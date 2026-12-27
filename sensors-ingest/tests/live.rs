//! The whole service in process against a real Mosquitto and the real schema: MQTT to rows end to end, acknowledged
//! (nothing redelivered after a restart), a persistent session that keeps what was published while the ingest was
//! down, a new device subscribed without a restart, garbage dead-lettered; and a reader alone whose queue has no room
//! for longer than its keepalive (its session and acknowledgements kept). Needs TEST_MQTT_HOST (tests/run.sh starts
//! a broker with users `ingest`/`ingest-pw` and `dev`/`dev-pw`).
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic, clippy::indexing_slicing, clippy::await_holding_lock)]

mod common;

use common::*;
use rumqttc::{AsyncClient, Event, MqttOptions, Packet, QoS};
use sensors_ingest::config::ConnCfg;
use sensors_ingest::mqtt::{self, Queue};
use sensors_ingest::service::{Envelope, Room, Settings, Shared};
use sensors_ingest::supervisor::{self, Options};
use sensors_ingest::ts::{Duration, Ts};
use std::sync::{Arc, Mutex};
use tokio::sync::{mpsc, watch};
use uuid::Uuid;

static SERIAL: Mutex<()> = Mutex::new(());
fn serial() -> std::sync::MutexGuard<'static, ()> {
    SERIAL.lock().unwrap_or_else(|p| p.into_inner())
}

fn broker() -> Option<String> {
    match std::env::var("TEST_MQTT_HOST") {
        Ok(h) if !h.is_empty() => Some(h),
        _ => {
            assert!(std::env::var("REQUIRE_DB").is_err(), "REQUIRE_DB is set but TEST_MQTT_HOST is not");
            eprintln!("SKIPPED: TEST_MQTT_HOST not set");
            None
        }
    }
}

struct Running {
    stop: watch::Sender<bool>,
    task: tokio::task::JoinHandle<Result<(), String>>,
}

fn start(url: &str, secrets: &std::path::Path) -> Running {
    let mut s = Settings::new(url);
    s.role = Some("sensors_ingest".into());
    s.batch_ms = 100;
    s.config_poll = std::time::Duration::from_secs(2);
    let opts = Options {
        settings: s,
        secrets_dir: secrets.to_path_buf(),
        ca_file: "/etc/ssl/certs/ca-certificates.crt".into(),
        queue_capacity: 10_000,
        queue_bytes: sensors_ingest::service::QUEUE_BYTES,
        http_addr: None,
    };
    let (stop, rx) = watch::channel(false);
    Running { stop, task: tokio::spawn(supervisor::run(opts, rx)) }
}

impl Running {
    async fn stop(self) {
        self.stop.send(true).unwrap();
        tokio::time::timeout(std::time::Duration::from_secs(30), self.task).await.unwrap().unwrap().unwrap();
    }
}

/// Publishes QoS 1 messages and waits until the broker acknowledged every one.
async fn publish(host: &str, msgs: &[(String, Vec<u8>)]) {
    let mut o = MqttOptions::new(format!("pub-{}", Uuid::new_v4()), host, 1883);
    o.set_credentials("dev", "dev-pw").set_inflight(500).set_max_packet_size(300 * 1024, 300 * 1024);
    let (c, mut el) = AsyncClient::new(o, 20_000);
    let n = msgs.len();
    let poller = tokio::spawn(async move {
        let mut acked = 0;
        while acked < n {
            match el.poll().await {
                Ok(Event::Incoming(Packet::PubAck(_))) => acked += 1,
                Ok(_) => {}
                Err(e) => panic!("publisher: {e}"),
            }
        }
    });
    for (t, p) in msgs {
        c.publish(t.clone(), QoS::AtLeastOnce, false, p.clone()).await.unwrap();
    }
    tokio::time::timeout(std::time::Duration::from_secs(60), poller).await.unwrap().unwrap();
}

struct World {
    url: String,
    host: String,
    secrets: tempdir::Dir,
    fx: Fx,
    ch: i32,
}

mod tempdir {
    pub struct Dir(pub std::path::PathBuf);
    impl Drop for Dir {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }
}

async fn world(client_id: &str) -> Option<World> {
    let url = url()?;
    let host = broker()?;
    let a = admin(&url).await;
    reset(&a).await;
    let fx = base(&a, 3).await;
    a.execute(
        "UPDATE sensors_connection SET host = $1, client_id = $2 WHERE id = $3",
        &[&host, &client_id, &fx.connection],
    )
    .await
    .unwrap();
    let dev = Uuid::from_u128(0xD201);
    device(&a, &fx, dev, "ZZ-LIVE", "live/plc", fx.format).await;
    let (_, ch) = channel(&a, dev, "A", "/a", "", "all", 0.0, 60, None).await;
    let dir = std::env::temp_dir().join(format!("ingest-secrets-{}", Uuid::new_v4()));
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::write(dir.join("mqtt_ingest"), "ingest-pw\n").unwrap();
    Some(World { url, host, secrets: tempdir::Dir(dir), fx, ch })
}

