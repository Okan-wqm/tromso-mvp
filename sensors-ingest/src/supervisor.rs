//! Ties the writer, the MQTT readers and the HTTP listener together (plan S7c). Readers run only while the writer is
//! Ready, on its generation; a configuration change resubscribes live (or restarts a reader whose session settings
//! changed); a database failure stops every reader at once (no acknowledgement can follow) and restarts them when the
//! writer is Ready again, so the broker redelivers. Shutdown: readers stop queueing, the writer commits and
//! acknowledges what is queued, then each session sends DISCONNECT (the broker keeps it), all within one deadline
//! (`STOP_BUDGET`).

use crate::config::{Config, ConnCfg};
use crate::http::{self, AppState};
use crate::mqtt::{self, Queue, Reader};
use crate::service::{self, Event, Room, Settings, Shared};
use std::collections::HashMap;
use std::net::SocketAddr;
use std::path::PathBuf;
use std::sync::atomic::Ordering;
use std::sync::{Arc, RwLock};
use std::time::Duration;
use tokio::sync::{mpsc, watch};
use tokio::time::Instant;
use uuid::Uuid;

/// How long a clean stop waits for the messages kept from a session the broker discarded to be written (their only
/// copy is the ingest's; `Shared::stripped`, counted until written).
pub const KEPT_WAIT: Duration = Duration::from_secs(10);

/// The whole clean stop, from the stop asked to the last DISCONNECT: the kept messages' wait, the writer's final commit
/// and acknowledgements, the DISCONNECTs and the HTTP listener share this one deadline. It ends 10 s inside the
/// container's `stop_grace_period` (60 s in deploy/compose.yml and docker-compose.yml; core/tests_deploy.py holds the
/// two together), so Docker's SIGKILL never lands in the final commit: a SIGKILL there loses the kept messages and has
/// the broker redeliver what was committed (REVIEW-impl-7 I7-2).
pub const STOP_BUDGET: Duration = Duration::from_secs(50);

/// Of the stop's budget, what is kept for the DISCONNECTs, sent together after the writer has stopped.
pub const DISCONNECT_TIME: Duration = Duration::from_secs(5);

/// What is left of the time to `deadline` at `now`, less `reserve` for what comes after (nothing once past it).
fn share(deadline: Instant, now: Instant, reserve: Duration) -> Duration {
    deadline.saturating_duration_since(now).saturating_sub(reserve)
}

