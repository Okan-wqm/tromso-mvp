#!/bin/sh
# The farm server's heartbeat to an outside monitor (docs/ops/monitoring.md). Run on the host every 5 minutes by a
# systemd timer, from deploy/. It checks what must never fail silently, prints one line per check, and:
#   - every check passes: asks HEARTBEAT_URL (the monitor's ping address, kept in farm.env), so the monitor hears the
#     server is well; when the pings stop (the server, its network, Docker or this script are down) the monitor alerts;
#   - a check fails: asks HEARTBEAT_FAIL_URL if set, so the alert comes at once, with the failing lines as the request's
#     body (a monitor that reads it shows them) and a last line naming every failing check;
#   - the two failures held until a person acts, the messages lost while only the ingest held them (until acknowledged)
#     and readings refused as too old (until the device is fixed), each have a check of their own when both of its
#     addresses are set (HEARTBEAT_KEPT_LOSS_URL and HEARTBEAT_KEPT_LOSS_FAIL_URL; HEARTBEAT_TOO_OLD_URL and
#     HEARTBEAT_TOO_OLD_FAIL_URL): asked at every run, the one or the other, and never part of the main check, so the
#     held failure cannot hide another (REVIEW-followups-3 F3-1, REVIEW-followups-4 F4-3). Without them it fails the
#     main check, the safe side. Its setup is a line of its own (`kept loss check`, `too old check`): one address alone,
#     or an address of the main check or of another such check, fails the main check by name, and so does a ping its
#     monitor refuses (a check deleted or paused there), said before the main check's ping (REVIEW-followups-4 F4-1,
#     F4-2). None for the kept loss is said, a failure once HEARTBEAT_REQUIRE_KEPT_LOSS_CHECK=1 (set at go-live).
# Which monitors take which addresses: docs/ops/monitoring.md. The ping goes from the server straight to the monitor,
# past neither the proxy nor Cloudflare. Exit 1 on a failure of the main check.
# The console's Server page (core.server) shows what the last run found: each line's check and state are written to the
# table core_server_lines, as the backup role, which may write that table alone. Never a line's words: they may name the
# server's folders and addresses, and stay here.
#   heartbeat.sh --say    the same lines, no monitor asked and nothing written (scripts/go-live.sh)
#
# Checks (each threshold from farm.env), each line named by the words before its first ":", a name of its own per check
# (REVIEW-followups-3 F3-2: `service <name>`, `jobs <job>` and `jobs loop`, `alarms worker`, `alarms dead man`, ...):
#   services    every service of the stack running and healthy (release: exited 0)
#   client address  while the Cloudflare Tunnel runs, the proxy takes each person's address from it (docs/ops/access.md, A):
#               without that its limits, the sign-in's too, count everybody as one
#   jobs        the jobs' own verdict (deploy/web/jobs.sh health): every job's last run passed (each one that did not
#               named), the loop going; said at once, before the container's health check turns
#   alarms      the alarm worker's own verdict (manage.py alarm_worker_health, as the pages say it): the alarms checked
#               and sent, or why not; and whether it has a dead man (ALARM_DEADMAN_URL): said before go-live, a failure
#               once HEARTBEAT_REQUIRE_DEADMAN=1 (set at go-live, docs/ops/GO-LIVE-CHECKLIST.md)
#   disk        the disk Docker keeps its volumes on below HEARTBEAT_DISK_PERCENT (80) %
#   certificates  the console's and the broker's certificate valid for HEARTBEAT_CERT_DAYS (21) days more
#   backup      the backup service healthy: its last dump, base backup and ship done and none overdue, its archiver ok
#   backup proof  the last backup really restored and counted, within BACKUP_PROOF_DAYS (7) and two days (agent.sh proof,
#               the compose service `proof`): what it showed, and how long ago
#   upgrade     no upgrade of the farm half done with nobody running it (deploy/scripts/upgrade.sh state: the server was
#               restarted in the middle of it, or it stopped and was left): the console may be down until somebody goes on
#   timescaledb the database's own jobs (compression, the rollups' refresh): none whose last run failed, none
#               switched off, none more than HEARTBEAT_JOB_LATE_MINUTES (60) past its start (the scheduler not
#               running, or out of background workers: docs/ops/upgrade.md), none running for longer than that (a run
#               that hangs, or one cut off without a word); the disk budget depends on them
# Every call into the stack has CALL_SECONDS: one that has not answered by then is that check's failure, said by name,
# so a hung `docker compose exec` cannot silence the whole heartbeat (the monitor would only see the pings stop).
#   probe days  no catch-up of the probe days under way for more than HEARTBEAT_CATCHUP_HOURS (6)
#   sensors silence  a reading stored within HEARTBEAT_SILENCE_MINUTES (30); 0 turns it off (a farm without sensors yet)
#   kept loss   no message kept from a discarded broker session lost before it was written since the last total a
#               person acknowledged (manage.py ack_kept_loss, or the Sensors overview), as the ingest's status rows
#               keep the count across its restarts and crashes; on its own monitor check when one is set
#   kept waiting  kept messages waiting to be written, said as a warning on a line of their own (unknown when the
#               ingest's newest status is more than 90 s old; past an hour, with none waiting at its last, no
#               connection reports and nothing is held back)
#   storage     the sensor data's storage as it must be (manage.py sensors_storage --check, in the jobs service): no job
#               deletes sensor data by age (no retention policy, no job calling drop_chunks), the rollups' refresh,
#               compression and daily jobs there and none failing, the late limit inside their window, the readings and
#               every rollup compressed per channel
#   server page  these lines written for the console's Server page: said only when that failed (the page then says itself that
#               it hears nothing)
#   too old     no message refused as too old in the last HEARTBEAT_TOO_OLD_MINUTES (60; 0 turns it off): each such
#               message is kept whole as a dead letter, but its readings are not stored (manage.py sensors_storage
#               --too-old names the devices); on its own monitor check when one is set
set -u
say_only=0
[ "${1:-}" != --say ] || say_only=1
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
TOO_OLD_MINUTES=$(setting HEARTBEAT_TOO_OLD_MINUTES 60)
URL=$(setting HEARTBEAT_URL '')
FAIL_URL=$(setting HEARTBEAT_FAIL_URL '')
report=""
failed=0
ok() { report="${report}ok    $*
"; }
bad() { report="${report}FAIL  $*
"; failed=1; }

# The monitor's addresses. An address names its check without its query, a trailing `/fail`, `/start`, `/log`, or an
# exit code after a uuid (healthchecks.io: `<uuid>`, `<uuid>/fail`, `<uuid>/1`; a numeric slug, `<ping key>/1`, is a
# check of its own; Uptime Kuma: `/api/push/<token>?status=...`), its scheme and host in lower case (a path, a Kuma
# token, keeps its case), so a pasted address is told for the check it names (REVIEW-followups-5 F5-4). Use one form
# for every check: the uuid.
UUID='[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'
url_base() {  # url_base URL: without its query, the scheme and host in lower case, no trailing /
  printf '%s\n' "${1%%\?*}" | awk '{ i = index($0, "://"); if (i == 0) { print; next }
    rest = substr($0, i + 3); j = index(rest, "/"); if (j == 0) j = length(rest) + 1
    print tolower(substr($0, 1, i + 2 + j - 1)) substr(rest, j) }' | sed -E 's:/+$::'
}
check_of() { url_base "$1" | sed -E "s:/(fail|start|log)\$::; s:/($UUID)/[0-9]{1,3}\$:/\\1:"; }
# Each monitor's spelling of a failure holds on its own addresses only (REVIEW-followups-6 F6-2): healthchecks.io takes
# no `status=` query (a GET there is a success ping), and an Uptime Kuma push path has no `/fail`.
is_push() { case "$(url_base "$1")" in */api/push/*) return 0 ;; *) return 1 ;; esac; }
says_failure() {  # says_failure URL: `status=down` on a Kuma push path; elsewhere `/fail` or an exit code after a uuid
  if is_push "$1"; then
    case "$1" in *'?status=down'|*'?status=down&'*|*'&status=down'|*'&status=down&'*) return 0 ;; *) return 1 ;; esac
  fi
  case "$(url_base "$1")" in */fail) return 0 ;; esac
  code=$(url_base "$1" | sed -nE "s:.*/$UUID/([0-9]{1,3})\$:\\1:p")
  [ -n "$code" ] && [ "$code" -ge 1 ] && [ "$code" -le 255 ]
}
# pair_wrong OK_SETTING OK_URL FAIL_SETTING FAIL_URL: why the two are not a check's success and failure addresses, or
# nothing; a success address in a failure setting would turn every failure into a success ping (REVIEW-followups-5 F5-1)
pair_wrong() {
  if [ -n "$2" ] && says_failure "$2"; then
    echo "$1 says failure: a success address belongs there"
  elif [ -n "$4" ] && { ! says_failure "$4" || { [ -n "$2" ] && [ "$(check_of "$2")" != "$(check_of "$4")" ]; }; }; then
    echo "$3 is not a failure address of $1's check"
  fi
}
# fail_ping URL: a failure, its body from stdin; an Uptime Kuma push address is asked by GET, the one method before Kuma
# 2.0 (a POST there is a 404), and Kuma shows its `msg`, never a body (REVIEW-followups-5 F5-3, F6-2: by its path)
fail_ping() {
  if is_push "$1"; then cat > /dev/null; curl -fsS -m 10 --retry 3 -o /dev/null "$1"
  else curl -fsS -m 10 --retry 3 -o /dev/null --data-binary @- "$1"; fi
}
# The main check's pair: wrong, no failure is sent to it (it would be taken for a success), so its monitor alerts when
# the pings stop.
main_pair=1
wrong=$(pair_wrong HEARTBEAT_URL "$URL" HEARTBEAT_FAIL_URL "$FAIL_URL")
if [ -n "$wrong" ]; then
  bad "main check: $wrong (no failure is sent to it: its monitor alerts when the pings stop)"
  main_pair=0
