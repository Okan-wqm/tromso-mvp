#!/bin/sh
# The farm server's heartbeat to an outside monitor (docs/ops/monitoring.md). Run on the host every 5 minutes by a
# systemd timer, from deploy/. It checks what must never fail silently, prints one line per check, and:
#   - every check passes: asks HEARTBEAT_URL (the monitor's ping address, kept in farm.env), so the monitor hears the
#     server is well; when the pings stop (the server, its network, Docker or this script are down) the monitor alerts;
#   - a check fails: asks HEARTBEAT_FAIL_URL if set (most monitors take <ping address>/fail), so the alert comes at once,
#     with the failing lines as the request's body.
# The ping goes from the server straight to the monitor, past neither the proxy nor Cloudflare. Exit 1 on a failure.
#
# Checks (each threshold from farm.env):
#   services    every service of the stack running and healthy (release: exited 0)
#   jobs        the jobs' own verdict (deploy/web/jobs.sh health): every job's last run passed (each one that did not
#               named), the loop going; said at once, before the container's health check turns
#   alarms      the alarm worker's own verdict (manage.py alarm_worker_health, as the pages say it): the alarms checked
#               and sent, or why not; and whether it has a dead man (ALARM_DEADMAN_URL): said before go-live, a failure
#               once HEARTBEAT_REQUIRE_DEADMAN=1 (set at go-live, docs/ops/GO-LIVE-CHECKLIST.md)
#   disk        the disk Docker keeps its volumes on below HEARTBEAT_DISK_PERCENT (80) %
#   certificates  the console's and the broker's certificate valid for HEARTBEAT_CERT_DAYS (21) days more
#   backup      the backup service healthy: its last dump, base backup and ship done and none overdue, its archiver ok
#   timescaledb the database's own jobs (compression, the rollups' refresh): none whose last run failed, none
#               switched off, none more than HEARTBEAT_JOB_LATE_MINUTES (60) past its start (the scheduler not
#               running, or out of background workers: docs/ops/upgrade.md), none running for longer than that (a run
#               that hangs, or one cut off without a word); the disk budget depends on them
# Every call into the stack has CALL_SECONDS: one that has not answered by then is that check's failure, said by name,
# so a hung `docker compose exec` cannot silence the whole heartbeat (the monitor would only see the pings stop).
#   probe days  no catch-up of the probe days under way for more than HEARTBEAT_CATCHUP_HOURS (6)
#   sensors     a reading stored within HEARTBEAT_SILENCE_MINUTES (30); 0 turns it off (a farm without sensors yet)
#   ingest      no message kept from a discarded broker session lost before it was written since the last total a
#               person acknowledged (manage.py ack_kept_loss, or the Sensors overview), as the ingest's status rows
#               keep the count across its restarts and crashes; kept ones waiting to be written are said, a warning,
#               on a line of their own
#   storage     the sensor data's storage as it must be (manage.py sensors_storage --check, in the jobs service): no job
#               deletes sensor data by age (no retention policy, no job calling drop_chunks), the rollups' refresh,
#               compression and daily jobs there and none failing, the late limit inside their window, the readings and
#               every rollup compressed per channel
#   too old     no message refused as too old in the last HEARTBEAT_TOO_OLD_MINUTES (60; 0 turns it off): each such
#               message is kept whole as a dead letter, but its readings are not stored (manage.py sensors_storage
#               --too-old names the devices)
set -u
cd "$(dirname "$0")/.." || exit 1
ENV_FILE=${ENV_FILE:-farm.env}
COMPOSE=${COMPOSE:-docker compose --env-file $ENV_FILE}
setting() {  # setting NAME DEFAULT: from the environment, else from farm.env, else the default
  value=$(printenv "$1" 2>/dev/null || true)
  if [ -z "$value" ] && [ -f "$ENV_FILE" ]; then value=$(sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1); fi
  echo "${value:-$2}"
}
SECRETS_DIR=$(setting SECRETS_DIR ./secrets)
DISK_PERCENT=$(setting HEARTBEAT_DISK_PERCENT 80)
CERT_DAYS=$(setting HEARTBEAT_CERT_DAYS 21)
JOB_LATE_MINUTES=$(setting HEARTBEAT_JOB_LATE_MINUTES 60)
SILENCE_MINUTES=$(setting HEARTBEAT_SILENCE_MINUTES 30)
REQUIRE_DEADMAN=$(setting HEARTBEAT_REQUIRE_DEADMAN 0)
CATCHUP_HOURS=$(setting HEARTBEAT_CATCHUP_HOURS 6)
STATE_FILE=$(setting HEARTBEAT_STATE_FILE ./state/heartbeat.failing)
TOO_OLD_MINUTES=$(setting HEARTBEAT_TOO_OLD_MINUTES 60)
URL=$(setting HEARTBEAT_URL '')
FAIL_URL=$(setting HEARTBEAT_FAIL_URL '')
report=""
failed=0
ok() { report="${report}ok    $*
"; }
bad() { report="${report}FAIL  $*
"; failed=1; }
# a minute: each check's own work takes seconds (a Django start, one query); a minute more is no answer, not a slow one
CALL_SECONDS=60
call() {  # call COMMAND...: its output (and errors); "no answer within CALL_SECONDS" and its status 124 when it hangs
  timeout -k 5 "$CALL_SECONDS" "$@" 2>&1
  status=$?
  case "$status" in 124|137) echo "no answer within $CALL_SECONDS s" ;; esac
  return "$status"
}
ask_db() {  # ask_db SQL: one value, asked as the backup role (reads every row, writes nothing)
  call $COMPOSE exec -T -e SQL="$1" db sh -c 'PGPASSWORD=$(head -n 1 /run/secrets/db_backup_password) psql -X -At \
    -v ON_ERROR_STOP=1 -h 127.0.0.1 -U balik_backup -d "$POSTGRES_DB" -c "$SQL"'
}

states=$(call $COMPOSE ps -a --format '{{.Service}} {{.State}} {{.Health}} {{.ExitCode}}') || bad "compose: $states"
for service in db web jobs alarms proxy mosquitto ingest backup; do
  line=$(echo "$states" | grep "^$service " | head -n 1)
  case "$line" in
    "$service running healthy"*) ok "service $service healthy" ;;
    '') bad "service $service: not there" ;;
    *) bad "service $service: ${line#"$service "}" ;;
  esac