fn plc(t: Ts, i: i64) -> (String, Vec<u8>) {
    ("live/plc".into(), serde_json::to_vec(&serde_json::json!({"ts": t.to_string(), "seq": i, "a": i})).unwrap())
}

async fn rows_until(a: &tokio_postgres::Client, sql: &str, want: i64) -> i64 {
    let mut got = 0;
    for _ in 0..300 {
        got = count(a, sql).await;
        if got >= want {
            return got;
        }
        tokio::time::sleep(std::time::Duration::from_millis(100)).await;
    }
    got
}

#[tokio::test]
async fn a_qos1_stream_is_stored_once_and_acknowledged_so_a_restart_redelivers_nothing() {
    let _g = serial();
    let Some(w) = world("ingest-live-1").await else { return };
    let a = admin(&w.url).await;
    let run = start(&w.url, &w.secrets.0);
    tokio::time::sleep(std::time::Duration::from_secs(2)).await;
    let t = Ts::now() - Duration::hours(1);
    let msgs: Vec<_> = (0..3000).map(|i| plc(t + Duration::milliseconds(i * 100), i)).collect();
    publish(&w.host, &msgs).await;
    let sql = format!("SELECT count(*) FROM sensors_reading WHERE channel_no = {}", w.ch);
    assert_eq!(rows_until(&a, &sql, 3000).await, 3000);
    run.stop().await;
    let st = a.query_one("SELECT connected, last_commit_at IS NOT NULL FROM sensors_ingest_status", &[]).await.unwrap();
    assert_eq!((st.get::<_, bool>(0), st.get::<_, bool>(1)), (false, true));
    // a restart: had any message not been acknowledged the broker would redeliver it as a LATE row
    let run = start(&w.url, &w.secrets.0);
    tokio::time::sleep(std::time::Duration::from_secs(4)).await;
    run.stop().await;
    assert_eq!(count(&a, &sql).await, 3000);
    let late: i64 = count(&a, "SELECT count(*) FROM sensors_reading WHERE quality & 8 <> 0").await;
    assert_eq!(late, 0);
    let dev = a.query_one("SELECT accepted_total, last_seq FROM sensors_device_state", &[]).await.unwrap();
    assert_eq!((dev.get::<_, i64>(0), dev.get::<_, Option<i64>>(1)), (3000, Some(2999)));
}

#[tokio::test]
async fn messages_published_while_the_ingest_is_down_arrive_after_it_comes_back() {
    let _g = serial();
    let Some(w) = world("ingest-live-2").await else { return };
    let a = admin(&w.url).await;
    // a first run makes the persistent session and its subscription
    let run = start(&w.url, &w.secrets.0);
    tokio::time::sleep(std::time::Duration::from_secs(2)).await;
    run.stop().await;
    let t = Ts::now() - Duration::hours(1);
    let msgs: Vec<_> = (0..500).map(|i| plc(t + Duration::seconds(i), i)).collect();
    publish(&w.host, &msgs).await;
    let run = start(&w.url, &w.secrets.0);
    let sql = format!("SELECT count(*) FROM sensors_reading WHERE channel_no = {}", w.ch);
    assert_eq!(rows_until(&a, &sql, 500).await, 500);
    run.stop().await;
}

/// A device whose format has no time path, with one channel at /a; its channel number.
async fn undated(a: &tokio_postgres::Client, fx: &Fx, n: u128, topic: &str, reduction: &str, deadband: f64) -> i32 {
    let format = Uuid::from_u128(0xF300 + n);
    format_row(a, format, &format!("undated {n}"), "object", "", "iso8601", "", "", "", "").await;
    let dev = Uuid::from_u128(0xD300 + n);
    device(a, fx, dev, &format!("ZZ-UNDATED-{n}"), topic, format).await;
    channel(a, dev, "A", "/a", "", reduction, deadband, 60, None).await.1
}

fn value(topic: &str, v: i64) -> (String, Vec<u8>) {
    (topic.into(), format!("{{\"a\": {v}}}").into_bytes())
}

