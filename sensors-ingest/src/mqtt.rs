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
//! one: a resumed session resends it and it is acknowledged then (a parked one is not parked twice: the resend, DUP
//! set, gives the parked one its acknowledgement, I5-2, I6-2); a new session, which numbers its messages from 1 again,
//! would have the acknowledgement free some other message. The clean stop's DISCONNECT goes the same way, after every
//! acknowledgement before it.
//!
//! The check is made when the PUBACK is handed to rumqttc. One handed over on connection N but not yet written when N
//! fails never reaches N+1 because rumqttc 0.25's `EventLoop::clean` drops the PUBACKs still in its request channel
//! (it keeps every other request); a unit test pins that (`rumqttc_drops_unsent_acknowledgements_on_a_connection_error`),
//! so an upgrade that changes it fails there (REVIEW-impl-6 I6-6). After a resumed session a merged parked message is
//! acknowledged before a resent one that was in the queue ahead of it: PUBACKs are not always in receive order
//! ([MQTT-4.6.0-2]); brokers match them by packet id (I6-8).
//!
//! Only past the parked bound (`PARK_MESSAGES`, `PARK_BYTES`: at least the bundled broker's session window) does a
//! reader wait for the queue without polling; it says so once an episode in the log and in `/healthz` (`park_full`).
//! With the bundled broker that happens only when it discarded a session while messages were parked: those are kept
//! (`stripped`) and the new session's window comes behind them (REVIEW-impl-6 I6-4).
//!
//! Subscriptions go through the client, never by cancelling a `poll` in flight.
//!
//! What waited at the broker while the ingest was away comes on the resumed session as if it were sent now. The reader
//! says so on each message (`Msg::waited`) until it knows the backlog read (`Backlog`), so that a reading dated by its
//! arrival does not make a silent probe look alive.

use crate::config::ConnCfg;
use crate::pipeline::Msg;
use crate::service::{Acker, Envelope, Kept, Room, Shared};
use crate::ts::Ts;
use rumqttc::{
    AsyncClient, Event, EventLoop, MqttOptions, Outgoing, Packet, Publish, QoS, SubscribeFilter, SubscribeReasonCode,
    TlsConfiguration, Transport,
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
    /// parked messages without an acknowledgement: kept from a session the broker discarded (always the oldest)
    stripped: usize,
}

/// How a QoS 1 message arrived: its packet id, and whether the broker marks it a resend (DUP).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Arrival {
    pub id: Option<u16>,
    pub dup: bool,
}

impl Arrival {
    /// A QoS 0 message: no packet id.
    pub const QOS0: Arrival = Arrival { id: None, dup: false };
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
    /// where the kept messages are counted (`service::Kept`, in `Shared::stripped`, all readers'): a reader's list;
    /// none in a test
    counted: Option<Arc<Shared>>,
    /// the connection it is the reader's of (named when kept messages are lost with it)
    connection: Uuid,
}

impl Parked {
    /// A reader's list, its kept messages counted in `shared` until they are written, and counted lost when the list
    /// ends with them (`service::Kept`).
    pub fn counted(shared: Arc<Shared>, connection: Uuid) -> Parked {
        Parked { inner: Mutex::default(), more: Notify::new(), less: Notify::new(), counted: Some(shared), connection }
    }

