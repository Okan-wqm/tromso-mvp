//! One batch of messages through route, decode, time rule, calibration, judgement and reducer: pure, no I/O. The
//! result is exactly what the writer commits in one transaction (readings, the final state of every touched channel,
//! device counters, dead letters aggregated by their unique key). The committed states are only read; the caller
//! replaces them with `Output::states` after COMMIT, so a failed transaction leaves the in-memory state as committed.

use crate::calib;
use crate::config::Config;
use crate::decode::decode;
use crate::model::DeadReason;
use crate::quality::{CLOCK_SUSPECT, RECEIVE_TIME, SIMULATED};
use crate::reduce::{self, Row, Sample, State};
use crate::timerule::{self, Limits};
use crate::ts::Ts;
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, HashMap, HashSet};
use uuid::Uuid;

/// Bytes of a dead message kept (the table's CHECK), but for one refused as too old (below).
pub const DEAD_PAYLOAD_MAX: usize = 4096;
/// New distinct dead letters per connection and hour before they fold into the `overflow` row, but for those refused as
/// too old (below).
pub const DEAD_PER_HOUR: usize = 1000;

/// Whether a dead letter of this reason holds readings: one refused as too old (older than the contract's late limit)
/// is a real reading the ingest did not store, and no reading is ever lost (the owner's rule): it is kept whole (every
/// message it decoded is at most `decode::MAX_PAYLOAD`, the table's CHECK for this reason) and never folds into the
/// `overflow` row, however many come in an hour (a gateway replaying a backlog older than the limit).
pub fn holds_readings(reason: DeadReason) -> bool {
    reason == DeadReason::TooOld
}
pub const OVERFLOW: &str = "overflow";

#[derive(Debug, Clone, PartialEq)]
pub struct Msg {
    pub connection_id: Uuid,
    pub topic: String,
    pub payload: Vec<u8>,
    pub received_at: Ts,
    /// The broker's stored copy, sent at a subscription (the PUBLISH's RETAIN flag; a message forwarded as it is
    /// published has none). How old it is nobody says, and it comes again at every reconnect.
    pub retained: bool,
    /// It may have waited at the broker (`mqtt::Backlog`): it came on a resumed session before its backlog was read.
    pub waited: bool,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Reading {
    pub channel_no: i32,
    pub row: Row,
}

#[derive(Debug, Clone, Default, PartialEq)]
pub struct DeviceDelta {
    pub last_message_at: Option<Ts>,
    pub last_seq: Option<i64>,
    pub accepted: i64,
    pub late: i64,
    pub dead: i64,
    pub ignored: i64,
}

#[derive(Debug, Clone, PartialEq)]
pub struct DeadLetter {
    pub connection_id: Uuid,
    pub device_id: Option<Uuid>,
    pub topic: String,
    pub reason: DeadReason,
    pub payload_sha256: String,
    pub payload: Vec<u8>,
    pub payload_len: i32,
    pub count: i32,
    pub first_at: Ts,
    pub last_at: Ts,
}

/// The newest message of a device somebody listens to (`config::DeviceCfg::listen_until`), for its form to show: its
/// first `DEAD_PAYLOAD_MAX` bytes, its whole size and when it came.
#[derive(Debug, Clone, PartialEq)]
pub struct Heard {
    pub device_id: Uuid,
    pub payload: Vec<u8>,
    pub payload_len: i32,
    pub received_at: Ts,
}

#[derive(Debug, Clone, Default, PartialEq)]
pub struct Output {
    pub readings: Vec<Reading>,
    pub states: BTreeMap<i32, State>,
    pub devices: BTreeMap<Uuid, DeviceDelta>,
    pub dead: Vec<DeadLetter>,
    /// Empty unless somebody listens; written apart from the rest, after it (`db::keep_heard`).
    pub heard: Vec<Heard>,
}

/// Bounds the dead letters a flood can create: per connection and clock hour, at most `cap` distinct keys keep their
/// own row; the rest are counted on the `overflow` row of their (topic, reason). Memory is at most `cap` keys per
/// connection.
#[derive(Debug, Clone)]
pub struct DeadLimiter {
    cap: usize,
    per_conn: HashMap<Uuid, (i64, HashSet<SeenKey>)>,
}

impl DeadLimiter {
    pub fn new(cap: usize) -> Self {
        DeadLimiter { cap, per_conn: HashMap::new() }
    }
}

impl DeadLimiter {
    /// The key a new dead letter is stored under: its own hash, or `overflow` once the hour's allowance is used.
    fn key(&mut self, conn: Uuid, topic: &str, reason: DeadReason, sha: String, at: Ts) -> String {
        let hour = at.unix_secs().div_euclid(3600);
        let (h, seen) = self.per_conn.entry(conn).or_insert_with(|| (hour, HashSet::new()));
        if *h != hour {
            *h = hour;
            seen.clear();
        }
        let k = (topic.to_string(), reason, sha);
        if seen.contains(&k) || seen.len() < self.cap {
            let sha = k.2.clone();
            seen.insert(k);
            sha
        } else {
            OVERFLOW.to_string()
        }
    }
}

type SeenKey = (String, DeadReason, String);
type DeadKey = (Uuid, String, DeadReason, String);

struct Batch<'a> {
    committed: &'a HashMap<i32, State>,
    out: Output,
    dead: BTreeMap<DeadKey, DeadLetter>,
}