/// ING-V1: a backlog of messages without a device time comes off the broker at the speed the ingest reads, and several
/// are read in one microsecond. Each is a reading of its own: every value sent is stored, or counted in a run. Only an
/// optimised build reads that fast (Cargo.toml, `[profile.test]`): before the fix it lost up to a third of them here,
/// with nothing but `ignored_total` to say so.
#[tokio::test(flavor = "multi_thread")]
async fn a_burst_of_messages_without_a_device_time_loses_none() {
    let _g = serial();
    let Some(w) = world("ingest-live-burst").await else { return };
    let a = admin(&w.url).await;
    let all = undated(&a, &w.fx, 1, "live/burst", "all", 0.0).await;
    let band = undated(&a, &w.fx, 2, "live/band", "deadband", 1e9).await;
    let run = start(&w.url, &w.secrets.0);
    tokio::time::sleep(std::time::Duration::from_secs(2)).await;
    run.stop().await;
    let n: i64 = 9_000;
    publish(&w.host, &(0..n).map(|v| value("live/burst", v)).collect::<Vec<_>>()).await;
    publish(&w.host, &(0..n).map(|v| value("live/band", v)).collect::<Vec<_>>()).await;
    let run = start(&w.url, &w.secrets.0);
    let taken = "SELECT coalesce(sum(accepted_total), 0)::bigint FROM sensors_device_state";
    assert_eq!(rows_until(&a, taken, 2 * n).await, 2 * n);
    run.stop().await;
    let values = format!("SELECT count(DISTINCT value) FROM sensors_reading WHERE channel_no = {all}");
    let run_n = format!(
        "SELECT (SELECT sum(n) FROM sensors_reading WHERE channel_no = {band}) \
         + (SELECT run_n FROM sensors_channel_state WHERE channel_no = {band})"
    );
    assert_eq!((count(&a, &values).await, count(&a, &run_n).await), (n, n));
    assert_eq!(count(&a, "SELECT sum(ignored_total)::bigint FROM sensors_device_state").await, 0);
    // acknowledged: a restart brings none of them again (each would be a new reading, dated by its new arrival)
    let run = start(&w.url, &w.secrets.0);
    tokio::time::sleep(std::time::Duration::from_secs(3)).await;
    run.stop().await;
    assert_eq!(count(&a, &format!("SELECT count(*) FROM sensors_reading WHERE channel_no = {all}")).await, n);
}

/// Publishes one retained message, and returns once the broker has it.
async fn retain(host: &str, topic: &str, qos: QoS, payload: &str) {
    let mut o = MqttOptions::new(format!("pub-{}", Uuid::new_v4()), host, 1883);
    o.set_credentials("dev", "dev-pw");
    let (c, mut el) = AsyncClient::new(o, 10);
    c.publish(topic, qos, true, payload).await.unwrap();
    // a QoS 1 message after it on the same connection: its PUBACK says that both arrived
    c.publish("live/none", QoS::AtLeastOnce, false, "{}").await.unwrap();
    let mut left = if qos == QoS::AtMostOnce { 1 } else { 2 };
    while left > 0 {
        if let Event::Incoming(Packet::PubAck(_)) = el.poll().await.unwrap() {
            left -= 1;
        }
    }
}

/// ING-1: a retained message without a device time is one reading, however often the broker sends its stored copy again
/// (every reconnect), and the channel does not come back to life by it. The copy that is the only one (QoS 0, published
/// while the ingest was off) is kept as a dead letter with its value.
#[tokio::test]
async fn a_retained_message_is_one_reading_and_its_only_copy_is_not_lost() {
    let _g = serial();
    let Some(w) = world(&format!("ingest-live-kept-{}", Uuid::new_v4())).await else { return };
    let a = admin(&w.url).await;
    let topic = format!("live/kept-{}", Uuid::new_v4()); // the broker keeps what an earlier run left on its own
    let ch = undated(&a, &w.fx, 1, &topic, "all", 0.0).await;
    let two = std::time::Duration::from_secs(2);
    let run = start(&w.url, &w.secrets.0);
    tokio::time::sleep(two).await;
    retain(&w.host, &topic, QoS::AtLeastOnce, "{\"a\": 7.0}").await;
    let rows = format!("SELECT count(*) FROM sensors_reading WHERE channel_no = {ch}");
    assert_eq!(rows_until(&a, &rows, 1).await, 1);
    run.stop().await;
    let seen = format!(
        "SELECT s.last_good_at, d.last_message_at FROM sensors_channel_state s, sensors_device_state d \
         WHERE s.channel_no = {ch}"
    );
    let state = |r: &tokio_postgres::Row| (r.get::<_, Option<Ts>>(0), r.get::<_, Option<Ts>>(1));
    let before = state(&a.query_one(&seen, &[]).await.unwrap());
    for _ in 0..3 {
        let run = start(&w.url, &w.secrets.0);
        tokio::time::sleep(two).await;
        run.stop().await;
    }
    let ignored = "SELECT sum(ignored_total)::bigint FROM sensors_device_state";
    let dead = "SELECT count(*) FROM sensors_dead_letter";
    assert_eq!((count(&a, &rows).await, count(&a, ignored).await, count(&a, dead).await), (1, 3, 0));
    assert_eq!(state(&a.query_one(&seen, &[]).await.unwrap()), before, "neither the probe nor its device was heard");
    // two more while the ingest is off, QoS 0: the broker queues neither, its stored copy is the last one's only trace
    retain(&w.host, &topic, QoS::AtMostOnce, "{\"a\": 6.1}").await;
    retain(&w.host, &topic, QoS::AtMostOnce, "{\"a\": 5.2}").await;
    let run = start(&w.url, &w.secrets.0);
    rows_until(&a, dead, 1).await;
    run.stop().await;
    let kept = a.query("SELECT reason, payload FROM sensors_dead_letter", &[]).await.unwrap();
    let kept: Vec<(String, Vec<u8>)> = kept.iter().map(|r| (r.get(0), r.get(1))).collect();
    assert_eq!(kept, vec![("missing_time".to_string(), b"{\"a\": 5.2}".to_vec())]);
    assert_eq!(count(&a, &rows).await, 1);
    assert_eq!(state(&a.query_one(&seen, &[]).await.unwrap()), before);
}

