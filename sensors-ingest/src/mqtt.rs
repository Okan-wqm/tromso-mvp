//! The MQTT side (plan S7c): one reader per broker connection. It turns each PUBLISH into an `Envelope` and puts it on
//! the queue to the writer, bounded in messages (`INGEST_QUEUE`) and in payload bytes (`service::Room`,
//! `INGEST_QUEUE_BYTES`). Spike S0e: with manual acks the broker stops at `max_inflight_messages` unacknowledged QoS 1
//! messages (and, the bundled one, at `max_inflight_bytes`), so for QoS 1 the queue is the brake.
//!
//! The reader keeps polling the rumqttc event loop while the queue has no place or no room (REVIEW-impl-4 I1): PINGREQ
//! and every PUBACK leave only through `poll`, and a reader that stopped polling for 1.5 x keepalive was dropped by the
//! broker, which threw away the PUBACKs of batches already committed and had the whole window written again. So a QoS
//! 1 message that finds no place or no room is parked on the reader (`Parked`, in arrival order, unacknowledged) and
//! moved to the queue in order as room frees, by one mover future per reader that is never rebuilt, so the room it has
//! gathered for the oldest parked message stays its own (REVIEW-impl-5 I5-5). A QoS 0 message is never parked:
//! finding no place, no room or messages parked before it, it is dropped and counted (`qos0_dropped`).
//!
//! Acknowledgements are per broker session (REVIEW-impl-5 I5-3, REVIEW-impl-4 I7). The writer acknowledges a committed
//! message by telling its reader (`Ctl::Ack`, with the connection it came on); the reader, between polls, sends it only
//! if that connection is still the current one. A message of an earlier connection is never acknowledged on a later
//! one: a resumed session resends it and it is acknowledged then (a parked one is not parked twice: the resent copy
//! gives the parked one its acknowledgement, I5-2); a new session, which numbers its messages from 1 again, would have
//! the acknowledgement free some other message. The clean stop's DISCONNECT goes the same way, after every
//! acknowledgement before it.
//!
//! Only past the parked bound (`PARK_MESSAGES`, `PARK_BYTES`: at least the bundled broker's session window, so never
//! with it) does a reader wait for the queue without polling; it says so in the log and in `/healthz` (`park_full`).
//!
//! Subscriptions go through the client, never by cancelling a `poll` in flight.

use crate::config::ConnCfg;
use crate::pipeline::Msg;
use crate::service::{Acker, Envelope, Room, Shared};
use crate::ts::Ts;
use rumqttc::{
    AsyncClient, Event, EventLoop, MqttOptions, Outgoing, Packet, Publish, QoS, TlsConfiguration, Transport,
};
use std::collections::{BTreeSet, HashMap, VecDeque};
use std::future::Future;
use std::pin::Pin;
use std::sync::atomic::Ordering;
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::Duration;
use tokio::sync::mpsc::error::TrySendError;
use tokio::sync::mpsc::{Permit, UnboundedReceiver, UnboundedSender};
use tokio::sync::{Notify, OwnedSemaphorePermit, mpsc};
use uuid::Uuid;

/// The largest MQTT packet accepted (above the broker's `max_packet_size`, so the client never refuses what the broker
/// sends and never loops on a redelivered large message).
pub const MAX_PACKET: usize = 300 * 1024;

/// The most QoS 1 messages one reader parks before it waits for the queue without polling: the bundled broker's
/// session window (`max_inflight_messages`, mosquitto.conf; a test holds the window at most this), which is all it
/// sends a session unacknowledged, so with it a reader never stops polling. Past this (an external broker with a
/// larger window) the reader waits for the queue without polling, as before I1, and says so.
pub const PARK_MESSAGES: usize = 20_000;

/// The most payload bytes one reader parks: the bundled broker's `max_inflight_bytes` (64 MiB), plus one packet (the
/// broker lets one message pass the byte limit while it is still under it).
pub const PARK_BYTES: usize = 64 * 1024 * 1024 + MAX_PACKET;

/// The queue to the writer: its sender and its room in payload bytes.
#[derive(Clone)]
pub struct Queue {
    pub tx: mpsc::Sender<Envelope>,
    pub room: Room,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Forwarded {
    Queued,
    /// QoS 1 and no place, no room, or messages parked before it: parked on the reader, unacknowledged.
    Parked,
    /// A resumed session's copy of a message still parked: the parked one takes its acknowledgement; no second copy.
    Redelivered,
    /// QoS 0 and no place, no room, or messages parked before it: counted and dropped.
    DroppedQos0,
    /// The service is stopping: not queued and not acknowledged (QoS 1 is redelivered by the broker).
    Stopping,
    /// The writer is gone.
    Closed,
}

/// A place on the queue and room for a payload, both taken now, or why not.
enum Space<'a> {
    Ready(OwnedSemaphorePermit, Permit<'a, Envelope>),
    Lacking,
    Closed,
}

fn space(queue: &Queue, len: usize) -> Space<'_> {
    let Some(room) = queue.room.try_take(len) else { return Space::Lacking };
    match queue.tx.try_reserve() {
        Ok(place) => Space::Ready(room, place),
        Err(TrySendError::Full(())) => Space::Lacking,
        Err(TrySendError::Closed(())) => Space::Closed,
    }
}

/// A parked message: its envelope, its packet id while a resumed session may resend it, and the connection it came on.
struct Held {
    env: Envelope,
    id: Option<u16>,
    link: u64,
}

#[derive(Default)]
struct Inner {
    list: VecDeque<Held>,
    bytes: usize,
    /// packet id -> position (`popped` + index) of the parked message with it
    ids: HashMap<u16, u64>,
    popped: u64,
}

/// The QoS 1 messages a reader holds, in arrival order and unacknowledged, while the queue has no place or no room
/// for them; moved to the queue in that order (`run`), so nothing overtakes them. Shared by the reader's loop (`offer`,
/// `session`) and its mover (`run`) on the same task: the lock is never held across an await.
#[derive(Default)]
pub struct Parked {
    inner: Mutex<Inner>,
    /// something was parked: the mover looks again
    more: Notify,
    /// something left: a reader at the bound looks again
    less: Notify,
}

