//! The MQTT side (plan S7c): one reader per broker connection. It turns each PUBLISH into an `Envelope` and puts it on
//! the queue to the writer, bounded in messages (`INGEST_QUEUE`) and in payload bytes (`service::Room`,
//! `INGEST_QUEUE_BYTES`). Spike S0e: with manual acks the broker stops at `max_inflight_messages` unacknowledged QoS 1
//! messages (and, the bundled one, at `max_inflight_bytes`), so for QoS 1 the queue is the brake.
//!
//! The reader keeps polling the rumqttc event loop while the queue has no place or no room (REVIEW-impl-4 I1): PINGREQ
//! and every PUBACK leave only through `poll`, and a reader that stopped polling for 1.5 x keepalive was dropped by the
//! broker, which threw away the PUBACKs of batches already committed (rumqttc drops queued PUBACKs on a connection
//! error) and had the whole window written again, in a loop while each commit took that long. So a QoS 1 message that
//! finds no place or no room is parked on the reader (`Parked`, in arrival order, unacknowledged) and queued in order
//! as room frees, while `poll` goes on; a QoS 0 message is never parked: finding no place, no room or messages parked
//! before it, it is dropped and counted (`qos0_dropped`). Only past the parked bound (`PARK_MESSAGES`, `PARK_BYTES`:
//! the bundled broker's session window, so never with it) does a reader wait without polling.
//!
//! Subscriptions and the clean stop go through the client (`Control`), never by cancelling a `poll` in flight.

use crate::config::ConnCfg;
use crate::pipeline::Msg;
use crate::service::{Acker, Envelope, Room, Shared};
use crate::ts::Ts;
use rumqttc::{
    AsyncClient, Event, EventLoop, MqttOptions, Outgoing, Packet, Publish, QoS, TlsConfiguration, Transport,
};
use std::collections::{BTreeSet, VecDeque};
use std::future::Future;
use std::sync::atomic::Ordering;
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tokio::sync::OwnedSemaphorePermit;
use tokio::sync::mpsc;
use tokio::sync::mpsc::Permit;
use tokio::sync::mpsc::error::TrySendError;
use uuid::Uuid;

/// The largest MQTT packet accepted (above the broker's `max_packet_size`, so the client never refuses what the broker
/// sends and never loops on a redelivered large message).
pub const MAX_PACKET: usize = 300 * 1024;

/// The most QoS 1 messages one reader parks while the queue has no place or no room: the bundled broker's session
/// window (`max_inflight_messages`, mosquitto.conf; a test holds them equal or above), which is all it sends a session
/// unacknowledged, so with it a reader never stops polling. Past this (an external broker with a larger window) the
/// reader waits for the queue without polling, as before I1.
pub const PARK_MESSAGES: usize = 20_000;

/// The most payload bytes one reader parks: the bundled broker's `max_inflight_bytes` (64 MiB), for the same reason.
pub const PARK_BYTES: usize = 64 * 1024 * 1024;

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

/// The QoS 1 messages a reader holds, in arrival order and unacknowledged, while the queue has no place or no room
/// for them; queued in that order as room frees (`send_one`), so nothing overtakes them.
#[derive(Default)]
pub struct Parked {
    list: VecDeque<Envelope>,
    bytes: usize,
}

