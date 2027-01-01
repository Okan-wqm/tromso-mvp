//! The writer against the real schema (Django migrations 0001/0002), acting as role `sensors_ingest`.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic, clippy::indexing_slicing, clippy::await_holding_lock)]

mod common;

use common::*;
use sensors_ingest::config::{self, SCHEMA_VERSION, VIEW_COLUMNS};
use sensors_ingest::db::{self, Status};
use sensors_ingest::model::DeadReason;
use sensors_ingest::pipeline::{self, DeadLimiter, Msg, Output, Reading};
use sensors_ingest::quality;
use sensors_ingest::reduce::{Row, State};
use sensors_ingest::ts::{Duration, Ts};
use std::collections::HashMap;
use std::sync::Mutex;
use uuid::Uuid;

/// The tests share one database: one at a time.
static SERIAL: Mutex<()> = Mutex::new(());

fn serial() -> std::sync::MutexGuard<'static, ()> {
    SERIAL.lock().unwrap_or_else(|p| p.into_inner())
}

fn t0() -> Ts {
    // twenty days ago at a whole second: before compression, reproducible keys
    let t = Ts::now() - Duration::days(20);
    Ts::from_unix_secs(t.unix_secs()).unwrap()
}

struct Setup {
    fx: Fx,
    dev: Uuid,
    ch_a: i32,
    ch_b: i32,
}

/// A device on `zz/plc` with two channels: A at /a (deadband 0.5, heartbeat 60 s, range 0..100) and B at /b (all).
async fn setup(a: &tokio_postgres::Client) -> Setup {
    reset(a).await;
    let fx = base(a, 1).await;
    let dev = Uuid::from_u128(0xD001);
    device(a, &fx, dev, "ZZ-PLC", "zz/plc", fx.format).await;
    let (_, ch_a) = channel(a, dev, "A", "/a", "", "deadband", 0.5, 60, Some((0.0, 100.0))).await;
    let (_, ch_b) = channel(a, dev, "B", "/b", "", "all", 0.0, 60, None).await;
    Setup { fx, dev, ch_a, ch_b }
}

fn msg(fx: &Fx, t: Ts, body: serde_json::Value) -> Msg {
    Msg {
        connection_id: fx.connection,
        topic: "zz/plc".into(),
        payload: serde_json::to_vec(&body).unwrap(),
        received_at: t,
        retained: false,
        waited: false,
    }
}

fn status(fx: &Fx) -> Vec<Status> {
    vec![Status {
        connection_id: fx.connection,
        connected: true,
        queue_depth: 3,
        version: "test".into(),
        qos0_dropped: 5,
        poison_total: 2,
        kept_unwritten: 1,
        kept_lost: 4,
    }]
}

