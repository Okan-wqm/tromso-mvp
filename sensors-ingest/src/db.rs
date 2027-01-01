//! The database side of the ingest (plan S7b): sign in, the single-writer advisory lock, the channel states, and the
//! batch transaction that commits readings, states, device counters, dead letters and the ingest status together.
//! The caller acknowledges the batch's messages only after `write_batch` returned Ok (COMMIT done).

use crate::pipeline::{DeadLetter, Heard, Output, Reading};
use crate::reduce::State;
use crate::ts::{self, Ts};
use std::collections::HashMap;
use std::str::FromStr;
use tokio_postgres::{Client, Error, NoTls};
use uuid::Uuid;

/// `pg_advisory_lock` key held by the one active ingest (the bytes of "SENS"), from sensors/CONTRACT.md.
pub const LOCK_KEY: i64 = 1_397_050_963;

/// What the ingest says about one broker connection in `sensors_ingest_status`.
#[derive(Debug, Clone, PartialEq)]
pub struct Status {
    pub connection_id: Uuid,
    pub connected: bool,
    pub queue_depth: i32,
    pub version: String,
    /// QoS 0 messages dropped on a full queue since the ingest started (sensors_ingest_status.qos0_dropped).
    pub qos0_dropped: i64,
    /// Messages the database refused, dead-lettered bad_value, since the ingest started.
    pub poison_total: i64,
    /// Messages kept from a discarded broker session and not written yet (`service::Kept`; `Shared::stripped`).
    pub kept_unwritten: i64,
    /// Kept messages lost before they were written since the installation (continued over restarts; the upsert stamps
    /// `kept_lost_at` when it grows: REVIEW-followups-1 F1-1).
    pub kept_lost: i64,
}

#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct Written {
    pub readings_inserted: u64,
    /// Rows the key already held (a redelivered message): not stored twice.
    pub readings_existing: u64,
    pub dead_letters: u64,
}

/// Connects with a libpq-style connection string plus an optional password (read from a secret file by the caller,
/// never from the environment), spawns the connection driver, and optionally `SET ROLE`s (tests sign in as the
/// database owner and act as `sensors_ingest`). A statement that runs longer than 60 s is cancelled by the server, so
/// a stuck database cannot hold a batch (and its unacked messages) for ever.
pub async fn connect(
    conninfo: &str,
    password: Option<&str>,
    role: Option<&str>,
    timeout: std::time::Duration,
) -> Result<Client, Error> {
    let mut cfg = tokio_postgres::Config::from_str(conninfo)?;
    if let Some(p) = password {
        cfg.password(p);
    }
    cfg.connect_timeout(timeout)
        .keepalives(true)
        .keepalives_idle(std::time::Duration::from_secs(30))
        .application_name("sensors-ingest");
    let (client, connection) = cfg.connect(NoTls).await?;
    tokio::spawn(async move {
        if let Err(e) = connection.await {
            tracing::error!(error = %e, "database connection closed");
        }
    });
    client.batch_execute("SET statement_timeout = '60s'; SET lock_timeout = '30s'; SET TIME ZONE 'UTC'").await?;
    if let Some(r) = role {
        // a role name from our own configuration, quoted as an identifier
        client.batch_execute(&format!("SET ROLE \"{}\"", r.replace('"', "\"\""))).await?;
    }
    Ok(client)
}

/// Why the session must not write as the ingest, or None: the ingest writes only as its own least-privilege role
/// (`sensors_ingest`, its grants in Django's sensors migrations), never as a superuser or as the owner of the schema's
/// tables, who could bypass every grant and trigger (the data-layering audit, L-14). Asked once a connection is made,
/// before the writer lock.
pub async fn refused_role(client: &Client) -> Result<Option<String>, Error> {
    let row = client
        .query_one(
            "SELECT current_user::text, r.rolsuper, EXISTS (SELECT 1 FROM pg_tables WHERE schemaname = 'public' \
             AND tableowner = current_user) FROM pg_roles r WHERE r.rolname = current_user",
            &[],
        )
        .await?;
    let (role, superuser, owner): (String, bool, bool) = (row.try_get(0)?, row.try_get(1)?, row.try_get(2)?);
    Ok(if superuser {
        Some(format!("role {role} is a superuser: sign in as the ingest's own role (sensors_ingest)"))
    } else if owner {
        Some(format!("role {role} owns tables of the schema: sign in as the ingest's own role (sensors_ingest)"))
    } else {
        None
    })
}