fi
# The checks of their own. `taken`: a line "<check> <setting>" per address in use (an address has no space), the main
# check's first.
taken=""
take() { [ -z "$2" ] || taken="$taken$(check_of "$2") $1
"; }
take HEARTBEAT_URL "$URL"
take HEARTBEAT_FAIL_URL "$FAIL_URL"
# own_check NAME OK_SETTING FAIL_SETTING WITHOUT [REQUIRE_SETTING]: `own=1`, with `own_ok` and `own_fail` its addresses,
# when both are set and name a check no other address names; otherwise a FAIL line saying why (WITHOUT: what happens
# meanwhile). Neither set is said on an ok line, a FAIL once REQUIRE_SETTING is 1.
own_check() {
  own=0
  own_ok=$(setting "$2" '')
  own_fail=$(setting "$3" '')
  if [ -z "$own_ok" ] && [ -z "$own_fail" ]; then
    if [ -z "${5:-}" ]; then ok "$1: none ($2 and $3 unset: $4)"
    elif [ "$(setting "$5" 0)" = 1 ]; then bad "$1: none ($2 and $3 unset): $4"
    else ok "$1: none yet ($2 and $3 unset: $4; from go-live $5=1 fails here)"; fi
    return
  fi
  if [ -z "$own_fail" ]; then bad "$1: $2 is set but $3 is not: set both, or neither (meanwhile $4)"; return; fi
  if [ -z "$own_ok" ]; then bad "$1: $3 is set but $2 is not: set both, or neither (meanwhile $4)"; return; fi
  for pair in "$2 $own_ok" "$3 $own_fail"; do
    named=$(check_of "${pair#* }")
    other=$(printf '%s' "$taken" | while read -r check name; do
      [ "$check" != "$named" ] || { echo "$name"; break; }; done)
    if [ -n "$other" ]; then
      bad "$1: ${pair%% *} names the same check as $other: it needs a check of its own (meanwhile $4)"; return
    fi
  done
  wrong=$(pair_wrong "$2" "$own_ok" "$3" "$own_fail")
  if [ -n "$wrong" ]; then bad "$1: $wrong (meanwhile $4)"; return; fi
  take "$2" "$own_ok"
  take "$3" "$own_fail"
  own=1
  ok "$1: set ($2 and $3, a check of its own)"
}
# own_ping NAME OK_URL FAIL_URL LINE: LINE (a failure) to its check's failure address as the body, or its success; a ping
# its monitor does not take (a check deleted there, or paused: 404) fails the main check, so it must come before that
# check's ping
own_ping() {
  if [ -n "$4" ]; then answer=$(printf 'FAIL  %s\n' "$4" | fail_ping "$3" 2>&1)
  else answer=$(curl -fsS -m 10 --retry 3 -o /dev/null "$2" 2>&1); fi
  status=$?
  [ "$status" = 0 ] || bad "$1: its monitor did not take the ping ($(echo "${answer:-curl exit $status}" | tail -n 1))"
}
# a minute: each check's own work takes seconds (a Django start, one query); a minute more is no answer, not a slow one
CALL_SECONDS=60
call() {  # call COMMAND...: its output (and errors); "no answer within CALL_SECONDS" and its status 124 when it hangs
  timeout -k 5 "$CALL_SECONDS" "$@" 2>&1
  status=$?
  case "$status" in 124|137) echo "no answer within $CALL_SECONDS s" ;; esac
  return "$status"
}
ask_db() {  # ask_db SQL: one value, asked as the backup role (reads every row, writes the Server page's lines alone)
  call $COMPOSE exec -T -e SQL="$1" db sh -c 'PGPASSWORD=$(head -n 1 /run/secrets/db_backup_password) psql -X -At \
    -v ON_ERROR_STOP=1 -h 127.0.0.1 -U balik_backup -d "$POSTGRES_DB" -c "$SQL"'
}

