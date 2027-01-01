//! The writer loop against the real schema: acknowledgement only after COMMIT, database failure, poison isolation,
//! shutdown drain, restart continuity, configuration reload, the single-writer lock.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic, clippy::indexing_slicing, clippy::await_holding_lock)]

mod common;

use common::*;
use sensors_ingest::config;
use sensors_ingest::pipeline::{self, DeadLimiter, Msg};
use sensors_ingest::service::{self, Acker, Envelope, Event, Kept, Settings, Shared};
use sensors_ingest::ts::{Duration, Ts};
use std::collections::HashMap;
use std::sync::atomic::Ordering;
use std::sync::{Arc, Mutex};
use tokio::sync::{mpsc, watch};
use uuid::Uuid;

static SERIAL: Mutex<()> = Mutex::new(());
fn serial() -> std::sync::MutexGuard<'static, ()> {
    SERIAL.lock().unwrap_or_else(|p| p.into_inner())
}

fn t0() -> Ts {
    let t = Ts::now() - Duration::days(20);
    Ts::from_unix_secs(t.unix_secs()).unwrap()
}

/// Records (message id, commits seen by the writer at the moment of the ack).
#[derive(Clone, Default)]
struct Log(Arc<Mutex<Vec<(u64, u64)>>>);
struct TestAck {
    id: u64,
    log: Log,
    shared: Arc<Shared>,
}
impl Acker for TestAck {
    fn ack(self: Box<Self>) {
        let commits = self.shared.commits.load(Ordering::SeqCst);
        self.log.0.lock().unwrap().push((self.id, commits));
    }
}
impl Log {
    fn ids(&self) -> Vec<u64> {
        self.0.lock().unwrap().iter().map(|x| x.0).collect()
    }
}

struct Harness {
    shared: Arc<Shared>,
    tx: mpsc::Sender<Envelope>,
    events: mpsc::UnboundedReceiver<Event>,
    stop: watch::Sender<bool>,
    task: tokio::task::JoinHandle<()>,
    log: Log,
    conn: Uuid,
}

fn settings(url: &str) -> Settings {
    let mut s = Settings::new(url);
    s.role = Some("sensors_ingest".into());
    s.batch_ms = 50;
    s.batch_max = 100;
    s.heartbeat = std::time::Duration::from_millis(300);
    s.config_poll = std::time::Duration::from_secs(2);
    s
}

fn start(s: Settings, conn: Uuid) -> Harness {
    let shared = Arc::new(Shared::default());
    let (tx, rx) = mpsc::channel(1000);
    let (etx, events) = mpsc::unbounded_channel();
    let (stop, srx) = watch::channel(false);
    let task = tokio::spawn(service::run(s, shared.clone(), rx, etx, srx));
    Harness { shared, tx, events, stop, task, log: Log::default(), conn }
}

impl Harness {
    async fn ready(&mut self) -> (u64, Arc<config::Config>) {
        loop {
            match tokio::time::timeout(std::time::Duration::from_secs(20), self.events.recv()).await {
                Ok(Some(Event::Ready { generation, config })) => return (generation, config),
                Ok(Some(_)) => {}
                other => panic!("no Ready: {other:?}"),
            }
        }
    }

    async fn send(&self, generation: u64, id: u64, topic: &str, body: serde_json::Value, t: Ts) {
        let msg = Msg {
            connection_id: self.conn,
            topic: topic.into(),
            payload: serde_json::to_vec(&body).unwrap(),
            received_at: t,
            retained: false,
            waited: false,
        };
        let ack = TestAck { id, log: self.log.clone(), shared: self.shared.clone() };
        self.tx
            .send(Envelope { generation, qos0: false, msg, ack: Some(Box::new(ack)), kept: None, room: None })
            .await
            .unwrap();
    }

    async fn wait_acked(&self, n: usize) {
        for _ in 0..200 {
            if self.log.ids().len() >= n {
                return;
            }
            tokio::time::sleep(std::time::Duration::from_millis(50)).await;
        }
        panic!("only {} of {n} acked", self.log.ids().len());
    }

    async fn stop(self) -> Log {
        self.stop.send(true).unwrap();
        tokio::time::timeout(std::time::Duration::from_secs(20), self.task).await.unwrap().unwrap();
        self.log
    }
}

async fn plc(a: &tokio_postgres::Client) -> (Fx, i32) {
    reset(a).await;
    let fx = base(a, 2).await;
    let dev = Uuid::from_u128(0xD101);
    device(a, &fx, dev, "ZZ-PLC2", "zz/plc", fx.format).await;
    let (_, ch) = channel(a, dev, "A", "/a", "", "deadband", 0.5, 60, None).await;
    (fx, ch)
}

fn body(t: Ts, v: f64) -> serde_json::Value {
    serde_json::json!({"ts": t.to_string(), "a": v})
}