/// Takes the single-writer lock without waiting; false when another session holds it.
pub async fn try_lock(client: &Client) -> Result<bool, Error> {
    client.query_one("SELECT pg_try_advisory_lock($1)", &[&LOCK_KEY]).await?.try_get(0)
}

/// The states of the given channels; channels without a row get the default (empty) state.
pub async fn load_states(client: &Client, channel_nos: &[i32]) -> Result<HashMap<i32, State>, Error> {
    let rows = client
        .query(
            "SELECT channel_no, last_seen_at, last_good_at, last_value, last_value_ts, last_quality, anchor_ts, \
             anchor_value, anchor_quality, run_n, run_sum, run_min, run_max, high_ts \
             FROM sensors_channel_state WHERE channel_no = ANY($1)",
            &[&channel_nos],
        )
        .await?;
    let mut out: HashMap<i32, State> = channel_nos.iter().map(|c| (*c, State::default())).collect();
    for r in rows {
        out.insert(
            r.try_get(0)?,
            State {
                last_seen_at: r.try_get(1)?,
                last_good_at: r.try_get(2)?,
                last_value: r.try_get(3)?,
                last_value_ts: r.try_get(4)?,
                last_quality: r.try_get(5)?,
                anchor_ts: r.try_get(6)?,
                anchor_value: r.try_get(7)?,
                anchor_quality: r.try_get(8)?,
                run_n: r.try_get(9)?,
                run_sum: r.try_get(10)?,
                run_min: r.try_get(11)?,
                run_max: r.try_get(12)?,
                high_ts: r.try_get(13)?,
                arrived: None,
            },
        );
    }
    Ok(out)
}

/// No conflict target: inferring the arbiter index needs SELECT on the key columns, which the role does not have;
/// the primary key `(channel_no, ts)` is the only unique index of the table, so the effect is the same.
const INSERT_READINGS: &str = "INSERT INTO sensors_reading (channel_no, ts, value, n, quality, run_sum, run_min, run_max) \
     SELECT * FROM UNNEST($1::int4[], $2::timestamptz[], $3::float8[], $4::int4[], $5::int2[], $6::float8[], \
     $7::float8[], $8::float8[]) ON CONFLICT DO NOTHING";

/// One reading per statement (see `write_batch`).
const INSERT_ONE_READING: &str = "INSERT INTO sensors_reading (channel_no, ts, value, n, quality, run_sum, run_min, run_max) \n     VALUES ($1, $2, $3, $4, $5, $6, $7, $8) ON CONFLICT DO NOTHING";

/// Chunks are compressed after 14 days (sensors/CONTRACT.md); a row younger than this many days lands in an
/// uncompressed chunk.
pub const COMPRESSION_HORIZON_DAYS: i64 = 13;