impl Parked {
    fn lock(&self) -> MutexGuard<'_, Inner> {
        match self.inner.lock() {
            Ok(g) => g,
            Err(p) => p.into_inner(),
        }
    }

    /// A message just received on connection `link` (`id`: its packet id, QoS 1): queued now when there is a place
    /// and room and nothing parked before it; a resumed session's copy of a message still parked gives that one its
    /// acknowledgement (`Redelivered`); otherwise a QoS 1 message is parked and a QoS 0 one dropped and counted. Never
    /// waits.
    pub fn offer(&self, queue: &Queue, mut env: Envelope, id: Option<u16>, link: u64, shared: &Shared) -> Forwarded {
        if shared.stopping.load(Ordering::SeqCst) {
            return Forwarded::Stopping;
        }
        let mut inner = self.lock();
        if let Some(p) = id {
            let popped = inner.popped;
            let at = inner.ids.get(&p).and_then(|pos| usize::try_from(pos.saturating_sub(popped)).ok());
            if let Some(held) = at.and_then(|i| inner.list.get_mut(i)) {
                if held.link < link && held.env.msg.topic == env.msg.topic && held.env.msg.payload == env.msg.payload {
                    held.env.ack = env.ack.take();
                    held.link = link;
                    return Forwarded::Redelivered;
                }
            }
        }
        let len = env.msg.payload.len();
        if inner.list.is_empty() {
            match space(queue, len) {
                Space::Ready(room, place) => {
                    env.room = Some(room);
                    place.send(env);
                    return Forwarded::Queued;
                }
                Space::Closed => return Forwarded::Closed,
                Space::Lacking => {}
            }
        }
        if env.qos0 {
            return dropped_qos0(shared);
        }
        let position = inner.popped.saturating_add(u64::try_from(inner.list.len()).unwrap_or(u64::MAX));
        if let Some(p) = id {
            inner.ids.insert(p, position);
        }
        inner.bytes = inner.bytes.saturating_add(len);
        inner.list.push_back(Held { env, id, link });
        drop(inner);
        self.more.notify_one();
        Forwarded::Parked
    }

    /// A new broker session began. Resumed: the broker resends what is parked, and each copy gives the parked one its
    /// acknowledgement (`offer`). Not resumed: the broker no longer has those messages and numbers the new session's
    /// from 1 again, so the parked ones are kept (nothing is lost) without their acknowledgements and their packet ids.
    /// The number of messages stripped.
    pub fn session(&self, resumed: bool) -> usize {
        if resumed {
            return 0;
        }
        let mut inner = self.lock();
        inner.ids.clear();
        let mut stripped = 0;
        for held in &mut inner.list {
            held.id = None;
            if held.env.ack.take().is_some() {
                stripped += 1;
            }
        }
        stripped
    }

    /// The mover: queues the oldest parked message as soon as it has a place and room, again and again; returns only
    /// when the writer is gone. One per reader, never rebuilt: the room it gathers for the oldest message stays its own
    /// (I5-5). The message leaves the list only once both are held. While the service stops it moves nothing (a parked
    /// message is then never queued nor acknowledged: the broker redelivers it).
    pub async fn run(&self, queue: &Queue, shared: &Shared) -> Forwarded {
        loop {
            let len = loop {
                if let Some(len) = self.lock().list.front().map(|h| h.env.msg.payload.len()) {
                    break len;
                }
                self.more.notified().await;
            };
            if shared.stopping.load(Ordering::SeqCst) {
                return std::future::pending().await;
            }
            let room = queue.room.take(len).await;
            let Ok(place) = queue.tx.reserve().await else { return Forwarded::Closed };
            if shared.stopping.load(Ordering::SeqCst) {
                drop((room, place));
                return std::future::pending().await;
            }
            let held = {
                let mut inner = self.lock();
                let held = inner.list.pop_front();
                if let Some(h) = &held {
                    inner.bytes = inner.bytes.saturating_sub(h.env.msg.payload.len());
                    let popped = inner.popped;
                    if let Some(p) = h.id {
                        if inner.ids.get(&p) == Some(&popped) {
                            inner.ids.remove(&p);
                        }
                    }
                }
                inner.popped = inner.popped.saturating_add(1);
                held
            };
            if let Some(mut h) = held {
                h.env.room = room;
                place.send(h.env);
            }
            self.less.notify_one();
        }
    }

    /// Over the bound (`PARK_MESSAGES`, `PARK_BYTES`): the reader waits for the queue without polling.
    pub fn full(&self) -> bool {
        let inner = self.lock();
        inner.list.len() > PARK_MESSAGES || inner.bytes > PARK_BYTES
    }

    pub fn len(&self) -> usize {
        self.lock().list.len()
    }

    pub fn is_empty(&self) -> bool {
        self.lock().list.is_empty()
    }

    pub fn bytes(&self) -> usize {
        self.lock().bytes
    }
}

/// A QoS 0 message that found no place, no room or messages parked before it: counted and dropped (no redelivery).
fn dropped_qos0(shared: &Shared) -> Forwarded {
    let n = shared.qos0_dropped.fetch_add(1, Ordering::SeqCst) + 1;
    if n.is_power_of_two() {
        tracing::warn!(dropped_total = n, "queue full: QoS 0 message dropped (QoS 0 has no redelivery)");
    }
    Forwarded::DroppedQos0
}

/// The session options of a connection: persistent session, manual acks, the packet limit, a request queue large
/// enough for every acknowledgement the queue can hold.
pub fn options(conn: &ConnCfg, password: Option<String>, queue_capacity: usize) -> MqttOptions {
    let mut o = MqttOptions::new(conn.client_id.clone(), conn.host.clone(), conn.port);
    o.set_clean_session(false)
        .set_manual_acks(true)
        .set_keep_alive(Duration::from_secs(u64::from(conn.keepalive_s)))
        .set_max_packet_size(MAX_PACKET, MAX_PACKET)
        .set_request_channel_capacity(queue_capacity.saturating_mul(2).max(20_000));
    if let Some(p) = password {
        o.set_credentials(conn.username.clone(), p);
    }
    o
}