/// When the newest good value of a channel came that is known to be new, and the newest value.
async fn good(a: &tokio_postgres::Client, ch: i32) -> (Option<Ts>, Option<f64>) {
    let sql = "SELECT last_good_at, last_value FROM sensors_channel_state WHERE channel_no = $1";
    a.query_opt(sql, &[&ch]).await.unwrap().map_or((None, None), |r| (r.get(0), r.get(1)))
}

/// ING-6: a backlog without device times is dated by its arrival, all of it now. Every message is stored, also the ones
/// beyond the broker's window (20,000), and the probe that stopped meanwhile does not look alive; the one that goes on
/// sending does, soon, though a stream and a retained message (sent again at every SUBSCRIBE) keep coming.
#[tokio::test(flavor = "multi_thread")]
async fn a_backlog_does_not_make_a_silent_probe_look_alive() {
    let _g = serial();
    let Some(w) = world(&format!("ingest-live-backlog-{}", Uuid::new_v4())).await else { return };
    let a = admin(&w.url).await;
    let run = Uuid::new_v4();
    let [stopped, goes_on, kept] = ["stopped", "goes-on", "kept"].map(|t| format!("live/{t}-{run}"));
    let silent = undated(&a, &w.fx, 1, &stopped, "all", 0.0).await;
    let alive = undated(&a, &w.fx, 2, &goes_on, "all", 0.0).await;
    undated(&a, &w.fx, 3, &kept, "all", 0.0).await;
    let two = std::time::Duration::from_secs(2);
    let run = start(&w.url, &w.secrets.0);
    tokio::time::sleep(two).await;
    retain(&w.host, &kept, QoS::AtLeastOnce, "{\"a\": 7.0}").await;
    publish(&w.host, &[value(&stopped, -1)]).await;
    let one = format!("SELECT count(*) FROM sensors_reading WHERE channel_no = {silent}");
    assert_eq!(rows_until(&a, &one, 1).await, 1);
    run.stop().await;
    let before = good(&a, silent).await;
    assert!(before.0.is_some());
    let n: i64 = 25_000;
    publish(&w.host, &(0..n).map(|v| value(&stopped, v)).collect::<Vec<_>>()).await;
    let started = Ts::now();
    let run = start(&w.url, &w.secrets.0);
    let (host, stop) = (w.host.clone(), Arc::new(std::sync::atomic::AtomicBool::new(false)));
    let stream = tokio::spawn({
        let (stop, topic) = (stop.clone(), goes_on.clone());
        async move {
            while !stop.load(std::sync::atomic::Ordering::SeqCst) {
                publish(&host, &(0..20).map(|v| value(&topic, v)).collect::<Vec<_>>()).await;
                tokio::time::sleep(std::time::Duration::from_millis(100)).await;
            }
        }
    });
    let values =
        format!("SELECT count(DISTINCT value) FROM sensors_reading WHERE channel_no = {silent} AND value >= 0");
    assert_eq!(rows_until(&a, &values, n).await, n);
    let mut seen = None;
    for _ in 0..100 {
        seen = good(&a, alive).await.0;
        if seen.is_some() {
            break;
        }
        tokio::time::sleep(std::time::Duration::from_millis(100)).await;
    }
    stop.store(true, std::sync::atomic::Ordering::SeqCst);
    stream.await.unwrap();
    run.stop().await;
    assert!(seen > Some(started), "the probe that goes on sending is known to be alive: {seen:?}");
    #[allow(clippy::cast_precision_loss)]
    let newest = Some((n - 1) as f64);
    assert_eq!(good(&a, silent).await, (before.0, newest), "its newest value, and when it was last known to be new");
}