done
case "$(echo "$states" | grep '^release ' | head -n 1)" in
  'release exited '*' 0') ok "release exited 0" ;;
  *) bad "release did not end well: $(echo "$states" | grep '^release ')" ;;
esac

jobs=$(call $COMPOSE exec -T jobs sh /app/deploy/web/jobs.sh health)
if [ "$jobs" = ok ]; then ok "jobs: every job's last run passed, the loop going"; else bad "jobs: $jobs"; fi

if alarms=$(call $COMPOSE exec -T alarms python manage.py alarm_worker_health); then
  ok "alarms: $(echo "$alarms" | tail -n 1)"
else
  bad "alarms: $(echo "$alarms" | tail -n 1)"
fi
# the worker's own setting as it runs (not farm.env's, which may not have been applied yet); the address is not printed
if deadman=$(call $COMPOSE exec -T alarms printenv ALARM_DEADMAN_URL); then
  if [ -n "$deadman" ]; then
    ok "alarms: its dead man is set (asked after each good pass, from off the server)"
  elif [ "$REQUIRE_DEADMAN" = 1 ]; then
    bad "alarms: no dead man (ALARM_DEADMAN_URL unset): nobody is called when the server or the worker dies"
  else
    ok "alarms: no dead man yet (ALARM_DEADMAN_URL unset; from go-live HEARTBEAT_REQUIRE_DEADMAN=1 fails here)"
  fi
