# sensors-ingest

The MQTT ingest of the Sensors subsystem (plan: sensors/PLAN.md decisions 1-12; contract: sensors/CONTRACT.md). It
listens to the broker only (no edge software), decodes each device's messages with its payload format, stores device
time, calibrates, reduces (deadband plus heartbeat with run statistics) and writes to TimescaleDB. Django owns every
table, view and page; this service reads the view `sensors_ingest_config` and writes the readings and the runtime
tables as the role `sensors_ingest`. It refuses to write as anything else: on every connection it asks what it is
(`db::refused_role`), and a superuser or an owner of the schema's tables is refused with the reason in the log, so a DSN
that names the wrong role never writes (the data-layering audit, L-14).

## The guarantees, and where each is tested

| Rule | Where | Test |
|---|---|---|
| A message is acknowledged (PUBACK) only after the transaction holding its rows, states and dead letters is committed, in delivery order | `service.rs` `flush`/`applied` | tests/service.rs `messages_are_acknowledged_only_after...`; e2e crash drill (failpoint after COMMIT) |
| A database failure acknowledges nothing; the MQTT sessions restart when the database is back, so the broker redelivers in order | `service.rs` `fail`, `supervisor.rs` | tests/service.rs `a_database_failure...`; e2e "database sessions killed" |
| Redelivery and duplicates store nothing twice: key `(channel_no, ts)`, the same instant again is a duplicate (no row), an older time a LATE row. Only a device's own time says that two messages are one | `reduce.rs`, `db.rs` | reduce property `redelivered_batch...`; tests/db.rs; e2e duplicates and crash drill |
| Without a device time (flags 2 and 4) two messages are always two readings: several of a backlog are read in one microsecond, so each is dated a microsecond after the one before (ING-V1: they were taken for duplicates, up to a third of a burst lost). The price: a message that comes again after its COMMIT (a crash before the PUBACK) is stored again, at its new arrival | `reduce.rs` `State::arrival` | pipeline tests `..._read_in_the_same_microsecond_...`; tests/live.rs `a_burst_of_messages_without_a_device_time_loses_none`, on an optimised build (`[profile.test]`) |
| The broker's stored copy of a retained message (RETAIN set: sent at every subscription, so at every reconnect) is no new measurement when it has no usable time of its own (flags 2 and 4): the value the channel took last is counted `ignored`, any other is a dead letter `missing_time` with a row of its own (it may be the only copy: a QoS 0 message published while the ingest was off, any message at a new session). No row, no state, and no retained copy moves the device's `last_message_at`. With a usable device time it is judged by that time, as any message (ING-1) | `pipeline.rs` `process`, `reduce.rs` `State::newest` | pipeline tests `a_retained_copy_...`; tests/live.rs `a_retained_message_is_one_reading_and_its_only_copy_is_not_lost` |
| What waited at the broker while the ingest was away (off, the network or the database down) is stored as ever, but without a usable device time it is no proof that its channel is alive: `last_good_at` stays at the last value known to be new, so a probe that stopped in the outage does not read as fresh (ING-6). A resumed session is behind until its backlog is read: the reader sends an UNSUBSCRIBE of a filter nobody uses (`mqtt::MARKER`), before the SUBSCRIBE and again after acknowledgements, and the backlog is over at the UNSUBACK at which fewer messages (and bytes) were in flight at the broker than its window held before. MQTT 3.1.1 marks no queued message, and the SUBACK comes before the part of a backlog beyond the window. A broker that answers an UNSUBSCRIBE before the messages it had to send first would end it early | `mqtt.rs` `Backlog`, `reduce.rs` | mqtt tests of `Backlog`; tests/live.rs `a_backlog_does_not_make_a_silent_probe_look_alive` (25,000 over a window of 20,000, a steady stream, a retained message), `what_waited_out_a_database_outage_does_not_look_new` |
| A subscription the broker refuses, or grants at QoS 0 only, is an ERROR in the log with its topic (the SUBACK is the only place it is said; no page shows it yet) | `mqtt.rs` `Topics` | mqtt test `a_refused_subscription_is_said_with_its_topic` |
| Device time is stored; no time path: receive time (flag 2); clock ahead beyond `future_skew_s`: receive time (flag 4); older than `late_limit_days`: dead letter `too_old` | `timerule.rs` | timerule unit and property tests; e2e late and skew switches |
| One timestamp type, UTC, no local time zone: a device's ISO 8601 time needs its offset (RFC 3339, second 60 is the next second), epoch s/ms is a time only in -262143..262142, everything is cut to microseconds; `/decode`'s `received_at` is read in the relaxed RFC 3339 form; times are written back as RFC 3339 with `Z`. On the `time` crate since chrono became unmaintained (RUSTSEC-2026-0543), with chrono's behaviour kept | `ts.rs`, `decode.rs` | `time_pins.rs` (written on chrono, unchanged on `time`); ts unit and property tests; tests/db.rs `timestamps_round_trip...` |
| A device whose payload format no longer fits its channels keeps its topic: its messages are dead letters `no_channel_match`, never unheard (the pages refuse such a change and name the channels) | `config.rs` `build` | config.rs `unknown_values_are_rejected_not_guessed`; tests/live.rs `a_device_whose_format_does_not_fit_its_channels_keeps_its_topic` |
| Nothing is dropped silently: undecodable, unmatched or refused content becomes a dead letter (sha256, first 4 KiB, full length, count); a flood folds into one `overflow` row per topic and reason after 1000 new keys per connection and hour; readings are never capped. A message refused as too old (`too_old`, older than the contract's late limit) holds readings: it is kept whole (up to 64 KiB) on its own row, never folded, never pruned (`pipeline::holds_readings`), written in byte-bounded statements (`db::DEAD_STATEMENT_BYTES`) | `pipeline.rs` | pipeline tests; tests/db.rs flood; e2e garbage; bench poison |
| A message the database refuses (an unforeseen rule) is isolated, dead-lettered `bad_value` and acknowledged, so it can never block the stream | `service.rs` `isolate` | tests/service.rs `a_message_that_breaks_its_batch...` |
| Statistics are exact: rollup sums over clean rows plus the open run equal the unreduced stream; a sample is counted at a row less than two heartbeats after it | `reduce.rs` | property `oracle`; tests/db.rs `statistics_oracle_through_the_database` |
| Bounded memory under backpressure, and the sessions kept while it lasts: the queue between readers and writer holds at most 40000 messages (`INGEST_QUEUE`) and 64 MiB of payload (`INGEST_QUEUE_BYTES`). A reader keeps polling its broker connection whatever the queue does, so PINGREQ and the PUBACKs of committed batches keep leaving (a reader that stopped polling for 1.5 x keepalive was dropped by the broker, and rumqttc threw the queued PUBACKs away: the batch came again, in a loop while each commit took that long; REVIEW-impl-4 I1). A QoS 1 message finding no place or no room is parked on its reader, unacknowledged, and moved to the queue in arrival order by one mover per reader that is never rebuilt, so the room it gathers stays its own (REVIEW-impl-5 I5-5): no QoS 1 message is lost, none acknowledged before its commit. A QoS 0 message finding no place, no room or parked messages before it is dropped and counted (`qos0_dropped`; QoS 0 is never redelivered). A reader waits for the queue without polling only over 20000 parked messages or 64 MiB + one packet (`mqtt::PARK_MESSAGES`, `PARK_BYTES`), at least the bundled broker's whole session window (20000 messages and 64 MiB per session, `max_inflight_bytes`; a test holds the window at most the bound), so with it a reader stops polling only after the broker discarded a session while messages were parked (those are kept and the new session's window comes behind them; REVIEW-impl-6 I6-4); an external broker with a larger window can pass it too. A reader over the bound logs it and counts it once an episode, until its parked list is empty again (`park_full` on `/healthz`). A payload is held once, at its own length: the reader moves the topic out of the PUBLISH, copies the payload to its own length and drops the PUBLISH, and an acknowledgement keeps only the packet id (a kept PUBLISH held every payload twice and pinned rumqttc's read buffer, REVIEW-impl-5 I5-1; a payload taken over as the read buffer's last slice kept the whole buffer, 64 KiB and more for a payload of a few hundred bytes, REVIEW-impl-6 I6-1). A batch closes at 20000 messages or 32 MiB of payload (`INGEST_BATCH_BYTES`) and holds about three copies of its payload while it is written; each MQTT client holds at most the packets it read at once (rumqttc reads up to 10, each at most 300 KiB: about 3 MiB). Each message also costs about 250 bytes beside its payload (envelope, a short topic, acknowledgement, the parked list's index; the topic is counted in none of the bounds, so long device topics on small payloads add their own length per message to these figures): about 10 MiB at a full queue, 5 MiB in a batch, 6 MiB in a full parked list. So the ingest holds at most about 74 MiB (queue) + 101 MiB (batch) + 73 MiB per connection (parked list and read buffer), worked out from those bounds, not measured: under `INGEST_MEMORY` (1 GiB) up to eleven connections. The bundled broker's window is per session, so with several connections their windows add up in the parked lists, not in the queue. An external broker's own queue and what it drops are its own settings | `mqtt.rs` `Parked`, `read_loop`, `envelope`, `service.rs` `Room` | mqtt unit tests (parked in order, never overtaken, room and place, QoS 0 dropped, the room gathered for the oldest parked message stays its own, the bound against mosquitto.conf, an envelope never keeps the frame its payload was read from, nor a whole read buffer when its payload was its last slice); live test `a_reader_waiting_for_room_keeps_its_session...` (keepalive 5 s, no room for 20 s: one CONNACK, the committed PUBACK delivered, nothing redelivered on a resumed session); service unit test (room given back); spike S0e |
| Acknowledgements per broker connection: the writer asks a committed message's reader to acknowledge it (`mqtt::Ctl`), and the reader sends the PUBACK, between polls, only if the message came on its current connection. A message of an earlier connection is never acknowledged on a later one (`stale_acks` on `/healthz`): a resumed session resends it and it is acknowledged then; a parked one is not parked twice, the resent copy gives it its acknowledgement; a resend is recognised by its DUP flag, so a new message that happens to repeat a parked one's packet id, topic and payload (a broker restored from an older snapshot numbers from there again) is written as its own (REVIEW-impl-6 I6-2); a new session (the broker discarded the old) numbers its messages from 1 again, so the parked ones are kept without acknowledgements and an old acknowledgement could have freed some other, uncommitted message (REVIEW-impl-5 I5-2, I5-3; REVIEW-impl-4 I7). Those kept messages' only copy is the ingest's: each is counted from then until its batch is committed (`service::Kept`; `stripped` on `/healthz`), wherever it is meanwhile (parked, queued, in a batch), and a clean stop waits up to 10 s for them to be written (`supervisor::KEPT_WAIT`); a hard stop, a database failure, a restart of that reader, a final batch not committed or the writer dropping one as stale loses them (REVIEW-impl-6 I6-3), and each one lost is counted (`kept_lost` on `/healthz`) and each loss said where it happens, with its count, as an ERROR (REVIEW-impl-7 I7-1, REVIEW-followups-1 F1-2; a database failure the heartbeat or the configuration poll meets while a batch waits for its deadline says that batch's too, `service::db_failed`: it was counted but not said, CI run 47412955885). The count is kept in the status rows (`sensors_ingest_status.kept_lost`, `kept_lost_at`, `kept_unwritten`; contract version 3), carried over restarts as `poison_total` is: a process that dies with kept messages waiting (OOM, SIGKILL, a panic: no destructor runs) has them counted lost at its next start from the last status (`db::status_counters`), and a clean stop counts those still parked lost in its last status. The figure the status says waiting is as old as the last commit or heartbeat (each commit writes it less the kept messages it stores, REVIEW-followups-2 F2-3); a session discarded while a slow commit runs reaches it after that commit, and a process killed in between loses that window's kept messages uncounted. The start counts only the last writer's rows (F2-2). The heartbeat fails while the total is above the last one a person acknowledged (sensors_kept_loss_acks, Django's own: the Sensors overview, `manage.py ack_kept_loss`), whatever restarted since and however long ago, says the ones waiting on a line of its own, and never advises a restart (REVIEW-followups-1 F1-1, REVIEW-followups-2 F2-1). The clean stop's DISCONNECT goes the same way, after every acknowledgement asked before it | `mqtt.rs` `Ctl`, `control`, `Parked::offer`, `Parked::session` | mqtt unit tests (a resend merged, a fresh message with the same id, topic and payload not, a new session strips and counts what it keeps, an earlier connection's acknowledgement not handed to rumqttc and the current one's handed, rumqttc dropping unsent PUBACKs on a connection error pinned); live tests `a_resumed_session_while_messages_are_parked...` (a takeover resumed while B and C are parked: each queued once, in order, the reader polling through three keepalives, nothing redelivered after) and `a_new_session_keeps_the_parked_messages...` (a clean takeover: B and C kept without acknowledgements; A's late acknowledgement does not free D, the new session's message with A's old packet id) |