states=$(call $COMPOSE ps -a --format '{{.Service}} {{.State}} {{.Health}} {{.ExitCode}}') || bad "compose: $states"
ingest_healthy=0                                   # read by the kept messages' line (REVIEW-followups-5 F5-6)
for service in db web jobs alarms proxy mosquitto ingest backup proof; do
  line=$(echo "$states" | grep "^$service " | head -n 1)
  case "$line" in
    "$service running healthy"*) ok "service $service healthy"; [ "$service" != ingest ] || ingest_healthy=1 ;;
    '') bad "service $service: not there" ;;
    *) bad "service $service: ${line#"$service "}" ;;
  esac
done
case "$(echo "$states" | grep '^release ' | head -n 1)" in
  'release exited '*' 0') ok "release exited 0" ;;
  *) bad "release: did not end well: $(echo "$states" | grep '^release ')" ;;
esac

# What the proxy runs with, not what farm.env says now (it may not have been applied yet).
if echo "$states" | grep -q '^cloudflared running'; then
  front=$(setting EDGE_SUBNET 172.31.250.0/24)
  believes=$(call $COMPOSE exec -T proxy printenv PROXY_REAL_IP_FROM PROXY_REAL_IP_HEADER | tail -n 2)
  if [ "$believes" = "$front
CF-Connecting-IP" ]; then
    ok "client address: each person's own, as the Cloudflare Tunnel passes it on"
  else
    bad "client address: the Cloudflare Tunnel runs, and the proxy counts everybody as one address in its limits, the \
sign-in's too ($(echo "$believes" | tr '\n' ' ')): set PROXY_REAL_IP_FROM=$front and \
PROXY_REAL_IP_HEADER=CF-Connecting-IP in farm.env and start the proxy again"
  fi
else
  ok "client address: the connection's own (no Cloudflare Tunnel runs)"
fi

# The jobs' verdict, a line for each failing job (`jobs <job>`) and one for the loop itself (`jobs loop`): every check
# has a name of its own (REVIEW-followups-3 F3-2), so the last line tells one job's failure from another's.
jobs=$(call $COMPOSE exec -T jobs sh /app/deploy/web/jobs.sh health)
if [ "$jobs" = ok ]; then
  ok "jobs: every job's last run passed, the loop going"
else
  case "$jobs" in
    *'failing: '*) loop_part=${jobs%%failing: *}; failing_part=${jobs#*failing: } ;;
    *) loop_part=$jobs; failing_part='' ;;
  esac
  loop_part=$(printf '%s' "$loop_part" | sed 's/; *$//')
  [ -z "$loop_part" ] || bad "jobs loop: $loop_part"
  while [ -n "$failing_part" ]; do
    item=${failing_part%%; *}
    bad "jobs ${item%%: *}: ${item#*: }"
    case "$failing_part" in *'; '*) failing_part=${failing_part#*; } ;; *) failing_part='' ;; esac
  done
fi

if alarms=$(call $COMPOSE exec -T alarms python manage.py alarm_worker_health); then
  ok "alarms worker: $(echo "$alarms" | tail -n 1)"
else
  bad "alarms worker: $(echo "$alarms" | tail -n 1)"
fi
# the worker's own setting as it runs (not farm.env's, which may not have been applied yet); the address is not printed
if deadman=$(call $COMPOSE exec -T alarms printenv ALARM_DEADMAN_URL); then
  if [ -n "$deadman" ]; then
    ok "alarms dead man: set (asked after each good pass, from off the server)"
  elif [ "$REQUIRE_DEADMAN" = 1 ]; then
    bad "alarms dead man: none (ALARM_DEADMAN_URL unset): nobody is called when the server or the worker dies"
  else
    ok "alarms dead man: none yet (ALARM_DEADMAN_URL unset; from go-live HEARTBEAT_REQUIRE_DEADMAN=1 fails here)"
  fi
else
  bad "alarms dead man: could not be read ($(echo "$deadman" | tail -n 1))"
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

proof=$(call $COMPOSE exec -T proof sh /usr/local/lib/balik-backup/agent.sh proof-health)
case "$proof" in
  ok*) ok "backup proof: ${proof#ok }" ;;
  *) bad "backup proof: $(echo "$proof" | tail -n 1)" ;;