else
  bad "alarms: its dead man could not be read ($(echo "$deadman" | tail -n 1))"
fi

if root=$(call docker info --format '{{.DockerRootDir}}'); then
  root=$(echo "$root" | tail -n 1)              # the path alone, should the CLI have warned on stderr
else
  bad "docker: $(echo "$root" | tail -n 1)"; root=/var/lib/docker
fi
used=$(df -P "$root" | awk 'NR == 2 {sub("%", "", $5); print $5}')
if [ -n "$used" ] && [ "$used" -lt "$DISK_PERCENT" ]; then ok "disk $used % used ($root)"; else bad "disk: ${used:-?} % used ($root), limit $DISK_PERCENT %"; fi

for cert in tls/fullchain.pem mqtt/server.crt; do
  if [ ! -r "$SECRETS_DIR/$cert" ]; then bad "certificate $cert: cannot be read"; continue; fi
  if openssl x509 -checkend $(( CERT_DAYS * 86400 )) -noout -in "$SECRETS_DIR/$cert" > /dev/null; then
    ok "certificate $cert valid for $CERT_DAYS days more"
  else
    bad "certificate $cert: ends within $CERT_DAYS days ($(openssl x509 -enddate -noout -in "$SECRETS_DIR/$cert"))"
  fi
done

backup=$(call $COMPOSE exec -T backup sh /usr/local/lib/balik-backup/agent.sh health)
if [ "$backup" = ok ]; then ok "backup: last dump, base backup and ship done, archiver ok"; else bad "backup: $backup"; fi

# Every job of the database's scheduler but the usage report (off: timescaledb.telemetry_level, deploy/compose.yml).
# A failed one is tried again by the scheduler and clears with its next success. A job running now has its next start
# at -infinity; the backup role cannot see the sessions (no pg_read_all_stats), so it cannot tell a run under way from
# one cut off without a word (a crash or a killed backend leaves -infinity too): either is said only once its run
# started longer than the late limit ago, never for a run of the last minutes.
case "$JOB_LATE_MINUTES" in ''|*[!0-9]*) JOB_LATE_MINUTES=60 ;; esac
late=$(ask_db "SELECT 'found ' || count(*) || coalesce(': ' || string_agg(format('job %s %s%s: %s', j.job_id, j.proc_name,
    coalesce(' on ' || j.hypertable_name, ''), CASE
      WHEN NOT j.scheduled THEN 'switched off'
      WHEN s.last_run_status = 'Failed' THEN format('its last run failed (started %s UTC; %s failed runs in all)',
        to_char(s.last_run_started_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI'), s.total_failures)
      WHEN s.next_start = '-infinity' THEN format('running, or cut off without a word, since %s UTC',
        to_char(s.last_run_started_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI'))
      ELSE format('not run since its start at %s UTC (is the scheduler running? out of background workers?)',
        to_char(s.next_start AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI')) END), '; ' ORDER BY j.job_id), '')
  FROM timescaledb_information.jobs j LEFT JOIN timescaledb_information.job_stats s USING (job_id)
  WHERE j.proc_name <> 'policy_telemetry' AND (NOT j.scheduled OR s.last_run_status = 'Failed'
    OR (s.next_start = '-infinity' AND s.last_run_started_at < now() - make_interval(mins => $JOB_LATE_MINUTES))
    OR (s.next_start > '-infinity' AND s.next_start < now() - make_interval(mins => $JOB_LATE_MINUTES)))")
case "$late" in
  'found 0') ok "timescaledb: no job failed, switched off or late (more than $JOB_LATE_MINUTES min)" ;;
  'found '*) bad "timescaledb: ${late#found * }" ;;
  *) bad "timescaledb: its jobs could not be asked ($late)" ;;
esac

# A catch-up of the probe days under way (the jobs stopped for a while: farm.ClosingCatchUp): its withdrawals wait while
# it lasts (no fish freed on half-closed days). The jobs give it four fifths of their limit every hour, so one still
# under way after HEARTBEAT_CATCHUP_HOURS (6) is not getting through: said as a failure, with since when.
case "$CATCHUP_HOURS" in ''|*[!0-9]*) CATCHUP_HOURS=6 ;; esac
catchup=$(ask_db "SELECT coalesce(to_char(min(created_at) AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') || ' UTC'
    || CASE WHEN min(created_at) < now() - make_interval(hours => $CATCHUP_HOURS) THEN ' late' ELSE '' END, 'none')
  FROM probe_day_catch_ups")
case "$catchup" in
  none) ok "probe days: no catch-up under way" ;;
  *' UTC late') bad "probe days: a catch-up under way since ${catchup% late}, more than $CATCHUP_HOURS h: its withdrawals wait" ;;
  *' UTC') ok "probe days: a catch-up under way since $catchup (its withdrawals wait meanwhile)" ;;
  *) bad "probe days: the catch-up could not be asked ($catchup)" ;;
