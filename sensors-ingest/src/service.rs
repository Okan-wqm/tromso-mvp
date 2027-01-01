//! The writer loop (plan S7b/S7c): takes envelopes from the bounded queue the MQTT readers fill, cuts batches (time or
//! size), runs the pipeline, commits one transaction per batch and only then acknowledges the batch's messages, in
//! order. It owns the single-writer lock, reloads the configuration on NOTIFY or a 30 s epoch poll, writes the status
//! heartbeat, isolates a message that makes a batch fail with a data error, and on any database failure acknowledges
//! nothing, bumps the generation (queued envelopes of the old generation are dropped unacknowledged) and asks the
//! supervisor to restart the MQTT sessions once the database is back, so the broker redelivers in order.

use crate::config::{self, Config};
use crate::db::{self, Status};
use crate::pipeline::{self, DeadLimiter, Heard, Msg, Output};
use crate::reduce::State;
use futures_util::StreamExt;
use std::collections::HashMap;
use std::str::FromStr;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicI64, AtomicU64, Ordering};
use std::time::Duration;
use tokio::sync::{OwnedSemaphorePermit, Semaphore, mpsc, watch};
use tokio_postgres::{AsyncMessage, Client};

/// Acknowledges one message to its broker. Called only after the message's batch is committed.
pub trait Acker: Send {
    fn ack(self: Box<Self>);
}

/// A message as the reader received it.
pub struct Envelope {
    /// The reader generation it came from; an envelope of an older generation is dropped unacknowledged.
    pub generation: u64,
    /// QoS 0 messages have no acknowledgement and are never redelivered.
    pub qos0: bool,
    pub msg: Msg,
    pub ack: Option<Box<dyn Acker>>,
    /// A message kept from a broker session the broker discarded (`mqtt::Parked::session`): its only copy is this one.
    pub kept: Option<Kept>,
    /// Its payload's share of the queue's bytes (`Room`), given back when the writer takes it off the queue.
    pub room: Option<OwnedSemaphorePermit>,
}

/// A message kept from a broker session the broker discarded: the broker no longer has it, so its only copy is the
/// ingest's. Counted in `Shared::stripped` from then until its batch is committed (`written`, in `Writer::applied`),
/// wherever it is meanwhile (parked, queued, in a batch), so the clean stop's wait means "written"; dropped before that
/// (a reader aborted or restarted, a database failure, the writer dropping it as stale, a final batch not committed)
/// it is counted lost (`Shared::kept_lost`, on /healthz and in the status rows, carried over restarts) and each loss
/// event is said where it happens (`said_lost`; REVIEW-impl-7 I7-1, REVIEW-followups-1 F1-2). A process that dies
/// (OOM, SIGKILL, a panic) runs no destructor: its kept messages are counted lost at the next start from the last
/// status row's `kept_unwritten` (`db::status_counters`, F1-1), written with every commit (less that batch's own kept
/// messages, which it stores: REVIEW-followups-2 F2-3) and every heartbeat. So the figure is as old as the last commit
/// or heartbeat: a session discarded while a slow commit runs reaches it only after that commit, and a process killed
/// in between loses that window's kept messages uncounted.
pub struct Kept {
    shared: Option<Arc<Shared>>,
}

impl Kept {
    /// Counted in `shared` (None: a test's list, counted nowhere).
    pub fn new(shared: Option<Arc<Shared>>) -> Kept {
        if let Some(s) = &shared {
            s.stripped.fetch_add(1, Ordering::SeqCst);
        }
        Kept { shared }
    }

    /// Its batch is committed: no longer the ingest's only copy.
    pub fn written(mut self) {
        if let Some(s) = self.shared.take() {
            s.stripped.fetch_sub(1, Ordering::SeqCst);
        }
    }
}

impl Drop for Kept {
    fn drop(&mut self) {
        if let Some(s) = self.shared.take() {
            s.stripped.fetch_sub(1, Ordering::SeqCst);
            let lost = s.kept_lost.fetch_add(1, Ordering::SeqCst) + 1;
            if lost.is_power_of_two() {
                tracing::error!(
                    kept_lost_total = lost,
                    "a message kept from a discarded broker session was lost before it was written (its only copy): a gap in the readings"
                );
            }
        }
    }
}

/// Says, where they are dropped, how many kept messages one event loses (REVIEW-followups-1 F1-2): every loss event
/// once, with its count in `kept_lost` (`Kept::drop` counts each one, and its own line is only a backstop). Nothing
/// when `n` is 0.
pub fn said_lost(n: usize, at: &str) {
    if n > 0 {
        tracing::error!(
            kept_lost = n,
            at,
            "messages kept from a discarded broker session lost before they were written (their only copy): a gap in the readings"
        );
    }
}

/// The kept messages among `settle` and the rest of a batch not reached yet: what an early return of `isolate` loses.
fn kept_left(settle: &Settle, rest: impl Iterator<Item = (Msg, Settle)>) -> usize {
    usize::from(settle.kept.is_some()) + rest.filter(|(_, s)| s.kept.is_some()).count()
}

/// The default byte bound of the queue between readers and writer (`INGEST_QUEUE_BYTES`, 64 MiB).
pub const QUEUE_BYTES: usize = 64 * 1024 * 1024;

/// The queue's bound in payload bytes, beside its bound in messages (`INGEST_QUEUE`). Whatever broker a connection
/// reads (the bundled one windows each session by `max_inflight_bytes`; another may not window by bytes at all, and
/// there may be several connections), the queue never holds more than this. A reader takes room for a message before
/// it queues it: a QoS 1 message finding none is parked on its reader, which keeps polling (`mqtt::Parked`; nothing is
/// dropped), a QoS 0 one is dropped and counted as on a full queue. The room comes back when the writer takes the message off the queue (`Batch::push`,
/// or a stale envelope dropped). A message larger than the whole room takes all of it, so it passes alone.
#[derive(Clone)]
pub struct Room {
    bytes: Arc<Semaphore>,
    size: usize,
}

