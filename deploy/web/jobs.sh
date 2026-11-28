#!/bin/sh
# The scheduled jobs of a farm's server (deploy/compose.yml service `jobs`; README, Management commands), as the app
# role, in one loop:
#   every JOBS_BROKER_SECONDS (60)  sensor_broker_sync: the broker's passwd and acl from the Sensors configuration (a
#                                   credential or device changed on the pages reaches the broker within a minute plus
#                                   the broker's own 5 s), with the ingest's own broker user (SENSORS_BROKER_EXTRA)
#   every JOBS_TASKS_SECONDS (3600) generate_tasks: the planned tasks of the recurring tasks; close_probe_days: the
#                                   temperature probes' days that are over (what a withdrawal's degree-days read
#                                   of the sensors; a day is closed once, so the hourly turn only finds new ones)
#   once a day                      sensors_housekeeping: dead letters older than 90 days; clearsessions: expired
#                                   sign-ins (Django's own)
# A job has JOBS_TIMEOUT_SECONDS (300) at most: then it is sent SIGTERM, and SIGKILL KILL_GRACE seconds later, and
# counts as failed, so a job that hangs holds the others up for that long and no longer. Each of these jobs is seconds
# of work at a farm's size, the catch-up after a long stop included; five minutes is room enough above that and ends
# well inside the staleness below, so a hang is said as that job's failure, by name. A job that needs longer once (a
# catch-up after a very long stop) is run by hand (docs/ops/monitoring.md).
# A failing job (an exit other than 0, or its time up) is logged, its marker written (STATE/jobs.failed.<job>: how it
# failed and when) and tried again at its next turn; the loop goes on, and the job's next success removes the marker.
# STATE/jobs.alive is touched after every job and every turn: the loop is going.
#
#   sh jobs.sh health   the verdict the container's health check and scripts/heartbeat.sh read: "ok", or (exit 1) why
#                       not: the loop not come round for JOBS_STALE_SECONDS (600), every failing job with its failure
#
# STATE is JOBS_STATE_DIR (/tmp: the container's tmpfs, so a restart starts clean and runs every job at once). The loop
# sleeps JOBS_TURN_SECONDS (15) between its turns. Timings that make no sense are refused, by the loop at its start and
# by the health check: each a whole number of seconds of at least 1, the timeout and its grace inside the staleness.
# The alarms are not here: they are the alarm worker's (deploy/compose.yml service `alarms`).
set -u
STATE=${JOBS_STATE_DIR:-/tmp}
BROKER_EVERY=${JOBS_BROKER_SECONDS:-60}
TASKS_EVERY=${JOBS_TASKS_SECONDS:-3600}
TIMEOUT=${JOBS_TIMEOUT_SECONDS:-300}
STALE=${JOBS_STALE_SECONDS:-600}
TURN=${JOBS_TURN_SECONDS:-15}
# seconds between a timed-out job's SIGTERM and its SIGKILL: a job that heeds SIGTERM ends at once (its transaction
# rolled back by the database); this is only for one that does not
KILL_GRACE=10

stamp() { date -u +%Y-%m-%dT%H:%M:%SZ; }

timings() {  # prints what is wrong with the timings; nothing when they make sense
  for setting in JOBS_BROKER_SECONDS="$BROKER_EVERY" JOBS_TASKS_SECONDS="$TASKS_EVERY" \
                 JOBS_TIMEOUT_SECONDS="$TIMEOUT" JOBS_STALE_SECONDS="$STALE" JOBS_TURN_SECONDS="$TURN"; do
    case "${setting#*=}" in
      ''|*[!0-9]*|0*)
        echo "${setting%%=*} must be a whole number of seconds of at least 1, not '${setting#*=}'"
        return ;;
    esac
  done
  [ $(( TIMEOUT + KILL_GRACE )) -lt "$STALE" ] || echo "JOBS_TIMEOUT_SECONDS ($TIMEOUT) and the kill's grace" \
    "($KILL_GRACE) must end inside JOBS_STALE_SECONDS ($STALE)"
  [ "$TURN" -lt "$STALE" ] || echo "JOBS_TURN_SECONDS ($TURN) must be shorter than JOBS_STALE_SECONDS ($STALE)"
}

health() {
  wrong=$(timings)
  if [ -n "$wrong" ]; then echo "the jobs' timings make no sense: $wrong"; return 1; fi
  loop=""
  if [ ! -f "$STATE/jobs.alive" ]; then
    loop="the jobs' loop has not come round yet"
  else
    age=$(( $(date +%s) - $(stat -c %Y "$STATE/jobs.alive") ))
    [ "$age" -lt "$STALE" ] || loop="the jobs' loop has not come round for $age s (limit $STALE s)"
  fi
  failing=""
  for marker in "$STATE"/jobs.failed.*; do
    [ -f "$marker" ] && failing="${failing:+$failing; }$(head -n 1 "$marker")"
  done
  if [ -z "$loop$failing" ]; then echo ok; return 0; fi
  echo "${loop}${loop:+${failing:+; }}${failing:+failing: $failing}"
  return 1
}

run() {  # run JOB [ARGUMENT...]: the job, within its time; its marker written when it fails, removed when it passes
  job=$1
  echo "$(stamp) jobs: $*"
  timeout -k "$KILL_GRACE" "$TIMEOUT" python manage.py "$@"
  status=$?
  case "$status" in
    0) rm -f "$STATE/jobs.failed.$job" ;;
    124) why="timed out after $TIMEOUT s" ;;
    137) why="killed (its $TIMEOUT s up and SIGTERM not heeded within $KILL_GRACE s, or out of memory)" ;;
    *) why="exit $status" ;;
  esac
  if [ "$status" != 0 ]; then
    echo "$(stamp) jobs: ERROR: $job failed: $why"
    echo "$job: $why, at $(stamp)" > "$STATE/jobs.failed.$job"
  fi
  touch "$STATE/jobs.alive"
}

case "${1:-}" in
  health) health; exit $? ;;
  '') ;;
  *) echo "usage: jobs.sh [health]" >&2; exit 2 ;;
esac
wrong=$(timings)
if [ -n "$wrong" ]; then echo "$(stamp) jobs: refused to start: $wrong" >&2; exit 1; fi
cd /app || exit 1
broker_last=0 tasks_last=0 housekeeping_day=

trap 'exit 0' TERM INT
while :; do
  now=$(date -u +%s)
  if [ $(( now - broker_last )) -ge "$BROKER_EVERY" ]; then
    if [ -n "${SENSORS_BROKER_EXTRA:-}" ]; then
      run sensor_broker_sync --extra "$SENSORS_BROKER_EXTRA"
    else
      run sensor_broker_sync
    fi
    broker_last=$now
  fi
  if [ $(( now - tasks_last )) -ge "$TASKS_EVERY" ]; then
    run generate_tasks
    run close_probe_days
    tasks_last=$now
  fi
  today=$(date -u +%Y-%m-%d)
  if [ "$today" != "$housekeeping_day" ]; then
    run sensors_housekeeping
    run clearsessions
    housekeeping_day=$today
  fi
  touch "$STATE/jobs.alive"
  sleep "$TURN" &
  wait $!
done