esac

if [ "$SILENCE_MINUTES" -gt 0 ]; then
  age=$(ask_db "SELECT coalesce(floor(extract(epoch FROM now() - max(ts)) / 60)::int, -1)
    FROM sensors_reading WHERE ts > now() - interval '7 days'")
  case "$age" in
    -1) bad "sensors: no reading stored for 7 days" ;;
    ''|*[!0-9]*) bad "sensors: the database could not be asked ($age)" ;;
    *) if [ "$age" -le "$SILENCE_MINUTES" ]; then ok "sensors: last reading $age min ago"
       else bad "sensors: last reading $age min ago, limit $SILENCE_MINUTES min"; fi ;;
  esac
fi

# The messages only the ingest holds (kept from a broker session the broker discarded: no broker redelivers them), as
# its status rows keep them across its restarts (sensors_ingest_status; REVIEW-followups-1 F1-1): `kept_lost` since the
# installation (a process that died with kept messages waiting has them counted at its next start), against the last
# total a person acknowledged (sensors_kept_loss_acks: the Sensors overview's tile leads to it, or manage.py
# ack_kept_loss); `kept_unwritten` waiting now, from rows of the last 90 s (a connection gone keeps an old row, a dead
# process its last). A loss not acknowledged is a failure until it is: never cleared by the clock or by a restart
# (REVIEW-followups-2 F2-1), and a new failure of another check is still alerted (below). Messages waiting are said on a
# line of their own in every case, and nothing here advises a restart (a stop or a restart now would lose them).
kept=$(ask_db "SELECT coalesce(max(kept_lost), 0) || ' '
    || coalesce(max(kept_unwritten) FILTER (WHERE heartbeat_at > now() - interval '90 seconds'), 0) || ' '
    || (SELECT coalesce(max(total), 0) FROM sensors_kept_loss_acks) || ' '
    || coalesce(to_char(max(kept_lost_at) AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI\"Z\"'), 'never')
  FROM sensors_ingest_status")
kept_status=$?
# shellcheck disable=SC2086 # four words, split on purpose
set -- $kept
if [ "$kept_status" != 0 ] || [ $# != 4 ] || ! [ "$1" -ge 0 ] 2>/dev/null || ! [ "$2" -ge 0 ] 2>/dev/null \
    || ! [ "$3" -ge 0 ] 2>/dev/null; then
  bad "ingest: its counts could not be read ($(echo "$kept" | tail -n 1))"
else
  if [ "$1" -gt "$3" ]; then
    bad "ingest: $(( $1 - $3 )) messages kept from a discarded broker session were lost before they were written" \
      "since the last acknowledgement ($1 since the installation, the last at $4): a gap in the readings no broker" \
      "redelivers; the ingest's log names each loss. Once looked at, acknowledge it on the Sensors overview or with" \
      "manage.py ack_kept_loss"
  elif [ "$1" -gt 0 ]; then
    ok "ingest: no message kept from a discarded broker session lost since the last acknowledgement ($1 since the" \
      "installation, the last at $4, acknowledged)"
  else
    ok "ingest: no message kept from a discarded broker session lost (0 since the installation)"
  fi
  if [ "$2" -gt 0 ]; then
    ok "ingest: WARNING $2 messages kept from a discarded broker session wait to be written (their only copy):" \
      "do not stop or restart the ingest until this is 0"
  else
    ok "ingest: no kept message waiting to be written"
  fi
fi

storage=$($COMPOSE exec -T jobs python manage.py sensors_storage --check 2>&1)
case "$storage" in
  ok*) ok "sensors storage: no job deletes sensor data by age; every rollup compressed per channel" ;;
  *) bad "sensors storage: $(echo "$storage" | grep -v '^$' | tr '\n' ' ')" ;;
esac

if [ "$TOO_OLD_MINUTES" -gt 0 ]; then
  too_old=$(call $COMPOSE exec -T jobs python manage.py sensors_storage --too-old "$TOO_OLD_MINUTES")
  case "$too_old" in
    ok*) ok "sensors: no message refused as too old in the last $TOO_OLD_MINUTES min" ;;
    *) bad "sensors: readings refused as too old: $(echo "$too_old" | grep -v '^$' | tr '\n' ' ')" ;;
  esac