/// Timestamps through the database driver, both ways, in the session's UTC (`db::connect`): microsecond precision
/// (finer is cut toward 2000-01-01, the protocol's zero), leap days, the years far from now, and what the driver refuses
/// to decode. Text in, text out (JSON as `/decode` writes it, PostgreSQL's own text): only the line naming the time
/// type differs between the chrono implementation and its replacement.
#[tokio::test]
async fn timestamps_round_trip_through_the_driver_at_microsecond_precision() {
    type Ts = sensors_ingest::ts::Ts;
    let Some(url) = url() else { return };
    let a = admin(&url).await;
    let cases = [
        // (as the ingest holds it, as PostgreSQL stores it, as the ingest reads it back)
        ("2026-11-04T12:00:00Z", "2026-11-04 12:00:00+00", "2026-11-04T12:00:00Z"),
        ("2024-02-29T23:59:59.999999Z", "2024-02-29 23:59:59.999999+00", "2024-02-29T23:59:59.999999Z"),
        ("2026-11-04T12:00:00.1234567Z", "2026-11-04 12:00:00.123456+00", "2026-11-04T12:00:00.123456Z"),
        ("2026-11-04T12:00:00.000001Z", "2026-11-04 12:00:00.000001+00", "2026-11-04T12:00:00.000001Z"),
        ("2026-03-29T01:30:00Z", "2026-03-29 01:30:00+00", "2026-03-29T01:30:00Z"),
        ("2026-10-25T01:30:00Z", "2026-10-25 01:30:00+00", "2026-10-25T01:30:00Z"),
        ("2000-01-01T00:00:00Z", "2000-01-01 00:00:00+00", "2000-01-01T00:00:00Z"),
        ("1999-12-31T23:59:59.9999995Z", "2000-01-01 00:00:00+00", "2000-01-01T00:00:00Z"),
        ("2000-01-01T00:00:00.0000005Z", "2000-01-01 00:00:00+00", "2000-01-01T00:00:00Z"),
        ("1970-01-01T00:00:00Z", "1970-01-01 00:00:00+00", "1970-01-01T00:00:00Z"),
        ("1969-12-31T23:59:59.999999Z", "1969-12-31 23:59:59.999999+00", "1969-12-31T23:59:59.999999Z"),
        ("0001-01-01T00:00:00Z", "0001-01-01 00:00:00+00", "0001-01-01T00:00:00Z"),
        ("0000-12-31T23:59:59Z", "0001-12-31 23:59:59+00 BC", "0000-12-31T23:59:59Z"),
        ("-4713-11-24T00:00:00Z", "4714-11-24 00:00:00+00 BC", "-4713-11-24T00:00:00Z"),
        ("9999-12-31T23:59:59.999999Z", "9999-12-31 23:59:59.999999+00", "9999-12-31T23:59:59.999999Z"),
        ("+10000-01-01T00:00:00Z", "10000-01-01 00:00:00+00", "+10000-01-01T00:00:00Z"),
        ("+262142-12-31T23:59:59.999999Z", "262142-12-31 23:59:59.999999+00", "+262142-12-31T23:59:59.999999Z"),
    ];
    for (held, stored, back) in cases {
        let t: Ts = serde_json::from_value(serde_json::json!(held)).unwrap();
        let text: String = a.query_one("SELECT $1::timestamptz::text", &[&t]).await.unwrap().get(0);
        assert_eq!(text, stored, "{held} to the database");
        let read: Ts = a.query_one("SELECT $1::text::timestamptz", &[&text]).await.unwrap().get(0);
        assert_eq!(serde_json::to_value(read).unwrap(), serde_json::json!(back), "{held} read back");
        // and as an array element (the batch statements bind arrays)
        let arr: String = a.query_one("SELECT ($1::timestamptz[])[1]::text", &[&vec![t]]).await.unwrap().get(0);
        assert_eq!(arr, stored, "{held} in an array");
    }
    // outside PostgreSQL's range the server refuses the value
    let t: Ts = serde_json::from_value(serde_json::json!("-4714-01-01T00:00:00Z")).unwrap();
    assert!(a.query_one("SELECT $1::timestamptz::text", &[&t]).await.is_err());
    // the driver refuses to decode what the ingest cannot hold: the infinities and years after 262142
    for text in ["infinity", "-infinity", "262143-01-01 00:00:00+00", "294276-12-31 23:59:59.999999+00"] {
        let r = a.query_one("SELECT $1::text::timestamptz", &[&text]).await.unwrap();
        let e = r.try_get::<_, Ts>(0).expect_err(text);
        let cause = std::error::Error::source(&e).map(ToString::to_string);
        assert_eq!(cause.as_deref(), Some("value too large to decode"), "{text}: {e}");
        assert!(r.try_get::<_, Option<Ts>>(0).is_err(), "{text} as an option");
    }
    assert_eq!(a.query_one("SELECT NULL::timestamptz", &[]).await.unwrap().get::<_, Option<Ts>>(0), None);
}

#[tokio::test]
async fn the_contract_view_columns_and_quality_flags_equal_the_ingest_copy() {
    let Some(url) = url() else { return };
    let _g = serial();
    let c = ingest(&url).await;
    assert_eq!(db::view_columns(&c).await.unwrap(), VIEW_COLUMNS.to_vec());
    let flags = db::quality_flags(&c).await.unwrap();
    let mine: Vec<(i16, String, bool)> = quality::FLAGS.iter().map(|f| (f.0, f.1.to_string(), f.2)).collect();
    assert_eq!(flags, mine);
}