esac

# The upgrade's own record, read by the script that wrote it (its copy beside the record: the checkout may be half-way).
UPGRADE_DIR=${UPGRADE_DIR:-/var/lib/balik/upgrade}
if [ -d "$UPGRADE_DIR" ] && [ ! -x "$UPGRADE_DIR" ]; then bad "upgrade: $UPGRADE_DIR cannot be read"
elif [ ! -e "$UPGRADE_DIR/record" ]; then ok "upgrade: none recorded"
elif upgrade=$(call sh "$UPGRADE_DIR/upgrade.sh" state); then ok "upgrade: $(echo "$upgrade" | head -n 1)"
else bad "upgrade: $(echo "$upgrade" | head -n 1) (what to do: sh $UPGRADE_DIR/upgrade.sh state)"; fi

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
    -1) bad "sensors silence: no reading stored for 7 days" ;;
    ''|*[!0-9]*) bad "sensors silence: the database could not be asked ($age)" ;;
    *) if [ "$age" -le "$SILENCE_MINUTES" ]; then ok "sensors silence: last reading $age min ago"
       else bad "sensors silence: last reading $age min ago, limit $SILENCE_MINUTES min"; fi ;;
  esac
fi

# The messages only the ingest holds (kept from a broker session the broker discarded: no broker redelivers them), as
# its status rows keep them across its restarts (sensors_ingest_status; REVIEW-followups-1 F1-1): `kept_lost` since the
# installation (a process that died with kept messages waiting has them counted at its next start), against the last
# total a person acknowledged (sensors_kept_loss_acks: the Sensors overview's tile leads to it, or manage.py
# ack_kept_loss). A loss not acknowledged is a failure until it is: never cleared by the clock or by a restart
# (REVIEW-followups-2 F2-1). It is held on purpose, so it is said on a check of its own when one is set (above), and
# then never fails the main check (REVIEW-followups-3 F3-1).
# `kept_unwritten` waiting now: from the last writer's rows (within 90 s of the newest), and only while the newest is
# itself less than 90 s old; an older status (a commit that runs long, the ingest down) is said unknown, never "none
# waiting" (F3-4). Past an hour with none waiting at its last, no connection reports (the farm's only one switched off
# leaves its row behind): said so, and nothing is held back, so an upgrade may stop the ingest (REVIEW-followups-4
# F4-6). Messages waiting are said on a line of their own in every case, and nothing here advises a restart (a stop or
# a restart now would lose them).
own_check "kept loss check" HEARTBEAT_KEPT_LOSS_URL HEARTBEAT_KEPT_LOSS_FAIL_URL \
  "a loss not acknowledged is said on the main check, and holds it down" HEARTBEAT_REQUIRE_KEPT_LOSS_CHECK