| The newest message of a device is kept only while somebody listens to it (`listen_until` of the view), its first 4 KiB, after its batch is committed and acknowledged and without waiting for a row somebody holds: no reading waits for it; nothing is written for any other device | `pipeline.rs` `process`, `db.rs` `keep_heard`, `service.rs` `keep` | tests/service.rs `the_newest_message_is_kept...` |
| Another contract version is refused before anything else of it is read; a running ingest goes on with the configuration it has | `config.rs` `load`, `service.rs` `reload` | tests/service.rs `another_contract_is_refused...` |
| One writer: `pg_advisory_lock` held on the writing session; a second ingest stands by | `db.rs`, `service.rs` | tests/db.rs, tests/service.rs `a_second_ingest_stands_by...` |
| Clean stop on SIGTERM: readers stop queueing, the queue is committed and acknowledged, then DISCONNECT (session kept), every session at once. The whole stop has one deadline, `supervisor::STOP_BUDGET` (50 s), 10 s inside the container's `stop_grace_period` (60 s in both compose files; core/tests_deploy.py holds them together), so Docker's SIGKILL never lands in the final commit: the kept messages' wait takes at most 10 s of it (none when the writer is gone), the writer what is left less 5 s for the DISCONNECTs (REVIEW-impl-7 I7-2). Before, the parts added up to 80 s and more against a 60 s grace | `supervisor.rs` | tests/service.rs `shutdown...`; tests/live.rs; e2e SIGTERM (0 redelivered rows); supervisor unit tests (the kept wait on a paused clock: none when nothing is kept, ends when they are written, gives up at its limit; the budget holds the wait and the DISCONNECTs) |
| Restart safety: the state row is all the reducer needs | `reduce.rs`, `db.rs` | property `resume_from_saved_state`; tests/service.rs `a_restarted_ingest...` |
| Configuration changes apply live: NOTIFY `sensors_config` plus a 30 s epoch poll; topics re-subscribed on the live session | `service.rs`, `supervisor.rs` | tests/service.rs `a_configuration_change...`; tests/live.rs |
| No runtime path unwraps or panics (clippy denies `unwrap`, `expect`, `panic`, indexing) | Cargo.toml `[lints]` | `cargo clippy -D warnings` |