#[tokio::test]
async fn messages_are_acknowledged_only_after_their_batch_is_committed_and_in_order() {
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let (fx, ch) = plc(&a).await;
    let mut h = start(settings(&url), fx.connection);
    let (generation, cfg) = h.ready().await;
    assert_eq!(cfg.channel_nos(), vec![ch]);
    for i in 0..250u64 {
        h.send(
            generation,
            i,
            "zz/plc",
            body(t0() + Duration::seconds(i as i64), i as f64),
            t0() + Duration::seconds(i as i64),
        )
        .await;
    }
    h.wait_acked(250).await;
    let log = h.stop().await;
    let entries = log.0.lock().unwrap().clone();
    assert_eq!(log.ids(), (0..250).collect::<Vec<_>>());
    assert!(entries.iter().all(|(_, commits)| *commits >= 1));
    assert_eq!(count(&a, "SELECT count(*) FROM sensors_reading").await, 250);
    let st = a.query_one("SELECT connected FROM sensors_ingest_status", &[]).await.unwrap();
    assert!(!st.get::<_, bool>(0), "a stopped ingest says it is disconnected");
}

#[tokio::test]
async fn a_database_failure_acknowledges_nothing_and_asks_for_redelivery() {
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let (fx, _) = plc(&a).await;
    let mut h = start(settings(&url), fx.connection);
    let (g1, _) = h.ready().await;
    for i in 0..10u64 {
        h.send(g1, i, "zz/plc", body(t0() + Duration::seconds(i as i64), i as f64), t0() + Duration::seconds(i as i64))
            .await;
    }
    h.wait_acked(10).await;
    // the writer's session is killed (a database restart, a network cut)
    a.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE application_name = 'sensors-ingest' AND datname = current_database() AND pid <> pg_backend_pid()", &[])
        .await
        .unwrap();
    for i in 10..20u64 {
        h.send(g1, i, "zz/plc", body(t0() + Duration::seconds(i as i64), i as f64), t0() + Duration::seconds(i as i64))
            .await;
    }
    let mut asked = false;
    let g2 = loop {
        match tokio::time::timeout(std::time::Duration::from_secs(30), h.events.recv()).await.unwrap().unwrap() {
            Event::RedeliverRequired => asked = true,
            Event::Ready { generation, .. } => break generation,
            _ => {}
        }
    };
    assert!(asked);
    assert!(g2 > g1);
    tokio::time::sleep(std::time::Duration::from_millis(500)).await;
    assert_eq!(h.log.ids(), (0..10).collect::<Vec<_>>(), "nothing after the failure was acknowledged");
    // the broker redelivers 10..20 on the new sessions
    for i in 10..20u64 {
        h.send(
            g2,
            100 + i,
            "zz/plc",
            body(t0() + Duration::seconds(i as i64), i as f64),
            t0() + Duration::seconds(i as i64),
        )
        .await;
    }
    h.wait_acked(20).await;
    h.stop().await;
    assert_eq!(count(&a, "SELECT count(*) FROM sensors_reading").await, 20);
}

#[tokio::test]
async fn a_message_that_breaks_its_batch_is_isolated_and_dead_lettered_and_the_rest_committed() {
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let (fx, ch) = plc(&a).await;
    // stands for any unforeseen row the table refuses
    a.batch_execute(
        "CREATE OR REPLACE FUNCTION zz_poison() RETURNS trigger AS $$ BEGIN \
         RAISE EXCEPTION 'poison' USING ERRCODE = '23514'; END $$ LANGUAGE plpgsql; \
         DROP TRIGGER IF EXISTS zz_poison ON sensors_reading; \
         CREATE TRIGGER zz_poison BEFORE INSERT ON sensors_reading FOR EACH ROW WHEN (NEW.value = 666) \
         EXECUTE FUNCTION zz_poison();",
    )
    .await
    .unwrap();
    let mut h = start(settings(&url), fx.connection);
    let (g, _) = h.ready().await;
    for (i, v) in [1.0, 2.0, 666.0, 3.0, 4.0].iter().enumerate() {
        h.send(g, i as u64, "zz/plc", body(t0() + Duration::seconds(i as i64), *v), t0() + Duration::seconds(i as i64))
            .await;
    }
    h.wait_acked(5).await;
    let shared = h.shared.clone();
    h.stop().await;
    a.batch_execute("DROP TRIGGER zz_poison ON sensors_reading; DROP FUNCTION zz_poison()").await.unwrap();
    let vals: Vec<f64> = a
        .query("SELECT value FROM sensors_reading WHERE channel_no = $1 ORDER BY ts", &[&ch])
        .await
        .unwrap()
        .iter()
        .map(|r| r.get(0))
        .collect();
    assert_eq!(vals, vec![1.0, 2.0, 3.0, 4.0]);
    let dl = a.query_one("SELECT reason, count FROM sensors_dead_letter", &[]).await.unwrap();
    assert_eq!((dl.get::<_, String>(0), dl.get::<_, i32>(1)), ("bad_value".into(), 1));
    assert_eq!(shared.poison.load(Ordering::SeqCst), 1);
    let p: i64 = a.query_one("SELECT poison_total FROM sensors_ingest_status", &[]).await.unwrap().get(0);
    assert_eq!(p, 1, "the poison count reaches the status row");
    // the state stayed consistent: the poison value never became the anchor
    let anchor: f64 = a
        .query_one("SELECT anchor_value FROM sensors_channel_state WHERE channel_no = $1", &[&ch])
        .await
        .unwrap()
        .get(0);
    assert_eq!(anchor, 4.0);
}