const UPSERT_STATES: &str = "INSERT INTO sensors_channel_state (channel_no, last_seen_at, last_good_at, last_value, \
     last_value_ts, last_quality, anchor_ts, anchor_value, anchor_quality, run_n, run_sum, run_min, run_max, high_ts) \
     SELECT * FROM UNNEST($1::int4[], $2::timestamptz[], $3::timestamptz[], $4::float8[], $5::timestamptz[], \
     $6::int2[], $7::timestamptz[], $8::float8[], $9::int2[], $10::int4[], $11::float8[], $12::float8[], \
     $13::float8[], $14::timestamptz[]) \
     ON CONFLICT (channel_no) DO UPDATE SET last_seen_at = EXCLUDED.last_seen_at, \
     last_good_at = EXCLUDED.last_good_at, last_value = EXCLUDED.last_value, last_value_ts = EXCLUDED.last_value_ts, \
     last_quality = EXCLUDED.last_quality, anchor_ts = EXCLUDED.anchor_ts, anchor_value = EXCLUDED.anchor_value, \
     anchor_quality = EXCLUDED.anchor_quality, run_n = EXCLUDED.run_n, run_sum = EXCLUDED.run_sum, \
     run_min = EXCLUDED.run_min, run_max = EXCLUDED.run_max, high_ts = EXCLUDED.high_ts";

const UPSERT_DEVICES: &str = "INSERT INTO sensors_device_state (device_id, last_message_at, last_seq, accepted_total, \
     late_total, dead_total, ignored_total) \
     SELECT * FROM UNNEST($1::uuid[], $2::timestamptz[], $3::int8[], $4::int8[], $5::int8[], $6::int8[], $7::int8[]) \
     ON CONFLICT (device_id) DO UPDATE SET \
     last_message_at = GREATEST(sensors_device_state.last_message_at, EXCLUDED.last_message_at), \
     last_seq = COALESCE(EXCLUDED.last_seq, sensors_device_state.last_seq), \
     accepted_total = sensors_device_state.accepted_total + EXCLUDED.accepted_total, \
     late_total = sensors_device_state.late_total + EXCLUDED.late_total, \
     dead_total = sensors_device_state.dead_total + EXCLUDED.dead_total, \
     ignored_total = sensors_device_state.ignored_total + EXCLUDED.ignored_total";

const UPSERT_DEAD: &str = "INSERT INTO sensors_dead_letter (connection_id, device_id, topic, reason, payload_sha256, \
     payload, payload_len, count, first_at, last_at) \
     SELECT * FROM UNNEST($1::uuid[], $2::uuid[], $3::text[], $4::text[], $5::text[], $6::bytea[], $7::int4[], \
     $8::int4[], $9::timestamptz[], $10::timestamptz[]) \
     ON CONFLICT (connection_id, topic, reason, payload_sha256) DO UPDATE SET \
     count = sensors_dead_letter.count + EXCLUDED.count, \
     last_at = GREATEST(sensors_dead_letter.last_at, EXCLUDED.last_at), \
     resolved_by_id = CASE WHEN EXCLUDED.last_at > sensors_dead_letter.resolved_at THEN NULL \
     ELSE sensors_dead_letter.resolved_by_id END, \
     resolved_at = CASE WHEN EXCLUDED.last_at > sensors_dead_letter.resolved_at THEN NULL \
     ELSE sensors_dead_letter.resolved_at END";

/// The status rows, upserted. `kept_lost_at` is stamped by the database whenever `kept_lost` grows: on a row that has
/// one, above its own total; on a new row, above every row's (a total carried from other rows is not a loss of now,
/// a loss before the first heartbeat is).
const UPSERT_STATUS: &str = "INSERT INTO sensors_ingest_status (connection_id, heartbeat_at, version, connected, \
     queue_depth, last_commit_at, qos0_dropped, poison_total, kept_unwritten, kept_lost, kept_lost_at) \
     SELECT c, now(), v, k, q, CASE WHEN $5 THEN now() END, d, p, w, l, \
     CASE WHEN l > (SELECT coalesce(max(kept_lost), 0) FROM sensors_ingest_status) THEN now() END \
     FROM UNNEST($1::uuid[], $2::text[], $3::bool[], $4::int4[], $6::int8[], $7::int8[], $8::int8[], $9::int8[]) \
     AS u(c, v, k, q, d, p, w, l) \
     ON CONFLICT (connection_id) DO UPDATE SET heartbeat_at = now(), version = EXCLUDED.version, \
     connected = EXCLUDED.connected, queue_depth = EXCLUDED.queue_depth, \
     last_commit_at = COALESCE(EXCLUDED.last_commit_at, sensors_ingest_status.last_commit_at), \
     qos0_dropped = EXCLUDED.qos0_dropped, poison_total = EXCLUDED.poison_total, \
     kept_unwritten = EXCLUDED.kept_unwritten, kept_lost = EXCLUDED.kept_lost, \
     kept_lost_at = CASE WHEN EXCLUDED.kept_lost > sensors_ingest_status.kept_lost THEN now() \
     ELSE sensors_ingest_status.kept_lost_at END";