/// What a reader is asked to send, in this order, on its own task between polls.
#[derive(Debug, PartialEq, Eq)]
pub enum Ctl {
    /// The acknowledgement of a committed message: sent only if `link`, the connection it came on, is still current.
    Ack { link: u64, pkid: u16, qos: QoS },
    /// The clean stop: after every acknowledgement asked before it.
    Disconnect,
}

/// The envelope of a PUBLISH received on connection `link` of connection `id`, and its packet id when it is QoS 1.
/// The topic and payload are moved out of the PUBLISH and the PUBLISH dropped: its payload is a slice of the
/// connection's read buffer, which a kept PUBLISH would pin and hold twice (REVIEW-impl-5 I5-1). The acknowledgement
/// keeps only what a PUBACK needs.
fn envelope(id: Uuid, generation: u64, link: u64, ctl: &UnboundedSender<Ctl>, p: Publish) -> (Envelope, Option<u16>) {
    let Publish { qos, topic, pkid, payload, .. } = p;
    let qos0 = qos == QoS::AtMostOnce;
    let msg = Msg { connection_id: id, topic, payload: Vec::from(payload), received_at: Ts::now() };
    let ack: Option<Box<dyn Acker>> =
        if qos0 { None } else { Some(Box::new(MqttAck { ctl: ctl.clone(), link, pkid, qos })) };
    (Envelope { generation, qos0, msg, ack, room: None }, (!qos0).then_some(pkid))
}

/// Asks the reader to acknowledge on the connection the message came on. If that connection is gone the broker
/// redelivers the message (written again: idempotent rows, a late row for a suppressed sample).
struct MqttAck {
    ctl: UnboundedSender<Ctl>,
    link: u64,
    pkid: u16,
    qos: QoS,
}

impl Acker for MqttAck {
    fn ack(self: Box<Self>) {
        if self.ctl.send(Ctl::Ack { link: self.link, pkid: self.pkid, qos: self.qos }).is_err() {
            tracing::debug!(
                pkid = self.pkid,
                "acknowledgement not sent: its reader is gone, the broker will redeliver"
            );
        }
    }
}

/// The PUBLISH a PUBACK is built from: rumqttc's `try_ack` reads only its packet id and QoS.
fn ack_of(pkid: u16, qos: QoS) -> Publish {
    let mut p = Publish::new("", qos, Vec::new());
    p.pkid = pkid;
    p
}

/// Handle of a running reader.
pub struct Reader {
    pub connection_id: Uuid,
    pub session_key: (String, u16, bool, String, String, String, u16),
    client: AsyncClient,
    topics: Arc<Mutex<BTreeSet<String>>>,
    ctl: UnboundedSender<Ctl>,
    task: tokio::task::JoinHandle<()>,
}

impl Reader {
    /// Subscribes to new topics and unsubscribes removed ones on the live session.
    pub fn update_topics(&self, wanted: &[String]) {
        let wanted: BTreeSet<String> = wanted.iter().cloned().collect();
        let mut cur = match self.topics.lock() {
            Ok(g) => g,
            Err(p) => p.into_inner(),
        };
        for t in wanted.difference(&cur) {
            if let Err(e) = self.client.try_subscribe(t.clone(), QoS::AtLeastOnce) {
                tracing::error!(error = %e, topic = %t, "subscribe not sent");
            }
        }
        for t in cur.difference(&wanted) {
            if let Err(e) = self.client.try_unsubscribe(t.clone()) {
                tracing::error!(error = %e, topic = %t, "unsubscribe not sent");
            }
        }
        *cur = wanted;
    }

    /// Clean stop: a DISCONNECT sent after every acknowledgement asked before it (the broker keeps the session), then
    /// waits for the event loop to send it.
    pub async fn disconnect(self, timeout: Duration) {
        let _ = self.ctl.send(Ctl::Disconnect);
        let mut task = self.task;
        if tokio::time::timeout(timeout, &mut task).await.is_err() {
            tracing::warn!(connection = %self.connection_id, "disconnect not confirmed in time; closing");
            task.abort();
        }
    }

    /// Hard stop (database failure): the TCP connection closes without DISCONNECT; every unacknowledged message is
    /// redelivered to the next session.
    pub fn abort(self) {
        self.task.abort();
    }
}

fn tls(ca_file: &str) -> Result<Transport, String> {
    let ca = std::fs::read(ca_file).map_err(|e| format!("CA file {ca_file}: {e}"))?;
    Ok(Transport::Tls(TlsConfiguration::Simple { ca, alpn: None, client_auth: None }))
}

/// What a reader works with.
struct Ctx {
    id: Uuid,
    client: AsyncClient,
    topics: Arc<Mutex<BTreeSet<String>>>,
    generation: u64,
    queue: Queue,
    shared: Arc<Shared>,
    acks: UnboundedSender<Ctl>,
}

/// Starts the reader of one connection for `generation`.
pub fn spawn(
    conn: &ConnCfg,
    password: Option<String>,
    ca_file: &str,
    generation: u64,
    queue: Queue,
    shared: Arc<Shared>,
    queue_capacity: usize,
) -> Result<Reader, String> {
    let mut opts = options(conn, password, queue_capacity);
    if conn.use_tls {
        opts.set_transport(tls(ca_file)?);
    }
    let (client, el) = AsyncClient::new(opts, queue_capacity.saturating_mul(2).max(20_000));
    let topics = Arc::new(Mutex::new(conn.topics().into_iter().collect::<BTreeSet<_>>()));
    let (ctl, ctl_rx) = mpsc::unbounded_channel();
    let ctx = Ctx {
        id: conn.connection_id,
        client: client.clone(),
        topics: topics.clone(),
        generation,
        queue,
        shared,
        acks: ctl.clone(),
    };
    let task = tokio::spawn(read_loop(ctx, el, ctl_rx));
    Ok(Reader { connection_id: conn.connection_id, session_key: conn.session_key(), client, topics, ctl, task })
}