## Running

- Compose (repository root): `docker compose --profile sensors up -d` starts `mosquitto`, `sensors-ingest` and the
  `node-red` field simulator. Files it needs under `.sensors/` are listed at the top of docker-compose.yml.
- Settings (environment; the table with their meaning is in src/env.rs). A value outside its range stops the start, and
  the log says which setting and which range; a name that begins with `INGEST_` and is none of these is a warning there.
  A farm sets one of them, the log's level (`INGEST_LOG` in farm.env): the others have the values they were measured with.

  | Setting | Default | Range |
  |---|---|---|
  | `INGEST_DB` | none, required | a libpq string WITHOUT password |
  | `INGEST_DB_PASSWORD_FILE` | `/run/secrets/sensors_ingest_db` | its first line is the password, never empty |
  | `INGEST_SECRETS_DIR` | `/run/secrets` | a folder |
  | `INGEST_MQTT_CA_FILE` | the image's CA bundle | a file |
  | `INGEST_HTTP` | `0.0.0.0:8080` | an address and port |
  | `INGEST_BATCH_MS` | 250 | 1 to 10000: a reading is on no page before its batch is stored |
  | `INGEST_BATCH_MAX` | 20000 | 1 to 200000 messages |
  | `INGEST_BATCH_BYTES` | 32 MiB | 1 MiB to 256 MiB |
  | `INGEST_QUEUE` | 40000 | 20000 (the broker's `max_inflight_messages`) to 400000 messages |
  | `INGEST_QUEUE_BYTES` | 64 MiB | 1 MiB to 4294967295 bytes |
  | `RUST_LOG` | `info` | `error`, `warn`, `info`, `debug`, `trace`; any other word is taken as `info`, and an error in the log says so |
- `GET /healthz` (container health check): 200 when the writer holds the lock, wrote to the database within 60 s, no
  reading has waited in memory for longer than its batch time and 60 s, and every broker connection is up. While
  readings wait longer than that no heartbeat is written either, so the pages and the alarm worker say that the ingest
  is down instead of taking its heartbeat for stored readings. The body has the counters (`waiting_s`: how long the
  oldest reading of the current batch has waited; `sessions`: new broker sessions since the start, of
  every reader it ran: a reconnect or a restart of the readers each adds one; `resumed`: those the broker resumed;
  `parked`, `park_full`, `stripped`: kept messages not written yet, `kept_lost`: kept messages lost since the start, `stale_acks`, `qos0_dropped`) and commit percentiles. `POST /decode` with
  `{format, channels, payload, received_at?}` returns what the ingest would decode, for a person at the container: no page asks it.
- The broker reloads `passwd`/`acl` within 5 s of `manage.py sensor_broker_sync` rewriting them
  (mosquitto/entrypoint.sh). A TLS listener for field devices goes in `mosquitto/conf.d/tls.conf`.

## Tests

- `tests/run.sh`: a fresh test database migrated by Django, a broker with the production configuration, then
  `cargo fmt --check`, `cargo test` (unit, property, database as role `sensors_ingest`, live MQTT; optimised, near the
  release's speed: Cargo.toml `[profile.test]`), `cargo clippy -D warnings`, `cargo deny check` (licences: permissive only, `rodbus` banned; advisories; sources) and THIRD_PARTY
  freshness. CI runs the same on every pull request (the root README, CI and dependency updates), on the toolchain
  pinned in `rust-toolchain.toml` (1.88.0, as the Dockerfile and `tests/run.sh`'s image). CI's deny checks yanked
  crates against a crates.io index fetched anew in every run; `tests/run.sh` reads the index kept in its `si-cargo`
  volume, which can miss a recent yank.
- `simulator/check.sh`: the Node-RED simulator's devices and switches; every run has its own containers, network and
  MQTT client id, so runs at the same time never disturb each other (`simulator/test_isolation.sh`).
- `simulator/farm-check.sh`: the farm flow on its own database with Django's demo sensors; per parameter code, values
  sent = samples stored or suppressed, rows stored for every code the demo made a channel of, nothing dead-lettered.
- `bench/run.sh throughput|drain|brokerkill|brokerkill-queued|poison|twoyears`: the S10 numbers in BENCH.md.
- `bench/multisource.sh [SECONDS] [N]`: N devices (500), each with its own connection, credential and topic, 1 msg/s,
  three payload formats, two brokers and two Connection rows, 50 devices out and back with a backlog; per device and
  per channel accounting, latency, CPU, memory, connections (BENCH.md).
- `e2e/run.sh`: Node-RED -> Mosquitto -> ingest image -> TimescaleDB with every switch, SIGTERM, SIGKILL, a crash right
  after a COMMIT, database sessions killed, broker restart and SIGKILL.
- Spikes S0e/S0f (rumqttc manual acks, Mosquitto `$7$` from hashlib): spikes/SPIKES.md.

## Field simulator (owner amendment A2)

`simulator/flows.json` is generated by `simulator/build-flows.js` (`docker run --rm -v "$PWD/simulator:/sim" -w /sim
node:22-bookworm-slim node build-flows.js`). Devices: `sim/plc-1/tags` (object of tags, ISO time +01:00),
`sim/o2-probe-1/data` (array of items, epoch ms), `sim/flow-meter-1/state` (ISO UTC). The editor (127.0.0.1:1880) has
one inject node per switch: outage start / end and replay, duplicates on / off, out of order, late messages, garbage,
clock skew ahead / behind / off. The broker login comes from `SIM_MQTT_USER` and the secret `sim_mqtt`, never the
flows.

## Licences

Every dependency and its licence: THIRD_PARTY (generated from Cargo.lock, checked by tests/run.sh). The gate:
deny.toml.

## Farm flow (owner scenario)

The tab "Farm" publishes for the water devices of the configuration view (the demo sensors `manage.py
sensors_demo_setup` makes for the tanks and systems of a database): `simulator/farm-config.sh DB FILE` writes the device
list (topics, payload formats, channels) from the view, the Node-RED container reads it at start
(`FARM_DEVICES_FILE`, compose mounts `.sensors/farm`). It behaves like real transmitters: its own MQTT connection and
credential (`SIM_FARM_USER`, default `demo-simulator`, secret file `sim_farm` from `sensors_demo_setup
--secret-file`), QoS 1, a persistent session, every device on its own timer with 15 % jitter, 40 messages per second in
total, each message carrying all the device's water values (8-9). Values come from a model, not a table: the day's
temperature curve, oxygen falling after feeding at 08, 12 and 16 and recovering, CO2 and turbidity rising with it, pH
following CO2, ammonia and nitrite peaks later, nitrate and phosphate rising through the week and alkalinity used up until the Monday
water exchange, saturation from oxygen and temperature. Switches: farm on, farm off.

To run it on a database: `manage.py sensors_demo_setup --confirm --secret-file <file>` (Django), copy that secret to
`.sensors/secrets/sim_farm` readable by uid 1000 (the Node-RED container user; the file Django writes is mode 600 and
the simulator says "cannot read" in its log otherwise), `manage.py sensor_broker_sync`, then
`sensors-ingest/simulator/farm-config.sh <database> .sensors/farm/farm-devices.json` and restart `node-red`.