#[tokio::test]
async fn config_loads_through_the_view_with_epochs_and_routes() {
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let s = setup(&a).await;
    let arr = Uuid::from_u128(0xF0A1);
    format_row(&a, arr, "array fmt", "array", "/t", "epoch_ms", "", "/items", "n", "v").await;
    let probe = Uuid::from_u128(0xD002);
    device(&a, &s.fx, probe, "ZZ-PROBE", "zz/+/probe", arr).await;
    let (do_id, ch_do) = channel(&a, probe, "DO", "", "do", "deadband", 0.1, 300, None).await;
    let t1 = t0();
    a.execute(
        "INSERT INTO sensors_calibration (valid_from, gain, \"offset\", performed_by, note, created_at, channel_id) \
         VALUES ($1, 2, 1, '', '', now(), $2), ($3, 3, 0, '', '', now(), $2)",
        &[&t1, &do_id, &(t1 + Duration::days(1))],
    )
    .await
    .unwrap();
    let mut c = ingest(&url).await;
    let cfg = config::load(&mut c).await.unwrap();
    assert!(cfg.rejected.is_empty(), "{:?}", cfg.rejected);
    assert_eq!(cfg.contract.schema_version, SCHEMA_VERSION);
    assert_eq!((cfg.contract.future_skew_s, cfg.contract.late_limit_days), (60, 60));
    let mut nos = cfg.channel_nos();
    nos.sort();
    assert_eq!(nos, vec![s.ch_a, s.ch_b, ch_do]);
    let d = cfg.route(s.fx.connection, "zz/hall/probe").unwrap();
    assert_eq!(d.device_id, probe);
    let ch = &d.channels[0];
    assert_eq!(ch.epochs.len(), 2);
    assert_eq!((ch.epochs[0].valid_from, ch.epochs[0].a, ch.epochs[0].b), (None, 2.0, 1.0));
    assert_eq!((ch.epochs[1].valid_from, ch.epochs[1].a), (Some(t1 + Duration::days(1)), 3.0));
    assert_eq!(cfg.route(s.fx.connection, "zz/plc").unwrap().device_id, s.dev);
    // the epoch moved with every change, and the contract row says so
    assert!(cfg.contract.config_epoch > 0);
}

#[tokio::test]
async fn one_writer_holds_the_lock() {
    let Some(url) = url() else { return };
    let _g = serial();
    let c1 = ingest(&url).await;
    let c2 = ingest(&url).await;
    assert!(db::try_lock(&c1).await.unwrap());
    assert!(!db::try_lock(&c2).await.unwrap());
    drop(c1);
    // the server releases a session lock when the session ends
    let mut got = false;
    for _ in 0..50 {
        if db::try_lock(&c2).await.unwrap() {
            got = true;
            break;
        }
        tokio::time::sleep(std::time::Duration::from_millis(100)).await;
    }
    assert!(got);
}