fn set_connected(shared: &Shared, id: Uuid, up: bool) {
    let mut m = match shared.connected.lock() {
        Ok(g) => g,
        Err(p) => p.into_inner(),
    };
    m.insert(id, up);
}

/// The reader's parked count in `Shared::parked` (all readers'), taken back out when the reader ends however it ends.
struct Gauge {
    shared: Arc<Shared>,
    shown: u64,
}

impl Gauge {
    fn set(&mut self, n: usize) {
        let n = u64::try_from(n).unwrap_or(u64::MAX);
        if n > self.shown {
            self.shared.parked.fetch_add(n - self.shown, Ordering::SeqCst);
        } else {
            self.shared.parked.fetch_sub(self.shown - n, Ordering::SeqCst);
        }
        self.shown = n;
    }
}

impl Drop for Gauge {
    fn drop(&mut self) {
        self.shared.parked.fetch_sub(self.shown, Ordering::SeqCst);
    }
}

/// Handles one request of the control channel on connection `link`; false once the channel is closed.
fn control(c: Option<Ctl>, ctx: &Ctx, link: u64, disconnecting: &mut bool) -> bool {
    match c {
        Some(Ctl::Ack { link: at, pkid, qos }) if at == link => {
            if let Err(e) = ctx.client.try_ack(&ack_of(pkid, qos)) {
                tracing::warn!(error = %e, pkid, "acknowledgement not sent: the broker will redeliver");
            }
            true
        }
        Some(Ctl::Ack { pkid, .. }) => {
            // an earlier connection's message: a resumed session resends it, a new one numbers from 1 again
            ctx.shared.stale_acks.fetch_add(1, Ordering::SeqCst);
            tracing::debug!(connection = %ctx.id, pkid, "acknowledgement of an earlier connection not sent");
            true
        }
        Some(Ctl::Disconnect) => {
            *disconnecting = true;
            let _ = ctx.client.try_disconnect();
            true
        }
        None => false,
    }
}

/// Runs `work` to its end (a `poll`, a back-off sleep: never cancelled) while the mover queues parked messages and the
/// control channel is served. None when the writer is gone.
async fn alongside<T, M: Future<Output = Forwarded>>(
    work: impl Future<Output = T>,
    mut mover: Pin<&mut M>,
    ctl: &mut UnboundedReceiver<Ctl>,
    state: &mut Serving,
    ctx: &Ctx,
) -> Option<T> {
    tokio::pin!(work);
    loop {
        tokio::select! {
            biased;
            out = &mut work => return Some(out),
            _ = mover.as_mut() => return None,
            c = ctl.recv(), if state.open => state.open = control(c, ctx, state.link, &mut state.disconnecting),
        }
    }
}

/// The reader's own state between polls.
struct Serving {
    /// the current broker connection: one more on every connection error, so an acknowledgement of an earlier one is
    /// never sent on it
    link: u64,
    open: bool,
    disconnecting: bool,
}