#[tokio::test]
async fn a_batch_of_large_messages_is_committed_once_its_bytes_reach_the_bound() {
    // A flood of large messages (a backlog refused as too old, each kept whole) closes its batch by bytes, long before
    // its count or its time would: the writer's memory and a transaction stay bounded, and the acks keep flowing.
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let (fx, _) = plc(&a).await;
    let mut s = settings(&url);
    s.batch_ms = 60_000; // neither time ...
    s.batch_max = 10_000; // ... nor count cuts these batches
    s.batch_bytes = 200_000;
    let mut h = start(s, fx.connection);
    let (g, cfg) = h.ready().await;
    let old = t0() - Duration::days(cfg.contract.late_limit_days + 1);
    let pad = "x".repeat(60_000);
    for i in 0..8u64 {
        let at = old + Duration::seconds(i as i64);
        h.send(g, i, "zz/plc", serde_json::json!({"ts": at.to_string(), "a": 1.0, "pad": pad}), t0()).await;
    }
    h.wait_acked(8).await;
    assert!(h.shared.commits.load(Ordering::SeqCst) >= 2);
    let log = h.stop().await;
    assert_eq!(log.ids(), (0..8).collect::<Vec<_>>());
    assert_eq!(count(&a, "SELECT count(*) FROM sensors_dead_letter WHERE reason = 'too_old'").await, 8);
}

#[tokio::test]
async fn shutdown_commits_and_acknowledges_everything_queued() {
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let (fx, _) = plc(&a).await;
    let mut s = settings(&url);
    s.batch_ms = 60_000; // only size or shutdown cuts a batch
    s.batch_max = 10_000;
    let mut h = start(s, fx.connection);
    let (g, _) = h.ready().await;
    for i in 0..300u64 {
        h.send(
            g,
            i,
            "zz/plc",
            body(t0() + Duration::seconds(i as i64), (i * 7 % 13) as f64),
            t0() + Duration::seconds(i as i64),
        )
        .await;
    }
    let log = h.stop().await;
    assert_eq!(log.ids(), (0..300).collect::<Vec<_>>());
    let n: i64 = a.query_one("SELECT sum(n)::int8 FROM sensors_reading", &[]).await.unwrap().get(0);
    let run_n: i32 = a.query_one("SELECT run_n FROM sensors_channel_state", &[]).await.unwrap().get(0);
    assert_eq!(n + i64::from(run_n), 300);
}

#[tokio::test]
async fn a_restarted_ingest_continues_exactly_where_the_committed_state_left() {
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let (fx, ch) = plc(&a).await;
    let stream: Vec<(Ts, f64)> =
        (0..400i64).map(|i| (t0() + Duration::seconds(i * 7), ((i * 37) % 23) as f64 * 0.11)).collect();
    for (part, range) in [(0, 0..170usize), (1, 170..400)] {
        let mut h = start(settings(&url), fx.connection);
        let (g, _) = h.ready().await;
        for i in range.clone() {
            let (t, v) = stream[i];
            h.send(g, i as u64, "zz/plc", body(t, v), t).await;
        }
        h.wait_acked(range.len()).await;
        h.stop().await;
        let _ = part;
    }
    // the same stream through the pipeline in one go
    let mut c = ingest(&url).await;
    let cfg = config::load(&mut c).await.unwrap();
    let msgs: Vec<Msg> = stream
        .iter()
        .map(|(t, v)| Msg {
            connection_id: fx.connection,
            topic: "zz/plc".into(),
            payload: serde_json::to_vec(&body(*t, *v)).unwrap(),
            received_at: *t,
            retained: false,
            waited: false,
        })
        .collect();
    let out = pipeline::process(&cfg, &HashMap::new(), &mut DeadLimiter::new(10), &msgs);
    let want: Vec<(Ts, f64, i32, i16)> =
        out.readings.iter().map(|r| (r.row.ts, r.row.value, r.row.n, r.row.quality)).collect();
    let got: Vec<(Ts, f64, i32, i16)> = a
        .query("SELECT ts, value, n, quality FROM sensors_reading WHERE channel_no = $1 ORDER BY ts", &[&ch])
        .await
        .unwrap()
        .iter()
        .map(|r| (r.get(0), r.get(1), r.get(2), r.get(3)))
        .collect();
    assert_eq!(got, want);
}