impl Parked {
    /// A message just received: queued now when there is a place and room and nothing parked before it; otherwise a
    /// QoS 1 message is parked and a QoS 0 one dropped and counted. Never waits.
    pub fn offer(&mut self, queue: &Queue, mut env: Envelope, shared: &Shared) -> Forwarded {
        if shared.stopping.load(Ordering::SeqCst) {
            return Forwarded::Stopping;
        }
        let len = env.msg.payload.len();
        if self.list.is_empty() {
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
        self.bytes = self.bytes.saturating_add(len);
        self.list.push_back(env);
        Forwarded::Parked
    }

    /// Waits for a place and room for the oldest parked message and queues it. Cancel-safe: the message leaves the
    /// list only once both are held, and a cancelled wait gives back what it took. Never ends while nothing is parked
    /// or the service is stopping (a parked message is then never queued nor acknowledged: the broker redelivers it).
    pub async fn send_one(&mut self, queue: &Queue, shared: &Shared) -> Forwarded {
        let Some(len) = self.list.front().map(|e| e.msg.payload.len()) else {
            return std::future::pending().await;
        };
        if shared.stopping.load(Ordering::SeqCst) {
            return std::future::pending().await;
        }
        let room = queue.room.take(len).await;
        let Ok(place) = queue.tx.reserve().await else { return Forwarded::Closed };
        if shared.stopping.load(Ordering::SeqCst) {
            return std::future::pending().await;
        }
        if let Some(mut env) = self.list.pop_front() {
            self.bytes = self.bytes.saturating_sub(len);
            env.room = room;
            place.send(env);
        }
        Forwarded::Queued
    }

    /// At the bound (`PARK_MESSAGES`, `PARK_BYTES`): the reader waits for the queue without polling.
    pub fn full(&self) -> bool {
        self.list.len() >= PARK_MESSAGES || self.bytes >= PARK_BYTES
    }

    pub fn len(&self) -> usize {
        self.list.len()
    }

    pub fn is_empty(&self) -> bool {
        self.list.is_empty()
    }
}

/// Runs `work` to its end (a `poll`, a back-off sleep: never cancelled) while queueing parked messages as room frees.
/// None when the writer is gone.
async fn alongside<T>(work: impl Future<Output = T>, parked: &mut Parked, queue: &Queue, shared: &Shared) -> Option<T> {
    tokio::pin!(work);
    loop {
        tokio::select! {
            biased;
            out = &mut work => return Some(out),
            sent = parked.send_one(queue, shared) => {
                if sent == Forwarded::Closed {
                    return None;
                }
            }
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

/// The envelope of a PUBLISH received on connection `id`: its message and, for QoS 1, its acknowledgement.
fn envelope(id: Uuid, generation: u64, client: &AsyncClient, p: Publish) -> Envelope {
    let qos0 = p.qos == QoS::AtMostOnce;
    let msg = Msg { connection_id: id, topic: p.topic.clone(), payload: p.payload.to_vec(), received_at: Ts::now() };
    let ack: Option<Box<dyn Acker>> =
        if qos0 { None } else { Some(Box::new(MqttAck { client: client.clone(), publish: p })) };
    Envelope { generation, qos0, msg, ack, room: None }
}

/// Acknowledges through the session the message came on. If that session is gone the broker redelivers the message
/// to the next one (written again: idempotent rows, a late row for a suppressed sample).
struct MqttAck {
    client: AsyncClient,
    publish: Publish,
}

impl Acker for MqttAck {
    fn ack(self: Box<Self>) {
        if let Err(e) = self.client.try_ack(&self.publish) {
            tracing::warn!(error = %e, pkid = self.publish.pkid, "acknowledgement not sent: the broker will redeliver");
        }
    }
}

/// Handle of a running reader.
pub struct Reader {
    pub connection_id: Uuid,
    pub session_key: (String, u16, bool, String, String, String, u16),
    client: AsyncClient,
    topics: Arc<Mutex<BTreeSet<String>>>,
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

    /// Clean stop: a DISCONNECT queued after every acknowledgement already queued (the broker keeps the session),
    /// then waits for the event loop to send it.
    pub async fn disconnect(self, timeout: Duration) {
        let _ = self.client.try_disconnect();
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
    let task =
        tokio::spawn(read_loop(conn.connection_id, el, client.clone(), topics.clone(), generation, queue, shared));
    Ok(Reader { connection_id: conn.connection_id, session_key: conn.session_key(), client, topics, task })
}

fn set_connected(shared: &Shared, id: Uuid, up: bool) {
    let mut m = match shared.connected.lock() {
        Ok(g) => g,
        Err(p) => p.into_inner(),
    };
    m.insert(id, up);
}

async fn read_loop(
    id: Uuid,
    mut el: EventLoop,
    client: AsyncClient,
    topics: Arc<Mutex<BTreeSet<String>>>,
    generation: u64,
    queue: Queue,
    shared: Arc<Shared>,
) {
    let mut backoff = Duration::from_millis(500);
    let mut parked = Parked::default();
    loop {
        if parked.full() {
            // past the parked bound (only a broker whose window is larger than it): wait for the queue without polling
            if parked.send_one(&queue, &shared).await == Forwarded::Closed {
                tracing::info!(connection = %id, "queue closed: reader ends");
                return;
            }
            continue;
        }
        let Some(event) = alongside(el.poll(), &mut parked, &queue, &shared).await else {
            tracing::info!(connection = %id, "queue closed: reader ends");
            return;
        };
        match event {
            Ok(Event::Incoming(Packet::ConnAck(ack))) => {
                backoff = Duration::from_millis(500);
                shared.sessions.fetch_add(1, Ordering::SeqCst);
                set_connected(&shared, id, true);
                let list: Vec<String> = match topics.lock() {
                    Ok(g) => g.iter().cloned().collect(),
                    Err(p) => p.into_inner().iter().cloned().collect(),
                };
                tracing::info!(connection = %id, session_present = ack.session_present, topics = list.len(), "connected to the broker");
                if !list.is_empty() {
                    let subs = list.into_iter().map(|t| rumqttc::SubscribeFilter::new(t, QoS::AtLeastOnce));
                    if let Err(e) = client.try_subscribe_many(subs) {
                        tracing::error!(connection = %id, error = %e, "subscribe not sent");
                    }
                }
            }
            Ok(Event::Incoming(Packet::Publish(p))) => {
                if shared.current_generation() != generation {
                    continue; // an old session: not queued, not acknowledged (redelivered to the new one)
                }
                if parked.offer(&queue, envelope(id, generation, &client, p), &shared) == Forwarded::Closed {
                    tracing::info!(connection = %id, "queue closed: reader ends");
                    return;
                }
            }
            Ok(Event::Outgoing(Outgoing::Disconnect)) => {
                set_connected(&shared, id, false);
                tracing::info!(connection = %id, "disconnected from the broker (session kept)");
                return;
            }
            Ok(_) => {}
            Err(e) => {
                set_connected(&shared, id, false);
                tracing::warn!(connection = %id, error = %e, retry_in_ms = backoff.as_millis() as u64, "broker connection failed");
                if alongside(tokio::time::sleep(backoff), &mut parked, &queue, &shared).await.is_none() {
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

    #[tokio::test]
    async fn a_message_is_queued_at_once_when_there_is_a_place_and_room_and_nothing_parked() {
        let shared = Shared::default();
        let acks = Arc::new(AtomicU64::new(0));
        let (q, mut rx) = queue(2, 1000);
        let mut parked = Parked::default();
        assert_eq!(parked.offer(&q, sized(false, &acks, 300), &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, sized(true, &acks, 200), &shared), Forwarded::Queued);
        assert_eq!(q.room.free(), 500);
        assert!(parked.is_empty());
        assert_eq!(rx.recv().await.as_ref().map(payload), Some(300));
        assert_eq!(q.room.free(), 800, "the room comes back when the writer takes it");
        assert_eq!(acks.load(Ordering::SeqCst), 0, "nothing is acknowledged by the reader");
    }

    #[tokio::test]
    async fn qos1_finding_no_place_is_parked_and_queued_in_order_once_a_place_frees() {
        let shared = Shared::default();
        let acks = Arc::new(AtomicU64::new(0));
        let (q, mut rx) = queue(1, 1000);
        let mut parked = Parked::default();
        assert_eq!(parked.offer(&q, sized(false, &acks, 1), &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, sized(false, &acks, 2), &shared), Forwarded::Parked);
        assert_eq!(parked.offer(&q, sized(false, &acks, 3), &shared), Forwarded::Parked);
        assert_eq!(parked.len(), 2);
        let waiting = tokio::time::timeout(Duration::from_millis(100), parked.send_one(&q, &shared)).await;
        assert!(waiting.is_err(), "no place: it waits");
        assert_eq!(parked.len(), 2, "a cancelled wait keeps the message");
        let mut got = vec![rx.recv().await.as_ref().map(payload)];
        for _ in 0..2 {
            assert_eq!(parked.send_one(&q, &shared).await, Forwarded::Queued);
            got.push(rx.recv().await.as_ref().map(payload));
        }
        assert_eq!(got, [Some(1), Some(2), Some(3)]);
        assert!(parked.is_empty());
        assert_eq!((shared.qos0_dropped.load(Ordering::SeqCst), acks.load(Ordering::SeqCst)), (0, 0));
    }

    #[tokio::test]
    async fn qos1_finding_no_room_for_its_bytes_is_parked_while_places_are_free() {
        let shared = Shared::default();
        let acks = Arc::new(AtomicU64::new(0));
        let (q, mut rx) = queue(100, 1000);
        let mut parked = Parked::default();
        assert_eq!(parked.offer(&q, sized(false, &acks, 800), &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, sized(false, &acks, 800), &shared), Forwarded::Parked);
        assert_eq!(q.room.free(), 200);
        let first = rx.recv().await.unwrap();
        let waiting = tokio::time::timeout(Duration::from_millis(100), parked.send_one(&q, &shared)).await;
        assert!(waiting.is_err(), "taken off the queue but not dropped yet: its room is still held");
        assert_eq!(q.room.free(), 200, "a cancelled wait gives back the room it had taken");
        drop(first);
        assert_eq!(parked.send_one(&q, &shared).await, Forwarded::Queued);
        assert_eq!(q.room.free(), 200);
        assert_eq!(rx.recv().await.as_ref().map(payload), Some(800));
        assert_eq!(q.room.free(), 1000);
    }

    #[tokio::test]
    async fn a_later_message_never_overtakes_a_parked_one() {
        let shared = Shared::default();
        let acks = Arc::new(AtomicU64::new(0));
        let (q, mut rx) = queue(100, 1000);
        let mut parked = Parked::default();
        assert_eq!(parked.offer(&q, sized(false, &acks, 900), &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, sized(false, &acks, 500), &shared), Forwarded::Parked);
        // room for 10 bytes and a place: still parked behind the 500
        assert_eq!(parked.offer(&q, sized(false, &acks, 10), &shared), Forwarded::Parked);
        // a QoS 0 message behind parked ones is dropped and counted, never queued ahead of them
        assert_eq!(parked.offer(&q, sized(true, &acks, 10), &shared), Forwarded::DroppedQos0);
        assert_eq!(shared.qos0_dropped.load(Ordering::SeqCst), 1);
        drop(rx.recv().await);
        assert_eq!(parked.send_one(&q, &shared).await, Forwarded::Queued);
        assert_eq!(parked.send_one(&q, &shared).await, Forwarded::Queued);
        let got = [rx.recv().await.as_ref().map(payload), rx.recv().await.as_ref().map(payload)];
        assert_eq!(got, [Some(500), Some(10)]);
        assert!(rx.try_recv().is_err());
    }

    #[tokio::test]
    async fn qos0_finding_no_place_or_no_room_is_dropped_and_counted_never_parked() {
        let shared = Shared::default();
        let acks = Arc::new(AtomicU64::new(0));
        let (q, mut rx) = queue(1, 1000);
        let mut parked = Parked::default();
        assert_eq!(parked.offer(&q, sized(true, &acks, 900), &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, sized(true, &acks, 900), &shared), Forwarded::DroppedQos0); // no room
        drop(rx.recv().await);
        let (q2, _rx2) = queue(1, 1000);
        assert_eq!(parked.offer(&q2, sized(true, &acks, 1), &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q2, sized(true, &acks, 1), &shared), Forwarded::DroppedQos0); // no place
        assert_eq!(shared.qos0_dropped.load(Ordering::SeqCst), 2);
        assert!(parked.is_empty());
        assert_eq!(q.room.free(), 1000, "a dropped message holds no room");
    }

    #[tokio::test]
    async fn a_message_larger_than_the_whole_room_passes_alone() {
        let shared = Shared::default();
        let acks = Arc::new(AtomicU64::new(0));
        let (q, mut rx) = queue(100, 10);
        let mut parked = Parked::default();
        assert_eq!(parked.offer(&q, sized(false, &acks, 50), &shared), Forwarded::Queued);
        assert_eq!(q.room.free(), 0);
        assert_eq!(parked.offer(&q, sized(false, &acks, 50), &shared), Forwarded::Parked);
        drop(rx.recv().await);
        assert_eq!(parked.send_one(&q, &shared).await, Forwarded::Queued);
        drop(rx.recv().await);
        assert_eq!(q.room.free(), 10);
    }

    #[tokio::test]
    async fn work_runs_to_its_end_while_parked_messages_are_queued_as_room_frees() {
        let shared = Shared::default();
        let acks = Arc::new(AtomicU64::new(0));
        let (q, mut rx) = queue(100, 1000);
        let mut parked = Parked::default();
        assert_eq!(parked.offer(&q, sized(false, &acks, 900), &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, sized(false, &acks, 900), &shared), Forwarded::Parked);
        let writer = tokio::spawn(async move {
            let mut got = vec![];
            while let Some(e) = rx.recv().await {
                got.push(payload(&e));
            }
            got
        });
        let done = alongside(tokio::time::sleep(Duration::from_millis(200)), &mut parked, &q, &shared).await;
        assert_eq!(done, Some(()), "the work (a poll) ran to its end, never cancelled");
        assert!(parked.is_empty(), "the parked message was queued meanwhile");
        drop(q);
        assert_eq!(writer.await.unwrap(), [900, 900]);
    }

    #[tokio::test]
    async fn while_stopping_nothing_is_queued_or_acknowledged() {
        let shared = Shared::default();
        let acks = Arc::new(AtomicU64::new(0));
        let (q, mut rx) = queue(1, 1000);
        let mut parked = Parked::default();
        assert_eq!(parked.offer(&q, env(false, &acks), &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, env(false, &acks), &shared), Forwarded::Parked);
        shared.stopping.store(true, Ordering::SeqCst);
        assert_eq!(parked.offer(&q, env(false, &acks), &shared), Forwarded::Stopping);
        drop(rx.recv().await);
        let r = tokio::time::timeout(Duration::from_millis(100), parked.send_one(&q, &shared)).await;
        assert!(r.is_err(), "a parked message is not queued while stopping");
        assert!(rx.try_recv().is_err());
        assert_eq!(acks.load(Ordering::SeqCst), 0);
        assert_eq!(q.room.free(), 1000);
    }

    #[tokio::test]
    async fn a_closed_queue_is_reported() {
        let shared = Shared::default();
        let acks = Arc::new(AtomicU64::new(0));
        let (q, rx) = queue(1, 1000);
        let mut parked = Parked::default();
        assert_eq!(parked.offer(&q, env(false, &acks), &shared), Forwarded::Queued);
        assert_eq!(parked.offer(&q, env(false, &acks), &shared), Forwarded::Parked);
        drop(rx);
        assert_eq!(parked.send_one(&q, &shared).await, Forwarded::Closed);
        assert_eq!(parked.offer(&q, env(false, &acks), &shared), Forwarded::Parked);
        let mut empty = Parked::default();
        assert_eq!(empty.offer(&q, env(false, &acks), &shared), Forwarded::Closed);
        assert_eq!(alongside(std::future::pending::<()>(), &mut parked, &q, &shared).await, None);
    }

    #[test]
    fn the_parked_bound_counts_messages_and_bytes() {
        let acks = Arc::new(AtomicU64::new(0));
        let mut parked = Parked::default();
        assert!(!parked.full());
        parked.list.extend((0..PARK_MESSAGES).map(|_| env(false, &acks)));
        assert!(parked.full());
        let mut heavy = Parked { list: VecDeque::from([env(false, &acks)]), bytes: PARK_BYTES - 1 };
        assert!(!heavy.full());
        heavy.bytes = PARK_BYTES;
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
        assert!(setting("max_inflight_bytes ") <= PARK_BYTES);
    }

    #[test]
    fn an_envelope_holds_its_payload_once_and_never_the_frame_it_was_read_from() {
        // REVIEW-impl-5 I5-1: rumqttc's payload is a slice of the connection's read buffer; an envelope (its message
        // and its acknowledgement) that kept the PUBLISH would hold the payload twice and pin that buffer
        let (client, _el) = AsyncClient::new(MqttOptions::new("t", "localhost", 1883), 10);
        let mut p = Publish::new("farm/x", QoS::AtLeastOnce, vec![7u8; 4096]);
        p.pkid = 9;
        let frame = p.payload.clone();
        let env = envelope(Uuid::nil(), 0, &client, p);
        assert_eq!((env.msg.topic.as_str(), env.msg.payload.as_slice()), ("farm/x", &[7u8; 4096][..]));
        assert!(env.ack.is_some());
        assert!(frame.is_unique(), "the envelope still holds the frame the payload was read from");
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