#[tokio::test]
async fn a_batch_commits_readings_states_devices_dead_letters_and_status_and_a_redelivery_adds_no_row() {
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let s = setup(&a).await;
    let mut c = ingest(&url).await;
    let cfg = config::load(&mut c).await.unwrap();
    let t = t0();
    let msgs: Vec<Msg> = (0..10)
        .map(|i| {
            let ti = t + Duration::seconds(i);
            msg(&s.fx, ti, serde_json::json!({"ts": ti.to_string(), "seq": i, "a": 10.0 + 0.1 * i as f64, "b": i}))
        })
        .chain([Msg {
            connection_id: s.fx.connection,
            topic: "zz/plc".into(),
            payload: b"{bad".to_vec(),
            received_at: t,
            retained: false,
            waited: false,
        }])
        .chain([Msg {
            connection_id: s.fx.connection,
            topic: "zz/none".into(),
            payload: b"{}".to_vec(),
            received_at: t,
            retained: false,
            waited: false,
        }])
        .collect();
    let committed = db::load_states(&c, &cfg.channel_nos()).await.unwrap();
    assert!(committed.values().all(|st| *st == State::default()));
    let out = pipeline::process(&cfg, &committed, &mut DeadLimiter::new(100), &msgs);
    let w = db::write_batch(&mut c, &out, &status(&s.fx)).await.unwrap();
    assert_eq!(w.readings_inserted as usize, out.readings.len());
    assert_eq!(w.readings_existing, 0);
    assert_eq!(count(&a, "SELECT count(*) FROM sensors_reading").await, out.readings.len() as i64);
    // A: 10.0 stored, 10.1..10.4 suppressed, 10.5 stored with n = 6
    let n_a: i64 =
        a.query_one("SELECT sum(n)::int8 FROM sensors_reading WHERE channel_no = $1", &[&s.ch_a]).await.unwrap().get(0);
    assert_eq!(n_a, 6);
    let loaded = db::load_states(&c, &[s.ch_a, s.ch_b]).await.unwrap();
    assert_eq!(loaded[&s.ch_a], out.states[&s.ch_a]);
    assert_eq!(loaded[&s.ch_b], out.states[&s.ch_b]);
    let dev = a
        .query_one(
            "SELECT accepted_total, late_total, dead_total, last_seq, last_message_at FROM sensors_device_state WHERE device_id = $1",
            &[&s.dev],
        )
        .await
        .unwrap();
    assert_eq!((dev.get::<_, i64>(0), dev.get::<_, i64>(1), dev.get::<_, i64>(2)), (10, 0, 1));
    assert_eq!(dev.get::<_, Option<i64>>(3), Some(9));
    let dl = a.query("SELECT reason, device_id, count FROM sensors_dead_letter ORDER BY reason", &[]).await.unwrap();
    let dl: Vec<(String, Option<Uuid>, i32)> = dl.iter().map(|r| (r.get(0), r.get(1), r.get(2))).collect();
    assert_eq!(dl, vec![("no_route".into(), None, 1), ("not_json".into(), Some(s.dev), 1)]);
    let st = a
        .query_one("SELECT connected, queue_depth, version, last_commit_at IS NOT NULL FROM sensors_ingest_status", &[])
        .await
        .unwrap();
    assert_eq!(
        (st.get::<_, bool>(0), st.get::<_, i32>(1), st.get::<_, String>(2), st.get::<_, bool>(3)),
        (true, 3, "test".into(), true)
    );

    // the same messages again (a redelivery after a crash between COMMIT and PUBACK)
    let committed: HashMap<i32, State> = out.states.clone().into_iter().collect();
    let out2 = pipeline::process(&cfg, &committed, &mut DeadLimiter::new(100), &msgs);
    assert!(out2.readings.iter().all(|r| r.row.quality & quality::LATE != 0));
    let w2 = db::write_batch(&mut c, &out2, &status(&s.fx)).await.unwrap();
    // stored rows conflict; the last message (at the newest time) is a duplicate; the other seven suppressed A
    // samples (10.1-10.4, 10.6-10.8) come back as LATE rows: the bounded residual of plan risk 2
    assert_eq!(w2.readings_inserted, 7);
    assert_eq!(w2.readings_existing as usize, out2.readings.len() - 7);
    let counts = a.query("SELECT count FROM sensors_dead_letter ORDER BY reason", &[]).await.unwrap();
    assert_eq!(counts.iter().map(|r| r.get::<_, i32>(0)).collect::<Vec<_>>(), vec![2, 2]);
    let dev =
        a.query_one("SELECT accepted_total, late_total, ignored_total FROM sensors_device_state", &[]).await.unwrap();
    assert_eq!((dev.get::<_, i64>(0), dev.get::<_, i64>(1), dev.get::<_, i64>(2)), (20, 9, 1));
}

#[tokio::test]
async fn a_failing_statement_writes_nothing_and_is_a_data_error() {
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let s = setup(&a).await;
    let mut c = ingest(&url).await;
    let good = Row { ts: t0(), value: 1.0, n: 1, quality: 0, run_sum: None, run_min: None, run_max: None };
    // n = 2 without run statistics breaks the table's CHECK
    let bad = Row { ts: t0() + Duration::seconds(1), n: 2, ..good };
    let mut out = Output {
        readings: vec![Reading { channel_no: s.ch_a, row: good }, Reading { channel_no: s.ch_a, row: bad }],
        ..Output::default()
    };
    out.states.insert(s.ch_a, State { run_n: 3, ..State::default() });
    let e = db::write_batch(&mut c, &out, &status(&s.fx)).await.unwrap_err();
    assert!(db::is_data_error(&e), "{e:?}");
    assert_eq!(count(&a, "SELECT count(*) FROM sensors_reading").await, 0);
    assert_eq!(count(&a, "SELECT count(*) FROM sensors_channel_state").await, 0);
    assert_eq!(count(&a, "SELECT count(*) FROM sensors_ingest_status").await, 0);
    // the session is usable afterwards
    out.readings.pop();
    db::write_batch(&mut c, &out, &status(&s.fx)).await.unwrap();
    assert_eq!(count(&a, "SELECT count(*) FROM sensors_reading").await, 1);
}