impl Room {
    /// Room for `bytes` payload bytes (at least 1, at most `u32::MAX`).
    pub fn new(bytes: usize) -> Room {
        let size = bytes.clamp(1, usize::try_from(u32::MAX).unwrap_or(usize::MAX));
        Room { bytes: Arc::new(Semaphore::new(size)), size }
    }

    fn need(&self, len: usize) -> u32 {
        u32::try_from(len.clamp(1, self.size)).unwrap_or(u32::MAX)
    }

    /// Waits for room for a payload of `len` bytes (None only if the room were closed, which it never is).
    pub async fn take(&self, len: usize) -> Option<OwnedSemaphorePermit> {
        self.bytes.clone().acquire_many_owned(self.need(len)).await.ok()
    }

    /// Room for a payload of `len` bytes if there is some now.
    pub fn try_take(&self, len: usize) -> Option<OwnedSemaphorePermit> {
        self.bytes.clone().try_acquire_many_owned(self.need(len)).ok()
    }

    /// Payload bytes free on the queue now.
    pub fn free(&self) -> usize {
        self.bytes.available_permits()
    }
}

/// What the writer tells the supervisor.
#[derive(Debug, Clone)]
pub enum Event {
    /// Waiting for another ingest to release the lock.
    Standby,
    /// Lock held, configuration and states loaded: readers of `generation` may run on this configuration.
    Ready { generation: u64, config: Arc<Config> },
    /// The configuration changed while running (same generation).
    ConfigChanged(Arc<Config>),
    /// The database failed: nothing of the current batch was acknowledged; restart the MQTT sessions when Ready.
    RedeliverRequired,
}

#[derive(Debug, Clone)]
pub struct Settings {
    pub conninfo: String,
    pub password: Option<String>,
    /// `SET ROLE` after sign-in (tests); production signs in as the role itself.
    pub role: Option<String>,
    pub batch_ms: u64,
    pub batch_max: usize,
    /// A batch is also closed once its messages hold this many payload bytes: a flood of large messages (a backlog
    /// refused as too old, each kept whole) must never make one transaction, or the writer's memory, unbounded.
    pub batch_bytes: usize,
    pub heartbeat: Duration,
    pub config_poll: Duration,
    /// How long past its batch time a message may wait for its commit before the service says it does not work
    /// (`wait_bound`).
    pub wait_grace: Duration,
    pub version: String,
    pub dead_per_hour: usize,
}

impl Settings {
    pub fn new(conninfo: &str) -> Self {
        Settings {
            conninfo: conninfo.to_string(),
            password: None,
            role: None,
            batch_ms: 250,
            batch_max: 20_000,
            batch_bytes: BATCH_BYTES,
            heartbeat: Duration::from_secs(10),
            config_poll: Duration::from_secs(30),
            wait_grace: WAIT_GRACE,
            version: env!("CARGO_PKG_VERSION").to_string(),
            dead_per_hour: crate::pipeline::DEAD_PER_HOUR,
        }
    }

    /// The longest a message may wait in memory before /healthz and the heartbeat stop saying that the ingest works:
    /// its batch time, as far as a batch time goes (`MAX_BATCH_MS`), and `wait_grace`.
    pub fn wait_bound(&self) -> Duration {
        Duration::from_millis(self.batch_ms.min(MAX_BATCH_MS)).saturating_add(self.wait_grace)
    }
}

/// The longest batch time the settings take (`INGEST_BATCH_MS`): until its batch is committed a reading is on no page and
/// raises no alarm.
pub const MAX_BATCH_MS: u64 = 10_000;
/// `Settings::wait_grace`: what a message may wait for besides its batch time while the service does work. A full queue
/// (40,000 messages) is written in 8 s at the slowest rate of BENCH.md, and a commit is given up after 60 s (`db::connect`,
/// statement_timeout), the age at which /healthz calls the last database write too old (`http::DB_STALE_S`).
pub const WAIT_GRACE: Duration = Duration::from_secs(60);

/// The default byte bound of a batch (`Settings::batch_bytes`, `INGEST_BATCH_BYTES`).
pub const BATCH_BYTES: usize = 32 * 1024 * 1024;

/// Commit durations kept for the percentiles.
pub const COMMIT_SAMPLES: usize = 10_000;

