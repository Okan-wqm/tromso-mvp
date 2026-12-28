#!/bin/sh
# The scheduled jobs of a farm's server (deploy/compose.yml service `jobs`; README, Management commands), as the app
# role, in one loop:
#   every JOBS_BROKER_SECONDS (60)  sensor_broker_sync: the broker's passwd and acl from the Sensors configuration (a
#                                   credential or device changed on the pages reaches the broker within a minute plus
#                                   the broker's own 5 s), with the ingest's own broker user (SENSORS_BROKER_EXTRA)
#   every JOBS_SEA_SECONDS (300)    sea_history: the temperature and the oxygen of the open sea at the sea cage sites, read
#                                   from Copernicus Marine and kept (a new site's two years within its first turns, the
#                                   last month and the days ahead once a day; a turn with nothing to read asks nobody).
#                                   JOBS_SEA_BUDGET (45) seconds a turn, so it never holds the broker's file up for long;
#                                   Copernicus not answering is said in the log and is no failure of the job
#   every JOBS_TASKS_SECONDS (3600) generate_tasks: the planned tasks of the recurring tasks; close_probe_days: the
#                                   temperature probes' days that are over (what a withdrawal's degree-days read
#                                   of the sensors; a day is closed once, so the hourly turn only finds new ones; a
#                                   day per transaction, no day begun past four fifths of the time limit, the rest
#                                   the next turn's)
#   once a day                      sensors_housekeeping: dead letters older than 90 days, never one refused as too
#                                   old (it holds a reading); clearsessions: expired
#                                   sign-ins (Django's own); clear_kept_sendings: what create forms held, kept
#                                   with their keys for ENTRY_KEY_SENT_DAYS (30) to answer a second sending (core.already)
# A job has JOBS_TIMEOUT_SECONDS (300) at most: then it is sent SIGTERM, and SIGKILL KILL_GRACE seconds later, and
# counts as failed, so a job that hangs holds the others up for that long and no longer. Five minutes: the longest of
# these jobs is the probe days' catch-up after the jobs were stopped, measured on the go-live stack (deploy/ci/stack.sh
# catchup: 60 days of one probe read every minute, a course in force judged at every day, closed in one run in 10 to
# 21 s on GitHub runners, the run's own start included: 160 to 350 ms a day, the slowest step 0.1 to 0.2 s); it stops
# itself at four fifths of the limit and goes on at the next turn, so no backlog needs more; the closing names each
# day before it begins and its time after, and a time-out of it says that the day it was
# in never fits (a single day longer than the limit is rolled back at every turn: the limit must be raised). The limit
# ends well inside the staleness below, so a hang is said as that job's failure, by name.
# A failing job (an exit other than 0, or its time up) is logged, its marker written (STATE/jobs.failed.<job>: how it
# failed and when; written beside and moved into place, so it is never read half written) and tried again at its next
# turn; the loop goes on, and the job's next success removes the marker. STATE/jobs.alive is touched after every job
# and every turn: the loop is going. While a failure could not be written down (the folder full or unwritable), alive
# is removed and not touched again, so the health check is red rather than well.
#
#   sh jobs.sh health   the verdict the container's health check and scripts/heartbeat.sh read: "ok", or (exit 1) why
#                       not: the loop not come round for JOBS_STALE_SECONDS (600), every failing job with its failure
#
# STATE is JOBS_STATE_DIR (/tmp: the container's tmpfs, so a restart starts clean and runs every job at once). The loop
# sleeps JOBS_TURN_SECONDS (15) between its turns. Timings that make no sense are refused, by the loop at its start and
# by the health check: each a whole number of seconds of at least 1, the timeout at least 2 (the closing's budget is
# four fifths of it in whole seconds) and with its grace inside the staleness.
# The alarms are not here: they are the alarm worker's (deploy/compose.yml service `alarms`).
set -u
STATE=${JOBS_STATE_DIR:-/tmp}
BROKER_EVERY=${JOBS_BROKER_SECONDS:-60}
TASKS_EVERY=${JOBS_TASKS_SECONDS:-3600}
SEA_EVERY=${JOBS_SEA_SECONDS:-300}
SEA_BUDGET=${JOBS_SEA_BUDGET:-45}
TIMEOUT=${JOBS_TIMEOUT_SECONDS:-300}
STALE=${JOBS_STALE_SECONDS:-600}
TURN=${JOBS_TURN_SECONDS:-15}
# seconds between a timed-out job's SIGTERM and its SIGKILL: a job that heeds SIGTERM ends at once; this is only for one
# that does not. Its open transaction is rolled back when the database finds its session gone, between statements or,
# during one, within client_connection_check_interval (deploy/compose.yml, db: 10 s), so its locks go with it. A stop of
# the container (SIGTERM) is passed on to the job under way the same way, and the loop ends once it has: the compose
# service gives it stop_grace_period 30 s, more than the grace
KILL_GRACE=10

stamp() { date -u +%Y-%m-%dT%H:%M:%SZ; }

timings() {  # prints what is wrong with the timings; nothing when they make sense
  for setting in JOBS_BROKER_SECONDS="$BROKER_EVERY" JOBS_TASKS_SECONDS="$TASKS_EVERY" \
                 JOBS_SEA_SECONDS="$SEA_EVERY" JOBS_SEA_BUDGET="$SEA_BUDGET" \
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
  # four fifths of the timeout in whole seconds is the closing's budget, which must be above 0 (review 4, R4-8)
  [ "$TIMEOUT" -ge 2 ] || echo "JOBS_TIMEOUT_SECONDS ($TIMEOUT) must be at least 2: the closing of probe days is given" \
    "four fifths of it, in whole seconds"
}