#[tokio::test]
async fn a_configuration_change_is_picked_up_without_a_restart() {
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let (fx, _) = plc(&a).await;
    let mut h = start(settings(&url), fx.connection);
    let (g, _) = h.ready().await;
    let dev2 = Uuid::from_u128(0xD102);
    device(&a, &fx, dev2, "ZZ-NEW", "zz/new", fx.format).await;
    let (_, ch2) = channel(&a, dev2, "N", "/a", "", "all", 0.0, 60, None).await;
    let cfg = loop {
        match tokio::time::timeout(std::time::Duration::from_secs(10), h.events.recv()).await.unwrap().unwrap() {
            Event::ConfigChanged(c) if c.channel_nos().contains(&ch2) => break c,
            _ => {}
        }
    };
    assert!(cfg.route(fx.connection, "zz/new").is_some());
    h.send(g, 1, "zz/new", body(t0(), 5.0), t0()).await;
    h.wait_acked(1).await;
    h.stop().await;
    assert_eq!(count(&a, &format!("SELECT count(*) FROM sensors_reading WHERE channel_no = {ch2}")).await, 1);
}

/// Somebody listens to the device until then, as its form asks (Django `sensors.services.listen`).
async fn listen(a: &tokio_postgres::Client, device: Uuid, until: Ts) {
    a.execute("INSERT INTO sensors_device_listening (device_id, until) VALUES ($1, $2)", &[&device, &until])
        .await
        .unwrap();
}

/// What is kept of the device's newest message.
async fn kept_message(
    a: &impl tokio_postgres::GenericClient,
    device: Uuid,
) -> (Option<Vec<u8>>, Option<i32>, Option<Ts>) {
    let sql = "SELECT payload, payload_len, received_at FROM sensors_device_listening WHERE device_id = $1";
    let r = a.query_one(sql, &[&device]).await.unwrap();
    (r.get(0), r.get(1), r.get(2))
}

#[tokio::test]
async fn the_newest_message_is_kept_while_somebody_listens_and_no_reading_waits_for_it() {
    let Some(url) = url() else { return };
    let _g = serial();
    let mut a = admin(&url).await;
    let (fx, _) = plc(&a).await;
    let dev = Uuid::from_u128(0xD101);
    let mut h = start(settings(&url), fx.connection);
    let (g, _) = h.ready().await;
    let began = t0();
    let at = |s: i64| began + Duration::seconds(s);
    let said = |s: i64| {
        let bytes = serde_json::to_vec(&body(at(s), s as f64)).unwrap();
        let len = i32::try_from(bytes.len()).unwrap();
        (Some(bytes), Some(len), Some(at(s)))
    };
    listen(&a, dev, at(100)).await;
    loop {
        match tokio::time::timeout(std::time::Duration::from_secs(10), h.events.recv()).await.unwrap().unwrap() {
            Event::ConfigChanged(c) if c.route(fx.connection, "zz/plc").unwrap().listen_until == Some(at(100)) => break,
            _ => {}
        }
    }
    let epoch = count(&a, "SELECT config_epoch FROM sensors_contract").await;
    h.send(g, 1, "zz/plc", body(at(1), 1.0), at(1)).await;
    for _ in 0..200 {
        if kept_message(&a, dev).await == said(1) {
            break;
        }
        tokio::time::sleep(std::time::Duration::from_millis(50)).await;
    }
    assert_eq!(kept_message(&a, dev).await, said(1));
    // a page holds the row: the readings are committed and acknowledged all the same, their messages skipped (the
    // second's acknowledgement comes after the first one's message was tried)
    let tx = a.transaction().await.unwrap();
    tx.execute("SELECT 1 FROM sensors_device_listening FOR UPDATE", &[]).await.unwrap();
    for (id, s) in [(2, 2), (3, 3)] {
        h.send(g, id, "zz/plc", body(at(s), s as f64), at(s)).await;
        h.wait_acked(id as usize).await;
    }
    assert_eq!(kept_message(&tx, dev).await, said(1));
    tx.rollback().await.unwrap();
    // free again: the next one is kept, the one that comes once the time is over is not
    for (id, s) in [(4, 4), (5, 100)] {
        h.send(g, id, "zz/plc", body(at(s), s as f64), at(s)).await;
        h.wait_acked(id as usize).await;
    }
    assert_eq!(h.stop().await.ids(), [1, 2, 3, 4, 5]);
    assert_eq!(kept_message(&a, dev).await, said(4));
    assert_eq!(count(&a, "SELECT sum(n)::int8 FROM sensors_reading").await, 5, "every reading is stored");
    // what the ingest keeps is no change of the configuration: it would load it again at every message
    assert_eq!(count(&a, "SELECT config_epoch FROM sensors_contract").await, epoch);
}