/// Shared with the readers and the health endpoint.
#[derive(Default)]
pub struct Shared {
    pub generation: AtomicU64,
    pub ready: AtomicBool,
    pub stopping: AtomicBool,
    /// Unix seconds of the last successful database write (commit or heartbeat), 0 never.
    pub last_db_ok: AtomicI64,
    /// Unix seconds at which the first message of the batch being filled or written came in, 0 while there is none. Each
    /// connection's messages come in order of arrival: while this one waits, what is behind it in the queue waits too.
    pub waiting_since: AtomicI64,
    /// `Settings::wait_bound` in seconds, 0 before the writer runs.
    pub wait_bound_s: AtomicI64,
    pub commits: AtomicU64,
    pub acked: AtomicU64,
    pub qos0_dropped: AtomicU64,
    /// New broker sessions (CONNACKs) since the ingest started, of every reader it ran: a reconnect, a restart of the
    /// readers (after a database failure, or a changed connection) each add one.
    pub sessions: AtomicU64,
    /// Of those, the ones the broker resumed (it kept the session and resends what was not acknowledged).
    pub resumed: AtomicU64,
    /// QoS 1 messages parked on the readers now, waiting for room on the queue (`mqtt::Parked`).
    pub parked: AtomicU64,
    /// Times a reader went over the parked bound and waited for the queue without polling (`mqtt::PARK_MESSAGES`), once
    /// an episode: until its parked list is empty again.
    pub park_full: AtomicU64,
    /// Messages kept from a broker session the broker discarded and not written yet (parked, queued or in a batch):
    /// their only copy is the ingest's (`Kept`; the clean stop waits for them to be written, `supervisor::KEPT_WAIT`).
    pub stripped: AtomicU64,
    /// Kept messages lost before they were written since the ingest started (`Kept`): a gap in the readings that no
    /// broker redelivers (REVIEW-impl-7 I7-1).
    pub kept_lost: AtomicU64,
    /// Acknowledgements not sent because their message came on an earlier broker connection (it is resent, or the
    /// broker no longer has it).
    pub stale_acks: AtomicU64,
    pub discarded: AtomicU64,
    pub poison: AtomicU64,
    pub queue_depth: AtomicI64,
    /// Durations of the most recent commits (milliseconds, at most COMMIT_SAMPLES), for /healthz percentiles.
    pub commit_ms: std::sync::Mutex<std::collections::VecDeque<u32>>,
    /// Connections the readers report connected, by connection id.
    pub connected: std::sync::Mutex<std::collections::HashMap<uuid::Uuid, bool>>,
}

impl Shared {
    pub fn record_commit(&self, d: Duration) {
        let ms = u32::try_from(d.as_millis()).unwrap_or(u32::MAX);
        let mut q = match self.commit_ms.lock() {
            Ok(g) => g,
            Err(p) => p.into_inner(),
        };
        if q.len() >= COMMIT_SAMPLES {
            q.pop_front();
        }
        q.push_back(ms);
    }

    /// (p50, p99, max, count) of the recorded commit durations in milliseconds.
    pub fn commit_percentiles(&self) -> (u32, u32, u32, usize) {
        let mut v: Vec<u32> = match self.commit_ms.lock() {
            Ok(g) => g.iter().copied().collect(),
            Err(p) => p.into_inner().iter().copied().collect(),
        };
        if v.is_empty() {
            return (0, 0, 0, 0);
        }
        v.sort_unstable();
        let at = |q: usize| v.get((v.len() * q).div_ceil(100).saturating_sub(1)).copied().unwrap_or(0);
        (at(50), at(99), v.last().copied().unwrap_or(0), v.len())
    }

    /// How long (seconds) the oldest uncommitted message has been in memory; 0 while none is.
    pub fn waited(&self) -> i64 {
        match self.waiting_since.load(Ordering::SeqCst) {
            0 => 0,
            since => now_s().saturating_sub(since).max(0),
        }
    }

    /// `waited`, where it is past the bound: readings come in and are not stored, whatever else works.
    pub fn waited_too_long(&self) -> Option<i64> {
        let bound = self.wait_bound_s.load(Ordering::SeqCst);
        Some(self.waited()).filter(|waited| bound > 0 && *waited > bound)
    }

    pub fn current_generation(&self) -> u64 {
        self.generation.load(Ordering::SeqCst)
    }
}

/// Runs until `shutdown` turns true; then drains the queue (commit, then acknowledge), writes the status as
/// disconnected and returns.
pub async fn run(
    settings: Settings,
    shared: Arc<Shared>,
    mut rx: mpsc::Receiver<Envelope>,
    events: mpsc::UnboundedSender<Event>,
    mut shutdown: watch::Receiver<bool>,
) {
    let bound = i64::try_from(settings.wait_bound().as_millis().div_ceil(1000)).unwrap_or(i64::MAX);
    shared.wait_bound_s.store(bound, Ordering::SeqCst);
    let mut w = Writer {
        limiter: DeadLimiter::new(settings.dead_per_hour),
        settings,
        shared,
        events,
        committed: HashMap::new(),
        cfg: None,
        client: None,
        listener: None,
        listen_client: None,
        counter_base: None,
        notices: None,
        stale_kept: 0,
        reported: std::collections::BTreeSet::new(),
    };
    loop {
        if *shutdown.borrow() {
            return;
        }
        if !w.open(&mut shutdown).await {
            return;
        }
        match w.serve(&mut rx, &mut shutdown).await {
            Served::Stopped => return,
            Served::DbFailed => w.fail(),
        }
    }
}

enum Served {
    Stopped,
    DbFailed,
}

/// Every database failure `serve` returns on, with the batch it drops: a failure the heartbeat or the epoch poll finds
/// while a batch waits for its deadline drops that batch's kept messages (`Kept::drop` counts them), so they are said
/// here, where they are lost, as a failed flush says its own (REVIEW-followups-1 F1-2). After a flush the batch is
/// empty and nothing is said twice.
fn db_failed(batch: Batch) -> Served {
    said_lost(batch.kept(), "a batch waiting for its commit when the database failed");
    Served::DbFailed
}

/// What a message's commit settles: its acknowledgement, and whether it is a kept message (`Kept`), counted until then.
struct Settle {
    ack: Option<Box<dyn Acker>>,
    kept: Option<Kept>,
}

/// A batch: the messages and, in the same order, what their commit settles, and the bytes of their payloads.
#[derive(Default)]
struct Batch {
    msgs: Vec<Msg>,
    settles: Vec<Settle>,
    bytes: usize,
}

impl Batch {
    /// Takes a message off the queue into the batch: its room on the queue is given back (the batch has its own
    /// bound, `full`).
    fn push(&mut self, e: Envelope) {
        let Envelope { msg, ack, kept, room, .. } = e;
        drop(room);
        self.bytes = self.bytes.saturating_add(msg.payload.len());
        self.msgs.push(msg);
        self.settles.push(Settle { ack, kept });
    }