kept_check=$own KEPT_URL=$own_ok KEPT_FAIL_URL=$own_fail
kept=$(ask_db "SELECT coalesce(max(kept_lost), 0) || ' '
    || coalesce(max(kept_unwritten) FILTER (WHERE heartbeat_at >= (SELECT max(heartbeat_at) FROM sensors_ingest_status)
       - interval '90 seconds'), 0) || ' '
    || (SELECT coalesce(max(total), 0) FROM sensors_kept_loss_acks) || ' '
    || coalesce(to_char(max(kept_lost_at) AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI\"Z\"'), 'never') || ' '
    || coalesce(floor(extract(epoch FROM now() - max(heartbeat_at)))::int, -1)
  FROM sensors_ingest_status")
kept_status=$?
kept_line=''
# shellcheck disable=SC2086 # five words, split on purpose
set -- $kept
if [ "$kept_status" != 0 ] || [ $# != 5 ] || ! [ "$1" -ge 0 ] 2>/dev/null || ! [ "$2" -ge 0 ] 2>/dev/null \
    || ! [ "$3" -ge 0 ] 2>/dev/null || ! [ "$5" -ge -1 ] 2>/dev/null; then
  bad "kept loss: its counts could not be read ($(echo "$kept" | tail -n 1))"
  kept_check=0                                     # its own check is not asked: its monitor says no ping came
else
  if [ "$1" -gt "$3" ]; then
    kept_line="kept loss: $(( $1 - $3 )) messages kept from a discarded broker session were lost before they were"
    kept_line="$kept_line written since the last acknowledgement ($1 since the installation, the last at $4): a gap in"
    kept_line="$kept_line the readings no broker redelivers; the ingest's log names each loss. Once looked at,"
    kept_line="$kept_line acknowledge it on the Sensors overview or with manage.py ack_kept_loss"
    if [ "$kept_check" = 1 ]; then ok "kept loss: WARNING ${kept_line#kept loss: } (its own check fails)"
    else bad "$kept_line"; fi
  elif [ "$1" -gt 0 ]; then
    ok "kept loss: no message kept from a discarded broker session lost since the last acknowledgement ($1 since" \
      "the installation, the last at $4, acknowledged)"
  else
    ok "kept loss: no message kept from a discarded broker session lost (0 since the installation)"
  fi
  if [ "$5" -lt 0 ]; then
    ok "kept waiting: no status of the ingest yet"
  elif [ "$5" -gt 3600 ] && [ "$2" = 0 ] && [ "$ingest_healthy" = 1 ]; then
    ok "kept waiting: no status from the ingest for $(( $5 / 60 )) min, none waiting at its last: no connection" \
      "reports, nothing it kept waits"
  elif [ "$5" -gt 3600 ]; then             # 0 waited too: a hung ingest never reports again (REVIEW-followups-6 F6-1)
    ok "kept waiting: WARNING the ingest has not reported for $(( $5 / 60 )) min ($2 waited then): lost if it was" \
      "stopped or died (its next start counts them), written only if a hung ingest recovers (docs/ops/incident.md," \
      "the messages the ingest alone held)"
  elif [ "$5" -gt 90 ]; then
    ok "kept waiting: WARNING the ingest's status is $5 s old (status unknown; $2 waited then): do not stop or" \
      "restart the ingest until it reports again"
  elif [ "$2" -gt 0 ]; then
    ok "kept waiting: WARNING $2 messages kept from a discarded broker session wait to be written (their only" \
      "copy): do not stop or restart the ingest until this is 0"
  else
    ok "kept waiting: no kept message waiting to be written"
  fi
fi

storage=$(call $COMPOSE exec -T jobs python manage.py sensors_storage --check)
case "$storage" in
  ok*) ok "sensors storage: no job deletes sensor data by age; every rollup compressed per channel" ;;
  *) bad "sensors storage: $(echo "$storage" | grep -v '^$' | tr '\n' ' ')" ;;
esac

# Readings refused as too old: held until the device is fixed (a technician's visit), so they too may have a check of
# their own (REVIEW-followups-4 F4-3). Each device's line (the command's FAIL lines) is said; an answer without one
# (no answer, an error) is the main check's failure and leaves its own check unpinged.
too_old_check=0 too_old_line=''
if [ "$TOO_OLD_MINUTES" -gt 0 ]; then
  own_check "too old check" HEARTBEAT_TOO_OLD_URL HEARTBEAT_TOO_OLD_FAIL_URL \
    "readings refused as too old are said on the main check, and hold it down until the device is fixed"
  too_old_check=$own TOO_OLD_URL=$own_ok TOO_OLD_FAIL_URL=$own_fail
  too_old=$(call $COMPOSE exec -T jobs python manage.py sensors_storage --too-old "$TOO_OLD_MINUTES")
  found=$(printf '%s\n' "$too_old" | sed -n 's/^FAIL  //p' | paste -sd ';' - | sed 's/;/; /g')
  case "$too_old" in
    ok*) ok "too old: no message refused as too old in the last $TOO_OLD_MINUTES min" ;;
    *) if [ -n "$found" ]; then
         too_old_line="too old: readings refused: $found"
         if [ "$too_old_check" = 1 ]; then ok "too old: WARNING ${too_old_line#too old: } (its own check fails)"
         else bad "$too_old_line"; fi
       else
         bad "too old: could not be asked ($(echo "$too_old" | grep -v '^$' | tail -n 1))"
         too_old_check=0                           # its own check is not asked: its monitor says no ping came
       fi ;;
  esac