#[tokio::test]
async fn the_heartbeat_writes_status_without_a_commit_time() {
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let s = setup(&a).await;
    let c = ingest(&url).await;
    db::write_status(&c, &status(&s.fx)).await.unwrap();
    let r = a.query_one("SELECT heartbeat_at, last_commit_at FROM sensors_ingest_status", &[]).await.unwrap();
    let first: Ts = r.get(0);
    assert!(r.get::<_, Option<Ts>>(1).is_none());
    tokio::time::sleep(std::time::Duration::from_millis(20)).await;
    let mut st = status(&s.fx);
    st[0].connected = false;
    db::write_status(&c, &st).await.unwrap();
    let r = a.query_one("SELECT heartbeat_at, connected FROM sensors_ingest_status", &[]).await.unwrap();
    assert!(r.get::<_, Ts>(0) > first);
    assert!(!r.get::<_, bool>(1));
    let c = a.query_one("SELECT qos0_dropped, poison_total FROM sensors_ingest_status", &[]).await.unwrap();
    assert_eq!((c.get::<_, i64>(0), c.get::<_, i64>(1)), (5, 2), "the counters reach the overview");
    // the kept messages (REVIEW-followups-1 F1-1): the first row with a total is stamped (a loss before the first
    // heartbeat is one); the same total again is not, nor a new row carrying the total the others have; a growth
    // is stamped
    let kept = "SELECT kept_unwritten, kept_lost, kept_lost_at FROM sensors_ingest_status WHERE connection_id = $1";
    let r = a.query_one(kept, &[&s.fx.connection]).await.unwrap();
    let first: Option<Ts> = r.get(2);
    assert_eq!((r.get::<_, i64>(0), r.get::<_, i64>(1), first.is_some()), (1, 4, true));
    let client = ingest(&url).await;
    let other = Uuid::from_u128(0x0E77);
    let mut both = st.clone();
    both.push(Status { connection_id: other, ..st[0].clone() });
    db::write_status(&client, &both).await.unwrap();
    let r = a.query_one(kept, &[&s.fx.connection]).await.unwrap();
    assert_eq!(r.get::<_, Option<Ts>>(2), first, "the same total: no new loss");
    let r = a.query_one(kept, &[&other]).await.unwrap();
    assert_eq!(r.get::<_, Option<Ts>>(2), None, "a new row carrying the total is not a loss");
    st[0].kept_lost = 5;
    db::write_status(&client, &st).await.unwrap();
    let r = a.query_one(kept, &[&s.fx.connection]).await.unwrap();
    assert!(r.get::<_, Option<Ts>>(2) > first, "a growth is stamped");
}

#[tokio::test]
async fn the_dead_letter_flood_is_capped_and_readings_never_are() {
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let s = setup(&a).await;
    let mut c = ingest(&url).await;
    let cfg = config::load(&mut c).await.unwrap();
    let t = t0();
    let mut msgs: Vec<Msg> = (0..30)
        .map(|i| Msg {
            connection_id: s.fx.connection,
            topic: "zz/plc".into(),
            payload: format!("junk {i}").into_bytes(),
            received_at: t,
            retained: false,
            waited: false,
        })
        .collect();
    msgs.extend((0..30).map(|i| {
        let ti = t + Duration::seconds(i);
        msg(&s.fx, ti, serde_json::json!({"ts": ti.to_string(), "b": i}))
    }));
    let out = pipeline::process(&cfg, &HashMap::new(), &mut DeadLimiter::new(10), &msgs);
    db::write_batch(&mut c, &out, &status(&s.fx)).await.unwrap();
    assert_eq!(count(&a, "SELECT count(*) FROM sensors_dead_letter").await, 11);
    assert_eq!(count(&a, "SELECT count::int8 FROM sensors_dead_letter WHERE payload_sha256 = 'overflow'").await, 20);
    assert_eq!(count(&a, "SELECT count(*) FROM sensors_reading").await, 30);
    let r = a
        .query_one(
            "SELECT payload_sha256, payload, payload_len FROM sensors_dead_letter WHERE payload = 'junk 0'::bytea",
            &[],
        )
        .await
        .unwrap();
    assert_eq!(r.get::<_, String>(0), pipeline::sha256_hex(b"junk 0"));
    assert_eq!(r.get::<_, i32>(2), 6);
}