    /// Its kept messages: their only copy is this batch.
    fn kept(&self) -> usize {
        self.settles.iter().filter(|s| s.kept.is_some()).count()
    }

    /// Full by count or by payload bytes (`Settings::batch_max`, `Settings::batch_bytes`).
    fn full(&self, settings: &Settings) -> bool {
        self.msgs.len() >= settings.batch_max || self.bytes >= settings.batch_bytes
    }
}

struct Writer {
    settings: Settings,
    shared: Arc<Shared>,
    events: mpsc::UnboundedSender<Event>,
    limiter: DeadLimiter,
    committed: HashMap<i32, State>,
    cfg: Option<Arc<Config>>,
    client: Option<Client>,
    listener: Option<tokio::task::JoinHandle<()>>,
    listen_client: Option<Client>,
    /// The status counters as the previous run left them (read once, at the first open).
    counter_base: Option<db::Counters>,
    /// Kept messages of an older generation dropped since the last were said (said once a burst: `say_stale`).
    stale_kept: usize,
    notices: Option<mpsc::UnboundedReceiver<i64>>,
    /// Every connection of an earlier configuration of this process: its status row goes on being written, not
    /// connected, after it leaves the configuration, so the counters (a kept message lost with its reader as it
    /// left) always reach the database, and the clean stop's last status too, even once no connection is left
    /// (REVIEW-followups-5 F5-2).
    reported: std::collections::BTreeSet<uuid::Uuid>,
}

fn now_s() -> i64 {
    crate::ts::Ts::now().unix_secs()
}

/// Sleeps, or returns false early when shutdown is asked.
async fn pause(d: Duration, shutdown: &mut watch::Receiver<bool>) -> bool {
    tokio::select! {
        _ = tokio::time::sleep(d) => true,
        r = shutdown.changed() => r.is_ok() && !*shutdown.borrow(),
    }
}

impl Writer {
    fn emit(&self, e: Event) {
        // the supervisor may be gone during shutdown; nothing else listens
        let _ = self.events.send(e);
    }

    /// Connects, takes the lock (standing by while another ingest holds it), loads the configuration and the states.
    /// Returns false when shutdown is asked meanwhile.
    async fn open(&mut self, shutdown: &mut watch::Receiver<bool>) -> bool {
        let mut backoff = Duration::from_millis(500);
        let mut standby_said = false;
        loop {
            if *shutdown.borrow() {
                return false;
            }
            match self.try_open(&mut standby_said).await {
                Ok(true) => return true,
                Ok(false) => {
                    if !pause(Duration::from_secs(2), shutdown).await {
                        return false;
                    }
                }
                Err(e) => {
                    tracing::error!(error = %e, retry_in_ms = backoff.as_millis() as u64, "database not usable");
                    self.client = None;
                    if !pause(backoff, shutdown).await {
                        return false;
                    }
                    backoff = (backoff * 2).min(Duration::from_secs(30));
                }
            }
        }
    }

    /// Ok(false): another ingest holds the lock.
    async fn try_open(&mut self, standby_said: &mut bool) -> Result<bool, String> {
        let s = &self.settings;
        if self.client.as_ref().is_none_or(|c| c.is_closed()) {
            let c = db::connect(&s.conninfo, s.password.as_deref(), s.role.as_deref(), Duration::from_secs(10))
                .await
                .map_err(|e| format!("connect: {e}"))?;
            if let Some(why) = db::refused_role(&c).await.map_err(|e| format!("role: {e}"))? {
                return Err(format!("refused to write: {why}"));
            }
            self.client = Some(c);
        }
        let client = self.client.as_mut().ok_or("no client")?;
        if !db::try_lock(client).await.map_err(|e| format!("lock: {e}"))? {
            if !*standby_said {
                tracing::info!("another ingest holds the writer lock: standing by");
                *standby_said = true;
                let _ = self.events.send(Event::Standby);
            }
            return Ok(false);
        }
        let cfg = config::load(client).await.map_err(|e| format!("configuration: {e}"))?;
        for r in &cfg.rejected {
            tracing::error!(row = %r, "configuration row left out");
        }
        self.committed = db::load_states(client, &cfg.channel_nos()).await.map_err(|e| format!("states: {e}"))?;
        if self.counter_base.is_none() {
            let counters = db::status_counters(client).await.map_err(|e| format!("status counters: {e}"))?;
            if counters.unclean > 0 {
                // REVIEW-followups-1 F1-1: the process before this one died (OOM, SIGKILL, a panic) with kept messages
                // waiting; no destructor ran, so they were not counted then
                tracing::error!(
                    kept_lost = counters.unclean,
                    "messages kept from a discarded broker session were lost in an unclean end of the ingest before this start (their only copy): a gap in the readings"
                );
            }
            self.counter_base = Some(counters);
        }
        let cfg = Arc::new(cfg);
        self.adopt(cfg.clone());
        self.start_listener().await;
        self.shared.ready.store(true, Ordering::SeqCst);
        self.shared.last_db_ok.store(now_s(), Ordering::SeqCst);
        let generation = self.shared.current_generation();
        tracing::info!(
            generation,
            epoch = cfg.contract.config_epoch,
            channels = cfg.channel_nos().len(),
            "writer ready"
        );
        self.emit(Event::Ready { generation, config: cfg });
        Ok(true)
    }