async fn status_rows(
    client: &impl tokio_postgres::GenericClient,
    status: &[Status],
    committed: bool,
) -> Result<(), Error> {
    if status.is_empty() {
        return Ok(());
    }
    let ids: Vec<Uuid> = status.iter().map(|s| s.connection_id).collect();
    let versions: Vec<&str> = status.iter().map(|s| s.version.as_str()).collect();
    let connected: Vec<bool> = status.iter().map(|s| s.connected).collect();
    let depth: Vec<i32> = status.iter().map(|s| s.queue_depth.max(0)).collect();
    let dropped: Vec<i64> = status.iter().map(|s| s.qos0_dropped).collect();
    let poison: Vec<i64> = status.iter().map(|s| s.poison_total).collect();
    let unwritten: Vec<i64> = status.iter().map(|s| s.kept_unwritten.max(0)).collect();
    let lost: Vec<i64> = status.iter().map(|s| s.kept_lost.max(0)).collect();
    client
        .execute(
            UPSERT_STATUS,
            &[&ids, &versions, &connected, &depth, &committed, &dropped, &poison, &unwritten, &lost],
        )
        .await?;
    Ok(())
}

/// One transaction: readings (`ON CONFLICT DO NOTHING`), channel states (upsert), device counters (added), dead
/// letters (counted on conflict), the status of the given connections with `last_commit_at = now()`. Nothing is
/// written if any statement fails.
pub async fn write_batch(client: &mut Client, out: &Output, status: &[Status]) -> Result<Written, Error> {
    let tx = client.transaction().await?;
    let mut w = Written::default();
    if !out.readings.is_empty() {
        // TimescaleDB 2.17.2 drops every later row of a multi-row INSERT ... ON CONFLICT DO NOTHING once one row
        // conflicts inside a COMPRESSED chunk (tests/db.rs late_rows_and_duplicates...). Rows that can meet a
        // compressed chunk with a conflict - late rows, and anything older than the compression horizon - go one per
        // statement; the rest (forward rows of recent, uncompressed chunks) in one batched statement.
        // 13 days back is always in range; were it not, every row would take the one-per-statement path, the safe one
        let now = Ts::now();
        let horizon = ts::try_days(COMPRESSION_HORIZON_DAYS).and_then(|d| now.checked_sub(d)).unwrap_or(now);
        let (single, batch): (Vec<&Reading>, Vec<&Reading>) =
            out.readings.iter().partition(|x| x.row.quality & crate::quality::LATE != 0 || x.row.ts < horizon);
        if !batch.is_empty() {
            let r = &batch;
            let ch: Vec<i32> = r.iter().map(|x| x.channel_no).collect();
            let ts: Vec<Ts> = r.iter().map(|x| x.row.ts).collect();
            let v: Vec<f64> = r.iter().map(|x| x.row.value).collect();
            let n: Vec<i32> = r.iter().map(|x| x.row.n).collect();
            let q: Vec<i16> = r.iter().map(|x| x.row.quality).collect();
            let s: Vec<Option<f64>> = r.iter().map(|x| x.row.run_sum).collect();
            let mn: Vec<Option<f64>> = r.iter().map(|x| x.row.run_min).collect();
            let mx: Vec<Option<f64>> = r.iter().map(|x| x.row.run_max).collect();
            w.readings_inserted = tx.execute(INSERT_READINGS, &[&ch, &ts, &v, &n, &q, &s, &mn, &mx]).await?;
        }
        if !single.is_empty() {
            let one = tx.prepare(INSERT_ONE_READING).await?;
            for x in single {
                let r = &x.row;
                w.readings_inserted += tx
                    .execute(
                        &one,
                        &[&x.channel_no, &r.ts, &r.value, &r.n, &r.quality, &r.run_sum, &r.run_min, &r.run_max],
                    )
                    .await?;
            }
        }
        w.readings_existing = (out.readings.len() as u64).saturating_sub(w.readings_inserted);
    }
    if !out.states.is_empty() {
        let st: Vec<(&i32, &State)> = out.states.iter().collect();
        let ch: Vec<i32> = st.iter().map(|x| *x.0).collect();
        let col_t = |f: fn(&State) -> Option<Ts>| st.iter().map(|x| f(x.1)).collect::<Vec<_>>();
        let col_f = |f: fn(&State) -> Option<f64>| st.iter().map(|x| f(x.1)).collect::<Vec<_>>();
        let col_q = |f: fn(&State) -> Option<i16>| st.iter().map(|x| f(x.1)).collect::<Vec<_>>();
        let run_n: Vec<i32> = st.iter().map(|x| x.1.run_n).collect();
        tx.execute(
            UPSERT_STATES,
            &[
                &ch,
                &col_t(|s| s.last_seen_at),
                &col_t(|s| s.last_good_at),
                &col_f(|s| s.last_value),
                &col_t(|s| s.last_value_ts),
                &col_q(|s| s.last_quality),
                &col_t(|s| s.anchor_ts),
                &col_f(|s| s.anchor_value),
                &col_q(|s| s.anchor_quality),
                &run_n,
                &col_f(|s| s.run_sum),
                &col_f(|s| s.run_min),
                &col_f(|s| s.run_max),
                &col_t(|s| s.high_ts),
            ],
        )
        .await?;
    }
    if !out.devices.is_empty() {
        let d: Vec<_> = out.devices.iter().collect();
        let ids: Vec<Uuid> = d.iter().map(|x| *x.0).collect();
        let at: Vec<Option<Ts>> = d.iter().map(|x| x.1.last_message_at).collect();
        let seq: Vec<Option<i64>> = d.iter().map(|x| x.1.last_seq).collect();
        let acc: Vec<i64> = d.iter().map(|x| x.1.accepted).collect();
        let late: Vec<i64> = d.iter().map(|x| x.1.late).collect();
        let dead: Vec<i64> = d.iter().map(|x| x.1.dead).collect();
        let ign: Vec<i64> = d.iter().map(|x| x.1.ignored).collect();
        tx.execute(UPSERT_DEVICES, &[&ids, &at, &seq, &acc, &late, &dead, &ign]).await?;
    }
    // The dead letters in statements of at most DEAD_STATEMENT_BYTES of payload each: a letter refused as too old keeps
    // its whole message (up to 64 KiB), so one statement for a flood of them could pass PostgreSQL's 1 GB limit of a
    // message, and hold several copies of it in the writer's memory meanwhile.
    for d in dead_statements(&out.dead) {
        let conn: Vec<Uuid> = d.iter().map(|x| x.connection_id).collect();
        let dev: Vec<Option<Uuid>> = d.iter().map(|x| x.device_id).collect();
        let topic: Vec<&str> = d.iter().map(|x| x.topic.as_str()).collect();
        let reason: Vec<&str> = d.iter().map(|x| x.reason.as_str()).collect();
        let sha: Vec<&str> = d.iter().map(|x| x.payload_sha256.as_str()).collect();
        let payload: Vec<&[u8]> = d.iter().map(|x| x.payload.as_slice()).collect();
        let len: Vec<i32> = d.iter().map(|x| x.payload_len).collect();
        let count: Vec<i32> = d.iter().map(|x| x.count).collect();
        let first: Vec<Ts> = d.iter().map(|x| x.first_at).collect();
        let last: Vec<Ts> = d.iter().map(|x| x.last_at).collect();
        w.dead_letters += tx
            .execute(UPSERT_DEAD, &[&conn, &dev, &topic, &reason, &sha, &payload, &len, &count, &first, &last])
            .await?;
    }
    status_rows(&tx, status, true).await?;
    tx.commit().await?;
    Ok(w)
}