#[tokio::test]
async fn another_contract_is_refused_by_its_version_and_a_running_ingest_goes_on_with_what_it_has() {
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let (fx, ch) = plc(&a).await;
    let mut h = start(settings(&url), fx.connection);
    let (g, _) = h.ready().await;
    // the contract before this one: its version, and a view without the newest column; a change of a device says so
    a.batch_execute(
        "ALTER VIEW sensors_ingest_config RENAME COLUMN listen_until TO not_yet; \
         UPDATE sensors_contract SET schema_version = 3; UPDATE sensors_device SET note = 'x'",
    )
    .await
    .unwrap();
    let mut c = ingest(&url).await;
    let refused = config::load(&mut c).await;
    tokio::time::sleep(std::time::Duration::from_millis(500)).await;
    h.send(g, 1, "zz/plc", body(t0(), 5.0), t0()).await;
    let mut redeliver = false;
    for _ in 0..100 {
        if !h.log.ids().is_empty() {
            break;
        }
        tokio::time::sleep(std::time::Duration::from_millis(50)).await;
    }
    while let Ok(e) = h.events.try_recv() {
        redeliver |= matches!(e, Event::RedeliverRequired);
    }
    let log = h.stop().await;
    a.batch_execute(
        "ALTER VIEW sensors_ingest_config RENAME COLUMN not_yet TO listen_until; \
         UPDATE sensors_contract SET schema_version = 4",
    )
    .await
    .unwrap();
    assert!(matches!(refused, Err(config::ConfigError::Version { found: 3, expected: 4 })), "{refused:?}");
    assert!(!redeliver, "no session was closed");
    assert_eq!(log.ids(), [1]);
    assert_eq!(count(&a, &format!("SELECT count(*) FROM sensors_reading WHERE channel_no = {ch}")).await, 1);
}

#[tokio::test]
async fn a_second_ingest_stands_by_until_the_first_stops() {
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let (fx, _) = plc(&a).await;
    let mut first = start(settings(&url), fx.connection);
    first.ready().await;
    let mut second = start(settings(&url), fx.connection);
    let ev = tokio::time::timeout(std::time::Duration::from_secs(10), second.events.recv()).await.unwrap().unwrap();
    assert!(matches!(ev, Event::Standby));
    assert!(!second.shared.ready.load(Ordering::SeqCst));
    first.stop().await;
    second.ready().await;
    assert!(second.shared.ready.load(Ordering::SeqCst));
    second.stop().await;
}

#[tokio::test]
async fn the_heartbeat_keeps_the_status_fresh_while_idle() {
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let (fx, _) = plc(&a).await;
    let mut h = start(settings(&url), fx.connection);
    h.ready().await;
    tokio::time::sleep(std::time::Duration::from_millis(400)).await;
    let first: Ts = a.query_one("SELECT heartbeat_at FROM sensors_ingest_status", &[]).await.unwrap().get(0);
    tokio::time::sleep(std::time::Duration::from_millis(800)).await;
    let later: Ts = a.query_one("SELECT heartbeat_at FROM sensors_ingest_status", &[]).await.unwrap().get(0);
    assert!(later > first);
    assert!(h.shared.last_db_ok.load(Ordering::SeqCst) > 0);
    h.stop().await;
}

#[tokio::test]
async fn no_heartbeat_is_written_while_a_reading_waits_in_memory_past_the_bound() {
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let (fx, ch) = plc(&a).await;
    let mut s = settings(&url);
    s.batch_ms = 3_600_000; // no setting takes it (env.rs): the writer that forgets its batch
    assert_eq!(s.wait_bound(), std::time::Duration::from_secs(70));
    let mut h = start(s, fx.connection);
    let (generation, _) = h.ready().await;
    let beat =
        async || -> Ts { a.query_one("SELECT heartbeat_at FROM sensors_ingest_status", &[]).await.unwrap().get(0) };
    let rows = async || -> i64 {
        a.query_one("SELECT count(*) FROM sensors_reading WHERE channel_no = $1", &[&ch]).await.unwrap().get(0)
    };
    // inside the bound: the heartbeat goes on
    let now = Ts::now();
    h.send(generation, 1, "zz/plc", body(now, 1.0), now).await;
    tokio::time::sleep(std::time::Duration::from_millis(400)).await;
    let first = beat().await;
    tokio::time::sleep(std::time::Duration::from_millis(800)).await;
    let last = beat().await;
    assert!(last > first);
    assert_eq!((rows().await, h.shared.waited_too_long()), (0, None));
    // past it (as if it came in 71 s ago): nothing says any more that readings are stored
    h.shared.waiting_since.store(Ts::now().unix_secs() - 71, Ordering::SeqCst);
    tokio::time::sleep(std::time::Duration::from_millis(600)).await;
    let held = beat().await;
    tokio::time::sleep(std::time::Duration::from_millis(800)).await;
    assert_eq!(beat().await, held);
    assert!(h.shared.waited_too_long().is_some_and(|waited| waited >= 71));
    // the stop stores it and waits for nothing any more
    let shared = h.shared.clone();
    assert_eq!(h.stop().await.ids(), vec![1]);
    assert_eq!((rows().await, shared.waited()), (1, 0));
    assert!(beat().await > held);
}

impl Harness {
    /// A message kept from a discarded broker session (no acknowledgement: its only copy is this one), of `generation`.
    async fn send_kept(&self, generation: u64, t: Ts) {
        self.send_kept_value(generation, t, 1.0).await;
    }

    async fn send_kept_value(&self, generation: u64, t: Ts, value: f64) {
        let msg = Msg {
            connection_id: self.conn,
            topic: "zz/plc".into(),
            payload: serde_json::to_vec(&body(t, value)).unwrap(),
            received_at: t,
            retained: false,
            waited: false,
        };
        let kept = Some(Kept::new(Some(self.shared.clone())));
        self.tx.send(Envelope { generation, qos0: false, msg, ack: None, kept, room: None }).await.unwrap();
    }