    /// LISTEN on its own connection; a lost listener only means the 30 s poll finds the change.
    async fn start_listener(&mut self) {
        if let Some(h) = self.listener.take() {
            h.abort();
        }
        self.listen_client = None;
        let s = &self.settings;
        let mut cfg = match tokio_postgres::Config::from_str(&s.conninfo) {
            Ok(c) => c,
            Err(e) => {
                tracing::warn!(error = %e, "listener not started");
                return;
            }
        };
        if let Some(p) = &s.password {
            cfg.password(p);
        }
        cfg.connect_timeout(Duration::from_secs(10)).application_name("sensors-ingest-listen");
        let (client, mut conn) = match cfg.connect(tokio_postgres::NoTls).await {
            Ok(v) => v,
            Err(e) => {
                tracing::warn!(error = %e, "listener not connected; the epoch poll covers it");
                return;
            }
        };
        let (tx, rx) = mpsc::unbounded_channel();
        self.listener = Some(tokio::spawn(async move {
            let mut stream = futures_util::stream::poll_fn(move |cx| conn.poll_message(cx));
            while let Some(m) = stream.next().await {
                match m {
                    Ok(AsyncMessage::Notification(n)) => {
                        if tx.send(n.payload().parse::<i64>().unwrap_or(-1)).is_err() {
                            return;
                        }
                    }
                    Ok(_) => {}
                    Err(e) => {
                        tracing::warn!(error = %e, "listener connection lost; the epoch poll covers it");
                        return;
                    }
                }
            }
        }));
        let mut setup = String::new();
        if let Some(r) = &s.role {
            setup.push_str(&format!("SET ROLE \"{}\"; ", r.replace('"', "\"\"")));
        }
        setup.push_str("LISTEN sensors_config");
        if let Err(e) = client.batch_execute(&setup).await {
            tracing::warn!(error = %e, "LISTEN failed; the epoch poll covers it");
            return;
        }
        self.listen_client = Some(client);
        self.notices = Some(rx);
    }

    /// The status committed with a batch: its own kept messages (`kept`) are stored by that very transaction, so they
    /// are not said waiting; a crash right after it then counts lost only those still unwritten (REVIEW-followups-2 F2-3).
    fn status_committing(&self, kept: usize) -> Vec<Status> {
        let kept = i64::try_from(kept).unwrap_or(i64::MAX);
        let mut status = self.status(None);
        for each in &mut status {
            each.kept_unwritten = each.kept_unwritten.saturating_sub(kept).max(0);
        }
        status
    }

    /// The configuration this writer runs on from now; the connections of the one before stay reported (`reported`).
    fn adopt(&mut self, cfg: Arc<Config>) {
        if let Some(old) = &self.cfg {
            self.reported.extend(old.connections.keys().copied());
        }
        self.cfg = Some(cfg);
    }

    /// A row per connection of the configuration, and per one that left it since this process started (not connected),
    /// each with the process's counters.
    fn status(&self, connected_override: Option<bool>) -> Vec<Status> {
        let Some(cfg) = &self.cfg else { return Vec::new() };
        let map = match self.shared.connected.lock() {
            Ok(g) => g.clone(),
            Err(p) => p.into_inner().clone(),
        };
        let depth = i32::try_from(self.shared.queue_depth.load(Ordering::SeqCst)).unwrap_or(i32::MAX);
        let base = self.counter_base.unwrap_or_default();
        let count = |n: &AtomicU64| i64::try_from(n.load(Ordering::SeqCst)).unwrap_or(i64::MAX);
        let ids: std::collections::BTreeSet<uuid::Uuid> =
            cfg.connections.keys().chain(self.reported.iter()).copied().collect();
        ids.into_iter()
            .map(|id| Status {
                connection_id: id,
                connected: cfg.connections.contains_key(&id)
                    && connected_override.unwrap_or_else(|| map.get(&id).copied().unwrap_or(false)),
                queue_depth: depth.max(0),
                version: self.settings.version.clone(),
                qos0_dropped: base.qos0_dropped.saturating_add(count(&self.shared.qos0_dropped)),
                poison_total: base.poison_total.saturating_add(count(&self.shared.poison)),
                kept_unwritten: count(&self.shared.stripped),
                kept_lost: base.kept_lost.saturating_add(count(&self.shared.kept_lost)),
            })
            .collect()
    }