/// The same after a database outage: everything unacknowledged comes again, and how long it waited nobody knows.
#[tokio::test(flavor = "multi_thread")]
async fn what_waited_out_a_database_outage_does_not_look_new() {
    let _g = serial();
    let Some(w) = world(&format!("ingest-live-outage-{}", Uuid::new_v4())).await else { return };
    let a = admin(&w.url).await;
    let topic = format!("live/outage-{}", Uuid::new_v4());
    let ch = undated(&a, &w.fx, 1, &topic, "all", 0.0).await;
    let run = start(&w.url, &w.secrets.0);
    tokio::time::sleep(std::time::Duration::from_secs(2)).await;
    publish(&w.host, &[value(&topic, 1)]).await;
    let rows = format!("SELECT count(*) FROM sensors_reading WHERE channel_no = {ch}");
    assert_eq!(rows_until(&a, &rows, 1).await, 1);
    let before = good(&a, ch).await;
    let lock = admin(&w.url).await;
    lock.batch_execute("BEGIN; LOCK TABLE sensors_reading IN ACCESS EXCLUSIVE MODE").await.unwrap();
    publish(&w.host, &[value(&topic, 2), value(&topic, 3)]).await;
    let killed = "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE datname = current_database() \
                  AND wait_event_type = 'Lock' AND pid <> pg_backend_pid()";
    assert!(rows_until(&a, killed, 1).await >= 1, "the write waiting for the lock is cut off");
    tokio::time::sleep(std::time::Duration::from_secs(3)).await;
    lock.batch_execute("ROLLBACK").await.unwrap();
    assert_eq!(rows_until(&a, &rows, 3).await, 3);
    assert_eq!(good(&a, ch).await, (before.0, Some(3.0)));
    publish(&w.host, &[value(&topic, 4)]).await;
    assert_eq!(rows_until(&a, &rows, 4).await, 4);
    run.stop().await;
    let after = good(&a, ch).await;
    assert!(after.0 > before.0 && after.1 == Some(4.0), "the next live one is new: {after:?}");
}

/// ING-3: a payload format that no longer fits a device's channels (one object made a list, say) once unsubscribed the
/// device, and what it sent meanwhile was nowhere. Its topic stays: every message is a reading or a dead letter.
#[tokio::test]
async fn a_device_whose_format_does_not_fit_its_channels_keeps_its_topic() {
    let _g = serial();
    let Some(w) = world(&format!("ingest-live-format-{}", Uuid::new_v4())).await else { return };
    let a = admin(&w.url).await;
    let topic = format!("live/format-{}", Uuid::new_v4());
    let ch = undated(&a, &w.fx, 1, &topic, "all", 0.0).await;
    let format = Uuid::from_u128(0xF301);
    let run = start(&w.url, &w.secrets.0);
    let wait = std::time::Duration::from_secs(5); // the configuration is looked at every 2 s
    tokio::time::sleep(std::time::Duration::from_secs(2)).await;
    publish(&w.host, &[value(&topic, 1)]).await;
    let rows = format!("SELECT count(*) FROM sensors_reading WHERE channel_no = {ch}");
    assert_eq!(rows_until(&a, &rows, 1).await, 1);
    let shape = "UPDATE sensors_payload_format SET shape = $1, name_key = $2, value_key = $3 WHERE id = $4";
    a.execute(shape, &[&"array", &"n", &"v", &format]).await.unwrap();
    tokio::time::sleep(wait).await;
    publish(&w.host, &[value(&topic, 2), value(&topic, 3)]).await;
    let dead = "SELECT count(*) FROM sensors_dead_letter WHERE reason = 'no_channel_match'";
    assert_eq!(rows_until(&a, dead, 2).await, 2);
    a.execute(shape, &[&"object", &"", &"", &format]).await.unwrap();
    tokio::time::sleep(wait).await;
    publish(&w.host, &[value(&topic, 4)]).await;
    assert_eq!(rows_until(&a, &rows, 2).await, 2);
    run.stop().await;
    assert_eq!((good(&a, ch).await.1, count(&a, dead).await), (Some(4.0), 2));
}

#[tokio::test]
async fn a_new_device_is_subscribed_and_garbage_is_dead_lettered_without_a_restart() {
    let _g = serial();
    let Some(w) = world("ingest-live-3").await else { return };
    let a = admin(&w.url).await;
    let run = start(&w.url, &w.secrets.0);
    tokio::time::sleep(std::time::Duration::from_secs(2)).await;
    let dev = Uuid::from_u128(0xD202);
    device(&a, &w.fx, dev, "ZZ-LIVE-NEW", "live/+/probe", w.fx.format).await;
    let (_, ch2) = channel(&a, dev, "B", "/a", "", "all", 0.0, 60, None).await;
    tokio::time::sleep(std::time::Duration::from_secs(2)).await;
    let t = Ts::now() - Duration::minutes(5);
    let body = serde_json::to_vec(&serde_json::json!({"ts": t.to_string(), "a": 7})).unwrap();
    publish(&w.host, &[("live/hall/probe".into(), body), ("live/plc".into(), b"not json".to_vec())]).await;
    let sql = format!("SELECT count(*) FROM sensors_reading WHERE channel_no = {ch2}");
    assert_eq!(rows_until(&a, &sql, 1).await, 1);
    assert_eq!(rows_until(&a, "SELECT count(*) FROM sensors_dead_letter WHERE reason = 'not_json'", 1).await, 1);
    run.stop().await;
}