/// Messages refused as too old hold readings (owner's rule: no reading is ever lost): the writer stores each whole, past
/// 4096 bytes and past the hour's cap, through the table's CHECK, in byte-bounded statements, and the readings of the
/// batch's other devices go in beside them.
#[tokio::test]
async fn messages_refused_as_too_old_are_stored_whole_and_uncapped() {
    // A flood: 300 too_old messages of about 60 KB (18 MB, more than one dead-letter statement holds: they go in
    // byte-bounded statements, db::DEAD_STATEMENT_BYTES) beside the readings of another device in the same batch. Every
    // letter is kept whole on its own row, and the other device's readings are stored with them.
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let s = setup(&a).await;
    let other = Uuid::from_u128(0xD002);
    device(&a, &s.fx, other, "ZZ-OTHER", "zz/other", s.fx.format).await;
    let (_, ch_other) = channel(&a, other, "O", "/b", "", "all", 0.0, 60, None).await;
    let mut c = ingest(&url).await;
    let cfg = config::load(&mut c).await.unwrap();
    let t = t0();
    let old = t - Duration::days(cfg.contract.late_limit_days + 1);
    let pad = "x".repeat(60_000);
    let mut msgs: Vec<Msg> = (0..300)
        .map(|i| msg(&s.fx, t, serde_json::json!({"ts": (old + Duration::seconds(i)).to_string(), "b": i, "pad": pad})))
        .collect();
    let flood: usize = msgs.iter().map(|m| m.payload.len()).sum();
    assert!(flood > 2 * db::DEAD_STATEMENT_BYTES);
    msgs.extend((0..50).map(|i| {
        let ti = t + Duration::seconds(i);
        Msg { topic: "zz/other".into(), ..msg(&s.fx, ti, serde_json::json!({"ts": ti.to_string(), "b": i})) }
    }));
    let out = pipeline::process(&cfg, &HashMap::new(), &mut DeadLimiter::new(10), &msgs);
    db::write_batch(&mut c, &out, &status(&s.fx)).await.unwrap();
    assert_eq!(count(&a, "SELECT count(*) FROM sensors_dead_letter WHERE reason = 'too_old'").await, 300);
    assert_eq!(count(&a, "SELECT count(*) FROM sensors_dead_letter WHERE payload_sha256 = 'overflow'").await, 0);
    assert_eq!(count(&a, &format!("SELECT count(*) FROM sensors_reading WHERE channel_no = {ch_other}")).await, 50);
    assert_eq!(count(&a, "SELECT count(*) FROM sensors_reading").await, 50);
    let rows = a
        .query("SELECT payload, payload_len FROM sensors_dead_letter WHERE reason = 'too_old' ORDER BY payload", &[])
        .await
        .unwrap();
    let mut sent: Vec<Vec<u8>> = msgs.iter().take(300).map(|m| m.payload.clone()).collect();
    sent.sort();
    let kept: Vec<Vec<u8>> = rows.iter().map(|r| r.get::<_, Vec<u8>>(0)).collect();
    assert_eq!(kept, sent);
    assert!(rows.iter().all(|r| usize::try_from(r.get::<_, i32>(1)).unwrap() > 60_000));
}