const KEEP_HEARD: &str = "WITH free AS MATERIALIZED (SELECT device_id FROM sensors_device_listening \
     WHERE device_id = ANY($1) FOR UPDATE SKIP LOCKED) \
     UPDATE sensors_device_listening AS l SET payload = h.payload, payload_len = h.payload_len, \
     received_at = h.received_at \
     FROM free, UNNEST($1::uuid[], $2::bytea[], $3::int4[], $4::timestamptz[]) \
     AS h(device_id, payload, payload_len, received_at) \
     WHERE l.device_id = free.device_id AND h.device_id = l.device_id AND h.received_at < l.until";

/// The newest message of each device somebody listens to, written over the one before (a statement of its own: the
/// readings are committed already, so they neither wait for it nor fail with it). A row a page holds just now is skipped,
/// not waited for: the device's next message finds it free.
pub async fn keep_heard(client: &Client, heard: &[Heard]) -> Result<u64, Error> {
    let ids: Vec<Uuid> = heard.iter().map(|h| h.device_id).collect();
    let payload: Vec<&[u8]> = heard.iter().map(|h| h.payload.as_slice()).collect();
    let len: Vec<i32> = heard.iter().map(|h| h.payload_len).collect();
    let at: Vec<Ts> = heard.iter().map(|h| h.received_at).collect();
    client.execute(KEEP_HEARD, &[&ids, &payload, &len, &at]).await
}