/// A reader of its own on the bundled broker (keepalive 5 s), with a queue the test holds.
fn park_reader(
    host: &str,
    client_id: &str,
    topic: &str,
    queue: Queue,
    shared: Arc<Shared>,
) -> sensors_ingest::mqtt::Reader {
    let conn = ConnCfg {
        connection_id: Uuid::new_v4(),
        host: host.into(),
        port: 1883,
        use_tls: false,
        username: "ingest".into(),
        secret_file: String::new(),
        client_id: client_id.into(),
        keepalive_s: 5,
        devices: vec![],
    };
    let reader = mqtt::spawn(&conn, Some("ingest-pw".into()), "", 0, queue, shared, 100).unwrap();
    reader.update_topics(&[topic.to_string()]);
    reader
}

async fn sessions(shared: &Shared, want: u64) {
    for _ in 0..100 {
        if shared.sessions.load(std::sync::atomic::Ordering::SeqCst) >= want {
            return;
        }
        tokio::time::sleep(std::time::Duration::from_millis(100)).await;
    }
    panic!("no session");
}

async fn next(rx: &mut mpsc::Receiver<Envelope>, secs: u64) -> Envelope {
    tokio::time::timeout(std::time::Duration::from_secs(secs), rx.recv()).await.expect("a message in time").unwrap()
}

/// REVIEW-impl-4 I1: a reader whose queue has no room for 20 s, four times its keepalive, keeps polling: its session
/// stays (one CONNACK), the PUBACK of a batch committed meanwhile reaches the broker (a resumed session redelivers
/// nothing), the QoS 1 messages that came meanwhile are queued in order once there is room, and a QoS 0 one behind
/// them is dropped and counted. Before, the reader stopped polling, the broker dropped it after 1.5 x keepalive, and
/// rumqttc threw the queued PUBACK away: the batch came again.
#[tokio::test]
async fn a_reader_waiting_for_room_keeps_its_session_and_its_acknowledgements_flowing() {
    let _g = serial();
    let Some(host) = broker() else { return };
    let topic = format!("live/park/{}", Uuid::new_v4());
    let client_id = format!("ingest-park-{}", Uuid::new_v4());
    let shared = Arc::new(Shared::default());
    let room = Room::new(1000);
    let (tx, mut rx) = mpsc::channel(100);
    let reader = park_reader(&host, &client_id, &topic, Queue { tx, room: room.clone() }, shared.clone());
    sessions(&shared, 1).await;
    tokio::time::sleep(std::time::Duration::from_secs(2)).await; // the subscription
    publish(&host, &[(topic.clone(), b"a".to_vec())]).await;
    let mut batch = next(&mut rx, 10).await; // the writer takes A into a batch
    assert_eq!(batch.msg.payload, b"a");
    batch.room = None;
    let hold = room.take(1000).await; // the queue has no room from now on, for 20 s
    publish(&host, &[(topic.clone(), b"b".to_vec()), (topic.clone(), b"c".to_vec())]).await;
    let mut o = MqttOptions::new(format!("pub-{}", Uuid::new_v4()), host.as_str(), 1883);
    o.set_credentials("dev", "dev-pw");
    let (qos0, mut el) = AsyncClient::new(o, 10);
    let poller = tokio::spawn(async move { while el.poll().await.is_ok() {} });
    qos0.publish(topic.clone(), QoS::AtMostOnce, false, b"q".to_vec()).await.unwrap();
    tokio::time::sleep(std::time::Duration::from_secs(1)).await;
    batch.ack.take().unwrap().ack(); // A's batch committed during the wait
    tokio::time::sleep(std::time::Duration::from_secs(19)).await;
    assert_eq!(shared.sessions.load(std::sync::atomic::Ordering::SeqCst), 1, "the broker never dropped the reader");
    assert!(rx.try_recv().is_err(), "no room: B and C wait, parked");
    assert_eq!(shared.qos0_dropped.load(std::sync::atomic::Ordering::SeqCst), 1, "Q behind them: dropped, counted");
    drop(hold);
    let mut b = next(&mut rx, 5).await;
    let mut c = next(&mut rx, 5).await;
    assert_eq!((b.msg.payload.as_slice(), c.msg.payload.as_slice()), (&b"b"[..], &b"c"[..]));
    b.ack.take().unwrap().ack();
    c.ack.take().unwrap().ack();
    tokio::time::sleep(std::time::Duration::from_secs(2)).await;
    assert!(rx.try_recv().is_err(), "nothing came twice");
    reader.disconnect(std::time::Duration::from_secs(5)).await;
    // the same session resumed: whatever was not acknowledged would come again now
    let (tx, mut rx) = mpsc::channel(100);
    let shared = Arc::new(Shared::default());
    let again = park_reader(&host, &client_id, &topic, Queue { tx, room: Room::new(1000) }, shared.clone());
    sessions(&shared, 1).await;
    assert_eq!(
        shared.resumed.load(std::sync::atomic::Ordering::SeqCst),
        1,
        "the session was resumed: a test that means it"
    );
    tokio::time::sleep(std::time::Duration::from_secs(3)).await;
    let redelivered: Vec<Vec<u8>> = std::iter::from_fn(|| rx.try_recv().ok()).map(|e| e.msg.payload).collect();
    assert!(redelivered.is_empty(), "redelivered after a resumed session: {redelivered:?}");
    again.disconnect(std::time::Duration::from_secs(5)).await;
    poller.abort();
}