    async fn serve(&mut self, rx: &mut mpsc::Receiver<Envelope>, shutdown: &mut watch::Receiver<bool>) -> Served {
        let mut batch = Batch::default();
        let mut deadline: Option<tokio::time::Instant> = None;
        let mut heartbeat = tokio::time::interval(self.settings.heartbeat);
        let mut poll = tokio::time::interval(self.settings.config_poll);
        poll.tick().await;
        let mut notices = self.notices.take();
        loop {
            let generation = self.shared.current_generation();
            self.shared.queue_depth.store(i64::try_from(rx.len()).unwrap_or(i64::MAX), Ordering::SeqCst);
            let sleep_until = deadline.unwrap_or_else(|| tokio::time::Instant::now() + Duration::from_secs(3600));
            tokio::select! {
                biased;
                r = shutdown.changed() => {
                    if r.is_err() || *shutdown.borrow() {
                        return self.stop(rx, batch).await;
                    }
                }
                env = rx.recv() => match env {
                    Some(e) if e.generation == generation => {
                        self.say_stale();
                        if batch.msgs.is_empty() {
                            self.shared.waiting_since.store(e.msg.received_at.unix_secs(), Ordering::SeqCst);
                        }
                        batch.push(e);
                        if deadline.is_none() {
                            deadline = Some(tokio::time::Instant::now() + Duration::from_millis(self.settings.batch_ms));
                        }
                        if batch.full(&self.settings) {
                            deadline = None;
                            if !self.flush(std::mem::take(&mut batch)).await { return db_failed(batch); }
                        }
                    }
                    Some(e) => {
                        // an older generation's (a database failure since it was queued): dropped unacknowledged, the
                        // broker redelivers it; a kept one is lost, said once the burst is over (REVIEW-followups-1 F1-2)
                        self.shared.discarded.fetch_add(1, Ordering::SeqCst);
                        self.stale_kept += usize::from(e.kept.is_some());
                        drop(e);
                        if rx.is_empty() { self.say_stale(); }
                    }
                    None => {
                        // every reader is gone: commit what is here and wait for the shutdown
                        deadline = None;
                        if !self.flush(std::mem::take(&mut batch)).await { return db_failed(batch); }
                        if shutdown.changed().await.is_err() || *shutdown.borrow() {
                            return self.stop(rx, Batch::default()).await;
                        }
                    }
                },
                _ = tokio::time::sleep_until(sleep_until), if deadline.is_some() => {
                    deadline = None;
                    if !self.flush(std::mem::take(&mut batch)).await { return db_failed(batch); }
                }
                n = async { match notices.as_mut() { Some(r) => r.recv().await, None => std::future::pending().await } } => {
                    match n {
                        Some(epoch) => {
                            let known = self.cfg.as_ref().map(|c| c.contract.config_epoch);
                            if Some(epoch) != known {
                                deadline = None;
                                if !self.flush(std::mem::take(&mut batch)).await { return db_failed(batch); }
                                if !self.reload().await { return db_failed(batch); }
                            }
                        }
                        None => notices = None,
                    }
                }
                _ = poll.tick() => {
                    let Some(client) = self.client.as_ref() else { return db_failed(batch) };
                    match client.query_one("SELECT config_epoch FROM sensors_contract WHERE id = 1", &[]).await {
                        Ok(row) => {
                            let epoch: Option<i64> = row.try_get(0).ok();
                            if epoch != self.cfg.as_ref().map(|c| c.contract.config_epoch) {
                                deadline = None;
                                if !self.flush(std::mem::take(&mut batch)).await { return db_failed(batch); }
                                if !self.reload().await { return db_failed(batch); }
                            }
                        }
                        Err(e) => { tracing::error!(error = %e, "epoch poll failed"); return db_failed(batch); }
                    }
                }
                _ = heartbeat.tick() => {
                    let st = self.status(None);
                    let Some(client) = self.client.as_ref() else { return db_failed(batch) };
                    // The pages and the alarm worker take a fresh heartbeat for "readings are stored"
                    // (sensors.read.ingest_state): none is written while they are not, and the database is only asked.
                    let waited = self.shared.waited_too_long();
                    let beat = match waited {
                        None => db::write_status(client, &st).await,
                        Some(waited_s) => {
                            tracing::error!(waited_s, messages = batch.msgs.len(), "readings wait in memory and are not stored: no heartbeat is written");
                            client.batch_execute("SELECT 1").await
                        }
                    };
                    match beat {
                        Ok(()) if waited.is_some() => {}
                        Ok(()) => self.shared.last_db_ok.store(now_s(), Ordering::SeqCst),
                        Err(e) => { tracing::error!(error = %e, "status heartbeat failed"); return db_failed(batch); }
                    }
                    let dropped = self.shared.qos0_dropped.load(Ordering::SeqCst);
                    if dropped > 0 {
                        tracing::warn!(qos0_dropped_total = dropped, "QoS 0 messages were dropped on a full queue");
                    }
                }
            }
        }
    }

    /// Reloads the configuration; states of channels new to it are read from the table.
    async fn reload(&mut self) -> bool {
        let Some(client) = self.client.as_mut() else { return false };
        let cfg = match config::load(client).await {
            Ok(c) => c,
            Err(config::ConfigError::Db(e)) => {
                tracing::error!(error = %e, "configuration reload failed");
                return false;
            }
            Err(e) => {
                tracing::error!(error = %e, "configuration not usable: the previous one stays");
                return true;
            }
        };
        for r in &cfg.rejected {
            tracing::error!(row = %r, "configuration row left out");
        }
        let new: Vec<i32> = cfg.channel_nos().into_iter().filter(|c| !self.committed.contains_key(c)).collect();
        if !new.is_empty() {
            match db::load_states(client, &new).await {
                Ok(s) => self.committed.extend(s),
                Err(e) => {
                    tracing::error!(error = %e, "states of new channels not read");
                    return false;
                }
            }
        }
        let cfg = Arc::new(cfg);
        tracing::info!(epoch = cfg.contract.config_epoch, channels = cfg.channel_nos().len(), "configuration reloaded");
        self.adopt(cfg.clone());
        self.emit(Event::ConfigChanged(cfg));
        true
    }

    /// A batch committed: its acknowledgements sent, its kept messages no longer counted as unwritten (`Kept`).
    fn applied(&mut self, out: Output, settles: Vec<Settle>) {
        self.committed.extend(out.states);
        self.shared.commits.fetch_add(1, Ordering::SeqCst);
        self.shared.last_db_ok.store(now_s(), Ordering::SeqCst);
        #[cfg(feature = "failpoints")]
        failpoint_after_commit(self.shared.commits.load(Ordering::SeqCst));
        for Settle { ack, kept } in settles {
            if let Some(a) = ack {
                a.ack();
                self.shared.acked.fetch_add(1, Ordering::SeqCst);
            }
            if let Some(k) = kept {
                k.written();
            }
        }
    }