/// Waits at most `limit` for the kept messages (`Shared::stripped`) to be written; how many are still not written then
/// (0 at once when none are kept).
pub async fn wait_kept(shared: &Shared, limit: Duration) -> u64 {
    let until = Instant::now() + limit;
    loop {
        let left = shared.stripped.load(Ordering::SeqCst);
        if left == 0 || Instant::now() >= until {
            return left;
        }
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
}

#[derive(Debug, Clone)]
pub struct Options {
    pub settings: Settings,
    /// Where each connection's `secret_file` is read (docker secrets: /run/secrets).
    pub secrets_dir: PathBuf,
    /// CA bundle for connections with `use_tls`.
    pub ca_file: String,
    /// The queue between readers and writer; at least the broker's `max_inflight_messages` per connection.
    pub queue_capacity: usize,
    /// The same queue's bound in payload bytes (`service::Room`).
    pub queue_bytes: usize,
    pub http_addr: Option<SocketAddr>,
}

struct Sup {
    opts: Options,
    shared: Arc<Shared>,
    queue: Queue,
    readers: HashMap<Uuid, Reader>,
    generation: u64,
    config: Arc<RwLock<Option<Arc<Config>>>>,
}

/// The broker password of a connection: the first line of its secret file (blank `secret_file`: no credentials).
fn password(dir: &std::path::Path, conn: &ConnCfg) -> Result<Option<String>, String> {
    if conn.secret_file.is_empty() {
        return Ok(None);
    }
    let path = dir.join(&conn.secret_file);
    let text = std::fs::read_to_string(&path).map_err(|e| format!("secret {}: {e}", path.display()))?;
    Ok(Some(text.lines().next().unwrap_or("").to_string()))
}

impl Sup {
    fn set_config(&self, cfg: &Arc<Config>) {
        match self.config.write() {
            Ok(mut g) => *g = Some(cfg.clone()),
            Err(p) => *p.into_inner() = Some(cfg.clone()),
        }
    }

    fn start_reader(&mut self, conn: &ConnCfg) {
        let pw = match password(&self.opts.secrets_dir, conn) {
            Ok(p) => p,
            Err(e) => {
                tracing::error!(connection = %conn.connection_id, error = %e, "reader not started");
                return;
            }
        };
        match mqtt::spawn(
            conn,
            pw,
            &self.opts.ca_file,
            self.generation,
            self.queue.clone(),
            self.shared.clone(),
            self.opts.queue_capacity,
        ) {
            Ok(r) => {
                self.readers.insert(conn.connection_id, r);
            }
            Err(e) => tracing::error!(connection = %conn.connection_id, error = %e, "reader not started"),
        }
    }

    fn abort_all(&mut self) {
        for (_, r) in self.readers.drain() {
            r.abort();
        }
        if let Ok(mut m) = self.shared.connected.lock() {
            m.clear();
        }
    }

    /// Brings the readers in line with a configuration.
    fn apply(&mut self, cfg: &Arc<Config>) {
        self.set_config(cfg);
        let gone: Vec<Uuid> = self.readers.keys().filter(|id| !cfg.connections.contains_key(id)).copied().collect();
        for id in gone {
            if let Some(r) = self.readers.remove(&id) {
                tracing::info!(connection = %id, "connection left the configuration: reader stopped");
                r.abort();
            }
        }
        for conn in cfg.connections.values() {
            let restart = self.readers.get(&conn.connection_id).map(|r| r.session_key != conn.session_key());
            match restart {
                None => self.start_reader(conn),
                Some(true) => {
                    if let Some(r) = self.readers.remove(&conn.connection_id) {
                        tracing::info!(connection = %conn.connection_id, "session settings changed: reconnecting");
                        r.abort();
                    }
                    self.start_reader(conn);
                }
                Some(false) => {
                    if let Some(r) = self.readers.get(&conn.connection_id) {
                        r.update_topics(&conn.topics());
                    }
                }
            }
        }
    }
}

/// Runs until `shutdown` turns true, then stops cleanly.
pub async fn run(opts: Options, mut shutdown: watch::Receiver<bool>) -> Result<(), String> {
    let shared = Arc::new(Shared::default());
    let (tx, rx) = mpsc::channel(opts.queue_capacity.max(1));
    let (etx, mut events) = mpsc::unbounded_channel();
    let (wstop, wstop_rx) = watch::channel(false);
    let writer = tokio::spawn(service::run(opts.settings.clone(), shared.clone(), rx, etx, wstop_rx));
    let config = Arc::new(RwLock::new(None));
    let http_task = match opts.http_addr {
        Some(addr) => {
            let listener =
                tokio::net::TcpListener::bind(addr).await.map_err(|e| format!("HTTP listener {addr}: {e}"))?;
            let app = http::router(AppState { shared: shared.clone(), config: config.clone() });
            let mut stop = shutdown.clone();
            Some(tokio::spawn(async move {
                let serve = axum::serve(listener, app).with_graceful_shutdown(async move {
                    while stop.changed().await.is_ok() {
                        if *stop.borrow() {
                            return;
                        }
                    }
                });
                if let Err(e) = serve.await {
                    tracing::error!(error = %e, "HTTP listener stopped");
                }
            }))
        }
        None => None,
    };
    let queue = Queue { tx, room: Room::new(opts.queue_bytes) };
    let mut sup = Sup { opts, shared: shared.clone(), queue, readers: HashMap::new(), generation: 0, config };
    let mut writer_gone = false;
    loop {
        tokio::select! {
            r = shutdown.changed() => {
                if r.is_err() || *shutdown.borrow() { break; }
            }
            ev = events.recv() => match ev {
                Some(Event::Ready { generation, config }) => {
                    sup.abort_all();
                    sup.generation = generation;
                    sup.apply(&config);
                }
                Some(Event::ConfigChanged(config)) => sup.apply(&config),
                Some(Event::RedeliverRequired) => {
                    tracing::warn!("database failure: every broker session closes unacknowledged until the database is back");
                    sup.abort_all();
                }
                Some(Event::Standby) => tracing::info!("standing by: another ingest is active"),
                None => {
                    writer_gone = true;
                    break;
                }
            }
        }
    }
    let readers: Vec<Reader> = sup.readers.drain().map(|(_, r)| r).collect();
    let stopping = || {
        shared.stopping.store(true, Ordering::SeqCst);
        let _ = wstop.send(true);
    };
    let report = stop_within(
        &shared,
        writer_gone,
        stopping,
        writer,
        readers.into_iter().map(|r| move |time: Duration| r.disconnect(time)).collect(),
    )
    .await;
    if let Some(h) = http_task {
        let _ = tokio::time::timeout(share(report.deadline, Instant::now(), Duration::ZERO), h).await;
    }
    let kept_lost = shared.kept_lost.load(Ordering::SeqCst);
    if kept_lost > 0 {
        tracing::error!(
            kept_lost_total = kept_lost,
            "messages kept from a discarded broker session were lost before they were written since the ingest started (their only copy): a gap in the readings"
        );
    }
    tracing::info!(
        acked = shared.acked.load(Ordering::SeqCst),
        qos0_dropped = shared.qos0_dropped.load(Ordering::SeqCst),
        kept_lost,
        "stopped"
    );
    Ok(())
}

/// What the clean stop did: its deadline, the kept messages still not written when the writer was told to stop, and
/// whether the writer outlived its share.
#[derive(Debug)]
pub struct StopReport {
    pub deadline: Instant,
    pub unwritten: u64,
    pub writer_timed_out: bool,
}

/// The clean stop, in order, within one deadline (STOP_BUDGET, REVIEW-impl-7 I7-2), apart from what it stops so that
/// its order and its shares are tested (REVIEW-followups-1 F1-4): first the messages kept from a session the broker
/// discarded, whose only copy is the ingest's, are given time to be written (REVIEW-impl-6 I6-3; counted until their
/// batch is committed, I7-1), unless the writer is gone and nothing can be written (I7-6); then `stop_writer` (readers
/// stop queueing, the writer commits and acknowledges what is queued), the writer awaited for the deadline less the
/// DISCONNECTs' share; then each reader's DISCONNECT, all at once, with what is left.
async fn stop_within<W, R, F>(
    shared: &Shared,
    writer_gone: bool,
    stop_writer: impl FnOnce(),
    writer: W,
    readers: Vec<R>,
) -> StopReport
where
    W: Future,
    R: FnOnce(Duration) -> F,
    F: Future<Output = ()>,
{
    let deadline = Instant::now() + STOP_BUDGET;
    let unwritten = if writer_gone {
        shared.stripped.load(Ordering::SeqCst)
    } else {
        wait_kept(shared, KEPT_WAIT.min(share(deadline, Instant::now(), DISCONNECT_TIME))).await
    };
    if unwritten > 0 {
        tracing::warn!(
            unwritten,
            "messages kept from a discarded broker session not written within the wait: those still parked are lost with the stop, those queued go with the final commit"
        );
    }
    stop_writer();
    let writer_time = share(deadline, Instant::now(), DISCONNECT_TIME);
    let writer_timed_out = tokio::time::timeout(writer_time, writer).await.is_err();
    if writer_timed_out {
        tracing::error!(
            seconds = writer_time.as_secs(),
            "writer did not stop within its share of the stop's budget: what it had not committed is not acknowledged (the broker redelivers it; kept messages among it are lost)"
        );
    }
    let disconnect_time = share(deadline, Instant::now(), Duration::ZERO).max(Duration::from_millis(100));
    futures_util::future::join_all(readers.into_iter().map(|r| r(disconnect_time))).await;
    StopReport { deadline, unwritten, writer_timed_out }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test(start_paused = true)]
    async fn the_kept_wait_does_not_wait_when_nothing_is_kept() {
        // REVIEW-impl-7 I7-3: a normal stop is not slowed by the wait
        let shared = Shared::default();
        let began = tokio::time::Instant::now();
        assert_eq!(wait_kept(&shared, KEPT_WAIT).await, 0);
        assert_eq!(began.elapsed(), Duration::ZERO);
    }

    #[tokio::test(start_paused = true)]
    async fn the_kept_wait_ends_as_soon_as_the_kept_messages_are_written() {
        let shared = Arc::new(Shared::default());
        shared.stripped.store(3, Ordering::SeqCst);
        let writer = shared.clone();
        tokio::spawn(async move {
            tokio::time::sleep(Duration::from_secs(2)).await;
            writer.stripped.store(0, Ordering::SeqCst);
        });
        let began = tokio::time::Instant::now();
        assert_eq!(wait_kept(&shared, KEPT_WAIT).await, 0);
        let waited = began.elapsed();
        assert!(waited >= Duration::from_secs(2) && waited <= Duration::from_millis(2100), "waited {waited:?}");
    }

    #[tokio::test(start_paused = true)]
    async fn the_kept_wait_gives_up_at_its_limit_and_says_how_many_are_left() {
        let shared = Shared::default();
        shared.stripped.store(3, Ordering::SeqCst);
        let began = tokio::time::Instant::now();
        assert_eq!(wait_kept(&shared, Duration::from_secs(10)).await, 3);
        let waited = began.elapsed();
        assert!(waited >= Duration::from_secs(10) && waited <= Duration::from_millis(10_100), "waited {waited:?}");
    }

    #[tokio::test]
    async fn the_stop_budget_holds_the_kept_wait_and_the_disconnects() {
        // REVIEW-impl-7 I7-2: one deadline for the whole stop, inside the container's stop_grace_period (checked
        // against both compose files by core/tests_deploy.py); the writer gets what the wait leaves, less the
        // DISCONNECTs' share
        assert!(KEPT_WAIT + DISCONNECT_TIME < STOP_BUDGET);
        let now = tokio::time::Instant::now();
        let deadline = now + STOP_BUDGET;
        assert_eq!(share(deadline, now, DISCONNECT_TIME), STOP_BUDGET - DISCONNECT_TIME);
        assert_eq!(share(deadline, deadline, DISCONNECT_TIME), Duration::ZERO, "past the deadline: nothing");
    }

    /// What one run of `stop_within` did, each moment counted from its start: when the writer was told to stop, and
    /// (start, time given) of each DISCONNECT.
    #[derive(Default)]
    struct Seen {
        writer_told: Option<Duration>,
        disconnects: Vec<(Duration, Duration)>,
    }

    /// Runs the stop with a writer that takes `writer` (None: never ends) and three readers whose DISCONNECT takes 2 s.
    async fn stop_with(stripped: u64, writer_gone: bool, writer: Option<Duration>) -> (Seen, StopReport, Duration) {
        let shared = Shared::default();
        shared.stripped.store(stripped, Ordering::SeqCst);
        let began = Instant::now();
        let seen = Arc::new(std::sync::Mutex::new(Seen::default()));
        let told = seen.clone();
        let writer = async move {
            match writer {
                Some(d) => tokio::time::sleep(d).await,
                None => std::future::pending().await,
            }
        };
        let readers: Vec<_> = (0..3)
            .map(|_| {
                let seen = seen.clone();
                move |time: Duration| async move {
                    seen.lock().unwrap().disconnects.push((began.elapsed(), time));
                    tokio::time::sleep(Duration::from_secs(2).min(time)).await;
                }
            })
            .collect();
        let report = stop_within(
            &shared,
            writer_gone,
            || told.lock().unwrap().writer_told = Some(began.elapsed()),
            writer,
            readers,
        )
        .await;
        let took = began.elapsed();
        let seen = std::mem::take(&mut *seen.lock().unwrap());
        (seen, report, took)
    }

    #[tokio::test(start_paused = true)]
    async fn the_stop_disconnects_every_reader_at_once_with_what_is_left_of_its_one_deadline() {
        // REVIEW-followups-1 F1-4: the order and the shares of `run`'s stop, run here (they were only constants)
        let (seen, report, took) = stop_with(0, false, Some(Duration::from_secs(1))).await;
        assert_eq!(seen.writer_told, Some(Duration::ZERO), "nothing kept: no wait before the writer");
        assert_eq!(seen.disconnects, vec![(Duration::from_secs(1), STOP_BUDGET - Duration::from_secs(1)); 3]);
        assert_eq!(took, Duration::from_secs(3), "the DISCONNECTs together, not one after another");
        assert_eq!((report.unwritten, report.writer_timed_out), (0, false));
    }

    #[tokio::test(start_paused = true)]
    async fn a_writer_that_does_not_stop_gets_the_budget_less_the_disconnects() {
        let (seen, report, took) = stop_with(0, false, None).await;
        let writer_share = STOP_BUDGET - DISCONNECT_TIME;
        assert_eq!(seen.disconnects, vec![(writer_share, DISCONNECT_TIME); 3]);
        assert!(report.writer_timed_out);
        assert!(took <= STOP_BUDGET, "{took:?}");
    }

    #[tokio::test(start_paused = true)]
    async fn kept_messages_are_waited_for_first_unless_the_writer_is_gone() {
        let (seen, report, took) = stop_with(2, false, None).await;
        assert_eq!(seen.writer_told, Some(KEPT_WAIT));
        assert_eq!(seen.disconnects, vec![(STOP_BUDGET - DISCONNECT_TIME, DISCONNECT_TIME); 3]);
        assert_eq!(report.unwritten, 2);
        assert!(took <= STOP_BUDGET, "{took:?}");
        let (seen, report, _) = stop_with(2, true, Some(Duration::from_secs(1))).await;
        assert_eq!(seen.writer_told, Some(Duration::ZERO), "the writer is gone: nothing can be written, no wait");
        assert_eq!(report.unwritten, 2);
    }
}