    fn lock(&self) -> MutexGuard<'_, Inner> {
        match self.inner.lock() {
            Ok(g) => g,
            Err(p) => p.into_inner(),
        }
    }

    /// A message just received on connection `link`: queued now when there is a place and room and nothing parked
    /// before it; a resumed session's resend (DUP) of a message still parked, same id, topic and payload, gives that
    /// one its acknowledgement (`Redelivered`); otherwise a QoS 1 message is parked and a QoS 0 one dropped and
    /// counted. Never waits. Only a resend is merged (REVIEW-impl-6 I6-2): a broker restored from an older snapshot
    /// numbers new messages from there again, and a new message (DUP 0) repeating a parked one's id, topic and payload
    /// is a message of its own, to be written.
    pub fn offer(&self, queue: &Queue, mut env: Envelope, at: Arrival, link: u64, shared: &Shared) -> Forwarded {
        if shared.stopping.load(Ordering::SeqCst) {
            return Forwarded::Stopping;
        }
        let mut inner = self.lock();
        if let (Some(p), true) = (at.id, at.dup) {
            let popped = inner.popped;
            let index = inner.ids.get(&p).and_then(|pos| usize::try_from(pos.saturating_sub(popped)).ok());
            if let Some(held) = index.and_then(|i| inner.list.get_mut(i)) {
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
        if let Some(p) = at.id {
            inner.ids.insert(p, position);
        }
        inner.bytes = inner.bytes.saturating_add(len);
        inner.list.push_back(Held { env, id: at.id, link });
        drop(inner);
        self.more.notify_one();
        Forwarded::Parked
    }

    /// A new broker session began. Resumed: the broker resends what is parked, and each copy gives the parked one its
    /// acknowledgement (`offer`). Not resumed: the broker no longer has those messages and numbers the new session's
    /// from 1 again, so the parked ones are kept without their acknowledgements and their packet ids: the ingest holds
    /// their only copy, each marked `service::Kept`: counted until its batch is written (the clean stop waits for them),
    /// counted lost and logged when dropped unwritten (a hard stop, REVIEW-impl-7 I7-1). The number of messages stripped
    /// now.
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
                held.env.kept = Some(Kept::new(self.counted.clone()));
            }
        }
        inner.stripped = inner.list.len();
        stripped
    }

    /// Parked messages kept from a session the broker discarded: their only copy is here.
    pub fn stripped(&self) -> usize {
        self.lock().stripped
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
                    if h.env.kept.is_some() {
                        // off the reader, still counted (`Kept`) until its batch is written
                        inner.stripped = inner.stripped.saturating_sub(1);
                    }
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

impl Drop for Parked {
    /// The reader ends (a hard stop, a database failure, its connection restarted): its kept messages go with it, each
    /// counted lost by its `Kept`; said here once, with how many and whose (REVIEW-impl-7 I7-1).
    fn drop(&mut self) {
        let kept = self.lock().stripped;
        if kept > 0 && self.counted.is_some() {
            tracing::error!(
                connection = %self.connection,
                kept_lost = kept,
                "messages kept from a discarded broker session lost with their reader before they were written (their only copy): a gap in the readings"
            );
        }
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
    /// The topics wanted from now on: new ones are subscribed, removed ones unsubscribed, on the live session.
    Topics(BTreeSet<String>),
    /// The clean stop: after every acknowledgement asked before it.
    Disconnect,
}

/// The envelope of a PUBLISH received on connection `link` of connection `id`, and how it arrived (packet id when
/// QoS 1, DUP); whether it is the broker's stored copy goes with the message. The topic is moved out and the PUBLISH dropped; the payload is copied to its own length: it is a slice
/// of the connection's read buffer, which a kept PUBLISH would pin and hold twice (REVIEW-impl-5 I5-1), and which
/// taking the slice over would keep whole when it is the buffer's last holder (REVIEW-impl-6 I6-1: `Vec::from(Bytes)`
/// then adopts the whole allocation). The acknowledgement keeps only what a PUBACK needs.
fn envelope(id: Uuid, generation: u64, link: u64, ctl: &UnboundedSender<Ctl>, p: Publish) -> (Envelope, Arrival) {
    let Publish { qos, topic, pkid, payload, dup, retain, .. } = p;
    let qos0 = qos == QoS::AtMostOnce;
    let msg = Msg {
        connection_id: id,
        topic,
        payload: payload.to_vec(),
        received_at: Ts::now(),
        retained: retain,
        waited: false,
    };
    drop(payload);
    let ack: Option<Box<dyn Acker>> =
        if qos0 { None } else { Some(Box::new(MqttAck { ctl: ctl.clone(), link, pkid, qos })) };
    (Envelope { generation, qos0, msg, ack, kept: None, room: None }, Arrival { id: (!qos0).then_some(pkid), dup })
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

/// The filter of the UNSUBSCRIBE that asks how far the broker is (`Backlog`). Nothing is ever subscribed under it, and no
/// device can publish on it (a topic starting with `$` is the broker's own; the device form refuses one).
const MARKER: &str = "$sensors-ingest/backlog";

/// Whether what a connection brings may have waited at the broker, and for how long (ING-6). MQTT 3.1.1 marks nothing
/// on a queued message, and the SUBACK is not the end of the queue: a broker sends a session at most its window of
/// unacknowledged messages, the rest as the acknowledgements come.
///
/// So the reader asks. The broker answers every UNSUBSCRIBE, in its turn: when the UNSUBACK comes, the messages in
/// flight at the broker as it answered are known (received and not acknowledged before the UNSUBSCRIBE was sent). Fewer
/// than were in flight at once before: its window has room, so nothing waits behind it. The window is counted in
/// messages or in bytes (Mosquitto: `max_inflight_messages`, `max_inflight_bytes`, which the last message may pass), so
/// both must have room. A SUBSCRIBE would ask as well, but it brings every retained message again.
///
/// Packet ids, not counts: a message resent after a reconnect is the same one. QoS 0 messages are not queued.
#[derive(Debug, Default)]
struct Backlog {
    behind: bool,
    /// the messages that came with `waited` set, for the log
    waited: u64,
    /// received on this connection and not acknowledged: packet id, payload bytes
    open: HashMap<u16, usize>,
    open_bytes: usize,
    /// the most ever in `open`: messages, bytes
    most: (usize, usize),
    largest: usize,
    /// handed to rumqttc, not yet written
    handed: bool,
    /// the packet id of the last UNSUBSCRIBE written, and what was acknowledged since: messages, bytes
    asked: Option<(u16, usize, usize)>,
}

impl Backlog {
    fn new(resumed: bool) -> Self {
        Backlog { behind: resumed, ..Backlog::default() }
    }

    /// A PUBLISH came (its packet id when QoS 1): whether it may have waited.
    fn received(&mut self, pkid: Option<u16>, len: usize) -> bool {
        if !self.behind {
            return false;
        }
        self.waited = self.waited.saturating_add(1);
        if let Some(pkid) = pkid {
            self.open_bytes = self.open_bytes.saturating_add(len);
            if let Some(before) = self.open.insert(pkid, len) {
                self.open_bytes = self.open_bytes.saturating_sub(before);
            }
            self.most = (self.most.0.max(self.open.len()), self.most.1.max(self.open_bytes));
            self.largest = self.largest.max(len);
        }
        true
    }

    fn acknowledged(&mut self, pkid: u16) {
        if let Some(len) = self.open.remove(&pkid) {
            self.open_bytes = self.open_bytes.saturating_sub(len);
            if let Some((_, n, bytes)) = &mut self.asked {
                *n = n.saturating_add(1);
                *bytes = bytes.saturating_add(len);
            }
        }
    }

    /// Whether the broker's window has room with `n` messages of `bytes` in flight.
    fn room(&self, n: usize, bytes: usize) -> bool {
        n == 0 || (n < self.most.0 && bytes.saturating_add(self.largest) <= self.most.1)
    }

    /// Whether to ask now: not while an answer is awaited, nor while the answer cannot be yes.
    fn ask(&self) -> bool {
        self.behind && !self.handed && self.asked.is_none() && self.room(self.open.len(), self.open_bytes)
    }

    /// An UNSUBSCRIBE was written: the marker, or a removed topic's, which is answered in its turn too.
    fn asked(&mut self, pkid: u16) {
        self.handed = false;
        self.asked = self.behind.then_some((pkid, 0, 0));
    }

    /// An UNSUBACK came: true when it ends the backlog.
    fn answered(&mut self, pkid: u16) -> bool {
        let Some((_, n, bytes)) = self.asked.take_if(|(id, ..)| *id == pkid) else { return false };
        if !self.behind || !self.room(self.open.len().saturating_add(n), self.open_bytes.saturating_add(bytes)) {
            return false;
        }
        *self = Backlog { waited: self.waited, ..Backlog::default() };
        true
    }
}

/// Handle of a running reader.
pub struct Reader {
    pub connection_id: Uuid,
    pub session_key: (String, u16, bool, String, String, String, u16),
    ctl: UnboundedSender<Ctl>,
    task: tokio::task::JoinHandle<()>,
}

impl Reader {
    /// Subscribes to new topics and unsubscribes removed ones on the live session.
    pub fn update_topics(&self, wanted: &[String]) {
        let _ = self.ctl.send(Ctl::Topics(wanted.iter().cloned().collect()));
    }

    /// Clean stop: a DISCONNECT sent after every acknowledgement asked before it (the broker keeps the session), then
    /// waits for the event loop to send it.
    pub async fn disconnect(self, timeout: Duration) {
        let _ = self.ctl.send(Ctl::Disconnect);
        let mut task = self.task;
        if tokio::time::timeout(timeout, &mut task).await.is_err() {
            tracing::warn!(connection = %self.connection_id, "disconnect not confirmed in time; closing");
            abort_and_reap(task, Duration::from_secs(1)).await;
        }
    }

    /// Hard stop (database failure): the TCP connection closes without DISCONNECT; every unacknowledged message is
    /// redelivered to the next session.
    pub fn abort(self) {
        self.task.abort();
    }
}

/// Aborts a reader's task and waits for it, at most `limit`: an abort takes effect at the task's next poll, so awaited,
/// its parked list, and the kept messages it loses, are counted before the stop says its totals (REVIEW-followups-1
/// F1-6; tested on its own, REVIEW-followups-2 F2-6).
async fn abort_and_reap(task: tokio::task::JoinHandle<()>, limit: Duration) {
    task.abort();
    let _ = tokio::time::timeout(limit, task).await;
}

fn tls(ca_file: &str) -> Result<Transport, String> {
    let ca = std::fs::read(ca_file).map_err(|e| format!("CA file {ca_file}: {e}"))?;
    Ok(Transport::Tls(TlsConfiguration::Simple { ca, alpn: None, client_auth: None }))
}

/// What a reader works with.
struct Ctx {
    id: Uuid,
    client: AsyncClient,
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
    let topics = conn.topics().into_iter().collect();
    let (ctl, ctl_rx) = mpsc::unbounded_channel();
    let ctx = Ctx { id: conn.connection_id, client, generation, queue, shared, acks: ctl.clone() };
    let task = tokio::spawn(read_loop(ctx, el, ctl_rx, topics));
    Ok(Reader { connection_id: conn.connection_id, session_key: conn.session_key(), ctl, task })
}

fn set_connected(shared: &Shared, id: Uuid, up: bool) {
    let mut m = match shared.connected.lock() {
        Ok(g) => g,
        Err(p) => p.into_inner(),
    };
    m.insert(id, up);
}

/// The reader's parked messages in `Shared::parked`, summed over all readers, taken back out when the reader ends
/// however it ends.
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

/// Handles one request of the control channel on the current connection; `open` is false once the channel is closed.
fn control(c: Option<Ctl>, ctx: &Ctx, state: &mut Serving) {
    match c {
        Some(Ctl::Ack { link, pkid, qos }) if link == state.link => {
            if let Err(e) = ctx.client.try_ack(&ack_of(pkid, qos)) {
                tracing::warn!(error = %e, pkid, "acknowledgement not sent (request channel full): the message stays unacknowledged on the broker until the next connection, which resends it");
            }
        }
        Some(Ctl::Ack { pkid, .. }) => {
            // an earlier connection's message: a resumed session resends it, a new one numbers from 1 again
            ctx.shared.stale_acks.fetch_add(1, Ordering::SeqCst);
            tracing::debug!(connection = %ctx.id, pkid, "acknowledgement of an earlier connection not sent");
        }
        Some(Ctl::Topics(wanted)) => state.topics.change(&ctx.client, wanted),
        Some(Ctl::Disconnect) => {
            state.disconnecting = true;
            let _ = ctx.client.try_disconnect();
        }
        None => state.open = false,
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
            c = ctl.recv(), if state.open => control(c, ctx, state),
        }
    }
}

/// The reader's own state between polls.
#[derive(Default)]
struct Serving {
    /// the current broker connection: one more on every connection error, so an acknowledgement of an earlier one is
    /// never sent on it
    link: u64,
    open: bool,
    disconnecting: bool,
    /// over the parked bound since it was last empty: one warning and one `park_full` an episode, not one a message
    at_bound: bool,
    topics: Topics,
}

/// The subscriptions of a connection, and which topics each SUBSCRIBE asked for: its SUBACK answers topic by topic but
/// names none (ING-10: a refused one was taken for a granted one, and the probe's silence for the probe's).
#[derive(Debug, Default)]
struct Topics {
    wanted: BTreeSet<String>,
    /// handed to rumqttc and not yet written, in their order
    handed: VecDeque<Vec<String>>,
    /// how many of them were handed over on a connection that failed since: rumqttc drops those for a new session
    earlier: usize,
    /// written on this connection and not yet answered, by packet id
    sent: HashMap<u16, Vec<String>>,
    up: bool,
}

impl Topics {
    fn subscribe(&mut self, client: &AsyncClient, topics: Vec<String>) {
        if topics.is_empty() {
            return;
        }
        match client.try_subscribe_many(topics.iter().map(|t| SubscribeFilter::new(t.clone(), QoS::AtLeastOnce))) {
            Ok(()) => self.handed.push_back(topics),
            Err(e) => tracing::error!(error = %e, topics = topics.join(", "), "subscribe not sent"),
        }
    }

    fn change(&mut self, client: &AsyncClient, wanted: BTreeSet<String>) {
        self.subscribe(client, wanted.difference(&self.wanted).cloned().collect());
        for t in self.wanted.difference(&wanted) {
            if let Err(e) = client.try_unsubscribe(t.clone()) {
                tracing::error!(error = %e, topic = %t, "unsubscribe not sent");
            }
        }
        self.wanted = wanted;
    }

    /// A connection is up: everything wanted is subscribed on it.
    fn connected(&mut self, client: &AsyncClient, resumed: bool) {
        if !resumed {
            self.handed.drain(..self.earlier.min(self.handed.len()));
        }
        (self.earlier, self.up) = (0, true);
        self.sent.clear();
        self.subscribe(client, self.wanted.iter().cloned().collect());
    }

    fn failed(&mut self) {
        if std::mem::take(&mut self.up) {
            self.earlier = self.handed.len();
        }
    }

    fn written(&mut self, pkid: u16) {
        self.sent.insert(pkid, self.handed.pop_front().unwrap_or_default());
    }

    /// The topics a SUBACK did not grant at QoS 1, each with the QoS it did grant (None: refused).
    fn answered(&mut self, pkid: u16, codes: &[SubscribeReasonCode]) -> Vec<(String, Option<QoS>)> {
        let topics = self.sent.remove(&pkid).filter(|t| t.len() == codes.len()).unwrap_or_default();
        let named = topics.into_iter().map(Some).chain(std::iter::repeat(None));
        let fell_short = codes.iter().zip(named).filter_map(|(code, topic)| {
            let granted = match code {
                SubscribeReasonCode::Success(QoS::AtMostOnce) => Some(QoS::AtMostOnce),
                SubscribeReasonCode::Success(_) => return None,
                SubscribeReasonCode::Failure => None,
            };
            Some((topic.unwrap_or_else(|| "(not known which)".into()), granted))
        });
        fell_short.collect()
    }
}

/// What the parked bound's episode does at a turn of the reader's loop (`Serving::bound`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Episode {
    /// over the bound for the first time since the list was last seen empty: counted (`park_full`) and said
    Began,
    /// the list seen empty after an episode: said
    Ended,
    Same,
}

impl Serving {
    /// The episode at a turn: `over` the bound (and neither disconnecting nor stopping), the list `empty`. One count
    /// and one warning an episode, from the first time over until the list is seen empty (REVIEW-impl-6 I6-5; tested
    /// on its own, REVIEW-impl-7 I7-3).
    fn bound(&mut self, over: bool, empty: bool) -> Episode {
        if self.at_bound && empty {
            self.at_bound = false;
            Episode::Ended
        } else if over && !self.at_bound {
            self.at_bound = true;
            Episode::Began
        } else {
            Episode::Same
        }
    }
}

/// Asks the broker how far it is, when that is due (`Backlog::ask`).
fn ask(backlog: &mut Backlog, client: &AsyncClient) {
    if backlog.ask() {
        backlog.handed = client.try_unsubscribe(MARKER).is_ok();
    }
}

async fn read_loop(ctx: Ctx, mut el: EventLoop, mut ctl: UnboundedReceiver<Ctl>, wanted: BTreeSet<String>) {
    let id = ctx.id;
    let mut backoff = Duration::from_millis(500);
    let parked = Parked::counted(ctx.shared.clone(), id);
    let mover = parked.run(&ctx.queue, &ctx.shared);
    tokio::pin!(mover);
    let mut gauge = Gauge { shared: ctx.shared.clone(), shown: 0 };
    let topics = Topics { wanted, ..Topics::default() };
    let mut state = Serving { link: 0, open: true, disconnecting: false, at_bound: false, topics };
    let mut backlog = Backlog::default();
    loop {
        gauge.set(parked.len());
        let over = parked.full() && !state.disconnecting && !ctx.shared.stopping.load(Ordering::SeqCst);
        match state.bound(over, parked.is_empty()) {
            Episode::Ended => tracing::info!(connection = %id, "parked list empty again: the reader polls throughout"),
            Episode::Began => {
                ctx.shared.park_full.fetch_add(1, Ordering::SeqCst);
                tracing::warn!(connection = %id, parked = parked.len(), bytes = parked.bytes(),
                    "parked bound reached (a broker window larger than PARK_MESSAGES/PARK_BYTES, or a discarded session's messages kept): waiting for the queue without polling while over it");
            }
            Episode::Same => {}
        }
        if over {
            while parked.full() && !state.disconnecting {
                tokio::select! {
                    _ = mover.as_mut() => {
                        tracing::info!(connection = %id, "queue closed: reader ends");
                        return;
                    }
                    _ = parked.less.notified() => {}
                    c = ctl.recv(), if state.open => control(c, &ctx, &mut state),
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
                backlog = Backlog::new(ack.session_present);
                ask(&mut backlog, &ctx.client); // before the SUBSCRIBE: what that brings is no part of the backlog
                tracing::info!(connection = %id, session_present = ack.session_present, topics = state.topics.wanted.len(), "connected to the broker");
                state.topics.connected(&ctx.client, ack.session_present);
            }
            Ok(Event::Outgoing(Outgoing::Subscribe(pkid))) => state.topics.written(pkid),
            Ok(Event::Incoming(Packet::SubAck(ack))) => {
                for (topic, granted) in state.topics.answered(ack.pkid, &ack.return_codes) {
                    match granted {
                        None => {
                            tracing::error!(connection = %id, topic, "the broker refused the subscription: no message on this topic reaches the ingest")
                        }
                        Some(_) => {
                            tracing::error!(connection = %id, topic, "the broker granted the subscription at QoS 0 only: what is sent on this topic while the ingest is away is lost")
                        }
                    }
                }
            }
            Ok(Event::Incoming(Packet::Publish(p))) => {
                if ctx.shared.current_generation() != ctx.generation {
                    continue; // an old session: not queued, not acknowledged (redelivered to the new one)
                }
                let (mut env, at) = envelope(id, ctx.generation, state.link, &ctx.acks, p);
                env.msg.waited = backlog.received(at.id, env.msg.payload.len());
                if parked.offer(&ctx.queue, env, at, state.link, &ctx.shared) == Forwarded::Closed {
                    tracing::info!(connection = %id, "queue closed: reader ends");
                    return;
                }
            }
            Ok(Event::Outgoing(Outgoing::PubAck(pkid))) => {
                backlog.acknowledged(pkid);
                ask(&mut backlog, &ctx.client);
            }
            Ok(Event::Outgoing(Outgoing::Unsubscribe(pkid))) => backlog.asked(pkid),
            Ok(Event::Incoming(Packet::UnsubAck(ack))) => {
                if backlog.answered(ack.pkid) {
                    tracing::info!(connection = %id, waited = backlog.waited, "the broker's backlog is read");
                }
                ask(&mut backlog, &ctx.client);
            }
            Ok(Event::Outgoing(Outgoing::Disconnect)) => {
                set_connected(&ctx.shared, id, false);
                tracing::info!(connection = %id, "disconnected from the broker (session kept)");
                return;
            }
            Ok(_) => ask(&mut backlog, &ctx.client), // a ping, say: asked again when there was no place for it before
            Err(e) => {
                state.link = state.link.saturating_add(1);
                state.topics.failed();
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

    /// A broker as Mosquitto is: a session's window in messages and bytes, its queue behind it.
    struct Broker {
        window: (usize, usize),
        queue: VecDeque<usize>,
        flight: VecDeque<(u16, usize)>,
        next: u16,
    }

    impl Broker {
        fn sends(&mut self) -> Vec<(u16, usize)> {
            let mut sent = Vec::new();
            while self.flight.len() < self.window.0 && self.flight.iter().map(|m| m.1).sum::<usize>() < self.window.1 {
                let Some(len) = self.queue.pop_front() else { break };
                self.next += 1;
                self.flight.push_back((self.next, len));
                sent.push((self.next, len));
            }
            sent
        }
    }

    /// The whole exchange: what waited is sent, a batch is acknowledged at a time, `live` more come meanwhile; how many
    /// messages were taken for waiting ones.
    fn exchange(window: (usize, usize), waiting: &[usize], batch: usize, live: &[usize]) -> (usize, usize) {
        let mut broker = Broker { window, queue: waiting.iter().copied().collect(), flight: VecDeque::new(), next: 0 };
        let (mut b, mut live, mut taken, mut asks) = (Backlog::new(true), live.iter(), 0, 0u16);
        let mut wire: VecDeque<Result<(u16, usize), u16>> = broker.sends().into_iter().map(Ok).collect();
        for _turn in 0..10_000 {
            if b.ask() {
                asks += 1;
                b.asked(asks);
                wire.push_back(Err(asks)); // the broker reads it after the acknowledgements before it
            }
            for _ in 0..batch.max(1) {
                match wire.pop_front() {
                    Some(Ok((pkid, len))) => taken += usize::from(b.received(Some(pkid), len)),
                    Some(Err(pkid)) => {
                        b.answered(pkid);
                    }
                    None => {}
                }
            }
            let done: Vec<u16> = b.open.keys().copied().take(batch).collect();
            for pkid in done {
                b.acknowledged(pkid);
                broker.flight.retain(|m| m.0 != pkid);
                wire.extend(broker.sends().into_iter().map(Ok));
            }
            if !b.behind {
                return (taken, usize::from(asks));
            }
            broker.queue.extend(live.next());
            wire.extend(broker.sends().into_iter().map(Ok));
        }
        panic!("the backlog never ended: {b:?}");
    }

    #[test]
    fn the_backlog_ends_when_the_brokers_window_has_room_again() {
        assert_eq!(exchange((10, 1 << 20), &[], 5, &[]), (0, 1), "nothing waited: the first answer says so");
        assert!(!Backlog::new(false).behind, "a new session has no queue");
        for waiting in [1, 2, 9, 10, 11, 500] {
            for batch in [1, 3, 10] {
                let (taken, _) = exchange((10, 1 << 20), &vec![20; waiting], batch, &[]);
                assert_eq!(taken, waiting, "window 10, {waiting} waiting, {batch} at a time");
            }
        }
    }

    #[test]
    fn a_window_counted_in_bytes_hides_no_backlog_behind_a_few_large_messages() {
        let sizes: Vec<usize> = (0..200).map(|i| if i % 7 == 0 { 900 } else { 10 + i % 5 }).collect();
        for batch in [1, 2, 8] {
            assert!(exchange((20_000, 1000), &sizes, batch, &[]).0 >= sizes.len(), "{batch} at a time");
        }
    }

    #[test]
    fn a_steady_stream_does_not_keep_the_backlog_from_ending() {
        let (taken, _) = exchange((10, 1 << 20), &[20; 40], 10, &[20; 9_000]);
        assert!((40..200).contains(&taken), "{taken}");
    }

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
                retained: false,
                waited: false,
            },
            ack: if qos0 { None } else { Some(Box::new(Count(acks.clone()))) },
            kept: None,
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

    /// A QoS 1 message sent for the first time (DUP 0) with packet id `id`.
    fn first(id: u16) -> Arrival {
        Arrival { id: Some(id), dup: false }
    }

    /// A resend (DUP 1) of packet id `id`.
    fn resent(id: u16) -> Arrival {
        Arrival { id: Some(id), dup: true }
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
        assert_eq!(parked.offer(&q, sized(false, &acks, 300), first(1), 0, &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, sized(true, &acks, 200), Arrival::QOS0, 0, &shared), Forwarded::Queued);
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
        assert_eq!(parked.offer(&q, sized(false, &acks, 1), first(1), 0, &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, sized(false, &acks, 2), first(2), 0, &shared), Forwarded::Parked);
        assert_eq!(parked.offer(&q, sized(false, &acks, 3), first(3), 0, &shared), Forwarded::Parked);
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
        assert_eq!(parked.offer(&q, sized(false, &acks, 800), first(1), 0, &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, sized(false, &acks, 800), first(2), 0, &shared), Forwarded::Parked);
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
        assert_eq!(parked.offer(&q, sized(false, &acks, 900), first(1), 0, &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, sized(false, &acks, 500), first(2), 0, &shared), Forwarded::Parked);
        // room for 10 bytes and a place: still parked behind the 500
        assert_eq!(parked.offer(&q, sized(false, &acks, 10), first(3), 0, &shared), Forwarded::Parked);
        // a QoS 0 message behind parked ones is dropped and counted, never queued ahead of them
        assert_eq!(parked.offer(&q, sized(true, &acks, 10), Arrival::QOS0, 0, &shared), Forwarded::DroppedQos0);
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
        assert_eq!(parked.offer(&q, sized(true, &acks, 900), Arrival::QOS0, 0, &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, sized(true, &acks, 900), Arrival::QOS0, 0, &shared), Forwarded::DroppedQos0); // no room
        drop(rx.recv().await);
        let (q2, _rx2) = queue(1, 1000);
        assert_eq!(parked.offer(&q2, sized(true, &acks, 1), Arrival::QOS0, 0, &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q2, sized(true, &acks, 1), Arrival::QOS0, 0, &shared), Forwarded::DroppedQos0); // no place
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
        assert_eq!(parked.offer(&q, sized(false, &acks, 50), first(1), 0, &shared), Forwarded::Queued);
        assert_eq!(q.room.free(), 0);
        assert_eq!(parked.offer(&q, sized(false, &acks, 50), first(2), 0, &shared), Forwarded::Parked);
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
        assert_eq!(large.offer(&q, sized(false, &acks, 500), first(1), 0, &shared), Forwarded::Queued);
        assert_eq!(large.offer(&q, sized(false, &acks, 500), first(2), 0, &shared), Forwarded::Queued);
        assert_eq!(large.offer(&q, sized(false, &acks, 900), first(3), 0, &shared), Forwarded::Parked);
        let m = mover(&large, &q, &shared);
        settle().await;
        drop(rx.recv().await); // 500 free: kept for the 900 waiting, not handed to anyone else
        settle().await;
        assert_eq!(q.room.free(), 0);
        assert_eq!(small.offer(&q, sized(false, &acks, 100), first(1), 0, &shared), Forwarded::Parked);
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
        assert_eq!(parked.offer(&q, sized(false, &old, 1), first(1), 0, &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, sized(false, &old, 5), first(5), 0, &shared), Forwarded::Parked);
        assert_eq!(parked.offer(&q, sized(false, &old, 6), first(6), 0, &shared), Forwarded::Parked);
        assert_eq!(parked.session(true), 0);
        assert_eq!(parked.offer(&q, sized(false, &new, 5), resent(5), 1, &shared), Forwarded::Redelivered);
        assert_eq!(parked.offer(&q, sized(false, &new, 6), resent(6), 1, &shared), Forwarded::Redelivered);
        assert_eq!(parked.len(), 2, "not parked a second time");
        // the same id on the same connection, or with other content, is another message
        assert_eq!(parked.offer(&q, sized(false, &new, 6), resent(6), 1, &shared), Forwarded::Parked);
        assert_eq!(parked.offer(&q, sized(false, &new, 9), resent(5), 2, &shared), Forwarded::Parked);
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
        let parked = Arc::new(Parked::counted(shared.clone(), Uuid::nil()));
        assert_eq!(parked.offer(&q, sized(false, &acks, 1), first(1), 0, &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, sized(false, &acks, 5), first(5), 0, &shared), Forwarded::Parked);
        assert_eq!(parked.session(false), 1);
        assert_eq!(parked.stripped(), 1, "its only copy is here now");
        assert_eq!(shared.stripped.load(Ordering::SeqCst), 1, "counted for the clean stop");
        // the new session's message 5 is another message, not a copy
        assert_eq!(parked.offer(&q, sized(false, &acks, 5), resent(5), 1, &shared), Forwarded::Parked);
        let m = mover(&parked, &q, &shared);
        drop(rx.recv().await);
        let (b, fresh) = (rx.recv().await.unwrap(), rx.recv().await.unwrap());
        assert!(b.ack.is_none() && b.kept.is_some(), "kept: no acknowledgement, counted as the only copy");
        assert!(fresh.ack.is_some() && fresh.kept.is_none());
        assert_eq!(parked.stripped(), 0, "none left on the reader");
        assert_eq!(shared.stripped.load(Ordering::SeqCst), 1, "queued, not written yet: still counted");
        b.kept.unwrap().written();
        assert_eq!(shared.stripped.load(Ordering::SeqCst), 0);
        m.abort();
    }

    #[test]
    fn kept_messages_are_counted_for_the_ingest_and_counted_lost_when_their_reader_ends() {
        // REVIEW-impl-6 I6-3: the clean stop waits for `Shared::stripped` to reach 0; a reader that ends (a hard stop)
        // loses its kept messages: REVIEW-impl-7 I7-1, they are counted lost (`kept_lost`, on /healthz), not only
        // taken out of the count
        let shared = Arc::new(Shared::default());
        let acks = Arc::new(AtomicU64::new(0));
        let (q, _rx) = queue(1, 1000);
        let parked = Parked::counted(shared.clone(), Uuid::nil());
        assert_eq!(parked.offer(&q, sized(false, &acks, 1), first(1), 0, &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, sized(false, &acks, 2), first(2), 0, &shared), Forwarded::Parked);
        assert_eq!(parked.offer(&q, sized(false, &acks, 3), first(3), 0, &shared), Forwarded::Parked);
        assert_eq!(parked.session(false), 2);
        assert_eq!(parked.session(false), 0, "nothing more to strip");
        assert_eq!(shared.stripped.load(Ordering::SeqCst), 2);
        assert_eq!(shared.kept_lost.load(Ordering::SeqCst), 0);
        drop(parked);
        assert_eq!(shared.stripped.load(Ordering::SeqCst), 0);
        assert_eq!(shared.kept_lost.load(Ordering::SeqCst), 2, "lost with their reader, and counted");
    }

    #[tokio::test]
    async fn a_kept_message_is_counted_until_its_batch_is_written_not_until_it_is_queued() {
        // REVIEW-impl-7 I7-1 (b): counted only until queued, a kept message that the final commit then failed, or that
        // the writer dropped as stale, was gone with nothing said, and the clean stop's wait ended before it was
        // written. It is counted until written, and counted lost when dropped unwritten.
        let shared = Arc::new(Shared::default());
        let acks = Arc::new(AtomicU64::new(0));
        let (q, mut rx) = queue(1, 1000);
        let parked = Arc::new(Parked::counted(shared.clone(), Uuid::nil()));
        assert_eq!(parked.offer(&q, sized(false, &acks, 1), first(1), 0, &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, sized(false, &acks, 2), first(2), 0, &shared), Forwarded::Parked);
        assert_eq!(parked.offer(&q, sized(false, &acks, 3), first(3), 0, &shared), Forwarded::Parked);
        assert_eq!(parked.session(false), 2);
        let m = mover(&parked, &q, &shared);
        drop(rx.recv().await);
        let b = rx.recv().await.unwrap();
        let c = rx.recv().await.unwrap();
        assert_eq!(parked.stripped(), 0, "none left on the reader");
        assert_eq!(shared.stripped.load(Ordering::SeqCst), 2, "queued, not written: still the only copy");
        b.kept.unwrap().written(); // its batch committed
        assert_eq!((shared.stripped.load(Ordering::SeqCst), shared.kept_lost.load(Ordering::SeqCst)), (1, 0));
        drop(c); // its batch not committed, or dropped as stale
        assert_eq!((shared.stripped.load(Ordering::SeqCst), shared.kept_lost.load(Ordering::SeqCst)), (0, 1));
        assert_eq!(acks.load(Ordering::SeqCst), 0, "a kept message is never acknowledged");
        m.abort();
    }

    #[test]
    fn the_parked_bound_is_counted_and_said_once_an_episode() {
        // REVIEW-impl-7 I7-3 (I6-5): over the bound, under it, over again: one episode until the list is seen empty;
        // then the next time over is a new one
        let mut state = Serving { open: true, ..Serving::default() };
        let seen: Vec<Episode> =
            [(true, false), (true, false), (false, false), (true, false), (false, true), (false, true), (true, false)]
                .into_iter()
                .map(|(over, empty)| state.bound(over, empty))
                .collect();
        use Episode::{Began, Ended, Same};
        assert_eq!(seen, [Began, Same, Same, Same, Ended, Same, Began]);
    }

    #[tokio::test]
    async fn while_stopping_nothing_is_queued_or_acknowledged() {
        let shared = Arc::new(Shared::default());
        let acks = Arc::new(AtomicU64::new(0));
        let (q, mut rx) = queue(1, 1000);
        let parked = Arc::new(Parked::default());
        assert_eq!(parked.offer(&q, env(false, &acks), first(1), 0, &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, env(false, &acks), first(2), 0, &shared), Forwarded::Parked);
        shared.stopping.store(true, Ordering::SeqCst);
        assert_eq!(parked.offer(&q, env(false, &acks), first(3), 0, &shared), Forwarded::Stopping);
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
        assert_eq!(parked.offer(&q, env(false, &acks), first(1), 0, &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, env(false, &acks), first(2), 0, &shared), Forwarded::Parked);
        drop(rx);
        assert_eq!(mover(&parked, &q, &shared).await.unwrap(), Forwarded::Closed);
        let empty = Parked::default();
        assert_eq!(empty.offer(&q, env(false, &acks), first(3), 0, &shared), Forwarded::Closed);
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
        assert_eq!(pkid, first(9));
        env.ack.unwrap().ack();
        assert_eq!(asked.try_recv(), Ok(Ctl::Ack { link: 3, pkid: 9, qos: QoS::AtLeastOnce }));
        let (env, pkid) = envelope(Uuid::nil(), 0, 3, &ctl, Publish::new("farm/x", QoS::AtMostOnce, vec![1]));
        assert!(env.ack.is_none() && env.qos0 && pkid == Arrival::QOS0);
        let mut again = Publish::new("farm/x", QoS::AtLeastOnce, vec![1]);
        (again.pkid, again.dup) = (9, true);
        assert_eq!(envelope(Uuid::nil(), 0, 3, &ctl, again).1, resent(9), "a resend says so");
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
        assert_eq!(parked.offer(&q, sized(false, &acks, 1), first(1), 0, &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, sized(false, &acks, 5), first(5), 0, &shared), Forwarded::Parked);
        assert_eq!(parked.session(true), 0);
        assert_eq!(parked.offer(&q, sized(false, &acks, 5), first(5), 1, &shared), Forwarded::Parked);
        assert_eq!(parked.len(), 2);
    }

    #[test]
    fn an_acknowledgement_goes_out_only_on_the_connection_its_message_came_on() {
        // REVIEW-impl-5 I5-3 (REVIEW-impl-4 I7); REVIEW-impl-6 I6-7: what reaches rumqttc's request channel is looked at,
        // not only the counter (a channel of one: a request in it makes the next one fail)
        let (client, mut el) = AsyncClient::new(MqttOptions::new("t", "localhost", 1883), 1);
        let probe = client.clone();
        let (acks, _rx) = mpsc::unbounded_channel();
        let (q, _qrx) = queue(1, 1);
        let shared = Arc::new(Shared::default());
        let ctx = Ctx { id: Uuid::nil(), client, generation: 0, queue: q, shared: shared.clone(), acks };
        let mut state = Serving { link: 2, open: true, ..Serving::default() };
        control(Some(Ctl::Ack { link: 1, pkid: 7, qos: QoS::AtLeastOnce }), &ctx, &mut state);
        assert_eq!(shared.stale_acks.load(Ordering::SeqCst), 1, "an earlier connection's: not sent");
        assert!(
            probe.try_subscribe("probe", QoS::AtMostOnce).is_ok(),
            "the channel was empty: nothing was handed over"
        );
        el.clean(); // empties the channel (keeping the probe in `pending`)
        control(Some(Ctl::Ack { link: 2, pkid: 7, qos: QoS::AtLeastOnce }), &ctx, &mut state);
        assert_eq!(shared.stale_acks.load(Ordering::SeqCst), 1);
        assert!(probe.try_subscribe("probe", QoS::AtMostOnce).is_err(), "the current one's PUBACK is in the channel");
        assert!(state.open && !state.disconnecting);
        control(Some(Ctl::Disconnect), &ctx, &mut state);
        assert!(state.open && state.disconnecting);
        control(None, &ctx, &mut state);
        assert!(!state.open);
    }

    /// What the log says, for a test that looks at it.
    #[derive(Clone, Default)]
    struct Said(Arc<Mutex<Vec<u8>>>);
    impl std::io::Write for Said {
        fn write(&mut self, b: &[u8]) -> std::io::Result<usize> {
            self.0.lock().unwrap().extend_from_slice(b);
            Ok(b.len())
        }
        fn flush(&mut self) -> std::io::Result<()> {
            Ok(())
        }
    }

    // ING-10: a broker that refuses a subscription (0x80) or grants less than was asked says so in the SUBACK only. The
    // broker here is a stand-in (Mosquitto's access file refuses the messages, never the subscription): it refuses
    // farm/closed, grants farm/weak at QoS 0 and the rest as asked.
    #[tokio::test]
    async fn a_refused_subscription_is_said_with_its_topic() {
        use tokio::io::{AsyncReadExt, AsyncWriteExt};
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let port = listener.local_addr().unwrap().port();
        tokio::spawn(async move {
            let (mut s, _) = listener.accept().await.unwrap();
            let mut buf = [0u8; 1024];
            let _connect = s.read(&mut buf).await.unwrap();
            s.write_all(&[0x20, 2, 0, 0]).await.unwrap();
            let mut got: Vec<u8> = Vec::new();
            loop {
                let n = s.read(&mut buf).await.unwrap();
                if n == 0 {
                    return;
                }
                got.extend_from_slice(&buf[..n]);
                while got.len() > 1 && got.len() >= 2 + usize::from(got[1]) {
                    let packet: Vec<u8> = got.drain(..2 + usize::from(got[1])).collect();
                    let (id, mut rest) = ([packet[2], packet[3]], &packet[4..]);
                    if packet[0] != 0x82 {
                        continue;
                    }
                    let mut answer = vec![0x90, 2, id[0], id[1]];
                    while let [_, len, tail @ ..] = rest {
                        let (topic, after) = tail.split_at(usize::from(*len));
                        answer.push(match topic {
                            b"farm/closed" => 0x80,
                            b"farm/weak" => 0,
                            _ => 1,
                        });
                        answer[1] += 1;
                        rest = &after[1..];
                    }
                    s.write_all(&answer).await.unwrap();
                }
            }
        });
        let said = Said::default();
        let to = said.clone();
        let log = tracing_subscriber::fmt().with_ansi(false).with_writer(move || to.clone()).finish();
        let _guard = tracing::subscriber::set_default(log); // this thread's, which runs the reader too
        let conn = ConnCfg {
            connection_id: Uuid::nil(),
            host: "127.0.0.1".into(),
            port,
            use_tls: false,
            username: String::new(),
            secret_file: String::new(),
            client_id: "t".into(),
            keepalive_s: 30,
            devices: vec![],
        };
        let (q, _rx) = queue(10, 100);
        let reader = spawn(&conn, None, "", 0, q, Arc::new(Shared::default()), 10).unwrap();
        let lines = |word: &str| -> Vec<String> {
            let text = String::from_utf8(said.0.lock().unwrap().clone()).unwrap();
            text.lines().filter(|l| l.contains("ERROR") && l.contains(word)).map(str::to_string).collect()
        };
        reader.update_topics(&["farm/open".into(), "farm/closed".into()]);
        for wanted in ["farm/closed", "farm/weak"] {
            for _ in 0..200 {
                if !lines(wanted).is_empty() {
                    break;
                }
                tokio::time::sleep(Duration::from_millis(20)).await;
            }
            reader.update_topics(&["farm/open".into(), "farm/closed".into(), "farm/weak".into()]);
        }
        reader.abort();
        assert!(lines("farm/closed").iter().all(|l| l.contains("refused the subscription")), "{:?}", lines("ERROR"));
        assert_eq!((lines("farm/closed").is_empty(), lines("farm/open").len()), (false, 0));
        assert!(lines("farm/weak").iter().any(|l| l.contains("QoS 0 only")), "{:?}", lines("ERROR"));
    }

    // Which topics a SUBACK answers: rumqttc drops what was handed to it on a connection that failed when the next one is
    // a new session, and writes it when it is the old one.
    #[test]
    fn a_suback_is_read_against_the_topics_of_its_own_subscribe() {
        use SubscribeReasonCode::{Failure, Success};
        let (client, _el) = AsyncClient::new(MqttOptions::new("t", "localhost", 1883), 100);
        let set = |t: &[&str]| t.iter().map(|t| (*t).to_string()).collect::<BTreeSet<_>>();
        for resumed in [false, true] {
            let mut t = Topics { wanted: set(&["a"]), ..Topics::default() };
            t.connected(&client, false);
            t.written(1);
            assert_eq!(t.answered(1, &[Success(QoS::AtLeastOnce)]), vec![]);
            t.change(&client, set(&["a", "b"])); // handed over, never written: the connection fails
            t.failed();
            t.change(&client, set(&["a", "b", "c"])); // while there is none
            t.failed(); // a try that did not connect
            t.connected(&client, resumed);
            if resumed {
                t.written(2);
                assert_eq!(t.answered(2, &[Failure]), vec![("b".into(), None)]);
            }
            t.written(3);
            t.written(4);
            assert_eq!(t.answered(3, &[Failure]), vec![("c".into(), None)]);
            let codes = [Success(QoS::AtLeastOnce), Success(QoS::AtMostOnce), Failure];
            let short = vec![("b".into(), Some(QoS::AtMostOnce)), ("c".into(), None)];
            assert_eq!(t.answered(4, &codes), short);
            assert_eq!(t.answered(9, &[Failure]), vec![("(not known which)".to_string(), None)]);
        }
    }

    #[test]
    fn rumqttc_drops_unsent_acknowledgements_on_a_connection_error() {
        // REVIEW-impl-6 I6-6: a PUBACK handed to rumqttc on connection N but not yet written when N fails must never be
        // written on N+1 (it could acknowledge another message there). rumqttc 0.25's `EventLoop::clean`, which runs on
        // every connection error, drops them and keeps every other request; an upgrade that keeps them fails here.
        let (client, mut el) = AsyncClient::new(MqttOptions::new("t", "localhost", 1883), 10);
        client.try_ack(&ack_of(5, QoS::AtLeastOnce)).unwrap();
        client.try_subscribe("marker", QoS::AtLeastOnce).unwrap();
        el.clean();
        assert!(el.pending.iter().any(|r| matches!(r, rumqttc::Request::Subscribe(_))), "other requests are kept");
        assert!(
            !el.pending.iter().any(|r| matches!(r, rumqttc::Request::PubAck(_))),
            "rumqttc kept an unsent PUBACK across a connection error: it would go out on the next connection"
        );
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

    #[tokio::test(start_paused = true)]
    async fn a_reader_aborted_at_the_stop_has_its_losses_counted_before_it_returns() {
        // REVIEW-followups-2 F2-6 (F1-6): an abort takes effect at the task's next poll; reaped, the task's kept messages
        // are counted lost by the time the stop reads its totals
        let shared = Arc::new(Shared::default());
        let held = Kept::new(Some(shared.clone()));
        let task = tokio::spawn(async move {
            let _held = held;
            std::future::pending::<()>().await;
        });
        tokio::task::yield_now().await; // the task holds it now
        abort_and_reap(task, Duration::from_secs(1)).await;
        assert_eq!((shared.kept_lost.load(Ordering::SeqCst), shared.stripped.load(Ordering::SeqCst)), (1, 0));
    }
}