    /// Commits a batch and then acknowledges it. False on a database failure (nothing acknowledged).
    async fn flush(&mut self, batch: Batch) -> bool {
        if batch.msgs.is_empty() {
            return true;
        }
        let started = std::time::Instant::now();
        let Some(cfg) = self.cfg.clone() else { return false };
        let mut out = pipeline::process(&cfg, &self.committed, &mut self.limiter, &batch.msgs);
        let heard = std::mem::take(&mut out.heard);
        let status = self.status_committing(batch.kept());
        let Some(client) = self.client.as_mut() else { return false };
        let stored = match db::write_batch(client, &out, &status).await {
            Ok(_) => {
                self.shared.record_commit(started.elapsed());
                self.applied(out, batch.settles);
                self.keep(&heard).await;
                true
            }
            Err(e) if db::is_data_error(&e) => {
                tracing::warn!(error = %e, messages = batch.msgs.len(), "batch refused by a data rule: isolating the message");
                self.isolate(&cfg, batch).await
            }
            Err(e) => {
                tracing::error!(error = %e, messages = batch.msgs.len(), "batch not committed: nothing acknowledged");
                said_lost(batch.kept(), "a batch the database did not commit");
                false
            }
        };
        if stored {
            self.shared.waiting_since.store(0, Ordering::SeqCst);
        }
        stored
    }

    /// One message per transaction; a message the database refuses becomes a `bad_value` dead letter (its payload kept
    /// as evidence), is counted as poison and acknowledged, so it can never block the stream.
    async fn isolate(&mut self, cfg: &Arc<Config>, batch: Batch) -> bool {
        let mut rest = batch.msgs.into_iter().zip(batch.settles);
        while let Some((msg, settle)) = rest.next() {
            let status = self.status_committing(usize::from(settle.kept.is_some()));
            let one = std::slice::from_ref(&msg);
            let mut out = pipeline::process(cfg, &self.committed, &mut self.limiter, one);
            let heard = std::mem::take(&mut out.heard);
            let Some(client) = self.client.as_mut() else {
                said_lost(kept_left(&settle, rest.by_ref()), "a batch the database did not commit");
                return false;
            };
            match db::write_batch(client, &out, &status).await {
                Ok(_) => self.applied(out, vec![settle]),
                Err(e) if db::is_data_error(&e) => {
                    let poison = pipeline::poison(cfg, &msg);
                    let mut settle = settle;
                    match db::write_batch(client, &poison, &status).await {
                        Ok(_) => {
                            tracing::error!(error = %e, topic = %msg.topic, "message refused by the database: dead-lettered as bad_value")
                        }
                        Err(e2) if db::is_data_error(&e2) => {
                            tracing::error!(
                                error = %e, dead_letter_error = %e2, topic = %msg.topic,
                                sha256 = %pipeline::sha256_hex(&msg.payload),
                                "message refused by the database and its dead letter too: acknowledged so it cannot block the stream"
                            );
                            // nothing of it is stored: a kept one (no broker has it) is lost, never counted written
                            // (REVIEW-followups-1 F1-7)
                            if settle.kept.take().is_some() {
                                said_lost(1, "a message the database refused, its dead letter too");
                            }
                        }
                        Err(e2) => {
                            tracing::error!(error = %e2, "dead letter not committed: nothing acknowledged");
                            said_lost(kept_left(&settle, rest.by_ref()), "a batch the database did not commit");
                            return false;
                        }
                    }
                    self.shared.poison.fetch_add(1, Ordering::SeqCst);
                    self.applied(Output::default(), vec![settle]);
                }
                Err(e) => {
                    tracing::error!(error = %e, "message not committed: nothing acknowledged");
                    said_lost(kept_left(&settle, rest.by_ref()), "a batch the database did not commit");
                    return false;
                }
            }
            self.keep(&heard).await;
        }
        true
    }

    /// Keeps the newest message of each device somebody listens to, once its batch is committed and acknowledged: the
    /// readings come first, so a failure here is said and is nothing more (a database that is gone is found by the next
    /// commit, the heartbeat or the epoch poll).
    async fn keep(&self, heard: &[Heard]) {
        let Some(client) = self.client.as_ref().filter(|_| !heard.is_empty()) else { return };
        if let Err(e) = db::keep_heard(client, heard).await {
            tracing::warn!(error = %e, devices = heard.len(), "the last message of a device somebody listens to was not kept");
        }
    }

    /// Database failure: forget the session, the lock and the in-memory states (reloaded when the database is back),
    /// and make every queued envelope stale so none is acknowledged.
    fn fail(&mut self) {
        self.shared.ready.store(false, Ordering::SeqCst);
        self.shared.waiting_since.store(0, Ordering::SeqCst); // the batch is dropped: the broker has it
        let g = self.shared.generation.fetch_add(1, Ordering::SeqCst) + 1;
        tracing::error!(
            generation = g,
            "database failure: MQTT sessions restart after the database is back; the broker redelivers what it still has, and the kept messages queued (no broker has them) are lost, each said where it is dropped"
        );
        self.client = None;
        self.committed.clear();
        if let Some(h) = self.listener.take() {
            h.abort();
        }
        self.emit(Event::RedeliverRequired);
    }

    /// Says the kept messages of an older generation dropped since the last time (REVIEW-followups-1 F1-2).
    fn say_stale(&mut self) {
        said_lost(std::mem::take(&mut self.stale_kept), "queued before a database failure, of an older generation");
    }