fi

# What fails, by name (the words before the first ":" of each FAIL line), and what fails now that did not at the last
# run (HEARTBEAT_STATE_FILE keeps the names). One failure held for long, a kept loss not yet acknowledged say, must not
# hide the next (REVIEW-followups-2 F2-1): the last line and the body sent to HEARTBEAT_FAIL_URL name every failing check
# and the new ones, and a check failing anew first asks HEARTBEAT_URL, so a monitor that alerts only when its state
# changes (healthchecks.io, Uptime Kuma: a failure while already down says nothing) goes up and down again and alerts
# for it (docs/ops/monitoring.md). The first run, with no state yet, alerts once.
failing=$(printf '%s' "$report" | sed -n 's/^FAIL  \([^:]*\):.*/\1/p' | sort -u)
newly=""
if [ -f "$STATE_FILE" ]; then
  newly=$(printf '%s\n' "$failing" | grep -vxF -f "$STATE_FILE" | grep -v '^$' || true)
fi
mkdir -p "$(dirname "$STATE_FILE")" 2>/dev/null
{ printf '%s\n' "$failing" > "$STATE_FILE.tmp" && mv -f "$STATE_FILE.tmp" "$STATE_FILE"; } 2>/dev/null \
  || echo "the failing checks could not be kept in $STATE_FILE: a new failure may not be alerted again"
names=$(printf '%s\n' "$failing" | grep -v '^$' | paste -sd ',' - | sed 's/,/, /g')
fresh=$(printf '%s\n' "$newly" | grep -v '^$' | paste -sd ',' - | sed 's/,/, /g')
printf '%s' "$report"
if [ "$failed" = 0 ]; then
  [ -z "$URL" ] || curl -fsS -m 10 --retry 3 -o /dev/null "$URL" || echo "the heartbeat could not reach the monitor"
  echo "heartbeat: every check passed"
else
  summary="heartbeat: failing: $names${fresh:+; newly failing: $fresh}"
  if [ -n "$fresh" ] && [ -n "$URL" ] && [ -n "$FAIL_URL" ]; then
    # up, then down again: the monitor's own change of state is the new alert
    curl -fsS -m 10 --retry 3 -o /dev/null "$URL" || echo "the heartbeat could not reach the monitor"
  fi
  [ -z "$FAIL_URL" ] || printf '%s%s\n%s\n' "$report" "${fresh:+newly failing: $fresh}" "$summary" \
    | curl -fsS -m 10 --retry 3 -o /dev/null --data-binary @- "$FAIL_URL" \
    || echo "the failure could not be reported to the monitor"
  echo "$summary"
  exit 1
fi
