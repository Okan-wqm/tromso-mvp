# Monitoring: nothing fails silently

A container's health check only changes a word in `docker compose ps`: nobody reads it at night. Each farm's server
therefore reports to a monitor **outside** the server, which alerts a person. `dc` is
`docker compose --env-file farm.env` in `deploy/`.

## What is watched, and by what

| What | Seen by | Turns red when |
|---|---|---|
| Every service of the stack | its health check (`deploy/compose.yml`) | a service stops, restarts in a loop, or answers wrong (web: the sign-in page; jobs: below; alarms: below; backup: below; ingest: no database write for 60 s or a broker connection down) |
| The scheduled jobs | `jobs.sh health` (the jobs service's health check; the heartbeat reads it too, so a failing job is named at once) | a job's last run failed, **by name** (`sensor_broker_sync`, `generate_tasks`, `close_probe_days`, `sensors_housekeeping`, `clearsessions`, `clear_kept_sendings`, and the six daily checks of the records, below), with how (its exit, or its time limit up: `JOBS_TIMEOUT_SECONDS`, 300 s, and a check's `JOBS_CHECK_TIMEOUT_SECONDS`, 1800 s) and when; or the loop has not come round for `JOBS_STALE_SECONDS` (600 s) |
| The alarms | `manage.py alarm_worker_health` (the alarms service's health check; the heartbeat reads it too) | the alarm worker stopped, no pass of it within its `stale_after` (45 s), its steps fail, its notifications not gone through, or a critical notification cannot be delivered: what the pages say ("The alarms are NOT being checked ..."). And its dead man: `scripts/heartbeat.sh` says when `ALARM_DEADMAN_URL` is unset, a failure from go-live on (`HEARTBEAT_REQUIRE_DEADMAN=1`) |
| A catch-up of the probe days | `scripts/heartbeat.sh` | one under way (the jobs stopped for a while; its withdrawals wait meanwhile) for more than `HEARTBEAT_CATCHUP_HOURS` (6): it is not getting through |
| Messages the ingest alone holds | `scripts/heartbeat.sh` (the ingest's status rows, `sensors_ingest_status`, and the acknowledgements, `sensors_kept_loss_acks`) | a message kept from a broker session the broker discarded was lost before it was written, and nobody has acknowledged it yet: a gap in the readings no broker redelivers. The count is kept across the ingest's restarts and crashes (a process that died with kept messages waiting has them counted lost at its next start), so neither a restart nor the clock clears it: a person does, once the gap is looked at, on the page the Sensors overview's tile leads to ("Messages lost while only the ingest held them", Connections: Edit) or with `dc run --rm manage python manage.py ack_kept_loss --by <user>` (logged); a later loss fails it again. The ingest's log names each loss (an ERROR line with `kept_lost`). It is said on a monitor check of its own (`HEARTBEAT_KEPT_LOSS_URL`, below), so while it fails a new failure of any other check is still alerted on the main one. Kept messages still waiting to be written are said on a line of their own as a warning, in every case (and as unknown when the ingest's newest status is more than 90 s old): do not stop or restart the ingest then. Past an hour with none waiting at its last, and the ingest healthy, no connection reports (none configured since the ingest started; REVIEW-followups-5 F5-6): said so, and nothing holds an upgrade back (incident.md, REVIEW-followups-4 F4-6) |
| TimescaleDB's own jobs | `scripts/heartbeat.sh` | a job of the database's scheduler (the readings' and the rollups' compression, the rollups' refresh) failed its last run, was switched off, is more than `HEARTBEAT_JOB_LATE_MINUTES` (60) past its start (the scheduler is not running: out of background workers, [upgrade.md](upgrade.md)), or has been running for longer than that (a run that hangs, or one cut off without a word: the backup role cannot tell them apart, and a run of the last minutes is never called late). The disk budget depends on them |
| Backups | `agent.sh health` (the backup service's health check) | a dump, base backup or ship failed last or is overdue; the weekly check or the retention failed; **the database's WAL archiver is failing** (`pg_stat_archiver`); a ship found a WAL segment shorter than 16 MiB; **the owner's monthly prune is overdue** (`prunecheck`) |
| The backup's own proof | `agent.sh proof-health` (the health check of the service `proof`; the heartbeat says it as `backup proof`) | the last restore of the newest dump into a throwaway database failed, found a table's rows not as counted, was not started for want of room or memory, or is more than two days overdue (`BACKUP_PROOF_DAYS`, 7) |
| An upgrade half done | `scripts/heartbeat.sh` (`scripts/upgrade.sh state`) | an upgrade or a way back that stopped in the middle, or that a restart of the server cut, and that nobody is running: the console may be down until somebody goes on ([upgrade.md](upgrade.md)); one under way is no failure of this line (its stopped services are, of theirs) |
| The disk | `scripts/heartbeat.sh` | the disk Docker keeps the volumes on is over `HEARTBEAT_DISK_PERCENT` (80 %): the database and the WAL archive stop when it is full |
| Certificates | `scripts/heartbeat.sh` | the console's or the broker's certificate ends within `HEARTBEAT_CERT_DAYS` (21) days |
| Sensors | `scripts/heartbeat.sh` | no reading stored for `HEARTBEAT_SILENCE_MINUTES` (30; `0` before the farm has sensors) |
| Sensor data kept | `scripts/heartbeat.sh` (`manage.py sensors_storage --check` in the jobs service) | a job would delete sensor data by age (a retention policy on the readings or a rollup, a job calling `drop_chunks`); a rollup's refresh or compression policy or the daily late job is missing, switched off, run less often than it was made to or failed its last run; the late limit is not inside the refresh window; the readings or a rollup are not compressed per channel (README, Sensors, Storage) |
| Readings refused as too old | `scripts/heartbeat.sh` (`manage.py sensors_storage --too-old`) | a device's messages were refused as too old (older than the late limit, 60 days) in the last `HEARTBEAT_TOO_OLD_MINUTES` (60; `0` turns it off): each is kept whole as a dead letter but its readings are not stored; the line names the device and topic and how many different messages came in that time (not how often each came). The device's clock alarm says it too, unless good values measure its clock (Alarms, device clock: "Messages older than the late limit (60 days) are refused …: the device clock is behind, or an old backlog is being replayed"). On a monitor check of its own when `HEARTBEAT_TOO_OLD_URL` and `HEARTBEAT_TOO_OLD_FAIL_URL` are set (below) |
| The server itself, its network, Docker | the outside monitor | the heartbeat stops arriving |
| The console from outside | the outside monitor (an HTTP check) | `https://<SITE_HOST>/accounts/login/` does not answer 200 (only where the monitor can reach it: on the VPN, or through Cloudflare with a service token) |

## The heartbeat

`deploy/scripts/heartbeat.sh` runs every 5 minutes on the host, checks all of the above and pings an outside monitor.
It has up to three checks there:

- **the main check**: all well, it requests `HEARTBEAT_URL`, and the monitor alerts when these requests **stop** (a
  dead-man switch: a dead server, a dead network, a stopped Docker or a broken script all end them); something wrong,
  it requests `HEARTBEAT_FAIL_URL` at once, with the failing lines as the body and, last, a line naming every failing
  check (`heartbeat: failing: jobs close_probe_days, sensors silence`). Every check has a name of its own (the words
  before the first ":" of its line: `service <name>`, `client address`, `jobs <job>`, `jobs loop`, `alarms worker`, `alarms dead man`,
  `sensors silence`, `too old`, `kept loss check`, ...).
- **the kept loss's own check** (required from go-live): the messages lost while only the ingest held them are held
  on purpose until a person acknowledges them (above). With `HEARTBEAT_KEPT_LOSS_URL` and `HEARTBEAT_KEPT_LOSS_FAIL_URL`
  both set the loss is said there, success or failure at every run, and never fails the main check, so a held loss can
  never hide another failure (REVIEW-followups-3 F3-1). Without them the loss fails the main check: the safe side, but
  then one unacknowledged loss keeps the main check down and a later failure of anything else alerts nobody. The line
  `kept loss check:` says the setup at every run: `none yet` (an ok line before go-live; a failure once
  `HEARTBEAT_REQUIRE_KEPT_LOSS_CHECK=1`, set at go-live), `set`, or why it is no check of its own, as a failure of the
  main check: one of the two addresses alone, or an address that names the main check (a pasted uuid or Kuma token,
  told with or without `/fail`, an exit code or the query) or another check of its own (REVIEW-followups-4 F4-1), or a
  failure address that is not one of its success address's check saying failure, in its own monitor's spelling:
  healthchecks.io `/fail` or an exit code 1-255 after the uuid (a `status=` query means nothing there), Uptime Kuma
  exactly `status=down` on its `/api/push/` path (no `/fail` there) (a success address pasted there would turn every
  failure into a success ping; REVIEW-followups-5 F5-1, REVIEW-followups-6 F6-2). The main pair is checked the same
  way, as `main check:`; a wrong main pair is never sent a failure, so its monitor alerts when the pings stop. Use the
  uuid form for every check: a slug and the uuid of one check are not told apart, and an exit code is told only after
  a uuid (a slug's `<key>/<slug>/1` is refused, loudly).
- **the too-old readings' own check** (optional, recommended): readings refused as too old (a device whose clock went
  back) fail until a technician fixes the device, so they too may have a check of their own, `HEARTBEAT_TOO_OLD_URL`
  and `HEARTBEAT_TOO_OLD_FAIL_URL`, set up and checked as the kept loss's is (`too old check:`; none is an ok line).

**The console shows it too.** Every run writes each check's name and state (in order, a warning, not in order, not yet), when
the last dump, the last ship and the last proof were made, and how full the disk is, to the table behind the console's Server
page (Company › Administration › Server; README, Server page): for the person at the farm who does not sign in here. The words of
the lines stay on the server and at the monitor, they may name its folders and addresses. The page says itself when it has
heard nothing for 20 minutes (Platform settings). It calls nobody: the monitor does. `--say` writes nothing. A write that fails is the line `server page:`, a
failure of the main check: `check-roles.sh` tells whether the backup role has its right on the table (`grants.sql`, made again at
every release).

Each check of its own is pinged before the main check. A ping its monitor does not take (a check deleted or paused
there answers 404) is a failure of the main check, `kept loss check: its monitor did not take the ping (...)`, so a
check removed at the monitor is not silent (REVIEW-followups-4 F4-2). An answer the heartbeat cannot read (the
database not answering) is said on the main check, and the check of its own is then not pinged: its monitor alerts
when the pings stop.

Nothing pings up and then down to alert again: a monitor can deliver the two notices out of order, close an incident
someone is working on, or count the "up" as a recovery (REVIEW-followups-3 F3-1).

**A failure held on the main check hides the next one.** While the main check is down, a new failure on it is no new
alert: a `/fail` on a check already down changes nothing at the monitor. Besides the two above, failures that last for
days by nature are held there: `certificate ...` (a renewal that failed, 21 days ahead), `disk` (over the limit until
space is freed), `backup` (the owner's monthly prune overdue), `timescaledb` (a job switched off), `too old` without its
own check. Meanwhile a broker-LAN drop, a stopped alarm worker or a failed dump alert nobody; a dead server is still
called by the alarms' dead man (`ALARM_DEADMAN_URL`). So a held failure is cleared soon, or the check's state is
watched: turn on the monitor's **repeated notifications while a check is down** (healthchecks.io: the account's
Settings, Email Reports, hourly reminders while any check is down; Uptime Kuma: "Resend Notification if Down X times
consecutively" on each push monitor), and read the body of the latest failure, not only the first alert
(REVIEW-followups-4 F4-3).

The requests go from the server straight to the monitor: not through the proxy, not through Cloudflare, so an outage
of either is reported too. Pick a monitor outside the farm's own network and hosting. Its alerts go to two people by two
channels (e-mail and SMS or a phone app).

**Monitors, as they are known to work** (from their own documentation and source, REVIEW-followups-3):

| Monitor | Success address | Failure address | The body (failing lines) | For a check of its own (kept loss, too old) |
|---|---|---|---|---|
| healthchecks.io (hosted, or self-hosted) | `https://hc-ping.com/<uuid>` | `https://hc-ping.com/<uuid>/fail` | shown in the alert and the check's log | yes: a second check, its own uuid |
| Uptime Kuma (push monitor, self-hosted on another machine) | `https://<kuma>/api/push/<token>?status=up&msg=OK` | `https://<kuma>/api/push/<token>?status=down&msg=heartbeat%20failing` (no `/fail` path) | not read: only `msg` is shown, so say which check in it. A failure address (one with `status=`) is asked by GET, the one method Kuma 1.23 takes on `/api/push` (a POST there is a 404; REVIEW-followups-5 F5-3) | yes: a second push monitor, its own token |
| UptimeRobot heartbeat | its one URL | none | none | **no**: no failure address, so it cannot say a held loss apart from a dead server; usable for the main check only as a dead man (a failure is then said only when the pings stop) |

**For the pilot: healthchecks.io**, three checks in one project (`<farm> server`, `<farm> kept loss` and `<farm> too
old`), period 5 minutes, grace 10 minutes, each with e-mail to two people and SMS or the phone app to one, and hourly
reminders while a check is down (above). It takes the `/fail` addresses and shows the failing lines.

```
# farm.env
HEARTBEAT_URL=https://hc-ping.com/<uuid of the server check>
HEARTBEAT_FAIL_URL=https://hc-ping.com/<uuid of the server check>/fail
HEARTBEAT_KEPT_LOSS_URL=https://hc-ping.com/<uuid of the kept-loss check>
HEARTBEAT_KEPT_LOSS_FAIL_URL=https://hc-ping.com/<uuid of the kept-loss check>/fail
HEARTBEAT_REQUIRE_KEPT_LOSS_CHECK=0   # 1 from go-live, once the two above are set and tested
HEARTBEAT_TOO_OLD_URL=https://hc-ping.com/<uuid of the too-old check>
HEARTBEAT_TOO_OLD_FAIL_URL=https://hc-ping.com/<uuid of the too-old check>/fail
HEARTBEAT_DISK_PERCENT=80
HEARTBEAT_CERT_DAYS=21
HEARTBEAT_JOB_LATE_MINUTES=60
HEARTBEAT_SILENCE_MINUTES=30
HEARTBEAT_REQUIRE_DEADMAN=0      # 1 from go-live, once ALARM_DEADMAN_URL is set
HEARTBEAT_CATCHUP_HOURS=6
HEARTBEAT_TOO_OLD_MINUTES=60
```

Every call the heartbeat makes into the stack (a container's verdict, a query) has a minute: one that does not answer
is that check's own failure line ("no answer within 60 s"), so a hung `docker compose exec` never silences the rest.

A red heartbeat's lines, as the monitor receives them, name what failed. Two of them in the same run are one cause
seen twice, e.g. while a job keeps failing:

```
FAIL  service jobs: running unhealthy 0
FAIL  jobs sensor_broker_sync: exit 1, at 2026-11-28T10:15:02Z
```

The jobs' line comes at once, the service's after its health check has looked three times (about three minutes).

## When a job fails

`dc logs --tail 100 jobs` shows the job's own error after its `jobs: ERROR: <job> failed` line. A failing job is
tried again at its next turn (the broker's files every minute, the tasks and probe days every hour, the housekeeping
once a day) and its line goes once a run passes; the other jobs go on meanwhile. Each run has `JOBS_TIMEOUT_SECONDS`
(300 s, `deploy/web/jobs.sh` says why) and counts as failed past it ("timed out after 300 s"). After fixing the cause,
`dc restart jobs` runs every job at once instead of waiting for its turn.

**The daily checks of the records.** Once a day the jobs run `check_stock`, `check_inventory`, `check_withdrawal --check --open-cases`, `check_hr`,
`check_reports` and `check_experiments`, one after the other, each its own line when it fails (`jobs check_stock: exit 1`) and its own
name on Company › Administration › Server, under The farm's records. They begin when the hours of the backup's weekly proof are over
(`BACKUP_PROOF_HOUR`, 1 UTC, and `BACKUP_PROOF_MINUTES`, 180: from 4 UTC) and wait for a backup that is being taken ("the records'
checks wait: a backup is being taken"); after a start of the service they run at once, outside those hours. Each may take
`JOBS_CHECK_TIMEOUT_SECONDS` (1800 s; on a farm of ten years the longest took 320 s and the six together nine minutes), and the
minute's jobs come round between them. They only read, but for the case `check_withdrawal`
opens on a harvest it finds inside a withdrawal ([incident.md](incident.md)). A red one is not the server's fault: [incident.md](incident.md), "A check of the
records is red", says what each names and who puts it right. It stays red until its next run passes, at the latest the next day;
`dc restart jobs` runs it at once.

The probe days' closing needs the limit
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
`HEARTBEAT_CATCHUP_HOURS` (6): look at the jobs' log for why it does not get through. The farm sees one on Water
chemistry › Temperature days: since when, and how many days it has left. A stop of the container is passed
on to the job under way by the loop, which ends once it has (`stop_grace_period` 30 s).
A farm whose jobs need longer every time sets `JOBS_TIMEOUT_SECONDS` (and `JOBS_STALE_SECONDS`, which must stay more
than 10 s longer) in `farm.env` and recreates the service (`dc up -d jobs`); the loop refuses timings that make no
sense.

## When the farm is slow

`sh scripts/slow-queries.sh` (from `deploy/`) lists the database queries whose slowest run took two seconds or more, the most
time in all first: how often each ran, its mean and slowest time, its rows and the role that sent it (`SLOW_MS=500` for a
lower bound; `RESET=1` starts the count again, before a change whose effect is to be seen). The database counts every query
with `$1` in place of each value (`pg_stat_statements`). It writes no slow statement to its log, and of a refused one the
error alone, because the program's statements hold what people typed, and the log is kept for months outside the rules on
privacy and erasure; the web server's, the jobs' and the alarm worker's logs leave the refused row out too (`core/logs.py`).
The one-time link of an invitation or a reset mail opens an account while it lives: these logs keep its beginning only
(`/accounts/reset/(not logged)`), whatever follows it, and the proxy's log leaves the key out of the link too.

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
  is connected yet (the mobile app's push comes later: `ALARM_TRANSPORTS`), so nobody is told by the console. Until the
  app's push is connected and tested, and the dead man (`ALARM_DEADMAN_URL`) set, the console does not go into the field
  (the owner, 2026-12-28; [GO-LIVE-CHECKLIST.md](GO-LIVE-CHECKLIST.md)).
- A wrong value that looks right and agrees with every other record: the daily checks of the records (below, and in
  [incident.md](incident.md)) find records that contradict each other or a rule, not a number typed wrong.