/// Payload bytes of the dead letters written in one statement.
pub const DEAD_STATEMENT_BYTES: usize = 8 * 1024 * 1024;

/// The dead letters in runs, in order, each run's payloads at most DEAD_STATEMENT_BYTES (a single larger letter, which
/// the table's CHECK never lets past 64 KiB, is a run of its own).
pub fn dead_statements(dead: &[DeadLetter]) -> Vec<Vec<&DeadLetter>> {
    let mut runs: Vec<Vec<&DeadLetter>> = Vec::new();
    let mut bytes = 0usize;
    for d in dead {
        match runs.last_mut() {
            Some(run) if bytes.saturating_add(d.payload.len()) <= DEAD_STATEMENT_BYTES => run.push(d),
            _ => {
                runs.push(vec![d]);
                bytes = 0;
            }
        }
        bytes = bytes.saturating_add(d.payload.len());
    }
    runs
}

/// The heartbeat: `sensors_ingest_status` rows with `heartbeat_at = now()`.
pub async fn write_status(client: &Client, status: &[Status]) -> Result<(), Error> {
    status_rows(client, status, false).await
}

/// A data or integrity error caused by the batch's content (SQLSTATE classes 22 and 23): retrying the same batch
/// fails again, so the caller isolates the message that causes it. Anything else (connection, server) is transient.
pub fn is_data_error(e: &Error) -> bool {
    e.code().is_some_and(|c| c.code().starts_with("22") || c.code().starts_with("23"))
}

/// The rows of `sensors_quality_flag`, in bit order.
pub async fn quality_flags(client: &Client) -> Result<Vec<(i16, String, bool)>, Error> {
    let rows = client.query("SELECT bit, name, is_bad FROM sensors_quality_flag ORDER BY bit", &[]).await?;
    rows.iter().map(|r| Ok((r.try_get(0)?, r.try_get(1)?, r.try_get(2)?))).collect()
}

/// The column names of the contract view, in order.
pub async fn view_columns(client: &Client) -> Result<Vec<String>, Error> {
    let stmt = client.prepare("SELECT * FROM sensors_ingest_config LIMIT 0").await?;
    Ok(stmt.columns().iter().map(|c| c.name().to_string()).collect())
}