impl Batch<'_> {
    fn state(&mut self, channel_no: i32) -> &mut State {
        let committed = self.committed;
        self.out.states.entry(channel_no).or_insert_with(|| committed.get(&channel_no).cloned().unwrap_or_default())
    }

    /// One dead letter of `m`; without a limiter it keeps a row of its own however many came before it.
    fn dead_letter(&mut self, lim: Option<&mut DeadLimiter>, m: &Msg, device_id: Option<Uuid>, reason: DeadReason) {
        let whole = holds_readings(reason);
        let sha = match lim {
            Some(lim) if !whole => lim.key(m.connection_id, &m.topic, reason, sha256_hex(&m.payload), m.received_at),
            _ => sha256_hex(&m.payload),
        };
        let overflow = sha == OVERFLOW;
        // the column holds 255 characters; MQTT allows 65535 bytes
        let topic: String = m.topic.chars().take(255).collect();
        let key = (m.connection_id, topic.clone(), reason, sha.clone());
        let e = self.dead.entry(key).or_insert_with(|| DeadLetter {
            connection_id: m.connection_id,
            device_id,
            topic,
            reason,
            payload_sha256: sha,
            payload: if overflow {
                Vec::new()
            } else if whole {
                m.payload.iter().take(crate::decode::MAX_PAYLOAD).copied().collect()
            } else {
                m.payload.iter().take(DEAD_PAYLOAD_MAX).copied().collect()
            },
            payload_len: if overflow { 0 } else { i32::try_from(m.payload.len()).unwrap_or(i32::MAX) },
            count: 0,
            first_at: m.received_at,
            last_at: m.received_at,
        });
        e.count = e.count.saturating_add(1);
        e.first_at = e.first_at.min(m.received_at);
        e.last_at = e.last_at.max(m.received_at);
    }
}

pub fn process(cfg: &Config, committed: &HashMap<i32, State>, limiter: &mut DeadLimiter, msgs: &[Msg]) -> Output {
    let limits = Limits { future_skew_s: cfg.contract.future_skew_s, late_limit_days: cfg.contract.late_limit_days };
    let mut b = Batch { committed, out: Output::default(), dead: BTreeMap::new() };
    let mut heard: BTreeMap<Uuid, &Msg> = BTreeMap::new();
    for m in msgs {
        let Some(dev) = cfg.route(m.connection_id, &m.topic) else {
            b.dead_letter(Some(&mut *limiter), m, None, DeadReason::NoRoute);
            continue;
        };
        let decoded = decode(&dev.format, &dev.maps, &m.payload);
        let mut faults: Vec<DeadReason> = decoded.faults.clone();
        let (mut used, mut late, mut duplicate, mut unplaced) = (false, false, false, false);
        let received_at = m.received_at.trunc_micros();
        for raw in &decoded.samples {
            let Some(ch) = dev.channels.iter().find(|c| c.channel_no == raw.channel_no) else { continue };
            let (ts, time_q) = match timerule::resolve(raw.device_ts, m.received_at, limits) {
                Ok(v) => v,
                Err(r) => {
                    faults.push(r);
                    continue;
                }
            };
            let by_arrival = time_q & (RECEIVE_TIME | CLOCK_SUSPECT) != 0;
            let Some(value) = calib::apply(&ch.epochs, ts, raw.value) else {
                faults.push(DeadReason::BadValue);
                continue;
            };
            // The broker's stored copy, without a time to place it by: it is no new measurement. Either it is the value
            // the channel took last, or nothing here says what it is (the broker queues no QoS 0 message for an ingest
            // that is off, and keeps nothing for a new session: then this copy is the only one).
            if m.retained && by_arrival {
                let newest = b.out.states.get(&ch.channel_no).or_else(|| committed.get(&ch.channel_no));
                if newest.and_then(State::newest) == Some(value) {
                    duplicate = true;
                } else {
                    unplaced = true;
                    faults.push(DeadReason::MissingTime);
                }
                continue;
            }
            let simulated = if dev.simulated { SIMULATED } else { 0 };
            let quality = time_q | simulated | calib::judge(value, ch.range, ch.maintenance);
            let state = b.state(ch.channel_no);
            let (ts, received_at) = if by_arrival {
                let at = state.arrival(ts);
                (at, at)
            } else {
                (ts, received_at)
            };
            let step = reduce::step(
                &ch.policy,
                state,
                Sample { ts, value, quality, received_at, waited: m.waited && by_arrival },
            );
            used = true;
            late |= step.late && !step.duplicate;
            duplicate |= step.duplicate;
            b.out.readings.extend(step.rows.into_iter().map(|row| Reading { channel_no: ch.channel_no, row }));
        }
        faults.sort();
        faults.dedup();
        for r in &faults {
            // a reading nobody could place is never folded into the `overflow` row, which has no payload: a broker keeps
            // one copy a topic, so they are few
            let limiter = (!(unplaced && *r == DeadReason::MissingTime)).then_some(&mut *limiter);
            b.dead_letter(limiter, m, Some(dev.device_id), *r);
        }
        let d = b.out.devices.entry(dev.device_id).or_default();
        if !m.retained {
            // a stored copy does not say that its device is there
            d.last_message_at = Some(d.last_message_at.map_or(received_at, |t| t.max(received_at)));
            if dev.listen_until.is_some_and(|until| m.received_at < until) {
                heard.insert(dev.device_id, m); // the batch is in the order it came: the last one is the newest
            }
        }
        if decoded.seq.is_some() {
            d.last_seq = decoded.seq;
        }
        d.accepted += i64::from(used);
        d.late += i64::from(late);
        d.ignored += i64::from(duplicate);
        d.dead += i64::from(!faults.is_empty());
    }
    b.out.heard = heard
        .into_iter()
        .map(|(device_id, m)| Heard {
            device_id,
            payload: m.payload.iter().take(DEAD_PAYLOAD_MAX).copied().collect(),
            payload_len: i32::try_from(m.payload.len()).unwrap_or(i32::MAX),
            received_at: m.received_at.trunc_micros(),
        })
        .collect();
    b.out.dead = b.dead.into_values().collect();
    b.out
}

