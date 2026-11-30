# Monitoring: nothing fails silently

A container's health check only changes a word in `docker compose ps`: nobody reads it at night. Each farm's server
therefore reports to a monitor **outside** the server, which alerts a person. `dc` is
`docker compose --env-file farm.env` in `deploy/`.

## What is watched, and by what

| What | Seen by | Turns red when |
|---|---|---|
| Every service of the stack | its health check (`deploy/compose.yml`) | a service stops, restarts in a loop, or answers wrong (web: the sign-in page; jobs: below; alarms: below; backup: below; ingest: no database write for 60 s or a broker connection down) |
| The scheduled jobs | `jobs.sh health` (the jobs service's health check; the heartbeat reads it too, so a failing job is named at once) | a job's last run failed, **by name** (`sensor_broker_sync`, `generate_tasks`, `close_probe_days`, `sensors_housekeeping`, `clearsessions`), with how (its exit, or its time limit `JOBS_TIMEOUT_SECONDS`, 300 s, up) and when; or the loop has not come round for `JOBS_STALE_SECONDS` (600 s) |
| The alarms | `manage.py alarm_worker_health` (the alarms service's health check; the heartbeat reads it too) | the alarm worker stopped, no pass of it within its `stale_after` (45 s), its steps fail, its notifications not gone through, or a critical notification cannot be delivered: what the pages say ("The alarms are NOT being checked ..."). And its dead man: `scripts/heartbeat.sh` says when `ALARM_DEADMAN_URL` is unset, a failure from go-live on (`HEARTBEAT_REQUIRE_DEADMAN=1`) |
| A catch-up of the probe days | `scripts/heartbeat.sh` | one under way (the jobs stopped for a while; its withdrawals wait meanwhile) for more than `HEARTBEAT_CATCHUP_HOURS` (6): it is not getting through |
| Messages the ingest alone holds | `scripts/heartbeat.sh` (the ingest's status rows, `sensors_ingest_status`, and the acknowledgements, `sensors_kept_loss_acks`) | a message kept from a broker session the broker discarded was lost before it was written, and nobody has acknowledged it yet: a gap in the readings no broker redelivers. The count is kept across the ingest's restarts and crashes (a process that died with kept messages waiting has them counted lost at its next start), so neither a restart nor the clock clears it: a person does, once the gap is looked at, on the page the Sensors overview's tile leads to ("Messages lost while only the ingest held them", Connections: Edit) or with `dc run --rm manage python manage.py ack_kept_loss --by <user>` (logged); a later loss fails it again. The ingest's log names each loss (an ERROR line with `kept_lost`). While it fails, a new failure of another check is still alerted (below). Kept messages still waiting to be written are said on a line of their own as a warning, in every case: do not stop or restart the ingest then |
| TimescaleDB's own jobs | `scripts/heartbeat.sh` | a job of the database's scheduler (the readings' and the rollups' compression, the rollups' refresh) failed its last run, was switched off, is more than `HEARTBEAT_JOB_LATE_MINUTES` (60) past its start (the scheduler is not running: out of background workers, [upgrade.md](upgrade.md)), or has been running for longer than that (a run that hangs, or one cut off without a word: the backup role cannot tell them apart, and a run of the last minutes is never called late). The disk budget depends on them |
| Backups | `agent.sh health` (the backup service's health check) | a dump, base backup or ship failed last or is overdue; the weekly check or the retention failed; **the database's WAL archiver is failing** (`pg_stat_archiver`); a ship found a WAL segment shorter than 16 MiB; **the owner's monthly prune is overdue** (`prunecheck`) |
| The disk | `scripts/heartbeat.sh` | the disk Docker keeps the volumes on is over `HEARTBEAT_DISK_PERCENT` (80 %): the database and the WAL archive stop when it is full |
| Certificates | `scripts/heartbeat.sh` | the console's or the broker's certificate ends within `HEARTBEAT_CERT_DAYS` (21) days |
| Sensors | `scripts/heartbeat.sh` | no reading stored for `HEARTBEAT_SILENCE_MINUTES` (30; `0` before the farm has sensors) |
| Sensor data kept | `scripts/heartbeat.sh` (`manage.py sensors_storage --check` in the jobs service) | a job would delete sensor data by age (a retention policy on the readings or a rollup, a job calling `drop_chunks`); a rollup's refresh or compression policy or the daily late job is missing or failed its last run; the late limit is not inside the refresh window; the readings or a rollup are not compressed per channel (README, Sensors, Storage) |
| Readings refused as too old | `scripts/heartbeat.sh` (`manage.py sensors_storage --too-old`) | a device's messages were refused as too old (older than the late limit, 60 days) in the last `HEARTBEAT_TOO_OLD_MINUTES` (60; `0` turns it off): each is kept whole as a dead letter but its readings are not stored; the line names the device and topic and how many different messages came in that time (not how often each came). The device's clock alarm says it too, unless good values measure its clock (Alarms, device clock: "Messages older than the late limit (60 days) are refused …: the device clock is behind, or an old backlog is being replayed") |
| The server itself, its network, Docker | the outside monitor | the heartbeat stops arriving |
| The console from outside | the outside monitor (an HTTP check) | `https://<SITE_HOST>/accounts/login/` does not answer 200 (only where the monitor can reach it: on the VPN, or through Cloudflare with a service token) |

## The heartbeat

`deploy/scripts/heartbeat.sh` runs every 5 minutes on the host, checks all of the above and:

- all well: requests `HEARTBEAT_URL`; the monitor alerts when these requests **stop** (a dead-man switch: a dead
  server, a dead network, a stopped Docker or a broken script all end them);
- something wrong: requests `HEARTBEAT_FAIL_URL` at once, with the failing lines as the body and, last, a line that
  names every failing check (`heartbeat: failing: ingest, sensors; newly failing: sensors`).

One failure held for long must not hide the next (REVIEW-followups-2 F2-1): a monitor that alerts only when its state
changes (healthchecks.io, Uptime Kuma: a `/fail` while the check is down already says nothing) would say nothing of a
second failure after the first. The heartbeat keeps the names of the failing checks in `HEARTBEAT_STATE_FILE`, and when
a check fails that did not at the last run, it requests `HEARTBEAT_URL` first and then `HEARTBEAT_FAIL_URL`: the check
goes up and down again, and the monitor alerts for the new failure (with an "up" notice between, said in the body as
"newly failing: ..."). A failure that stays the same alerts once. The first run after an installation, with no state
yet, alerts once.

The requests go from the server straight to the monitor: not through the proxy, not through Cloudflare, so an outage
of either is reported too. Any monitor with heartbeat ("cron job") checks works (a hosted one such as healthchecks.io,
or a self-hosted one on another machine, e.g. Uptime Kuma); pick one outside the farm's own network and hosting.
Its alerts go to two people by two channels (e-mail and SMS or a phone app).

```
# farm.env
HEARTBEAT_URL=https://<monitor>/ping/<check id>
HEARTBEAT_FAIL_URL=https://<monitor>/ping/<check id>/fail
HEARTBEAT_DISK_PERCENT=80
HEARTBEAT_CERT_DAYS=21
HEARTBEAT_JOB_LATE_MINUTES=60
HEARTBEAT_SILENCE_MINUTES=30
HEARTBEAT_REQUIRE_DEADMAN=0      # 1 from go-live, once ALARM_DEADMAN_URL is set
HEARTBEAT_CATCHUP_HOURS=6
HEARTBEAT_STATE_FILE=./state/heartbeat.failing   # the checks failing at the last run (deploy/state, not in git)
HEARTBEAT_TOO_OLD_MINUTES=60
```

Every call the heartbeat makes into the stack (a container's verdict, a query) has a minute: one that does not answer
is that check's own failure line ("no answer within 60 s"), so a hung `docker compose exec` never silences the rest.

The monitor's check: period 5 minutes, grace 10 minutes.

A red heartbeat's lines, as the monitor receives them, name what failed. Two of them in the same run are one cause
seen twice, e.g. while a job keeps failing:

```
FAIL  service jobs: running unhealthy 0
FAIL  jobs: failing: sensor_broker_sync: exit 1, at 2026-11-28T10:15:02Z
```

The jobs' line comes at once, the service's after its health check has looked three times (about three minutes).

## When a job fails

`dc logs --tail 100 jobs` shows the job's own error after its `jobs: ERROR: <job> failed` line. A failing job is
tried again at its next turn (the broker's files every minute, the tasks and probe days every hour, the housekeeping
once a day) and its line goes once a run passes; the other jobs go on meanwhile. Each run has `JOBS_TIMEOUT_SECONDS`
(300 s, `deploy/web/jobs.sh` says why) and counts as failed past it ("timed out after 300 s"). After fixing the cause,
`dc restart jobs` runs every job at once instead of waiting for its turn. The probe days' closing needs the limit
raised only when a single day takes longer than it: it closes a day per transaction and stops beginning days at four
fifths of it, so a long catch-up goes on at the next run where this one stopped ("N days left for the next run"). It
names each day before it begins ("closing <clock> <day> ...") and its time after ("done in 0.2 s", and the slowest
step at the end), and says "waiting for the closing's lock" before it waits for another closing. A time-out of it is
followed by `jobs: close_probe_days: its last line above says where it was cut`: a "closing ..." with no "done in" is
a day cut by the limit, rolled back and begun again at every turn (raise `JOBS_TIMEOUT_SECONDS`); a wait for the lock
is another closing holding it. However a catch-up is cut (its budget, a failing step, a stop of the container, a
kill), the days it began with and the withdrawals as they stood then are kept with its first step and judged against
until those days are closed, so it
never ends a withdrawal earlier than the run that began it would have, had it closed every day then, followed by the
normal closings; its withdrawals wait meanwhile, and a floor a person lifts during it is set again by its next step
(README, Operations › Health, degree-days). A catch-up whose clock no place is on any more (a site's time zone changed
during it) ends with days of its own not closed, said as an error in the jobs' log ("A catch-up ended with days of its
own not closed"). The heartbeat says a catch-up under way and fails when one is older than
`HEARTBEAT_CATCHUP_HOURS` (6): look at the jobs' log for why it does not get through. A stop of the container is passed
on to the job under way by the loop, which ends once it has (`stop_grace_period` 30 s).
A farm whose jobs need longer every time sets `JOBS_TIMEOUT_SECONDS` (and `JOBS_STALE_SECONDS`, which must stay more
than 10 s longer) in `farm.env` and recreates the service (`dc up -d jobs`); the loop refuses timings that make no
sense.

## When the alarm worker is red

`dc logs --tail 100 alarms` and the Alarms page say why (the same verdict). The worker ends itself when it cannot go
on (the database away for a minute, passes failing whole, a hang) and Docker starts it again; a worker that stays down
is started with `dc up -d alarms`. Started again after a stretch with no pass, it raises a critical alarm naming the
stretch ("The alarms were not checked from ... to ..."): look at the farm's values of that time. While it is down the
pages say the alarms are not being checked; the site's own hard-wired alarms are what protects the fish meanwhile.

systemd units on the host (as root):

```
# /etc/systemd/system/balik-heartbeat.service
[Unit]
Description=Farm server heartbeat
After=docker.service
[Service]
Type=oneshot
WorkingDirectory=/opt/balik/deploy
ExecStart=/bin/sh scripts/heartbeat.sh

# /etc/systemd/system/balik-heartbeat.timer
[Unit]
Description=Farm server heartbeat every 5 minutes
[Timer]
OnBootSec=5min
OnUnitActiveSec=5min
[Install]
WantedBy=timers.target
```

`systemctl enable --now balik-heartbeat.timer`; `journalctl -u balik-heartbeat` shows each run's lines.

## Proved

The go-live stack workflow runs the heartbeat on the running stack (all green), then makes each of these fail for a
real reason and back, the heartbeat red with the right line each time and green again after (`deploy/ci/stack.sh`,
steps `heartbeat` and `alarms`):

- the WAL archive unwritable: the backup unhealthy ("the WAL archiver is failing");
- the broker's files' folder read-only: `sensor_broker_sync` fails, the heartbeat names it within a minute, the jobs
  service turns unhealthy; writable again, its next run passes and both are green;
- a TimescaleDB job whose run fails (one made for it), the scheduler stopped with the readings' policy job past its
  start, and a job running for longer than the late limit: each named; a job running within it stays green; the jobs
  removed and the scheduler started again, green;
- no dead man set: said, and a failure once it is required;
- the alarm worker stopped: its service and its verdict red; started again after its `stale_after`, it raises the
  critical alarm naming the stretch and both are green.

The jobs' loop itself (a failing, a hanging and a stubborn job and its processes gone, a failure that cannot be
written down, a loop that stops, timings refused) is proved by `core/tests_jobs.py` in the test suite; the probe days'
closing in steps (the same ends and floors as at once, a run stopped with days left) by
`farm/tests/test_probe_day_catch_up.py`; and the closing of 60 days in one run, timed, by the stack (step `catchup`).

## What it does not cover

- **The fish.** The alarm worker runs on every server and raises the alarms on the pages; no notification transport
  is connected yet (the mobile app's push comes later: `ALARM_TRANSPORTS`), so nobody is told by the console. Until a
  transport is connected and tested, and the dead man (`ALARM_DEADMAN_URL`) set, the console is a monitoring and record
  system only, and the site's own alarms are the alarms ([GO-LIVE-CHECKLIST.md](GO-LIVE-CHECKLIST.md)).
- A wrong value that looks right: the integrity commands (`check_stock`, `check_inventory`, ...) are run by a person.