elif [ -n "$(setting HEARTBEAT_TOO_OLD_URL '')$(setting HEARTBEAT_TOO_OLD_FAIL_URL '')" ]; then
  bad "too old check: set, but HEARTBEAT_TOO_OLD_MINUTES=0 turns the question off: its monitor gets no ping"
fi

# The checks of their own (when set): each one's failure, or its success, every run, before the main check's ping, so
# a ping its monitor refuses is the main check's failure. Nothing here pings up and then down to alert again: a monitor
# can deliver the two out of order, or resolve an incident someone works on (REVIEW-followups-3 F3-1).
if [ "$say_only" = 1 ]; then kept_check=0 too_old_check=0 URL='' FAIL_URL=''; fi
[ "$kept_check" = 0 ] || own_ping "kept loss check" "$KEPT_URL" "$KEPT_FAIL_URL" "$kept_line"
[ "$too_old_check" = 0 ] || own_ping "too old check" "$TOO_OLD_URL" "$TOO_OLD_FAIL_URL" "$too_old_line"
# The Server page's rows, tab-separated: name, state, moment, amount. A row per check, its state the worst of its lines:
# failing (FAIL), warning (its words begin with WARNING), none (nothing is set up, made or heard yet) or ok;
# then the facts no check judges, without a state: when a dump, a ship and a proof last succeeded, how full the disk is.
page_rows() {
  printf '%s' "$report" | awk 'BEGIN { split("ok none warning failing", states, " ") }
    /^(ok    |FAIL  )/ {
      line = substr($0, 7); name = line; sub(/:.*/, "", name)
      if (match(line, /^(disk|release|(service|certificate) [^ :]+)/)) name = substr(line, 1, RLENGTH)
      said = substr(line, length(name) + 1)
      state = /^FAIL/ ? 4 : said ~ /^: WARNING/ ? 3 : said ~ /^: (none( yet)?( \(|:)|no status of the ingest yet)/ ? 2 : 1
      gsub(/[^A-Za-z0-9 ._\/-]/, "?", name); name = substr(name, 1, 80)
      if (!(name in worst)) order[++rows] = name
      if (state > worst[name]) worst[name] = state
    }
    END { for (i = 1; i <= rows; i++) printf "%s\t%s\t\\N\t\\N\n", order[i], states[worst[order[i]]] }'
  { call $COMPOSE exec -T backup sh /usr/local/lib/balik-backup/agent.sh times
    call $COMPOSE exec -T proof sh /usr/local/lib/balik-backup/agent.sh proof-times
  } | sed -nE 's/^(dump|ship|proof) ([0-9]{9,11})$/\1 \2/p' | while read -r job at; do
    printf 'last %s\t\t%s\t\\N\n' "$job" "$(date -u -d "@$at" '+%Y-%m-%d %H:%M:%S+00')"
  done
  case "$used" in ''|*[!0-9]*) ;; *) printf 'disk used\t\t\\N\t%s\n' "$used" ;; esac
}
# Written after the checks' own pings (their failures are lines too) and before the main one, which says a write that failed.
# Not by --say: a run by hand would make a timer that has stopped look alive on the page.
if [ "$say_only" = 0 ]; then
  written=$(page_rows | call $COMPOSE exec -T db sh -c 'PGPASSWORD=$(head -n 1 /run/secrets/db_backup_password) psql -X -q -1 \
    -v ON_ERROR_STOP=1 -h 127.0.0.1 -U balik_backup -d "$POSTGRES_DB" -c "DELETE FROM core_server_lines" \
    -c "COPY core_server_lines (name, state, moment, amount) FROM STDIN"') \
    || bad "server page: these lines could not be written for it ($(echo "$written" | tail -n 1))"
fi
# The main check. Its last line names every failing check (the words before the first ":" of each FAIL line, a name of
# its own for each check: REVIEW-followups-3 F3-2), so the body a monitor shows says what fails without reading it all.
names=$(printf '%s' "$report" | sed -n 's/^FAIL  \([^:]*\):.*/\1/p' | LC_ALL=C sort -u | paste -sd ',' - \
  | sed 's/,/, /g')
printf '%s' "$report"
if [ "$failed" = 0 ]; then
  [ -z "$URL" ] || curl -fsS -m 10 --retry 3 -o /dev/null "$URL" || echo "the heartbeat could not reach the monitor"
  echo "heartbeat: every check passed"
else
  summary="heartbeat: failing: $names"
  if [ -n "$FAIL_URL" ] && [ "$main_pair" = 1 ]; then
    printf '%s%s\n' "$report" "$summary" | fail_ping "$FAIL_URL" || echo "the failure could not be reported to the monitor"
  fi
  echo "$summary"
  exit 1
fi