/// The output for a message the database refused: one `bad_value` dead letter (no limiter: a poison message is rare
/// and must stay visible) and the device's dead counter.
pub fn poison(cfg: &Config, m: &Msg) -> Output {
    let device_id = cfg.route(m.connection_id, &m.topic).map(|d| d.device_id);
    let mut b = Batch { committed: &HashMap::new(), out: Output::default(), dead: BTreeMap::new() };
    b.dead_letter(None, m, device_id, DeadReason::BadValue);
    if let Some(id) = device_id {
        let last_message_at = (!m.retained).then(|| m.received_at.trunc_micros());
        b.out.devices.insert(id, DeviceDelta { last_message_at, dead: 1, ..DeviceDelta::default() });
    }
    b.out.dead = b.dead.into_values().collect();
    b.out
}

pub fn sha256_hex(bytes: &[u8]) -> String {
    let mut h = Sha256::new();
    h.update(bytes);
    h.finalize().iter().map(|b| format!("{b:02x}")).collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::{build, tests as cfgt};
    use crate::quality::{HEARTBEAT, LATE, MAINTENANCE, OUT_OF_RANGE};
    use crate::ts::Duration;

    fn now() -> Ts {
        Ts::ymd_hms(2026, 11, 4, 12, 0, 0).unwrap()
    }
    fn conn() -> Uuid {
        Uuid::from_u128(1)
    }
    fn dev() -> Uuid {
        Uuid::from_u128(10)
    }
    fn cfg() -> Config {
        let mut r1 = cfgt::row(1, 10, "farm/plc", 1);
        r1.a = 2.0;
        r1.b = 1.0;
        let mut r2 = cfgt::row(1, 10, "farm/plc", 2);
        r2.channel_state = "maintenance".into();
        r2.reduction = "all".into();
        r2.deadband = 0.0;
        build(cfgt::contract(), vec![r1, r2]).unwrap()
    }
    fn msg(body: serde_json::Value, at: Ts) -> Msg {
        Msg {
            connection_id: conn(),
            topic: "farm/plc".into(),
            payload: serde_json::to_vec(&body).unwrap(),
            received_at: at,
            retained: false,
            waited: false,
        }
    }
    fn iso(t: Ts) -> String {
        t.to_string()
    }

    // The dead-letter key stores this hex (sensors_dead_letter.payload_sha256), so a hash crate upgrade must not move
    // it: the FIPS 180-2 test vectors, lower-case hex, 64 digits.
    #[test]
    fn sha256_hex_gives_the_standard_digests() {
        assert_eq!(sha256_hex(b""), "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
        assert_eq!(sha256_hex(b"abc"), "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
        assert_eq!(
            sha256_hex(b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq"),
            "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1"
        );
    }

    #[test]
    fn a_devices_newest_message_is_kept_only_while_somebody_listens_to_it() {
        let mut listened = cfgt::row(1, 10, "farm/plc", 1);
        listened.listen_until = Some(now() + Duration::seconds(10));
        let other = cfgt::row(1, 11, "farm/other", 2);
        let c = build(cfgt::contract(), vec![listened, other]).unwrap();
        let at = |s: i64| now() + Duration::seconds(s);
        let one = |topic: &str, payload: &[u8], at: Ts, retained: bool| Msg {
            topic: topic.into(),
            payload: payload.to_vec(),
            retained,
            ..msg(serde_json::json!(null), at)
        };
        let long = vec![b'x'; DEAD_PAYLOAD_MAX + 1];
        let kept = |msgs: &[Msg]| process(&c, &HashMap::new(), &mut DeadLimiter::new(10), msgs).heard;
        // the newest of the batch, whatever became of it: this one is no JSON; never another device's
        let first = one("farm/plc", b"{\"v1\": 1}", at(0), false);
        let msgs = [first.clone(), one("farm/plc", &long, at(1), false), one("farm/other", b"{}", at(2), false)];
        let want =
            Heard { device_id: dev(), payload: vec![b'x'; DEAD_PAYLOAD_MAX], payload_len: 4097, received_at: at(1) };
        assert_eq!(kept(&msgs), [want]);
        // not the broker's stored copy (nobody says how old it is), and nothing once the time is over
        assert_eq!(kept(&[first, one("farm/plc", b"{}", at(1), true)])[0].received_at, at(0));
        assert_eq!(kept(&[one("farm/plc", b"{}", at(10), false)]), []);
    }

    #[test]
    fn values_of_a_simulated_device_are_flagged_simulated() {
        let mut r = cfgt::row(1, 10, "farm/plc", 1);
        r.is_simulated = true;
        let c = build(cfgt::contract(), vec![r]).unwrap();
        let m = msg(serde_json::json!({"ts": iso(now()), "v1": 1.0}), now());
        let out = process(&c, &HashMap::new(), &mut DeadLimiter::new(10), &[m]);
        assert_eq!(out.readings[0].row.quality, crate::quality::SIMULATED);
        // a simulated value is bad: never the latest good value
        assert_eq!(out.states[&1].last_value, None);
    }

    #[test]
    fn a_message_becomes_calibrated_judged_rows_state_and_device_counters() {
        let m = msg(serde_json::json!({"ts": iso(now()), "seq": 5, "v1": 10.0, "v2": 3.0}), now());
        let out = process(&cfg(), &HashMap::new(), &mut DeadLimiter::new(10), &[m]);
        assert_eq!(out.readings.len(), 2);
        let r1 = out.readings.iter().find(|r| r.channel_no == 1).unwrap();
        assert_eq!((r1.row.ts, r1.row.value, r1.row.quality, r1.row.n), (now(), 21.0, 0, 1));
        let r2 = out.readings.iter().find(|r| r.channel_no == 2).unwrap();
        assert_eq!(r2.row.quality, MAINTENANCE);
        assert_eq!(out.states[&1].anchor_value, Some(21.0));
        assert_eq!(out.states[&1].last_seen_at, Some(now()));
        // a maintenance value is bad: seen, but not the latest good value
        assert_eq!(out.states[&2].last_value, None);
        let d = &out.devices[&dev()];
        assert_eq!(
            d,
            &DeviceDelta { last_message_at: Some(now()), last_seq: Some(5), accepted: 1, late: 0, dead: 0, ignored: 0 }
        );
        assert!(out.dead.is_empty());
    }

    #[test]
    fn out_of_range_after_calibration_is_stored_flagged() {
        // range -5..40; raw 20 -> 41
        let m = msg(serde_json::json!({"ts": iso(now()), "v1": 20.0}), now());
        let out = process(&cfg(), &HashMap::new(), &mut DeadLimiter::new(10), &[m]);
        assert_eq!(out.readings[0].row.quality, OUT_OF_RANGE);
        assert_eq!(out.readings[0].row.value, 41.0);
    }

    #[test]
    fn too_old_is_measured_by_the_late_limit() {
        // 61 days: one day beyond the 60-day late limit
        let old = msg(serde_json::json!({"ts": iso(now() - Duration::days(61)), "v1": 1.0}), now());
        let edge = msg(serde_json::json!({"ts": iso(now() - Duration::days(60)), "v1": 1.0}), now());
        let out = process(&cfg(), &HashMap::new(), &mut DeadLimiter::new(10), &[old, edge]);
        assert_eq!(out.dead.iter().map(|d| d.reason).collect::<Vec<_>>(), vec![DeadReason::TooOld]);
        assert_eq!(out.readings.len(), 1);
        assert_eq!(out.readings[0].row.ts, now() - Duration::days(60));
    }

    #[test]
    fn the_time_rule_flags_and_refuses() {
        let ahead = msg(serde_json::json!({"ts": iso(now() + Duration::minutes(10)), "v1": 1.0}), now());
        let old = msg(serde_json::json!({"ts": iso(now() - Duration::days(800)), "v1": 1.0}), now());
        let out = process(&cfg(), &HashMap::new(), &mut DeadLimiter::new(10), &[ahead, old]);
        assert_eq!(out.readings.len(), 1);
        assert_eq!((out.readings[0].row.ts, out.readings[0].row.quality), (now(), CLOCK_SUSPECT));
        assert_eq!(out.dead.len(), 1);
        assert_eq!(out.dead[0].reason, DeadReason::TooOld);
        assert_eq!(out.dead[0].device_id, Some(dev()));
        assert_eq!(out.devices[&dev()].dead, 1);
        assert_eq!(out.devices[&dev()].accepted, 1);
    }

    #[test]
    fn no_time_path_gives_receive_time() {
        let mut r = cfgt::row(1, 10, "farm/plc", 1);
        r.time_path = String::new();
        let c = build(cfgt::contract(), vec![r]).unwrap();
        let m = msg(serde_json::json!({"v1": 1.0}), now() + Duration::nanoseconds(1_234_567));
        let out = process(&c, &HashMap::new(), &mut DeadLimiter::new(10), &[m]);
        assert_eq!(out.readings[0].row.quality, RECEIVE_TIME);
        assert_eq!(out.readings[0].row.ts, now() + Duration::microseconds(1234));
    }

    /// One device without a time path, one channel, reduction all.
    fn undated() -> Config {
        let mut r = cfgt::row(1, 10, "farm/plc", 1);
        r.time_path = String::new();
        (r.reduction, r.deadband) = ("all".into(), 0.0);
        build(cfgt::contract(), vec![r]).unwrap()
    }

    /// What the database would hold: the first row of a key stays, a second one is dropped.
    fn stored(outs: &[Output]) -> Vec<f64> {
        let mut rows = BTreeMap::new();
        for r in outs.iter().flat_map(|o| &o.readings) {
            rows.entry((r.channel_no, r.row.ts)).or_insert(r.row.value);
        }
        rows.into_values().collect()
    }

    // ING-V1: a backlog comes off the broker faster than a microsecond a message, so two messages were read at one
    // instant, and the second was taken for a duplicate of the first: no row, no dead letter, acknowledged.
    #[test]
    fn messages_without_a_device_time_read_in_the_same_microsecond_are_each_a_reading() {
        let msgs: Vec<Msg> = (0..5).map(|i| msg(serde_json::json!({"v1": i}), now())).collect();
        let out = process(&undated(), &HashMap::new(), &mut DeadLimiter::new(10), &msgs);
        assert_eq!(stored(std::slice::from_ref(&out)), vec![0.0, 1.0, 2.0, 3.0, 4.0]);
        assert_eq!(out.readings.iter().map(|r| r.row.quality).collect::<Vec<_>>(), vec![RECEIVE_TIME; 5]);
        assert_eq!(out.readings[4].row.ts, now() + Duration::microseconds(4), "a microsecond apart, in their order");
        assert_eq!((out.devices[&dev()].accepted, out.devices[&dev()].ignored), (5, 0));
        assert_eq!(out.states[&1].last_value, Some(4.0));
    }

    #[test]
    fn messages_of_a_clock_far_ahead_read_in_the_same_microsecond_are_each_a_reading() {
        let ahead = iso(now() + Duration::days(3650));
        let msgs: Vec<Msg> = (0..3).map(|i| msg(serde_json::json!({"ts": ahead, "v1": i, "v2": i}), now())).collect();
        let out = process(&cfg(), &HashMap::new(), &mut DeadLimiter::new(10), &msgs);
        let all: Vec<f64> = out.readings.iter().filter(|r| r.channel_no == 2).map(|r| r.row.value).collect();
        assert_eq!(all, vec![0.0, 1.0, 2.0]);
        assert_eq!(out.devices[&dev()].ignored, 0);
    }

    #[test]
    fn suppressed_messages_read_in_the_same_microsecond_are_each_counted_in_the_run() {
        let mut r = cfgt::row(1, 10, "farm/plc", 1);
        r.time_path = String::new();
        let c = build(cfgt::contract(), vec![r]).unwrap();
        let msgs: Vec<Msg> = (0..4).map(|_| msg(serde_json::json!({"v1": 7.0}), now())).collect();
        let out = process(&c, &HashMap::new(), &mut DeadLimiter::new(10), &msgs);
        assert_eq!((out.readings.len(), out.states[&1].run_n), (1, 3));
    }

    // Behind the channel's newest time (the server's clock was set back, or the device's own times ran up to the skew
    // ahead) they take the late path, where a second row of one microsecond would be refused by the key: also across
    // two batches, the first of which is committed.
    #[test]
    fn late_messages_read_in_the_same_microsecond_are_each_a_reading_across_batches_too() {
        let c = undated();
        let first = process(
            &c,
            &HashMap::new(),
            &mut DeadLimiter::new(10),
            &[msg(serde_json::json!({"v1": 9.0}), now() + Duration::minutes(10))],
        );
        let at = |v: f64| msg(serde_json::json!({"v1": v}), now());
        let a =
            process(&c, &first.states.clone().into_iter().collect(), &mut DeadLimiter::new(10), &[at(1.0), at(2.0)]);
        let b = process(&c, &a.states.clone().into_iter().collect(), &mut DeadLimiter::new(10), &[at(3.0), at(4.0)]);
        assert!(a.readings.iter().chain(&b.readings).all(|r| r.row.quality == RECEIVE_TIME | LATE));
        assert_eq!(stored(&[first, a, b]), vec![1.0, 2.0, 3.0, 4.0, 9.0]);
    }

    fn copy(body: serde_json::Value, at: Ts) -> Msg {
        Msg { retained: true, ..msg(body, at) }
    }

    /// The states after `outs`, as the next batch reads them.
    fn committed(out: &Output) -> HashMap<i32, State> {
        out.states.clone().into_iter().collect()
    }

    // ING-1: at every reconnect the broker sends its stored copy of a retained message again. Without a time of its own
    // it read as a new measurement of a probe that may be dead for weeks.
    #[test]
    fn a_retained_copy_of_the_newest_value_writes_nothing_and_is_counted_ignored() {
        for (c, body) in [
            (undated(), serde_json::json!({"v1": 7.0})),
            (cfg(), serde_json::json!({"ts": iso(now() + Duration::days(3650)), "v1": 7.0, "v2": 7.0})),
        ] {
            let live = process(&c, &HashMap::new(), &mut DeadLimiter::new(10), &[msg(body.clone(), now())]);
            let later = now() + Duration::hours(3);
            let again = process(&c, &committed(&live), &mut DeadLimiter::new(10), &[copy(body, later)]);
            assert!(again.readings.is_empty() && again.dead.is_empty(), "{:?}", again.dead);
            assert!(again.states.is_empty(), "nothing of the channel moves: not the value, not its freshness");
            assert_eq!(again.devices[&dev()], DeviceDelta { ignored: 1, ..DeviceDelta::default() });
        }
    }

    #[test]
    fn a_retained_copy_of_the_newest_value_is_known_when_that_was_suppressed_or_bad() {
        let mut r = cfgt::row(1, 10, "farm/plc", 1);
        r.time_path = String::new();
        let c = build(cfgt::contract(), vec![r]).unwrap();
        for newest in [7.001, 99.0] {
            let v = |x: f64| serde_json::json!({"v1": x});
            let sent = [msg(v(7.0), now()), msg(v(newest), now() + Duration::seconds(5))];
            let live = process(&c, &HashMap::new(), &mut DeadLimiter::new(10), &sent);
            let at = now() + Duration::hours(3);
            let again = process(&c, &committed(&live), &mut DeadLimiter::new(10), &[copy(v(newest), at)]);
            assert_eq!((again.readings.len(), again.dead.len(), again.devices[&dev()].ignored), (0, 0, 1), "{newest}");
        }
    }

    // ING-6: what waited at the broker comes at the reconnect as if it were sent now. It is stored as ever, and says
    // nothing about the channel being alive; a device's own time says how old a reading is, whatever it waited.
    #[test]
    fn a_message_that_waited_is_stored_and_does_not_make_its_channel_look_alive() {
        let later = now() + Duration::hours(3);
        let waited = |body| Msg { waited: true, ..msg(body, later) };
        let v = |x: f64| serde_json::json!({"v1": x});
        let live = process(&undated(), &HashMap::new(), &mut DeadLimiter::new(10), &[msg(v(7.0), now())]);
        let out = process(&undated(), &committed(&live), &mut DeadLimiter::new(10), &[waited(v(8.0)), waited(v(9.0))]);
        assert_eq!(stored(std::slice::from_ref(&out)), vec![8.0, 9.0]);
        let st = &out.states[&1];
        assert_eq!((st.last_value, st.last_value_ts), (Some(9.0), Some(later + Duration::microseconds(1))));
        assert_eq!(st.last_good_at, live.states[&1].last_good_at, "the last one known to be new");
        let first = process(&undated(), &HashMap::new(), &mut DeadLimiter::new(10), &[waited(v(8.0))]);
        assert_eq!(first.states[&1].last_good_at, None);
        let next = process(&undated(), &committed(&out), &mut DeadLimiter::new(10), &[msg(v(9.5), later)]);
        assert!(next.states[&1].last_good_at >= Some(later), "the first live one is good now");
        let dated = serde_json::json!({"ts": iso(now()), "v1": 8.0});
        let out = process(&cfg(), &HashMap::new(), &mut DeadLimiter::new(10), &[waited(dated)]);
        assert_eq!((out.states[&1].last_good_at, out.states[&1].last_value_ts), (Some(later), Some(now())));
    }

    // The broker's stored copy is the only one of a QoS 0 message published while the ingest was off, and of any when
    // the session is new: its value is kept where a person sees it, without a place on the time axis nobody knows.
    #[test]
    fn a_retained_copy_of_another_value_is_a_dead_letter_beyond_the_cap_and_never_a_reading() {
        let live = process(
            &undated(),
            &HashMap::new(),
            &mut DeadLimiter::new(1),
            &[msg(serde_json::json!({"v1": 7.0}), now())],
        );
        let at = now() + Duration::hours(3);
        for states in [committed(&live), HashMap::new()] {
            let mut full = DeadLimiter::new(0);
            let out = process(&undated(), &states, &mut full, &[copy(serde_json::json!({"v1": 5.2}), at)]);
            assert!(out.readings.is_empty() && out.states.is_empty());
            let [d] = out.dead.as_slice() else { panic!("{:?}", out.dead) };
            assert_eq!((d.reason, d.payload.as_slice(), d.count), (DeadReason::MissingTime, &b"{\"v1\":5.2}"[..], 1));
            assert_eq!((d.payload_sha256.len(), d.device_id), (64, Some(dev())), "a row of its own, however many came");
            assert_eq!(out.devices[&dev()], DeviceDelta { dead: 1, ..DeviceDelta::default() });
        }
    }

    // With a time of the device's own the copy is what it always was: a duplicate, a late row or a newer reading.
    #[test]
    fn a_retained_copy_with_a_device_time_is_judged_by_that_time() {
        let at = |m: i64| iso(now() + Duration::minutes(m));
        let live = process(
            &cfg(),
            &HashMap::new(),
            &mut DeadLimiter::new(10),
            &[msg(serde_json::json!({"ts": at(0), "v1": 7.0}), now())],
        );
        let run = |m: i64, v: f64| {
            let body = serde_json::json!({"ts": at(m), "v1": v});
            let received = now() + Duration::hours(3);
            process(&cfg(), &committed(&live), &mut DeadLimiter::new(10), &[copy(body, received)])
        };
        let (same, older, newer) = (run(0, 7.0), run(-5, 6.0), run(5, 8.0));
        assert_eq!((same.readings.len(), same.devices[&dev()].ignored), (0, 1));
        assert_eq!((older.readings[0].row.value, older.readings[0].row.quality & LATE), (13.0, LATE));
        assert_eq!((newer.readings[0].row.value, newer.states[&1].last_value), (17.0, Some(17.0)));
        assert!([same, older, newer].iter().all(|o| o.devices[&dev()].last_message_at.is_none() && o.dead.is_empty()));
    }

    #[test]
    fn unrouted_and_undecodable_messages_are_dead_letters_with_hash_and_capped_payload() {
        let big = vec![b'x'; 5000];
        let m1 = Msg {
            connection_id: conn(),
            topic: "nobody/here".into(),
            payload: big.clone(),
            received_at: now(),
            retained: false,
            waited: false,
        };
        let m2 = Msg {
            connection_id: conn(),
            topic: "farm/plc".into(),
            payload: b"{oops".to_vec(),
            received_at: now(),
            retained: false,
            waited: false,
        };
        let out = process(&cfg(), &HashMap::new(), &mut DeadLimiter::new(10), &[m1, m2]);
        assert!(out.readings.is_empty());
        let nr = out.dead.iter().find(|d| d.reason == DeadReason::NoRoute).unwrap();
        assert_eq!((nr.device_id, nr.payload.len(), nr.payload_len), (None, DEAD_PAYLOAD_MAX, 5000));
        assert_eq!(nr.payload_sha256, sha256_hex(&big));
        assert_eq!(nr.payload_sha256.len(), 64);
        let nj = out.dead.iter().find(|d| d.reason == DeadReason::NotJson).unwrap();
        assert_eq!(nj.device_id, Some(dev()));
        assert_eq!(out.devices[&dev()].dead, 1);
        assert_eq!(out.devices[&dev()].accepted, 0);
    }

    #[test]
    fn a_dead_letter_topic_is_cut_to_the_column_width() {
        // MQTT topics may be 65535 bytes; the column holds 255 characters: a longer one would refuse the batch
        let long: String = "ø".repeat(300);
        let m = Msg {
            connection_id: conn(),
            topic: long,
            payload: b"{}".to_vec(),
            received_at: now(),
            retained: false,
            waited: false,
        };
        let out = process(&cfg(), &HashMap::new(), &mut DeadLimiter::new(10), &[m]);
        assert_eq!(out.dead[0].topic.chars().count(), 255);
        assert_eq!(out.dead[0].reason, DeadReason::NoRoute);
    }

    #[test]
    fn the_same_dead_message_twice_in_a_batch_is_one_row_counted_twice() {
        let m = Msg {
            connection_id: conn(),
            topic: "farm/plc".into(),
            payload: b"garbage".to_vec(),
            received_at: now(),
            retained: false,
            waited: false,
        };
        let mut m2 = m.clone();
        m2.received_at = now() + Duration::seconds(1);
        let out = process(&cfg(), &HashMap::new(), &mut DeadLimiter::new(10), &[m, m2]);
        assert_eq!(out.dead.len(), 1);
        assert_eq!(
            (out.dead[0].count, out.dead[0].first_at, out.dead[0].last_at),
            (2, now(), now() + Duration::seconds(1))
        );
    }

    #[test]
    fn a_flood_of_distinct_garbage_folds_into_the_overflow_row_per_hour() {
        let msgs: Vec<Msg> = (0..25)
            .map(|i| Msg {
                connection_id: conn(),
                topic: "farm/plc".into(),
                payload: format!("junk {i}").into_bytes(),
                received_at: now(),
                retained: false,
                waited: false,
            })
            .collect();
        let mut lim = DeadLimiter::new(10);
        let out = process(&cfg(), &HashMap::new(), &mut lim, &msgs);
        assert_eq!(out.dead.len(), 11);
        let over = out.dead.iter().find(|d| d.payload_sha256 == OVERFLOW).unwrap();
        assert_eq!((over.count, over.payload.len(), over.reason), (15, 0, DeadReason::NotJson));
        // a key already seen this hour keeps its row
        let again = process(&cfg(), &HashMap::new(), &mut lim, &msgs[..1]);
        assert_eq!(again.dead[0].payload_sha256, sha256_hex(b"junk 0"));
        // the next hour starts a new allowance
        let mut next = msgs[20].clone();
        next.received_at = now() + Duration::hours(1);
        let later = process(&cfg(), &HashMap::new(), &mut lim, &[next]);
        assert_eq!(later.dead[0].payload_sha256, sha256_hex(b"junk 20"));
    }

    #[test]
    fn a_message_refused_as_too_old_is_kept_whole_and_never_folds_into_the_overflow() {
        // A gateway replaying a backlog older than the late limit: big batches (past 4096 bytes) and more than the hour's
        // allowance of distinct ones. Each holds readings, so each keeps its own row and its whole message (owner's rule:
        // no reading is ever lost), and the other reasons keep their cap beside them.
        let old = now() - Duration::days(61);
        let msgs: Vec<Msg> = (0..25)
            .map(|i| {
                let pad = "x".repeat(6000);
                msg(serde_json::json!({"ts": iso(old + Duration::seconds(i)), "v1": 1.0, "pad": pad}), now())
            })
            .collect();
        let junk: Vec<Msg> = (0..25)
            .map(|i| Msg {
                connection_id: conn(),
                topic: "farm/plc".into(),
                payload: format!("junk {i}").into_bytes(),
                received_at: now(),
                retained: false,
                waited: false,
            })
            .collect();
        let mut lim = DeadLimiter::new(10);
        let out = process(&cfg(), &HashMap::new(), &mut lim, &[msgs.clone(), junk].concat());
        let too_old: Vec<_> = out.dead.iter().filter(|d| d.reason == DeadReason::TooOld).collect();
        assert_eq!(too_old.len(), 25);
        for d in &too_old {
            assert!(d.payload.len() > DEAD_PAYLOAD_MAX);
            assert_ne!(d.payload_sha256, OVERFLOW);
            assert_eq!(d.payload.len(), usize::try_from(d.payload_len).unwrap());
            assert_eq!(d.payload_sha256, sha256_hex(&d.payload));
        }
        let mut kept: Vec<Vec<u8>> = too_old.iter().map(|d| d.payload.clone()).collect();
        let mut sent: Vec<Vec<u8>> = msgs.iter().map(|m| m.payload.clone()).collect();
        kept.sort();
        sent.sort();
        assert_eq!(kept, sent);
        // the other dead letters still fold at the cap: 10 of their own, the rest on the overflow row
        let over = out.dead.iter().find(|d| d.payload_sha256 == OVERFLOW).unwrap();
        assert_eq!((over.reason, over.count), (DeadReason::NotJson, 15));
        assert!(holds_readings(DeadReason::TooOld));
        assert!(!holds_readings(DeadReason::NotJson));
    }

    #[test]
    fn the_batch_works_on_a_copy_of_the_committed_state() {
        let mut committed = HashMap::new();
        let m = msg(serde_json::json!({"ts": iso(now()), "v1": 10.0}), now());
        let out = process(&cfg(), &committed, &mut DeadLimiter::new(10), &[m.clone()]);
        assert!(committed.is_empty());
        committed.extend(out.states);
        // redelivered at the newest time: a duplicate, no row, counted as ignored
        let out2 = process(&cfg(), &committed, &mut DeadLimiter::new(10), &[m.clone()]);
        assert!(out2.readings.is_empty());
        assert_eq!((out2.devices[&dev()].late, out2.devices[&dev()].ignored), (0, 1));
        // an older time takes the late path
        let mut older = m;
        older.payload =
            serde_json::to_vec(&serde_json::json!({"ts": iso(now() - Duration::seconds(5)), "v1": 3.0})).unwrap();
        let out3 = process(&cfg(), &committed, &mut DeadLimiter::new(10), &[older]);
        assert_eq!(out3.readings[0].row.quality, LATE);
        assert_eq!(out3.devices[&dev()].late, 1);
        assert_eq!(out2.devices[&dev()].accepted, 1);
    }

    #[test]
    fn suppressed_samples_carry_into_the_closing_row_across_messages_of_one_batch() {
        let msgs: Vec<Msg> = (0..=6)
            .map(|i| {
                let t = now() + Duration::seconds(i * 10);
                msg(serde_json::json!({"ts": iso(t), "v1": 10.0}), t)
            })
            .collect();
        let out = process(&cfg(), &HashMap::new(), &mut DeadLimiter::new(10), &msgs);
        let rows: Vec<&Row> = out.readings.iter().filter(|r| r.channel_no == 1).map(|r| &r.row).collect();
        assert_eq!(rows.len(), 2);
        assert_eq!((rows[1].n, rows[1].quality), (6, HEARTBEAT));
        assert_eq!(out.states[&1].run_n, 0);
        assert_eq!(out.devices[&dev()].accepted, 7);
    }

    #[test]
    fn a_calibration_that_overflows_is_a_bad_value() {
        let mut r = cfgt::row(1, 10, "farm/plc", 1);
        r.a = 1e300;
        let c = build(cfgt::contract(), vec![r]).unwrap();
        let m = msg(serde_json::json!({"ts": iso(now()), "v1": 1e300}), now());
        let out = process(&c, &HashMap::new(), &mut DeadLimiter::new(10), &[m]);
        assert!(out.readings.is_empty());
        assert_eq!(out.dead[0].reason, DeadReason::BadValue);
    }
}