/// Late data and redeliveries into a COMPRESSED chunk (20 days back; compression runs after 14) and into a recent
/// uncompressed one (5 days back): new keys are stored, existing keys are not stored twice, as the role.
#[tokio::test]
async fn late_rows_and_duplicates_reach_compressed_and_recent_chunks() {
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let s = setup(&a).await;
    let mut c = ingest(&url).await;
    let old = Ts::from_unix_secs((Ts::now() - Duration::days(20)).unix_secs()).unwrap();
    let row = |ts: Ts, v: f64| Reading {
        channel_no: s.ch_b,
        row: Row { ts, value: v, n: 1, quality: 0, run_sum: None, run_min: None, run_max: None },
    };
    let first = Output {
        readings: (0..10).map(|i| row(old + Duration::seconds(i * 10), i as f64)).collect(),
        ..Output::default()
    };
    db::write_batch(&mut c, &first, &status(&s.fx)).await.unwrap();
    let compressed: i64 = a
        .query_one(
            "SELECT count(compress_chunk(ch, if_not_compressed => true)) FROM show_chunks('sensors_reading', older_than => now() - interval '12 days') ch",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    assert!(compressed >= 1, "a chunk 20 days back was compressed");
    let recent = Ts::from_unix_secs((Ts::now() - Duration::days(5)).unix_secs()).unwrap();
    let late = Output {
        readings: vec![
            row(old + Duration::seconds(5), 0.5),   // new key inside the compressed chunk
            row(old + Duration::seconds(10), 99.0), // existing key: a redelivery, not stored twice
            row(recent, 7.0),                       // five days late, uncompressed chunk
            row(recent, 7.0),                       // the same key twice in one batch
        ],
        ..Output::default()
    };
    let w = db::write_batch(&mut c, &late, &status(&s.fx)).await.unwrap();
    assert_eq!((w.readings_inserted, w.readings_existing), (2, 2));
    let v: f64 = a
        .query_one(
            "SELECT value FROM sensors_reading WHERE channel_no = $1 AND ts = $2",
            &[&s.ch_b, &(old + Duration::seconds(10))],
        )
        .await
        .unwrap()
        .get(0);
    assert_eq!(v, 1.0, "the stored row is kept, never overwritten");
    assert_eq!(count(&a, "SELECT count(*) FROM sensors_reading").await, 12);
}

#[tokio::test]
async fn the_ingest_role_cannot_read_readings_or_configuration() {
    let Some(url) = url() else { return };
    let _g = serial();
    let c = ingest(&url).await;
    for sql in [
        "SELECT 1 FROM sensors_reading LIMIT 1",
        "SELECT 1 FROM sensors_channel LIMIT 1",
        "SELECT 1 FROM sensors_credential LIMIT 1",
        // of who listens to a device: until when, and only its message is written, never the time nor a row
        "SELECT payload FROM sensors_device_listening",
        "UPDATE sensors_device_listening SET until = now()",
        "INSERT INTO sensors_device_listening (device_id, until) VALUES (gen_random_uuid(), now())",
        "DELETE FROM sensors_device_listening",
    ] {
        let e = c.query(sql, &[]).await.unwrap_err();
        assert_eq!(e.code().map(|c| c.code()), Some("42501"), "{sql}");
    }
}

/// The statistics oracle through PostgreSQL: a long noisy stream with plateaus, written batch by batch through the
/// real writer; the rollup formulas (count-weighted sum, min, max over clean rows) plus the open run equal the
/// unreduced stream, overall and per hour bucket within the run-attribution bound.
#[tokio::test]
async fn statistics_oracle_through_the_database() {
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let s = setup(&a).await;
    let mut c = ingest(&url).await;
    let cfg = config::load(&mut c).await.unwrap();
    let mut committed = db::load_states(&c, &cfg.channel_nos()).await.unwrap();
    let mut lim = DeadLimiter::new(100);
    let t = t0();
    let mut x: u64 = 0x9E37_79B9_7F4A_7C15;
    let mut rnd = || {
        x ^= x << 13;
        x ^= x >> 7;
        x ^= x << 17;
        (x % 10_000) as f64 / 10_000.0
    };
    let mut v = 20.0;
    let mut values = Vec::new();
    let mut msgs = Vec::new();
    for i in 0..6000i64 {
        // plateaus: 2 of every 10 minutes flat
        if (i / 60) % 10 >= 2 {
            v += (rnd() - 0.5) * 0.4;
        }
        let v = v.clamp(1.0, 99.0);
        values.push(v);
        let ti = t + Duration::seconds(i);
        msgs.push(msg(&s.fx, ti, serde_json::json!({"ts": ti.to_string(), "a": v})));
    }
    for chunk in msgs.chunks(250) {
        let out = pipeline::process(&cfg, &committed, &mut lim, chunk);
        db::write_batch(&mut c, &out, &status(&s.fx)).await.unwrap();
        committed.extend(out.states);
    }
    let st = &committed[&s.ch_a];
    let r = a
        .query_one(
            "SELECT sum(n)::int8, sum(coalesce(run_sum, value)), min(coalesce(run_min, value)), \
             max(coalesce(run_max, value)), count(*) FROM sensors_reading WHERE channel_no = $1 AND quality & 240 = 0",
            &[&s.ch_a],
        )
        .await
        .unwrap();
    let n: i64 = r.get(0);
    let sum: f64 = r.get(1);
    let rows: i64 = r.get(4);
    assert_eq!(n + i64::from(st.run_n), values.len() as i64);
    let want: f64 = values.iter().sum();
    assert!((sum + st.run_sum.unwrap_or(0.0) - want).abs() < 1e-6 * want, "{sum} {want}");
    let mn = values.iter().cloned().fold(f64::INFINITY, f64::min);
    let mx = values.iter().cloned().fold(f64::NEG_INFINITY, f64::max);
    assert_eq!(r.get::<_, f64>(2).min(st.run_min.unwrap_or(f64::INFINITY)), mn);
    assert_eq!(r.get::<_, f64>(3).max(st.run_max.unwrap_or(f64::NEG_INFINITY)), mx);
    eprintln!(
        "oracle: {} samples stored as {rows} rows ({:.1} %)",
        values.len(),
        100.0 * rows as f64 / values.len() as f64
    );
    // per hour: each sample is counted at most two heartbeats (120 s) after it, so an hour's count differs from the
    // stream's by at most the samples of the last 120 s of the hour
    let hours = a
        .query(
            "SELECT time_bucket('1 hour', ts) AS h, sum(n)::int8 FROM sensors_reading WHERE channel_no = $1 \
             AND quality & 240 = 0 GROUP BY h ORDER BY h",
            &[&s.ch_a],
        )
        .await
        .unwrap();
    for h in hours {
        let start: Ts = h.get(0);
        let got: i64 = h.get(1);
        let direct = (0..values.len() as i64).filter(|i| {
            let ti = t + Duration::seconds(*i);
            ti >= start && ti < start + Duration::hours(1)
        });
        let direct = direct.count() as i64;
        assert!((got - direct).abs() <= 120, "hour {start}: {got} vs {direct}");
    }
    let _ = DeadReason::ALL;
}

#[tokio::test]
async fn the_ingest_writes_only_as_its_own_role() {
    let Some(url) = url() else { return };
    let _g = serial();
    // the tests' owner connection (a superuser that owns the schema) is refused; the ingest's role is not
    let a = admin(&url).await;
    assert!(db::refused_role(&a).await.unwrap().is_some());
    let c = ingest(&url).await;
    assert_eq!(db::refused_role(&c).await.unwrap(), None);
}

#[tokio::test]
async fn a_resolved_dead_letter_opens_again_when_its_message_comes_back_later() {
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let s = setup(&a).await;
    let mut c = ingest(&url).await;
    let cfg = config::load(&mut c).await.unwrap();
    let t = t0();
    let bad = |at: Ts| Msg {
        connection_id: s.fx.connection,
        topic: "zz/plc".into(),
        payload: b"{bad".to_vec(),
        received_at: at,
        retained: false,
        waited: false,
    };
    let out = |msgs: Vec<Msg>| pipeline::process(&cfg, &HashMap::new(), &mut DeadLimiter::new(100), &msgs);
    db::write_batch(&mut c, &out(vec![bad(t)]), &status(&s.fx)).await.unwrap();
    a.batch_execute("UPDATE sensors_dead_letter SET resolved_at = last_at").await.unwrap();
    let resolved = "SELECT count(*) FROM sensors_dead_letter WHERE resolved_at IS NOT NULL";
    // the same message delivered again (received when it first was): it was dealt with, it stays resolved
    db::write_batch(&mut c, &out(vec![bad(t)]), &status(&s.fx)).await.unwrap();
    assert_eq!(count(&a, resolved).await, 1);
    // it comes back after the resolution: its cause is not dealt with, the letter is open again (the default list)
    db::write_batch(&mut c, &out(vec![bad(t + Duration::seconds(60))]), &status(&s.fx)).await.unwrap();
    assert_eq!(count(&a, resolved).await, 0);
    assert_eq!(count(&a, "SELECT count::int8 FROM sensors_dead_letter").await, 3);
}

#[tokio::test]
async fn an_unclean_ends_waiting_messages_are_counted_once_at_the_start() {
    // REVIEW-followups-2 F2-6: the start counts the messages an unclean end left waiting, and in the same statement sets
    // every row to the new total and none waiting, so a second start (a crash before the first heartbeat) does not
    // count them again
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let s = setup(&a).await;
    a.execute(
        "INSERT INTO sensors_ingest_status (connection_id, heartbeat_at, kept_unwritten, kept_lost) \
         VALUES ($1, now(), 5, 1)",
        &[&s.fx.connection],
    )
    .await
    .unwrap();
    let c = ingest(&url).await;
    let first = db::status_counters(&c).await.unwrap();
    assert_eq!((first.kept_lost, first.unclean), (6, 5));
    let r = a.query_one("SELECT kept_unwritten, kept_lost FROM sensors_ingest_status", &[]).await.unwrap();
    assert_eq!((r.get::<_, i64>(0), r.get::<_, i64>(1)), (0, 6), "counted on the rows, none waiting");
    let again = db::status_counters(&c).await.unwrap();
    assert_eq!((again.kept_lost, again.unclean), (6, 0), "not counted twice");
}