/// The counters the status rows already hold (the largest over the connections), so a restarted ingest continues
/// them instead of starting again at zero.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Counters {
    pub qos0_dropped: i64,
    pub poison_total: i64,
    /// Kept messages lost since the installation, those an unclean end left waiting included.
    pub kept_lost: i64,
    /// Of them, those an unclean end left waiting (`kept_unwritten` above 0: the process died without its stop), counted
    /// lost now.
    pub unclean: i64,
}

/// Reads the counters (`Counters`). Kept messages the last status said were waiting are gone with the process that
/// held them (a clean stop leaves 0): they are counted lost, and every row is set to that total and to nothing waiting,
/// in one statement, so they are counted once (REVIEW-followups-1 F1-1). Only the last writer's rows count (those
/// within 90 s of the newest heartbeat): a connection taken out of the configuration keeps an old row with an old
/// figure, set to nothing waiting here too (REVIEW-followups-2 F2-2).
pub async fn status_counters(client: &Client) -> Result<Counters, Error> {
    let r = client
        .query_one(
            "WITH was AS (SELECT coalesce(max(qos0_dropped), 0) AS d, coalesce(max(poison_total), 0) AS p, \
             coalesce(max(kept_lost), 0) AS l, \
             coalesce(max(kept_unwritten) FILTER (WHERE heartbeat_at >= \
             (SELECT max(heartbeat_at) FROM sensors_ingest_status) - interval '90 seconds'), 0) AS w \
             FROM sensors_ingest_status), \
             counted AS (UPDATE sensors_ingest_status SET kept_unwritten = 0, kept_lost = was.l + was.w, \
             kept_lost_at = CASE WHEN was.w > 0 THEN now() ELSE sensors_ingest_status.kept_lost_at END \
             FROM was WHERE was.w > 0 OR sensors_ingest_status.kept_unwritten > 0 RETURNING 1) \
             SELECT d, p, l + w, w FROM was",
            &[],
        )
        .await?;
    Ok(Counters {
        qos0_dropped: r.try_get(0)?,
        poison_total: r.try_get(1)?,
        kept_lost: r.try_get(2)?,
        unclean: r.try_get(3)?,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::model::DeadReason;

    fn letter(bytes: usize) -> DeadLetter {
        DeadLetter {
            connection_id: Uuid::from_u128(1),
            device_id: None,
            topic: "t".into(),
            reason: DeadReason::TooOld,
            payload_sha256: String::new(),
            payload: vec![b'x'; bytes],
            payload_len: i32::try_from(bytes).unwrap(),
            count: 1,
            first_at: Ts::now(),
            last_at: Ts::now(),
        }
    }

    #[test]
    fn dead_letters_go_in_statements_of_bounded_bytes_every_one_once_in_order() {
        // 300 whole too_old letters of 60 000 bytes (18 MB): never more than DEAD_STATEMENT_BYTES in one statement
        let dead: Vec<DeadLetter> = (0..300).map(|i| letter(60_000 + i)).collect();
        let runs = dead_statements(&dead);
        assert!(runs.len() >= 3);
        assert!(runs.iter().all(|r| r.iter().map(|d| d.payload.len()).sum::<usize>() <= DEAD_STATEMENT_BYTES));
        let flat: Vec<usize> = runs.iter().flatten().map(|d| d.payload.len()).collect();
        assert_eq!(flat, (0..300).map(|i| 60_000 + i).collect::<Vec<_>>());
        assert!(dead_statements(&[]).is_empty());
        // one letter larger than the bound (never past the CHECK's 64 KiB in practice) is a statement of its own
        let big = [letter(10), letter(DEAD_STATEMENT_BYTES + 1), letter(10)];
        assert_eq!(dead_statements(&big).iter().map(Vec::len).collect::<Vec<_>>(), vec![1, 1, 1]);
    }
}