/// Takes the reader's broker session over for a moment with a second client of the same id, as a gateway reboot or a
/// second ingest would: the broker drops the reader, which reconnects. `clean`: the takeover asks for a clean session,
/// so the broker discards the reader's session and the reader's next one starts empty. Returns whether the broker
/// still had the session when the takeover connected. Acknowledges nothing it is sent.
async fn take_over(host: &str, client_id: &str, clean: bool) -> bool {
    let mut o = MqttOptions::new(client_id, host, 1883);
    o.set_credentials("ingest", "ingest-pw").set_clean_session(clean).set_manual_acks(true);
    let (client, mut el) = AsyncClient::new(o, 100);
    let present = loop {
        match tokio::time::timeout(std::time::Duration::from_secs(10), el.poll()).await.expect("takeover in time") {
            Ok(Event::Incoming(Packet::ConnAck(ack))) => break ack.session_present,
            Ok(_) => {}
            Err(e) => panic!("takeover: {e}"),
        }
    };
    client.disconnect().await.unwrap();
    loop {
        match tokio::time::timeout(std::time::Duration::from_secs(10), el.poll()).await.expect("takeover ends") {
            Ok(Event::Outgoing(rumqttc::Outgoing::Disconnect)) | Err(_) => break present,
            Ok(_) => {}
        }
    }
}

/// What the queue holds within `secs`, in order (the writer's view).
async fn drain(rx: &mut mpsc::Receiver<Envelope>, secs: u64) -> Vec<Envelope> {
    let mut got = vec![];
    while let Ok(Some(e)) = tokio::time::timeout(std::time::Duration::from_secs(secs), rx.recv()).await {
        got.push(e);
    }
    got
}

fn bodies(envs: &[Envelope]) -> Vec<&[u8]> {
    envs.iter().map(|e| e.msg.payload.as_slice()).collect()
}

/// REVIEW-impl-5 I5-2: the broker session is taken over and resumed while B and C are parked. The resumed session
/// resends them (unacknowledged); they are not parked a second time (the parked list would double and reach its bound,
/// and the reader would stop polling again). Once there is room they are queued once each, in order; nothing is lost;
/// the reader keeps polling through a hold of three keepalives; their acknowledgements, sent on the resumed session,
/// leave nothing to redeliver.
#[tokio::test]
async fn a_resumed_session_while_messages_are_parked_parks_no_second_copy() {
    let _g = serial();
    let Some(host) = broker() else { return };
    let topic = format!("live/resume/{}", Uuid::new_v4());
    let client_id = format!("ingest-resume-{}", Uuid::new_v4());
    let shared = Arc::new(Shared::default());
    let room = Room::new(1000);
    let (tx, mut rx) = mpsc::channel(100);
    let reader = park_reader(&host, &client_id, &topic, Queue { tx, room: room.clone() }, shared.clone());
    sessions(&shared, 1).await;
    tokio::time::sleep(std::time::Duration::from_secs(2)).await;
    publish(&host, &[(topic.clone(), b"a".to_vec())]).await;
    let mut a = next(&mut rx, 10).await;
    a.room = None;
    let hold = room.take(1000).await;
    publish(&host, &[(topic.clone(), b"b".to_vec()), (topic.clone(), b"c".to_vec())]).await;
    a.ack.take().unwrap().ack(); // A committed: acknowledged on the session it came on
    tokio::time::sleep(std::time::Duration::from_secs(1)).await;
    assert!(take_over(&host, &client_id, false).await, "the broker kept the session: the reader's next one resumes it");
    sessions(&shared, 2).await;
    tokio::time::sleep(std::time::Duration::from_secs(2)).await; // the resumed session resends B and C
    assert!(shared.resumed.load(std::sync::atomic::Ordering::SeqCst) >= 1, "the reader's session was resumed");
    assert_eq!(shared.parked.load(std::sync::atomic::Ordering::SeqCst), 2, "B and C parked once, not twice");
    let settled = shared.sessions.load(std::sync::atomic::Ordering::SeqCst);
    tokio::time::sleep(std::time::Duration::from_secs(15)).await; // three keepalives without room
    assert_eq!(shared.sessions.load(std::sync::atomic::Ordering::SeqCst), settled, "the reader kept polling");
    assert!(rx.try_recv().is_err(), "no room: still parked");
    drop(hold);
    let mut got = drain(&mut rx, 3).await;
    assert_eq!(bodies(&got), [&b"b"[..], &b"c"[..]], "each once, in order");
    for e in &mut got {
        e.ack.take().expect("acknowledged on the resumed session").ack();
    }
    tokio::time::sleep(std::time::Duration::from_secs(1)).await;
    reader.disconnect(std::time::Duration::from_secs(5)).await;
    let (tx, mut rx) = mpsc::channel(100);
    let shared = Arc::new(Shared::default());
    let again = park_reader(&host, &client_id, &topic, Queue { tx, room: Room::new(1000) }, shared.clone());
    sessions(&shared, 1).await;
    assert_eq!(shared.resumed.load(std::sync::atomic::Ordering::SeqCst), 1, "resumed");
    let redelivered = drain(&mut rx, 3).await;
    assert!(redelivered.is_empty(), "redelivered after the resumed session: {:?}", bodies(&redelivered));
    again.disconnect(std::time::Duration::from_secs(5)).await;
}