    async fn until_kept_lost(&self, n: u64) {
        for _ in 0..400 {
            if self.shared.kept_lost.load(Ordering::SeqCst) >= n {
                return;
            }
            tokio::time::sleep(std::time::Duration::from_millis(50)).await;
        }
        panic!("only {} of {n} kept messages counted lost", self.shared.kept_lost.load(Ordering::SeqCst));
    }
}

/// (kept_lost, kept_lost_at set, kept_unwritten) of the status row.
async fn kept_status(a: &tokio_postgres::Client) -> (i64, bool, i64) {
    let r = a
        .query_one("SELECT kept_lost, kept_lost_at IS NOT NULL, kept_unwritten FROM sensors_ingest_status", &[])
        .await
        .unwrap();
    (r.get(0), r.get(1), r.get(2))
}

/// The log lines of the test's own thread, as JSON (the writer task runs on it: a current-thread runtime).
#[derive(Clone, Default)]
struct Captured(Arc<Mutex<Vec<u8>>>);

impl std::io::Write for Captured {
    fn write(&mut self, b: &[u8]) -> std::io::Result<usize> {
        self.0.lock().unwrap().extend_from_slice(b);
        Ok(b.len())
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

impl Captured {
    fn start(&self) -> tracing::subscriber::DefaultGuard {
        let me = self.clone();
        tracing::subscriber::set_default(tracing_subscriber::fmt().json().with_writer(move || me.clone()).finish())
    }

    /// The sum of `kept_lost` over the ERROR lines that name a loss (the event lines; the backstop's is `kept_lost_total`).
    fn kept_lost_said(&self) -> u64 {
        let text = String::from_utf8_lossy(&self.0.lock().unwrap()).to_string();
        text.lines()
            .filter_map(|l| serde_json::from_str::<serde_json::Value>(l).ok())
            .filter(|e| e["level"] == "ERROR")
            .filter_map(|e| e["fields"]["kept_lost"].as_u64())
            .sum()
    }
}

#[tokio::test]
async fn kept_messages_lost_stay_counted_in_the_status_across_a_restart() {
    // REVIEW-followups-1 F1-1: the count lived in the process only, so any restart erased the failure. It is kept in
    // the status rows as poison_total is (continued at the next start), with the time it last grew.
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let (fx, _) = plc(&a).await;
    let mut h = start(settings(&url), fx.connection);
    let (g, _) = h.ready().await;
    for i in 0..2 {
        h.send_kept(g + 1000, t0() + Duration::seconds(i)).await; // another generation: dropped as stale, lost
    }
    h.until_kept_lost(2).await;
    tokio::time::sleep(std::time::Duration::from_millis(700)).await; // a status heartbeat
    assert_eq!(kept_status(&a).await, (2, true, 0));
    h.stop().await;
    let mut again = start(settings(&url), fx.connection);
    again.ready().await;
    tokio::time::sleep(std::time::Duration::from_millis(700)).await;
    assert_eq!(kept_status(&a).await, (2, true, 0), "continued, not started again at 0");
    again.stop().await;
}

#[tokio::test]
async fn an_unclean_end_with_kept_messages_waiting_counts_them_lost_at_the_next_start() {
    // REVIEW-followups-1 F1-1: a process that dies (OOM, SIGKILL, a panic) runs no destructor: its kept messages are
    // gone with no count. Its last status row still says how many were waiting: the next start counts them lost.
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let (fx, _) = plc(&a).await;
    a.execute(
        "INSERT INTO sensors_ingest_status (connection_id, heartbeat_at, connected, kept_unwritten, kept_lost) \
         VALUES ($1, now() - interval '1 minute', true, 5, 1)",
        &[&fx.connection],
    )
    .await
    .unwrap();
    let log = Captured::default();
    let _logging = log.start();
    let mut h = start(settings(&url), fx.connection);
    h.ready().await;
    tokio::time::sleep(std::time::Duration::from_millis(700)).await;
    assert_eq!(kept_status(&a).await, (6, true, 0));
    assert_eq!(log.kept_lost_said(), 5, "the unclean end's loss is said");
    h.stop().await;
}

#[tokio::test]
async fn a_clean_stop_counts_the_kept_messages_still_parked_as_lost() {
    // REVIEW-followups-1 F1-1: a stop moves no parked message any more; those kept and still parked when the writer
    // stops are lost with the readers that end after it, so the last status says them lost, none waiting.
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let (fx, _) = plc(&a).await;
    let mut h = start(settings(&url), fx.connection);
    h.ready().await;
    let parked = Kept::new(Some(h.shared.clone())); // a kept message still on its reader
    tokio::time::sleep(std::time::Duration::from_millis(700)).await;
    assert_eq!(kept_status(&a).await, (0, false, 1), "said waiting while the ingest runs");
    h.stop().await;
    assert_eq!(kept_status(&a).await, (1, true, 0));
    drop(parked);
}

#[tokio::test]
async fn the_only_connection_leaving_with_a_kept_message_parked_has_it_counted_lost_without_a_restart() {
    // REVIEW-followups-5 F5-2: the status rows were written for the configured connections only, so once the farm's
    // only connection left the configuration nothing was written again while the process lived: its row said the
    // parked message waiting for ever, and the loss (dropped with its reader) never reached the database. The row of a
    // connection that left goes on being written, not connected, with the process's counters.
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let (fx, _) = plc(&a).await;
    let mut h = start(settings(&url), fx.connection);
    h.ready().await;
    let parked = Kept::new(Some(h.shared.clone())); // a kept message parked on the connection's reader
    tokio::time::sleep(std::time::Duration::from_millis(700)).await;
    assert_eq!(kept_status(&a).await, (0, false, 1), "said waiting while its connection is configured");
    a.execute("UPDATE sensors_connection SET is_active = false WHERE id = $1", &[&fx.connection]).await.unwrap();
    loop {
        match tokio::time::timeout(std::time::Duration::from_secs(10), h.events.recv()).await.unwrap().unwrap() {
            Event::ConfigChanged(c) if c.connections.is_empty() => break,
            _ => {}
        }
    }
    let left: Ts = a.query_one("SELECT now()", &[]).await.unwrap().get(0);
    drop(parked); // its reader is stopped as the connection leaves: the parked message is lost with it
    tokio::time::sleep(std::time::Duration::from_millis(700)).await;
    let r = a
        .query_one(
            "SELECT kept_lost, kept_lost_at IS NOT NULL, kept_unwritten, connected, heartbeat_at \
             FROM sensors_ingest_status WHERE connection_id = $1",
            &[&fx.connection],
        )
        .await
        .unwrap();
    let (lost, stamped, waiting, connected): (i64, bool, i64, bool) = (r.get(0), r.get(1), r.get(2), r.get(3));
    let heartbeat: Ts = r.get(4);
    assert_eq!((lost, stamped, waiting, connected), (1, true, 0, false));
    assert!(heartbeat > left, "written after the connection left, not frozen at its last row");
    // REVIEW-followups-6 F6-6: one more kept message parked across the stop (a reader of another session), so the
    // stop's own last status is what is read: counted lost there, none waiting, on the row of the connection that left
    let across = Kept::new(Some(h.shared.clone()));
    tokio::time::sleep(std::time::Duration::from_millis(700)).await;
    assert_eq!(kept_status(&a).await, (1, true, 1), "said waiting before the stop");
    h.stop().await;
    assert_eq!(kept_status(&a).await, (2, true, 0), "the clean stop's last status written for it too");
    drop(across);
}

#[tokio::test]
async fn a_database_failure_says_the_kept_messages_it_loses() {
    // REVIEW-followups-1 F1-2: the likeliest loss (a backlog means a slow database, the one most likely to fail) said
    // where it happens, with how many kept messages each drop loses, not only at power-of-two totals.
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let (fx, _) = plc(&a).await;
    let log = Captured::default();
    let _logging = log.start();
    let mut h = start(settings(&url), fx.connection);
    let (g1, _) = h.ready().await;
    a.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE application_name = 'sensors-ingest' AND datname = current_database() AND pid <> pg_backend_pid()", &[])
        .await
        .unwrap();
    for i in 0..3 {
        h.send_kept(g1, t0() + Duration::seconds(i)).await;
    }
    while !matches!(
        tokio::time::timeout(std::time::Duration::from_secs(30), h.events.recv()).await.unwrap().unwrap(),
        Event::Ready { .. }
    ) {}
    h.until_kept_lost(3).await;
    tokio::time::sleep(std::time::Duration::from_millis(300)).await;
    assert_eq!(log.kept_lost_said(), 3, "each loss said with its count");
    h.stop().await;
}

#[tokio::test]
async fn a_database_failure_the_heartbeat_finds_says_the_kept_messages_of_the_waiting_batch() {
    // CI run 47412955885 (attempt 1): the test above failed when the heartbeat met the failure while its kept messages
    // waited in a batch for its deadline; they were counted lost (Kept::drop) but never said. Here the batch waits a
    // minute, so the heartbeat (300 ms) always meets the failure first.
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let (fx, _) = plc(&a).await;
    let log = Captured::default();
    let _logging = log.start();
    let mut s = settings(&url);
    s.batch_ms = 60_000;
    let mut h = start(s, fx.connection);
    let (g, _) = h.ready().await;
    for i in 0..3 {
        h.send_kept(g, t0() + Duration::seconds(i)).await;
    }
    tokio::time::sleep(std::time::Duration::from_millis(100)).await; // taken off the queue into the batch
    a.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE application_name = 'sensors-ingest' AND datname = current_database() AND pid <> pg_backend_pid()", &[])
        .await
        .unwrap();
    h.until_kept_lost(3).await;
    tokio::time::sleep(std::time::Duration::from_millis(300)).await;
    assert_eq!(log.kept_lost_said(), 3, "the waiting batch's loss said with its count");
    h.stop().await;
}

#[tokio::test]
async fn a_frozen_row_of_a_connection_no_longer_written_is_not_an_unclean_end() {
    // REVIEW-followups-2 F2-2: a connection taken out of the configuration keeps its last row, written by an earlier
    // run; its waiting figure is not this ingest's last one, so the start counts only the last writer's rows (as the
    // heartbeat reads only fresh ones)
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let (fx, _) = plc(&a).await;
    a.execute(
        "INSERT INTO sensors_ingest_status (connection_id, heartbeat_at, connected, kept_unwritten) \
         VALUES ($1, now() - interval '1 hour', true, 5), ($2, now() - interval '1 minute', false, 0)",
        &[&Uuid::from_u128(0xF20), &fx.connection],
    )
    .await
    .unwrap();
    let log = Captured::default();
    let _logging = log.start();
    let mut h = start(settings(&url), fx.connection);
    h.ready().await;
    tokio::time::sleep(std::time::Duration::from_millis(700)).await;
    let r = a
        .query_one(
            "SELECT kept_lost, kept_lost_at IS NOT NULL FROM sensors_ingest_status WHERE connection_id = $1",
            &[&fx.connection],
        )
        .await
        .unwrap();
    assert_eq!((r.get::<_, i64>(0), r.get::<_, bool>(1)), (0, false), "no loss counted");
    assert_eq!(log.kept_lost_said(), 0);
    h.stop().await;
}

#[tokio::test]
async fn the_status_committed_with_a_batch_counts_its_kept_messages_written() {
    // REVIEW-followups-2 F2-3: the status row a batch commits with is the figure a crash right after leaves; it said the
    // batch's own kept messages waiting, though that very transaction stores them, so the next start counted them lost
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let (fx, _) = plc(&a).await;
    let mut s = settings(&url);
    s.heartbeat = std::time::Duration::from_secs(3600); // only the batch writes the status after the first tick
    let mut h = start(s, fx.connection);
    let (g, _) = h.ready().await;
    tokio::time::sleep(std::time::Duration::from_millis(300)).await;
    let parked = Kept::new(Some(h.shared.clone())); // one kept message still on its reader
    let commits = h.shared.commits.load(Ordering::SeqCst);
    h.send_kept(g, t0()).await;
    for _ in 0..200 {
        if h.shared.commits.load(Ordering::SeqCst) > commits {
            break;
        }
        tokio::time::sleep(std::time::Duration::from_millis(50)).await;
    }
    let waiting: i64 = a
        .query_one("SELECT kept_unwritten FROM sensors_ingest_status WHERE connection_id = $1", &[&fx.connection])
        .await
        .unwrap()
        .get(0);
    assert_eq!(waiting, 1, "the parked one waits; the one this batch stored does not");
    h.stop().await;
    drop(parked);
}

#[tokio::test]
async fn a_kept_message_refused_with_its_dead_letter_too_is_lost_not_written() {
    // REVIEW-followups-2 F2-6 (F1-7): nothing of it is stored, and no broker has it
    let Some(url) = url() else { return };
    let _g = serial();
    let a = admin(&url).await;
    let (fx, _) = plc(&a).await;
    a.batch_execute(
        "CREATE OR REPLACE FUNCTION zz_poison() RETURNS trigger AS $$ BEGIN \
         RAISE EXCEPTION 'poison' USING ERRCODE = '23514'; END $$ LANGUAGE plpgsql; \
         DROP TRIGGER IF EXISTS zz_poison ON sensors_reading; \
         CREATE TRIGGER zz_poison BEFORE INSERT ON sensors_reading FOR EACH ROW WHEN (NEW.value = 666) \
         EXECUTE FUNCTION zz_poison(); \
         DROP TRIGGER IF EXISTS zz_poison_letter ON sensors_dead_letter; \
         CREATE TRIGGER zz_poison_letter BEFORE INSERT ON sensors_dead_letter FOR EACH ROW \
         WHEN (NEW.reason = 'bad_value') EXECUTE FUNCTION zz_poison();",
    )
    .await
    .unwrap();
    let log = Captured::default();
    let _logging = log.start();
    let mut h = start(settings(&url), fx.connection);
    let (g, _) = h.ready().await;
    let poison = h.shared.poison.load(Ordering::SeqCst);
    h.send_kept_value(g, t0(), 666.0).await;
    for _ in 0..200 {
        if h.shared.poison.load(Ordering::SeqCst) > poison {
            break;
        }
        tokio::time::sleep(std::time::Duration::from_millis(50)).await;
    }
    let shared = h.shared.clone();
    h.stop().await;
    a.batch_execute(
        "DROP TRIGGER zz_poison ON sensors_reading; DROP TRIGGER zz_poison_letter ON sensors_dead_letter; \
         DROP FUNCTION zz_poison()",
    )
    .await
    .unwrap();
    assert_eq!(shared.poison.load(Ordering::SeqCst), poison + 1);
    assert_eq!((shared.kept_lost.load(Ordering::SeqCst), shared.stripped.load(Ordering::SeqCst)), (1, 0));
    assert_eq!(log.kept_lost_said(), 1, "said where it is dropped");
}