    /// Shutdown: everything already queued is committed and then acknowledged; the status says disconnected.
    async fn stop(&mut self, rx: &mut mpsc::Receiver<Envelope>, mut batch: Batch) -> Served {
        let generation = self.shared.current_generation();
        let mut committed = true;
        while let Ok(e) = rx.try_recv() {
            if e.generation == generation {
                batch.push(e);
                if batch.full(&self.settings) && committed {
                    committed = self.flush(std::mem::take(&mut batch)).await;
                }
            } else {
                self.stale_kept += usize::from(e.kept.is_some());
            }
        }
        self.say_stale();
        let (n, kept) = (batch.msgs.len(), batch.kept());
        if !committed {
            // an earlier batch of the drain failed (said there): this one is not tried
            tracing::error!(messages = n, "final batch not committed: not acknowledged (the broker redelivers)");
            said_lost(kept, "the final batch, not committed");
        } else if !self.flush(batch).await {
            // its kept messages are said by the flush that failed
            tracing::error!(messages = n, "final batch not committed: not acknowledged (the broker redelivers)");
        }
        // Kept messages still parked now are lost with the readers, which end after the writer (the stop moves no
        // parked message): the last status counts them lost and none waiting, so neither the heartbeat nor the next
        // start takes them for waiting ones (REVIEW-followups-1 F1-1). Their readers say them when they end.
        let parked = i64::try_from(self.shared.stripped.load(Ordering::SeqCst)).unwrap_or(i64::MAX);
        let mut last = self.status(Some(false));
        for status in &mut last {
            status.kept_lost = status.kept_lost.saturating_add(parked);
            status.kept_unwritten = 0;
        }
        if let Some(client) = self.client.as_ref() {
            if let Err(e) = db::write_status(client, &last).await {
                tracing::warn!(error = %e, "final status not written");
            }
        }
        self.shared.ready.store(false, Ordering::SeqCst);
        if let Some(h) = self.listener.take() {
            h.abort();
        }
        tracing::info!(drained = n, "writer stopped");
        Served::Stopped
    }
}

/// Test builds only (`--features failpoints`, never the production image): `INGEST_FAILPOINT_ABORT_AFTER_COMMIT=N`
/// aborts the process right after the N-th COMMIT and before its acknowledgements, once per container (a marker file
/// stops the restarted process from aborting again). The end-to-end drill measures what the broker then redelivers.
#[cfg(feature = "failpoints")]
fn failpoint_after_commit(commits: u64) {
    let marker = std::path::Path::new("/tmp/ingest-failpoint-done");
    let at = std::env::var("INGEST_FAILPOINT_ABORT_AFTER_COMMIT").ok().and_then(|v| v.parse::<u64>().ok());
    if at == Some(commits) && !marker.exists() {
        let _ = std::fs::write(marker, b"done");
        tracing::error!(commits, "failpoint: aborting after COMMIT, before the acknowledgements");
        std::process::abort();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::ts::Ts;

    #[tokio::test]
    async fn a_message_taken_into_the_batch_gives_its_room_on_the_queue_back() {
        let room = Room::new(1000);
        let msg = Msg {
            connection_id: uuid::Uuid::nil(),
            topic: "t".into(),
            payload: vec![0; 600],
            received_at: Ts::now(),
            retained: false,
            waited: false,
        };
        let env = Envelope { generation: 0, qos0: true, msg, ack: None, kept: None, room: room.take(600).await };
        assert_eq!(room.free(), 400);
        let mut batch = Batch::default();
        batch.push(env);
        assert_eq!(room.free(), 1000);
        assert_eq!((batch.msgs.len(), batch.bytes), (1, 600));
    }

    #[test]
    fn the_room_is_at_least_one_byte_and_at_most_what_a_permit_count_holds() {
        assert_eq!(Room::new(0).free(), 1);
        assert_eq!(Room::new(usize::MAX).free(), usize::try_from(u32::MAX).unwrap());
        assert_eq!(Room::new(10).need(0), 1);
        assert_eq!(Room::new(10).need(50), 10);
    }

    fn writer(shared: Arc<Shared>) -> Writer {
        let settings = Settings::new("host=unused");
        Writer {
            limiter: DeadLimiter::new(settings.dead_per_hour),
            settings,
            shared,
            events: mpsc::unbounded_channel().0,
            committed: HashMap::new(),
            cfg: None,
            client: None,
            listener: None,
            listen_client: None,
            counter_base: None,
            notices: None,
            stale_kept: 0,
            reported: std::collections::BTreeSet::new(),
        }
    }

    fn kept(shared: &Arc<Shared>, n: u8) -> Envelope {
        let msg = Msg {
            connection_id: uuid::Uuid::nil(),
            topic: "t".into(),
            payload: vec![n],
            received_at: Ts::now(),
            retained: false,
            waited: false,
        };
        Envelope { generation: 0, qos0: false, msg, ack: None, kept: Some(Kept::new(Some(shared.clone()))), room: None }
    }

    #[test]
    fn a_kept_message_is_written_with_its_committed_batch_and_lost_with_one_that_is_not() {
        // REVIEW-impl-7 I7-1: `Shared::stripped` counts a kept message until its batch is committed (`applied`), and a
        // batch dropped uncommitted (a database failure, a final batch that failed) counts its kept messages lost
        let shared = Arc::new(Shared::default());
        let mut committed = Batch::default();
        committed.push(kept(&shared, 1));
        let mut failed = Batch::default();
        failed.push(kept(&shared, 2));
        failed.push(kept(&shared, 3));
        assert_eq!((shared.stripped.load(Ordering::SeqCst), failed.kept()), (3, 2));
        writer(shared.clone()).applied(Output::default(), committed.settles);
        assert_eq!((shared.stripped.load(Ordering::SeqCst), shared.kept_lost.load(Ordering::SeqCst)), (2, 0));
        assert_eq!(shared.acked.load(Ordering::SeqCst), 0, "a kept message has no acknowledgement to send");
        drop(failed);
        assert_eq!((shared.stripped.load(Ordering::SeqCst), shared.kept_lost.load(Ordering::SeqCst)), (0, 2));
    }
}