/// REVIEW-impl-5 I5-2 and I5-3: the broker discards the reader's session while B and C are parked and A is in a batch
/// being written. The next session starts empty and numbers its messages from 1 again, so no acknowledgement of the
/// old session may go out on it: B and C are kept (nothing is lost) without their acknowledgements, and A's, sent
/// late, does not acknowledge D, the new session's message with A's old id. D, unacknowledged, comes again on the
/// next resumed session.
#[tokio::test]
async fn a_new_session_keeps_the_parked_messages_and_sends_no_acknowledgement_of_the_old_one() {
    let _g = serial();
    let Some(host) = broker() else { return };
    let topic = format!("live/fresh/{}", Uuid::new_v4());
    let client_id = format!("ingest-fresh-{}", Uuid::new_v4());
    let shared = Arc::new(Shared::default());
    let room = Room::new(1000);
    let (tx, mut rx) = mpsc::channel(100);
    let reader = park_reader(&host, &client_id, &topic, Queue { tx, room: room.clone() }, shared.clone());
    sessions(&shared, 1).await;
    tokio::time::sleep(std::time::Duration::from_secs(2)).await;
    publish(&host, &[(topic.clone(), b"a".to_vec())]).await;
    let mut a = next(&mut rx, 10).await; // the session's first message: packet id 1
    a.room = None;
    let hold = room.take(1000).await;
    publish(&host, &[(topic.clone(), b"b".to_vec()), (topic.clone(), b"c".to_vec())]).await;
    tokio::time::sleep(std::time::Duration::from_secs(1)).await;
    take_over(&host, &client_id, true).await; // a clean session: the broker discards the reader's
    sessions(&shared, 2).await;
    tokio::time::sleep(std::time::Duration::from_secs(2)).await; // subscribed again
    assert_eq!(shared.resumed.load(std::sync::atomic::Ordering::SeqCst), 0, "the broker discarded the session");
    assert_eq!(shared.parked.load(std::sync::atomic::Ordering::SeqCst), 2, "B and C kept");
    drop(hold);
    let got = drain(&mut rx, 3).await;
    assert_eq!(bodies(&got), [&b"b"[..], &b"c"[..]], "kept, in order");
    assert!(got.iter().all(|e| e.ack.is_none()), "an acknowledgement of the discarded session would ack another");
    assert!(got.iter().all(|e| e.kept.is_some()), "kept: counted as the only copy until written (REVIEW-impl-7 I7-1)");
    // D is the new session's first message: Mosquitto numbers a new client context from 1 again (its `last_mid`
    // starts at 0), so D gets A's packet id; the leg below means something only because of that (REVIEW-impl-6 I6-7).
    // On the code before the fix this test already failed earlier (B and C still had acknowledgements), so this leg
    // was never seen red on its own; `stale_acks` carries it.
    publish(&host, &[(topic.clone(), b"d".to_vec())]).await; // the new session's first message: packet id 1 again
    let d = next(&mut rx, 10).await;
    assert_eq!(d.msg.payload, b"d");
    a.ack.take().unwrap().ack(); // A's batch commits late: its acknowledgement belongs to the old session
    tokio::time::sleep(std::time::Duration::from_secs(1)).await;
    assert_eq!(shared.stale_acks.load(std::sync::atomic::Ordering::SeqCst), 1, "A's acknowledgement not sent");
    drop(d); // D not committed: not acknowledged
    reader.disconnect(std::time::Duration::from_secs(5)).await;
    let (tx, mut rx) = mpsc::channel(100);
    let shared = Arc::new(Shared::default());
    let again = park_reader(&host, &client_id, &topic, Queue { tx, room: Room::new(1000) }, shared.clone());
    sessions(&shared, 1).await;
    assert_eq!(shared.resumed.load(std::sync::atomic::Ordering::SeqCst), 1, "resumed");
    let redelivered = drain(&mut rx, 5).await;
    assert_eq!(bodies(&redelivered), [&b"d"[..]], "D was never acknowledged: it comes again");
    again.disconnect(std::time::Duration::from_secs(5)).await;
}