health() {
  wrong=$(timings)
  if [ -n "$wrong" ]; then echo "the jobs' timings make no sense: $wrong"; return 1; fi
  loop=""
  if [ ! -f "$STATE/jobs.alive" ]; then
    loop="the jobs' loop has not said it is going (just started, or a failure it could not write down: see its log)"
  else
    age=$(( $(date +%s) - $(stat -c %Y "$STATE/jobs.alive") ))
    [ "$age" -lt "$STALE" ] || loop="the jobs' loop has not come round for $age s (limit $STALE s)"
  fi
  failing=""
  for marker in "$STATE"/jobs.failed.*; do
    [ -e "$marker" ] || continue
    line=$(head -n 1 "$marker" 2>/dev/null)
    failing="${failing:+$failing; }${line:-${marker##*/jobs.failed.}: failed (its marker says no more)}"
  done
  if [ -z "$loop$failing" ]; then echo ok; return 0; fi
  echo "${loop}${loop:+${failing:+; }}${failing:+failing: $failing}"
  return 1
}

run() {  # run JOB [ARGUMENT...]: the job, within its time; its marker written when it fails, removed when it passes
  job=$1
  [ -z "$stopping" ] || exit 0                   # a stop that came after the last job: no new one begins
  echo "$(stamp) jobs: $*"
  # in the background, so that a stop (SIGTERM) reaches the job at once (`stop`) rather than after it; a stop that
  # came between its start and `child` being known is passed on here
  timeout -k "$KILL_GRACE" "$TIMEOUT" python manage.py "$@" &
  child=$!
  [ -z "$stopping" ] || kill -TERM "$child" 2>/dev/null
  wait "$child"
  status=$?
  while [ -n "$stopping" ] && kill -0 "$child" 2>/dev/null; do wait "$child"; done
  child=
  if [ -n "$stopping" ]; then echo "$(stamp) jobs: stopped; $job was ended with the loop"; exit 0; fi
  case "$status" in
    0) rm -f "$STATE/jobs.failed.$job" && unwritten=$(echo " $unwritten " | sed "s/ $job / /; s/^ *//; s/ *$//") ;;
    124) why="timed out after $TIMEOUT s" ;;
    137) why="killed (its $TIMEOUT s up and SIGTERM not heeded within $KILL_GRACE s, or out of memory)" ;;
    *) why="exit $status" ;;
  esac
  if [ "$status" != 0 ]; then
    echo "$(stamp) jobs: ERROR: $job failed: $why"
    case "$job:$status" in
      # a day per transaction, each named before it begins, and a wait for the closing's lock too (manage.py
      # close_probe_days): the step cut here is rolled back and begun again at the next turn, so one that never fits
      # makes no progress at all (review 4, R4-7; REVIEW-followups-1 F1-5)
      close_probe_days:124|close_probe_days:137)
        echo "$(stamp) jobs: close_probe_days: its last line above says where it was cut. A \"closing ...\" with no" \
          "\"done in\": that step did not end within JOBS_TIMEOUT_SECONDS ($TIMEOUT s) and was rolled back; a step" \
          "that never fits is begun again at every turn and never gets through: raise JOBS_TIMEOUT_SECONDS." \
          "\"waiting for the closing's lock\": another closing held it (a manual close_probe_days). A step already" \
          "\"done in\": it hung before the next one began (the database)" ;;
    esac
    marker="$STATE/jobs.failed.$job" beside="$STATE/.jobs.failed.$job.tmp"
    if ! { echo "$job: $why, at $(stamp)" > "$beside" && mv -f "$beside" "$marker"; } 2>/dev/null; then
      rm -f "$STATE/jobs.alive"
      case " $unwritten " in *" $job "*) ;; *) unwritten="${unwritten:+$unwritten }$job" ;; esac
      echo "$(stamp) jobs: ERROR: the failure of $job could not be written to $STATE: the loop stops saying it is going"
    fi
  fi
  alive
}

stop() {  # SIGTERM or SIGINT: the job under way is sent SIGTERM (its time's SIGKILL follows within KILL_GRACE if it
          # does not stop), its end is waited for, then the loop ends with 0
  stopping=1
  [ -z "$child" ] || kill -TERM "$child" 2>/dev/null
}

alive() {  # the loop is going: said unless a failure could not be written down
  [ -n "$unwritten" ] || touch "$STATE/jobs.alive"
}

case "${1:-}" in
  health) health; exit $? ;;
  '') ;;
  *) echo "usage: jobs.sh [health]" >&2; exit 2 ;;
esac
wrong=$(timings)
if [ -n "$wrong" ]; then echo "$(stamp) jobs: refused to start: $wrong" >&2; exit 1; fi
cd /app || exit 1
broker_last=0 tasks_last=0 sea_last=0 housekeeping_day= unwritten= child= stopping=

trap stop TERM INT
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
    run close_probe_days --budget $(( TIMEOUT * 4 / 5 ))
    tasks_last=$now
  fi
  today=$(date -u +%Y-%m-%d)
  if [ "$today" != "$housekeeping_day" ]; then
    run sensors_housekeeping
    run clearsessions
    run clear_kept_sendings
    housekeeping_day=$today
  fi
  # last in the turn: it asks a service abroad, and nothing of the farm's own waits for it
  if [ $(( now - sea_last )) -ge "$SEA_EVERY" ]; then
    run sea_history --budget "$SEA_BUDGET"
    sea_last=$now
  fi
  alive
  sleep "$TURN" &
  wait $!
  [ -z "$stopping" ] || exit 0
done