async fn read_loop(ctx: Ctx, mut el: EventLoop, mut ctl: UnboundedReceiver<Ctl>) {
    let id = ctx.id;
    let mut backoff = Duration::from_millis(500);
    let parked = Parked::default();
    let mover = parked.run(&ctx.queue, &ctx.shared);
    tokio::pin!(mover);
    let mut gauge = Gauge { shared: ctx.shared.clone(), shown: 0 };
    let mut state = Serving { link: 0, open: true, disconnecting: false };
    loop {
        gauge.set(parked.len());
        if parked.full() && !state.disconnecting && !ctx.shared.stopping.load(Ordering::SeqCst) {
            ctx.shared.park_full.fetch_add(1, Ordering::SeqCst);
            tracing::warn!(connection = %id, parked = parked.len(), bytes = parked.bytes(),
                "parked bound reached (a broker window larger than PARK_MESSAGES/PARK_BYTES): waiting for the queue without polling");
            while parked.full() && !state.disconnecting {
                tokio::select! {
                    _ = mover.as_mut() => {
                        tracing::info!(connection = %id, "queue closed: reader ends");
                        return;
                    }
                    _ = parked.less.notified() => {}
                    c = ctl.recv(), if state.open => {
                        state.open = control(c, &ctx, state.link, &mut state.disconnecting);
                    }
                }
            }
            continue;
        }
        let Some(event) = alongside(el.poll(), mover.as_mut(), &mut ctl, &mut state, &ctx).await else {
            tracing::info!(connection = %id, "queue closed: reader ends");
            return;
        };
        match event {
            Ok(Event::Incoming(Packet::ConnAck(ack))) => {
                backoff = Duration::from_millis(500);
                ctx.shared.sessions.fetch_add(1, Ordering::SeqCst);
                if ack.session_present {
                    ctx.shared.resumed.fetch_add(1, Ordering::SeqCst);
                }
                let stripped = parked.session(ack.session_present);
                if stripped > 0 {
                    tracing::warn!(connection = %id, stripped, "a new broker session: parked messages kept, their acknowledgements dropped");
                }
                set_connected(&ctx.shared, id, true);
                let list: Vec<String> = match ctx.topics.lock() {
                    Ok(g) => g.iter().cloned().collect(),
                    Err(p) => p.into_inner().iter().cloned().collect(),
                };
                tracing::info!(connection = %id, session_present = ack.session_present, topics = list.len(), "connected to the broker");
                if !list.is_empty() {
                    let subs = list.into_iter().map(|t| rumqttc::SubscribeFilter::new(t, QoS::AtLeastOnce));
                    if let Err(e) = ctx.client.try_subscribe_many(subs) {
                        tracing::error!(connection = %id, error = %e, "subscribe not sent");
                    }
                }
            }
            Ok(Event::Incoming(Packet::Publish(p))) => {
                if ctx.shared.current_generation() != ctx.generation {
                    continue; // an old session: not queued, not acknowledged (redelivered to the new one)
                }
                let (env, pkid) = envelope(id, ctx.generation, state.link, &ctx.acks, p);
                if parked.offer(&ctx.queue, env, pkid, state.link, &ctx.shared) == Forwarded::Closed {
                    tracing::info!(connection = %id, "queue closed: reader ends");
                    return;
                }
            }
            Ok(Event::Outgoing(Outgoing::Disconnect)) => {
                set_connected(&ctx.shared, id, false);
                tracing::info!(connection = %id, "disconnected from the broker (session kept)");
                return;
            }
            Ok(_) => {}
            Err(e) => {
                state.link = state.link.saturating_add(1);
                set_connected(&ctx.shared, id, false);
                tracing::warn!(connection = %id, error = %e, retry_in_ms = backoff.as_millis() as u64, "broker connection failed");
                let slept = alongside(tokio::time::sleep(backoff), mover.as_mut(), &mut ctl, &mut state, &ctx).await;
                if slept.is_none() {
                    tracing::info!(connection = %id, "queue closed: reader ends");
                    return;
                }
                backoff = (backoff * 2).min(Duration::from_secs(30));
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::pipeline::Msg;
    use crate::service::Acker;
    use std::sync::Arc;
    use std::sync::atomic::{AtomicU64, Ordering};
    use std::time::Duration;
    use uuid::Uuid;

    struct Count(Arc<AtomicU64>);
    impl Acker for Count {
        fn ack(self: Box<Self>) {
            self.0.fetch_add(1, Ordering::SeqCst);
        }
    }

    fn env(qos0: bool, acks: &Arc<AtomicU64>) -> Envelope {
        sized(qos0, acks, 2)
    }

    fn sized(qos0: bool, acks: &Arc<AtomicU64>, len: usize) -> Envelope {
        Envelope {
            generation: 0,
            qos0,
            msg: Msg {
                connection_id: Uuid::nil(),
                topic: "t".into(),
                payload: vec![b'x'; len],
                received_at: Ts::now(),
            },
            ack: if qos0 { None } else { Some(Box::new(Count(acks.clone()))) },
            room: None,
        }
    }

    fn queue(places: usize, bytes: usize) -> (Queue, mpsc::Receiver<Envelope>) {
        let (tx, rx) = mpsc::channel(places);
        (Queue { tx, room: Room::new(bytes) }, rx)
    }

    fn payload(e: &Envelope) -> usize {
        e.msg.payload.len()
    }

    /// The reader's mover on a task of its own (in the reader it shares the reader's task).
    fn mover(p: &Arc<Parked>, q: &Queue, s: &Arc<Shared>) -> tokio::task::JoinHandle<Forwarded> {
        let (p, q, s) = (p.clone(), q.clone(), s.clone());
        tokio::spawn(async move { p.run(&q, &s).await })
    }

    async fn settle() {
        tokio::time::sleep(Duration::from_millis(50)).await;
    }

    #[tokio::test]
    async fn a_message_is_queued_at_once_when_there_is_a_place_and_room_and_nothing_parked() {
        let shared = Shared::default();
        let acks = Arc::new(AtomicU64::new(0));
        let (q, mut rx) = queue(2, 1000);
        let parked = Parked::default();
        assert_eq!(parked.offer(&q, sized(false, &acks, 300), Some(1), 0, &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, sized(true, &acks, 200), None, 0, &shared), Forwarded::Queued);
        assert_eq!(q.room.free(), 500);
        assert!(parked.is_empty());
        assert_eq!(rx.recv().await.as_ref().map(payload), Some(300));
        assert_eq!(q.room.free(), 800, "the room comes back when the writer takes it");
        assert_eq!(acks.load(Ordering::SeqCst), 0, "nothing is acknowledged by the reader");
    }

    #[tokio::test]
    async fn qos1_finding_no_place_is_parked_and_moved_in_order_as_places_free() {
        let shared = Arc::new(Shared::default());
        let acks = Arc::new(AtomicU64::new(0));
        let (q, mut rx) = queue(1, 1000);
        let parked = Arc::new(Parked::default());
        assert_eq!(parked.offer(&q, sized(false, &acks, 1), Some(1), 0, &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, sized(false, &acks, 2), Some(2), 0, &shared), Forwarded::Parked);
        assert_eq!(parked.offer(&q, sized(false, &acks, 3), Some(3), 0, &shared), Forwarded::Parked);
        let m = mover(&parked, &q, &shared);
        settle().await;
        assert_eq!(parked.len(), 2, "no place: both wait, parked");
        let mut got = vec![];
        for _ in 0..3 {
            got.push(rx.recv().await.as_ref().map(payload));
        }
        assert_eq!(got, [Some(1), Some(2), Some(3)]);
        settle().await;
        assert!(parked.is_empty());
        assert_eq!((shared.qos0_dropped.load(Ordering::SeqCst), acks.load(Ordering::SeqCst)), (0, 0));
        m.abort();
    }

    #[tokio::test]
    async fn qos1_finding_no_room_for_its_bytes_is_parked_while_places_are_free() {
        let shared = Arc::new(Shared::default());
        let acks = Arc::new(AtomicU64::new(0));
        let (q, mut rx) = queue(100, 1000);
        let parked = Arc::new(Parked::default());
        assert_eq!(parked.offer(&q, sized(false, &acks, 800), Some(1), 0, &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, sized(false, &acks, 800), Some(2), 0, &shared), Forwarded::Parked);
        let m = mover(&parked, &q, &shared);
        let first = rx.recv().await.unwrap();
        settle().await;
        assert_eq!(parked.len(), 1, "taken off the queue but not dropped yet: its room is still held");
        drop(first);
        assert_eq!(rx.recv().await.as_ref().map(payload), Some(800));
        assert_eq!(q.room.free(), 1000);
        assert!(parked.is_empty());
        m.abort();
    }

    #[tokio::test]
    async fn a_later_message_never_overtakes_a_parked_one() {
        let shared = Arc::new(Shared::default());
        let acks = Arc::new(AtomicU64::new(0));
        let (q, mut rx) = queue(100, 1000);
        let parked = Arc::new(Parked::default());
        assert_eq!(parked.offer(&q, sized(false, &acks, 900), Some(1), 0, &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, sized(false, &acks, 500), Some(2), 0, &shared), Forwarded::Parked);
        // room for 10 bytes and a place: still parked behind the 500
        assert_eq!(parked.offer(&q, sized(false, &acks, 10), Some(3), 0, &shared), Forwarded::Parked);
        // a QoS 0 message behind parked ones is dropped and counted, never queued ahead of them
        assert_eq!(parked.offer(&q, sized(true, &acks, 10), None, 0, &shared), Forwarded::DroppedQos0);
        assert_eq!(shared.qos0_dropped.load(Ordering::SeqCst), 1);
        let m = mover(&parked, &q, &shared);
        drop(rx.recv().await);
        let got = [rx.recv().await.as_ref().map(payload), rx.recv().await.as_ref().map(payload)];
        assert_eq!(got, [Some(500), Some(10)]);
        settle().await;
        assert!(rx.try_recv().is_err());
        m.abort();
    }

    #[tokio::test]
    async fn qos0_finding_no_place_or_no_room_is_dropped_and_counted_never_parked() {
        let shared = Shared::default();
        let acks = Arc::new(AtomicU64::new(0));
        let (q, mut rx) = queue(1, 1000);
        let parked = Parked::default();
        assert_eq!(parked.offer(&q, sized(true, &acks, 900), None, 0, &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, sized(true, &acks, 900), None, 0, &shared), Forwarded::DroppedQos0); // no room
        drop(rx.recv().await);
        let (q2, _rx2) = queue(1, 1000);
        assert_eq!(parked.offer(&q2, sized(true, &acks, 1), None, 0, &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q2, sized(true, &acks, 1), None, 0, &shared), Forwarded::DroppedQos0); // no place
        assert_eq!(shared.qos0_dropped.load(Ordering::SeqCst), 2);
        assert!(parked.is_empty());
        assert_eq!(q.room.free(), 1000, "a dropped message holds no room");
    }

    #[tokio::test]
    async fn a_message_larger_than_the_whole_room_passes_alone() {
        let shared = Arc::new(Shared::default());
        let acks = Arc::new(AtomicU64::new(0));
        let (q, mut rx) = queue(100, 10);
        let parked = Arc::new(Parked::default());
        assert_eq!(parked.offer(&q, sized(false, &acks, 50), Some(1), 0, &shared), Forwarded::Queued);
        assert_eq!(q.room.free(), 0);
        assert_eq!(parked.offer(&q, sized(false, &acks, 50), Some(2), 0, &shared), Forwarded::Parked);
        let m = mover(&parked, &q, &shared);
        drop(rx.recv().await);
        drop(rx.recv().await);
        settle().await;
        assert_eq!(q.room.free(), 10);
        m.abort();
    }

    #[tokio::test]
    async fn room_freed_for_the_oldest_parked_message_stays_its_own() {
        // REVIEW-impl-5 I5-5: the mover is never rebuilt, so the room it gathers is not taken by another reader's
        // smaller messages meanwhile (with several connections a reader of large messages starved and hit its bound)
        let shared = Arc::new(Shared::default());
        let acks = Arc::new(AtomicU64::new(0));
        let (q, mut rx) = queue(100, 1000);
        let large = Arc::new(Parked::default());
        let small = Parked::default();
        assert_eq!(large.offer(&q, sized(false, &acks, 500), Some(1), 0, &shared), Forwarded::Queued);
        assert_eq!(large.offer(&q, sized(false, &acks, 500), Some(2), 0, &shared), Forwarded::Queued);
        assert_eq!(large.offer(&q, sized(false, &acks, 900), Some(3), 0, &shared), Forwarded::Parked);
        let m = mover(&large, &q, &shared);
        settle().await;
        drop(rx.recv().await); // 500 free: kept for the 900 waiting, not handed to anyone else
        settle().await;
        assert_eq!(q.room.free(), 0);
        assert_eq!(small.offer(&q, sized(false, &acks, 100), Some(1), 0, &shared), Forwarded::Parked);
        drop(rx.recv().await);
        assert_eq!(rx.recv().await.as_ref().map(payload), Some(900));
        m.abort();
    }

    #[tokio::test]
    async fn a_resumed_sessions_copy_of_a_parked_message_gives_it_its_acknowledgement_and_is_not_parked_again() {
        // REVIEW-impl-5 I5-2
        let shared = Arc::new(Shared::default());
        let (old, new) = (Arc::new(AtomicU64::new(0)), Arc::new(AtomicU64::new(0)));
        let (q, mut rx) = queue(1, 1000);
        let parked = Arc::new(Parked::default());
        assert_eq!(parked.offer(&q, sized(false, &old, 1), Some(1), 0, &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, sized(false, &old, 5), Some(5), 0, &shared), Forwarded::Parked);
        assert_eq!(parked.offer(&q, sized(false, &old, 6), Some(6), 0, &shared), Forwarded::Parked);
        assert_eq!(parked.session(true), 0);
        assert_eq!(parked.offer(&q, sized(false, &new, 5), Some(5), 1, &shared), Forwarded::Redelivered);
        assert_eq!(parked.offer(&q, sized(false, &new, 6), Some(6), 1, &shared), Forwarded::Redelivered);
        assert_eq!(parked.len(), 2, "not parked a second time");
        // the same id on the same connection, or with other content, is another message
        assert_eq!(parked.offer(&q, sized(false, &new, 6), Some(6), 1, &shared), Forwarded::Parked);
        assert_eq!(parked.offer(&q, sized(false, &new, 9), Some(5), 2, &shared), Forwarded::Parked);
        let m = mover(&parked, &q, &shared);
        drop(rx.recv().await);
        let mut got = vec![];
        for _ in 0..4 {
            got.push(rx.recv().await.unwrap());
        }
        assert_eq!(got.iter().map(payload).collect::<Vec<_>>(), [5, 6, 6, 9]);
        for e in &mut got {
            e.ack.take().unwrap().ack();
        }
        assert_eq!((old.load(Ordering::SeqCst), new.load(Ordering::SeqCst)), (0, 4), "acknowledged on the new session");
        m.abort();
    }

    #[tokio::test]
    async fn a_new_session_keeps_the_parked_messages_without_their_acknowledgements() {
        // REVIEW-impl-5 I5-2, I5-3: the broker no longer has them and numbers the new session's messages from 1 again
        let shared = Arc::new(Shared::default());
        let acks = Arc::new(AtomicU64::new(0));
        let (q, mut rx) = queue(1, 1000);
        let parked = Arc::new(Parked::default());
        assert_eq!(parked.offer(&q, sized(false, &acks, 1), Some(1), 0, &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, sized(false, &acks, 5), Some(5), 0, &shared), Forwarded::Parked);
        assert_eq!(parked.session(false), 1);
        // the new session's message 5 is another message, not a copy
        assert_eq!(parked.offer(&q, sized(false, &acks, 5), Some(5), 1, &shared), Forwarded::Parked);
        let m = mover(&parked, &q, &shared);
        drop(rx.recv().await);
        let (kept, fresh) = (rx.recv().await.unwrap(), rx.recv().await.unwrap());
        assert!(kept.ack.is_none() && fresh.ack.is_some());
        m.abort();
    }

    #[tokio::test]
    async fn while_stopping_nothing_is_queued_or_acknowledged() {
        let shared = Arc::new(Shared::default());
        let acks = Arc::new(AtomicU64::new(0));
        let (q, mut rx) = queue(1, 1000);
        let parked = Arc::new(Parked::default());
        assert_eq!(parked.offer(&q, env(false, &acks), Some(1), 0, &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, env(false, &acks), Some(2), 0, &shared), Forwarded::Parked);
        shared.stopping.store(true, Ordering::SeqCst);
        assert_eq!(parked.offer(&q, env(false, &acks), Some(3), 0, &shared), Forwarded::Stopping);
        let m = mover(&parked, &q, &shared);
        drop(rx.recv().await);
        settle().await;
        assert!(rx.try_recv().is_err(), "a parked message is not queued while stopping");
        assert_eq!(parked.len(), 1);
        assert_eq!(acks.load(Ordering::SeqCst), 0);
        assert_eq!(q.room.free(), 1000);
        m.abort();
    }

    #[tokio::test]
    async fn a_closed_queue_is_reported() {
        let shared = Arc::new(Shared::default());
        let acks = Arc::new(AtomicU64::new(0));
        let (q, rx) = queue(1, 1000);
        let parked = Arc::new(Parked::default());
        assert_eq!(parked.offer(&q, env(false, &acks), Some(1), 0, &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, env(false, &acks), Some(2), 0, &shared), Forwarded::Parked);
        drop(rx);
        assert_eq!(mover(&parked, &q, &shared).await.unwrap(), Forwarded::Closed);
        let empty = Parked::default();
        assert_eq!(empty.offer(&q, env(false, &acks), Some(3), 0, &shared), Forwarded::Closed);
    }

    #[test]
    fn the_parked_bound_is_passed_only_over_it() {
        let acks = Arc::new(AtomicU64::new(0));
        let parked = Parked::default();
        parked.lock().list.extend((0..PARK_MESSAGES).map(|_| Held { env: env(false, &acks), id: None, link: 0 }));
        assert!(!parked.full(), "a whole session window parked: still polling");
        parked.lock().list.push_back(Held { env: env(false, &acks), id: None, link: 0 });
        assert!(parked.full());
        let heavy = Parked::default();
        heavy.lock().bytes = PARK_BYTES;
        assert!(!heavy.full());
        heavy.lock().bytes = PARK_BYTES + 1;
        assert!(heavy.full());
    }

    #[test]
    fn the_parked_bound_holds_the_bundled_brokers_whole_session_window() {
        // what the bundled broker sends one session unacknowledged fits in the parked bound: with it a reader never
        // stops polling (I1)
        let conf = include_str!("../mosquitto/mosquitto.conf");
        let setting = |name: &str| -> usize {
            conf.lines()
                .filter_map(|l| l.trim().strip_prefix(name))
                .find_map(|v| v.trim().parse().ok())
                .unwrap_or_else(|| panic!("{name} not in mosquitto.conf"))
        };
        assert!(setting("max_inflight_messages ") <= PARK_MESSAGES);
        assert!(setting("max_inflight_bytes ") + MAX_PACKET <= PARK_BYTES);
    }

    #[test]
    fn an_envelope_holds_its_payload_once_and_never_the_frame_it_was_read_from() {
        // REVIEW-impl-5 I5-1: rumqttc's payload is a slice of the connection's read buffer; an envelope (its message
        // and its acknowledgement) that kept the PUBLISH would hold the payload twice and pin that buffer
        let (ctl, mut asked) = mpsc::unbounded_channel();
        let mut p = Publish::new("farm/x", QoS::AtLeastOnce, vec![7u8; 4096]);
        p.pkid = 9;
        let frame = p.payload.clone();
        let (env, pkid) = envelope(Uuid::nil(), 0, 3, &ctl, p);
        assert_eq!((env.msg.topic.as_str(), env.msg.payload.as_slice()), ("farm/x", &[7u8; 4096][..]));
        assert!(frame.is_unique(), "the envelope still holds the frame the payload was read from");
        assert_eq!(pkid, Some(9));
        env.ack.unwrap().ack();
        assert_eq!(asked.try_recv(), Ok(Ctl::Ack { link: 3, pkid: 9, qos: QoS::AtLeastOnce }));
        let (env, pkid) = envelope(Uuid::nil(), 0, 3, &ctl, Publish::new("farm/x", QoS::AtMostOnce, vec![1]));
        assert!(env.ack.is_none() && env.qos0 && pkid.is_none());
    }

    #[test]
    fn a_payload_that_is_the_last_slice_of_the_read_buffer_is_copied_to_its_own_length() {
        // REVIEW-impl-6 I6-1: rumqttc reads several packets out of one buffer; when the reader has moved on, the last
        // payload is the buffer's only holder, and taking it over whole would keep the whole buffer (here 64 KiB and
        // more) for a payload of 180 bytes that the room and the parked bound count as 180
        let mut wire = Default::default(); // rumqttc's read buffer
        let mut first = Publish::new("farm/x", QoS::AtLeastOnce, vec![1u8; 300]);
        first.pkid = 1;
        let mut last = Publish::new("farm/x", QoS::AtLeastOnce, vec![2u8; 180]);
        last.pkid = 2;
        Publish::write(&first, &mut wire).unwrap();
        Publish::write(&last, &mut wire).unwrap();
        wire.reserve(64 * 1024);
        let mut read = vec![];
        for _ in 0..2 {
            match Packet::read(&mut wire, MAX_PACKET).unwrap() {
                Packet::Publish(p) => read.push(p),
                other => panic!("not a PUBLISH: {other:?}"),
            }
        }
        drop(wire); // the reader moved on: the two payloads are all that hold the buffer
        let (ctl, _asked) = mpsc::unbounded_channel();
        let last = read.pop().unwrap();
        let first = read.pop().unwrap();
        let (a, _) = envelope(Uuid::nil(), 0, 0, &ctl, first);
        let (b, _) = envelope(Uuid::nil(), 0, 0, &ctl, last);
        for e in [&a, &b] {
            assert_eq!(e.msg.payload.capacity(), e.msg.payload.len(), "a payload holds its own length, no buffer");
        }
        assert_eq!((a.msg.payload.len(), b.msg.payload.len()), (300, 180));
    }

    #[tokio::test]
    async fn a_fresh_message_with_a_parked_ones_id_topic_and_payload_is_not_taken_for_its_copy() {
        // REVIEW-impl-6 I6-2: a broker restored from an older snapshot numbers new messages again from there; a new
        // message (DUP 0) that repeats a parked one's id, topic and payload is a message of its own: parked and
        // written, never merged (merged, its acknowledgement would go out with no row of its own)
        let shared = Arc::new(Shared::default());
        let acks = Arc::new(AtomicU64::new(0));
        let (q, _rx) = queue(1, 1000);
        let parked = Parked::default();
        assert_eq!(parked.offer(&q, sized(false, &acks, 1), Some(1), 0, &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, sized(false, &acks, 5), Some(5), 0, &shared), Forwarded::Parked);
        assert_eq!(parked.session(true), 0);
        assert_eq!(parked.offer(&q, sized(false, &acks, 5), Some(5), 1, &shared), Forwarded::Parked);
        assert_eq!(parked.len(), 2);
    }

    #[test]
    fn an_acknowledgement_goes_out_only_on_the_connection_its_message_came_on() {
        // REVIEW-impl-5 I5-3 (REVIEW-impl-4 I7)
        let (client, _el) = AsyncClient::new(MqttOptions::new("t", "localhost", 1883), 10);
        let (acks, _rx) = mpsc::unbounded_channel();
        let (q, _qrx) = queue(1, 1);
        let shared = Arc::new(Shared::default());
        let ctx = Ctx {
            id: Uuid::nil(),
            client,
            topics: Arc::new(Mutex::new(BTreeSet::new())),
            generation: 0,
            queue: q,
            shared: shared.clone(),
            acks,
        };
        let mut disconnecting = false;
        assert!(control(Some(Ctl::Ack { link: 1, pkid: 7, qos: QoS::AtLeastOnce }), &ctx, 2, &mut disconnecting));
        assert_eq!(shared.stale_acks.load(Ordering::SeqCst), 1, "an earlier connection's: not sent");
        assert!(control(Some(Ctl::Ack { link: 2, pkid: 7, qos: QoS::AtLeastOnce }), &ctx, 2, &mut disconnecting));
        assert_eq!(shared.stale_acks.load(Ordering::SeqCst), 1, "the current one's: sent");
        assert!(!disconnecting);
        assert!(control(Some(Ctl::Disconnect), &ctx, 2, &mut disconnecting));
        assert!(disconnecting);
        assert!(!control(None, &ctx, 2, &mut disconnecting));
    }

    #[test]
    fn the_parked_gauge_is_taken_back_when_the_reader_ends() {
        let shared = Arc::new(Shared::default());
        let mut gauge = Gauge { shared: shared.clone(), shown: 0 };
        gauge.set(5);
        gauge.set(3);
        assert_eq!(shared.parked.load(Ordering::SeqCst), 3);
        drop(gauge);
        assert_eq!(shared.parked.load(Ordering::SeqCst), 0);
    }

    #[test]
    fn session_options_are_persistent_with_manual_acks() {
        let conn = ConnCfg {
            connection_id: Uuid::nil(),
            host: "broker".into(),
            port: 1883,
            use_tls: false,
            username: "ingest".into(),
            secret_file: "x".into(),
            client_id: "sensors-ingest".into(),
            keepalive_s: 30,
            devices: vec![],
        };
        let o = options(&conn, Some("pw".into()), 10_000);
        assert!(!o.clean_session());
        assert!(o.manual_acks());
        assert_eq!(o.keep_alive(), Duration::from_secs(30));
        assert_eq!(o.client_id(), "sensors-ingest");
        assert_eq!(o.broker_address(), ("broker".to_string(), 1883));
        assert_eq!(o.max_packet_size(), MAX_PACKET);
        assert!(o.request_channel_capacity() >= 20_000);
        assert_eq!(o.credentials().map(|l| (l.username, l.password)), Some(("ingest".to_string(), "pw".to_string())));
    }
}
