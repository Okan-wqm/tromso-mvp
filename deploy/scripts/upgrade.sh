#!/bin/sh
# One command to move a farm to a new release, and one to go back (docs/ops/upgrade.md, whose steps it runs in their
# order). As root, from deploy/:
#
#   sh scripts/upgrade.sh to <release tag> [--anyway] [--withdrawals-end-earlier "<who says so, and why>"]
#       The refusals first (nothing is touched): not root, no such release, one older than what runs, a file of the
#       checkout changed by hand, another upgrade at work, a line of the heartbeat that fails already (--anyway goes on
#       past those lines, and past kept messages that wait to be written). Then, stopping at the first that fails:
#         1 backup    a dump, a base backup and a ship
#         2 code      the release checked out
#         3 settings  what its farm.env.example changed is shown; the four images of farm.env get the release's name
#         4 images    built; then, with everything still running: the database's own version, the deploy check, the new
#                     CHECK constraints against the rows there are
#         5 stop      web, jobs, alarms and ingest; the end of every open medicine withdrawal is written down as the release
#                     that ran until now works it out (its own image); the moment to go back to, its WAL archived, shipped
#         6 start     the release step (migrations, rights, files); the withdrawals' ends as the new release works them out
#                     against those, while nobody can harvest by them yet; then everything
#         7 health    every service healthy
#         8 checks    what only the superuser may set (deploy/db/sql/functions.sql, limits.sql: idempotent, every time),
#                     the roles, the project's check, and the heartbeat's lines against those of before
#       A stop says which step, what state the farm is in and what to do. The same command goes on from there, after a
#       restart of the server too; with another release (a corrected one) it goes forward to that one, and the moment to
#       go back to stays the first one's while the database holds migrations.
#       A withdrawal that would end earlier on the new release stops step 6: fish the farm was told to hold would be free.
#       It names them with both days, and the two ways on: keep the longer ends (manage.py withdrawal_ends compare --floor),
#       or --withdrawals-end-earlier, which goes past the very lines that were shown and is kept in the record. A release
#       from before that command cannot be compared: said there and again at the end, never passed over.
#   sh scripts/upgrade.sh back
#       To the release before. While no migration ran: the old code and images, nothing lost. It looks at the database first:
#       one that was moved to another TimescaleDB or migrated by hand (step 4 may send a person there) is none the old release
#       can run on, and it refuses, with nothing touched, and names the way back. After a migration it is a restore:
#       step 1's base backup and the WAL up to the moment of step 5. It says from when everything is lost and wants that
#       moment typed. The data it replaces is not deleted: it stays in a volume of its own, named at the end.
#   sh scripts/upgrade.sh state
#       What was begun and how far it came: none, under way, half done (nobody is running it: exit 1), done, gone back.
#       The heartbeat reads its first line (`upgrade`).
#
# What it writes down is in UPGRADE_DIR (/var/lib/balik/upgrade), outside the checkout it changes: the record, a log per
# upgrade, and the copy of this script it runs from, which is the new release's own: the first upgrade from a release
# without this script takes it from the new one (docs/ops/upgrade.md). Settings, from the environment: ENV_FILE
# (farm.env), COMPOSE, UPGRADE_DIR, UPGRADE_WAIT_SECONDS (900: how long the services may take to turn healthy, and a
# database that goes back to open; the backup's own health check is asked once a minute).
set -u
umask 022                                  # what git writes goes into the images, whose servers are no root (UPGRADE_DIR is 0700)
DIR=${UPGRADE_DIR:-/var/lib/balik/upgrade}
RECORD=$DIR/record
AGENT=/usr/local/lib/balik-backup/agent.sh
WAIT=${UPGRADE_WAIT_SECONDS:-900}
NAMES='WEB_IMAGE DB_IMAGE BACKUP_IMAGE INGEST_IMAGE'
step='' LOG=''

say() { [ -z "$LOG" ] || printf '%s\n' "$*" >> "$LOG"; printf '%s\n' "$*"; }
die() { say "REFUSED: $*"; say "Nothing was changed."; exit 1; }
get() { [ ! -f "$RECORD" ] || sed -n "s/^$1=//p" "$RECORD" | tail -n 1; }
put() {  # put NAME VALUE [NAME VALUE ...]: whole or not at all, and on the disk: a server may stop at any moment
  { [ ! -f "$RECORD" ] || cat "$RECORD"; while [ $# -gt 0 ]; do printf '%s=%s\n' "$1" "$2"; shift 2; done; } \
    | awk '{ name = substr($0, 1, index($0, "=") - 1); if (!(name in last)) order[++n] = name; last[name] = $0 }
        END { for (i = 1; i <= n; i++) print last[order[i]] }' > "$RECORD.new" \
    && sync "$RECORD.new" && mv "$RECORD.new" "$RECORD" && sync "$DIR" || { echo "FAIL: $RECORD cannot be written" >&2; exit 1; }
}
setting() {  # setting NAME DEFAULT: as compose reads it, the environment before farm.env
  value=$(printenv "$1" 2>/dev/null || true)
  [ -n "$value" ] || value=$(sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1)
  echo "${value:-$2}"
}
dc() { $COMPOSE "$@"; }
run() {  # run COMMAND...: said, run, its output on the screen and in the log (`answer`: its last line); its own status
  say "+ $*"
  rm -f "$DIR/status"                      # one that cannot be written (a full disk) is a failure, never the last one's word
  { "$@" 2>&1; echo $? > "$DIR/status"; } | tee "$DIR/answer" | tee -a "$LOG"
  answer=$(tail -n 1 "$DIR/answer")
  status=$(cat "$DIR/status" 2> /dev/null)
  return "${status:-1}"
}
run_brief() {  # the same, but only its FAIL lines and its last line on the screen; the log has the whole of it
  say "+ $*"
  "$@" > "$DIR/answer" 2>&1
  status=$?
  cat "$DIR/answer" >> "$LOG"
  { grep '^FAIL' "$DIR/answer"; tail -n 1 "$DIR/answer"; } | uniq
  return $status
}
ask() {  # ask SQL: one value of the farm's database, as its superuser; nothing said
  value=$($PSQL -c "$1" 2>> "${LOG:-/dev/null}") && [ -n "$value" ] && printf '%s\n' "$value" | tail -n 1
}
local_time() {  # local_time MOMENT: to the minute, as the farm's clock shows it (a server without the zones: in UTC, and so said)
  zone=$(setting COMPANY_TIME_ZONE Europe/Oslo)
  if [ -f "/usr/share/zoneinfo/$zone" ]; then TZ=$zone date -d "$1" '+%Y-%m-%d %H:%M'; else date -u -d "$1" '+%Y-%m-%d %H:%M UTC'; fi
}
stamp() { date -u +%Y%m%dT%H%M%SZ; }

# ---- what state the farm is in, from the record alone

farm_now() {
  case "$(get past)$(get database)" in
    going) data="its database is being put back to $(get moment)" ;;
    restored) data="its database is as it was at $(get moment)" ;;
    changed) data="its database holds migrations of the new release, all or a part of them: the release before must not be started on it" ;;
    same) data="its database is as the release before knows it: there was no migration to run" ;;
    '') data="nothing was changed in its database" ;;
    *) data="its database was changed by hand: $(get past). The release before must not be started on it" ;;
  esac
  case "$(get services)" in
    stopped) echo "the console, the jobs, the alarm worker and the ingest are STOPPED: nobody can sign in, no alarm is raised, and the broker keeps the sensors' messages meanwhile; $data" ;;
    new) echo "it runs on $(get to_name); $data" ;;
    *) echo "it runs on $(get from_name), as before; $data" ;;
  esac
}
commands() {
  if [ "$(get swap)" != '' ]; then
    say "To end going back:     sh $DIR/upgrade.sh back      (there is no way forward from here; nothing more is lost by it)"
    return
  fi
  say "To go on, after that:  sh $DIR/upgrade.sh to $(get to_name)"
  say "                       (or to a corrected release, by its own tag)"
  if [ -n "$(get past)" ]; then
    say "To go back:            not with this script, $(get from_name) cannot run on the database: $(way_back)"
  elif [ "$(get database)" = changed ]; then
    say "To go back:            sh $DIR/upgrade.sh back      everything since $(local_time "$(get moment)") would be lost; it asks first"
  else
    say "To go back:            sh $DIR/upgrade.sh back      nothing is lost by it (it looks first whether the database was changed by hand)"
  fi
}
way_back() {
  made_at=$(get backup)
  echo "a restore on its images, to the moment written down before that was done, or of the dump from before it (docs/ops/upgrade.md, \"When it fails\"${made_at:+; step 1 of this upgrade made a backup at $made_at})"
}
stopped() {  # stopped WHY WHAT-TO-DO: the end of a run that cannot go on
  trap '' INT TERM HUP
  put why "$1"
  say ""
  say "STOPPED in step $step: $1"
  say "The farm now: $(farm_now)."
  say "What to do: $2"
  commands
  say "All of it is in $LOG"
  exit 1
}
state_line() {
  if [ ! -f "$RECORD" ]; then echo "none recorded"; return; fi
  went="the upgrade from $(get from_name) to $(get to_name)"
  case "$(get state)" in
    done) echo "none half done (the last, to $(get to_name), was done at $(get ended))" ;;
    back) echo "none half done ($went was taken back at $(get ended))" ;;
    *) if [ "${1:-}" = held ]; then echo "$went is under way, in step $(get step)"
       else echo "$went is HALF DONE since $(get touched), and nobody is running it: it stopped in step $(get step)"; return 1; fi ;;
  esac
}
begin() {  # begin STEP WORDS: written down before its work begins
  step=$1
  put step "$1" why '' touched "$(date -u '+%Y-%m-%d %H:%M UTC')"
  say ""
  say "== $1: $2"
}

# ---- the steps to a new release

lines_of_heartbeat() { run_brief sh scripts/heartbeat.sh --say; heartbeat_status=$?; cp "$DIR/answer" "$DIR/$1"; }
failing() { sed -n 's/^FAIL  \([^:]*\):.*/\1/p' "$DIR/$1" | LC_ALL=C sort -u; }

step_backup() {
  begin "1 backup" "a dump, a base backup and a ship"
  if [ -n "$(get backup)" ]; then say "   made at $(get backup), when this upgrade began"; return; fi
  todo="no release goes in without a backup: see what failed above, and docs/ops/backup-and-restore.md"
  run dc exec -T backup sh $AGENT now || stopped "the backup failed" "$todo"
  run dc exec -T backup sh $AGENT snapshots || stopped "the repository's snapshots cannot be listed" "$todo"
  put backup "$(date -u '+%Y-%m-%d %H:%M UTC')"
}

step_code() {
  begin "2 code" "the release $ref"
  run git checkout -q --detach "$ref" || stopped "git could not check $ref out" "read git's words above"
}

images() { grep -E "^($(echo "$NAMES" | tr ' ' '|'))=" "$1"; }
put_images() {  # put_images FILE: the image lines of farm.env are FILE's, no more and no fewer; nothing else in it changes
  cp -p "$ENV_FILE" "$ENV_FILE.new" && awk -v file="$1" -v names="$NAMES" '
    BEGIN { count = split(names, name, " "); while ((getline line < file) > 0) image[substr(line, 1, index(line, "=") - 1)] = line }
    { for (i = 1; i <= count; i++) if (index($0, name[i] "=") == 1) { if (name[i] in image) print image[name[i]]; delete image[name[i]]; next }
      print }
    END { for (i = 1; i <= count; i++) if (name[i] in image) print image[name[i]] }' "$ENV_FILE" > "$ENV_FILE.new" \
    && sync "$ENV_FILE.new" && mv "$ENV_FILE.new" "$ENV_FILE"
}

step_settings() {
  begin "3 settings" "what the release changes in farm.env.example, and its images' names in $ENV_FILE"
  run git diff "$(get from)" "$(get to)" -- farm.env.example || stopped "git could not compare the two" "read git's words above"
  tag=$(echo "$ref" | tr -c 'A-Za-z0-9_.\n-' '-' | cut -c1-120)
  for name in $NAMES; do
    now=$(setting "$name" "balik-$(echo "${name%_IMAGE}" | tr 'A-Z' 'a-z'):local")
    case "${now##*/}" in *:*) now=${now%:*} ;; esac
    echo "$name=$now:$tag"
  done > "$DIR/images.new"
  put_images "$DIR/images.new" || stopped "$ENV_FILE cannot be written" "is the disk full?"
  say "   $(tr '\n' ' ' < "$DIR/images.new")"
  run dc config -q || stopped "$ENV_FILE does not have what the release needs" \
    "add the setting named above to $ENV_FILE (farm.env.example says what it is for)"
}

holds() { docker run --rm --entrypoint sh "$1" -c 'echo "PostgreSQL $(postgres --version | sed "s/[^0-9]*\([0-9]*\).*/\1/") TimescaleDB $(sed -n "s/^default_version = .\(.*\).$/\1/p" "$(pg_config --sharedir)/extension/timescaledb.control")"'; }
HOLDS="SELECT format('PostgreSQL %s TimescaleDB %s', current_setting('server_version_num')::int / 10000, extversion)
  FROM pg_extension WHERE extname = 'timescaledb'"

made() { git ls-tree -r --name-only --full-tree "$1" | grep '/migrations/[0-9][^/]*\.py$'; }
# What keeps the release before from being started on the database as it is, though no migration of this upgrade does: a move to
# another TimescaleDB, or the new release's `migrate`, by hand. Asked of the image and of the code of both releases, never of
# what the database was when the upgrade began: it may have been done by then.
past_it() {  # in words; nothing when nothing does; 1 when it cannot be asked
  image=$(sed -n 's/^DB_IMAGE=//p' "$DIR/images.before" | tail -n 1)
  old=$(holds "${image:-balik-db:local}") && there=$(ask "$HOLDS") \
    && $PSQL -c "SELECT app || '/migrations/' || name || '.py' FROM django_migrations" > "$DIR/applied" 2>> "$LOG" \
    && made "$(get from)" > "$DIR/made.before" && made "$(get to)" > "$DIR/made.after" || return 1
  words=''
  [ "$old" = "$there" ] || words="it holds $there, and the image of $(get from_name) is $old"
  only=$(grep -xFf "$DIR/made.after" "$DIR/applied" | grep -vxFf "$DIR/made.before" | LC_ALL=C sort | tr '\n' ' ')
  [ -z "$only" ] || words="${words:+$words; }it holds migrations $(get from_name) does not have: ${only% }"
  [ -z "$words" ] || echo "$words"
}

step_images() {
  begin "4 images" "built, and tried against the farm while it still runs"
  run dc build || stopped "an image could not be built" "read the build's last lines above (no room? no network?)"
  for image in $(dc config --images | grep '@sha256:' | sort -u); do
    docker image inspect "$image" > /dev/null 2>&1 || run docker pull "$image" \
      || stopped "$image could not be fetched" "is the network there? Nothing starts without it"
  done
  new=$(holds "$(setting DB_IMAGE balik-db:local)") && old=$(ask "$HOLDS") \
    || stopped "the database's version could not be asked" "is the database healthy (docker compose ps)? See the log"
  if [ "$new" != "$old" ]; then
    stopped "the release's database image holds $new, the farm's database $old" \
      "move it first, by hand: docs/ops/upgrade.md, \"A new TimescaleDB\" (a new PostgreSQL major is a restore into a new server)"
  fi
  if [ "$(get database)" != changed ]; then        # else the migrations there are this upgrade's own, and its moment is from before
    past=$(past_it) || stopped "whether $(get from_name) could run on the database again could not be asked" \
      "is its database image still here (docker image ls), and the database healthy? See the log"
    put past "$past"
  fi
  run dc run --rm --no-deps -T release python manage.py check --deploy --fail-level WARNING \
    || stopped "the deploy check refuses a setting" "correct what its id above names in $ENV_FILE or in the secrets"
  run dc run --rm --no-deps -T manage python manage.py check_pending_constraints \
    || stopped "the new CHECK constraints could not be tried, or would refuse rows that are there" \
      "correct the rows named above, if any, in the console, or as the release's notes say (when the console is stopped, go back first)"
}

stop_what_writes() {
  if [ "$(get services)" != stopped ]; then
    if [ "$(get anyway)" != 1 ]; then
      lines_of_heartbeat lines.now
      if grep -q '^ok    kept waiting: WARNING' "$DIR/lines.now"; then
        grep '^ok    kept waiting: WARNING' "$DIR/lines.now"
        stopped "the ingest holds messages that are nowhere else, and stopping it would lose them" \
          "wait until the heartbeat says \"no kept message waiting to be written\" (docs/ops/incident.md)"
      fi
    fi
    # the image the console ran on until now, by its id: farm.env has the new release's name by now
    old=$(docker inspect -f '{{.Image}}' "$(dc ps -aq web | head -n 1)" 2>> "$LOG") || old=$(sed -n 's/^WEB_IMAGE=//p' "$DIR/images.before")
    echo "WEB_IMAGE=${old:-balik-web:local}" > "$DIR/web.before"
  fi
  put services stopped
  run dc stop web jobs alarms ingest || stopped "a service could not be stopped" "see docker compose ps"
}

# The ends of the medicine withdrawals, by the release that ran until now and by the new one, on the same records (README,
# Landing a change of the withdrawal rule). As root in its container: the folder is root's, and the file names the farm's fish.
ends_before() {
  mkdir -p "$DIR/ends" && rm -f "$DIR/ends/before.json"
  todo="see the lines above, and the log"
  there=$(dc --env-file "$DIR/web.before" run --rm --no-deps -T manage \
    sh -c 'test -f farm/management/commands/withdrawal_ends.py && echo there || echo missing' 2>> "$LOG" | tail -n 1)
  case "$there" in
    there) ;;
    missing) say "   NOT COMPARED: the release that ran until now cannot say where the medicine withdrawals end (it has no withdrawal_ends)"
      return ;;
    *) stopped "the release that ran until now could not be asked for the ends of the medicine withdrawals" "$todo" ;;
  esac
  run dc --env-file "$DIR/web.before" run --rm --no-deps -T -u root -v "$DIR/ends:/ends" manage \
    python manage.py withdrawal_ends dump --out /ends/before.json \
    || stopped "the ends of the medicine withdrawals could not be written down" "$todo"
}
ends_after() {
  put not_compared ''
  if [ ! -s "$DIR/ends/before.json" ]; then put not_compared 1; say_not_compared; return; fi
  compare="run --rm --no-deps -T -u root -v $DIR/ends:/ends:ro manage python manage.py withdrawal_ends compare /ends/before.json"
  run dc $compare && return
  earlier=$(grep '^EARLIER' "$DIR/answer")
  [ -n "$earlier" ] || stopped "the ends of the medicine withdrawals could not be compared" \
    "see the lines above: until they are, nobody knows whether fish would be let go too early"
  shown=$(printf '%s\n' "$earlier" | cksum)
  if [ -n "$(get ends_taken_by)" ] && [ "$(get ends_taken)" = "$shown" ]; then
    say "   gone past, as said on the command line: $(get ends_taken_by)"
    return
  fi
  put ends_shown "$shown"
  stopped "$(printf '%s\n' "$earlier" | wc -l) medicine withdrawal(s) would end EARLIER on $(get to_name) than the farm was told: the lines EARLIER above say which fish, until when they were held and until when they would be" \
    "ask who answers for the fish's medicines. Then one of two, and the same upgrade again:
  keep the longer ends (each stays as it was until a person lifts it, manage.py withdrawal_floors):
    $COMPOSE $compare --floor --reason \"<what changed, and who said to keep them>\"
  or let them end earlier, which the record of this upgrade keeps with who said so:
    sh $DIR/upgrade.sh to $(get to_name) --withdrawals-end-earlier \"<who says so, and why>\""
}
say_not_compared() {
  say "   NOT COMPARED: whether a medicine withdrawal ends earlier on this release than the farm was told is not known. Before"
  say "   the next harvest or delivery, look at the end of every open withdrawal (Treatments) against what was written down before"
}

step_stop() {
  begin "5 stop" "nothing writes any more; the withdrawals' ends as they were; the moment to go back to"
  if [ "$(get database)" = changed ]; then
    say "   the database holds migrations already: the moment to go back to stays $(get moment)"
    # the farm is in use on a release that stopped later, and goes forward to another: what it was told since counts
    if [ "$(get services)" = new ] && [ "$(get runs)" != "$(get to)" ]; then stop_what_writes; ends_before; fi
    return
  fi
  stop_what_writes
  ends_before
  todo="see the database: docker compose logs db"
  run $PSQL -c "SELECT clock_timestamp()" && date -d "$answer" > /dev/null || stopped "the database does not say its time" "$todo"
  moment=$answer
  # a transaction after the moment, which the way back stops before; its WAL segment is the last one it needs
  run $PSQL -c "SELECT pg_current_xact_id()" || stopped "the database answers no more" "$todo"
  run $PSQL -c "SELECT pg_walfile_name(pg_switch_wal())" || stopped "the WAL could not be switched" "$todo"
  segment=$answer
  tries=0
  until last=$(ask "SELECT last_archived_wal FROM pg_stat_archiver") && [ "$(printf '%s\n%s\n' "$segment" "$last" | LC_ALL=C sort | head -n 1)" = "$segment" ]; do
    tries=$((tries + 1))
    [ $tries -lt 60 ] && [ $tries -lt "$WAIT" ] || stopped "the WAL up to that moment is not archived (last: ${last:-none}, wanted: $segment)" \
      "without it there is no way back to this moment: see the archiver (the heartbeat's line \"backup\") and the disk"
    sleep 2
  done
  base=$(dc exec -T backup sh -c 'ls -1d /backups/base/balik-*Z' | tail -n 1)
  held=$(ask "$HOLDS") && migrations=$(ask "SELECT count(*) || ' ' || max(id) FROM django_migrations") && [ -n "$base" ] \
    || stopped "what the way back needs could not be written down (the base backup, the migrations there are)" "$todo"
  put base "$base" holds "$held" migrations "$migrations" moment "$moment"
  say "   the moment to go back to: $moment ($(local_time "$moment") at the farm)"
  run dc exec -T backup sh $AGENT ship || stopped "the ship off the server failed" "see docs/ops/backup-and-restore.md"
}

release_step() {  # the release's own step alone: nothing that serves, or that closes a day, runs before the ends are compared
  before=$(get database)
  began=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  put database changed                     # until its own words say otherwise: a server may stop in the middle of it
  run dc up -d release && run docker wait "$(dc ps -aq release | head -n 1)" && [ "$answer" = 0 ]
  ended=$?
  words=$(dc logs --no-log-prefix --since "$began" release 2>&1) || words="release: migrate (its log cannot be read)"
  printf '%s\n' "$words" >> "$LOG"
  if [ "$before" != changed ]; then
    case "$words" in
      *"release: migrate"*"No migrations to apply"*) put database same ;;
      *"release: migrate"*) ;;
      *) put database "$before" ;;
    esac
  fi
  if [ "$ended" != 0 ]; then
    printf '%s\n' "$words" | tail -n 25
    case "$words" in
      *"release: migrate"*) stopped "the release step failed at the migrations, or after them" \
        "read its lines above. Go forward to a corrected release, or go back: what failed is not repaired by hand" ;;
      *) stopped "the release step refused before the migrations" \
        "correct what its lines above name; rows are corrected with the release before running, so go back first" ;;
    esac
  fi
}

step_start() {
  begin "6 start" "the release step, the withdrawals' ends, then every service"
  if [ "$(get services)" != new ]; then release_step; ends_after; fi
  began=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  run dc up -d                             # the release step once more, which finds nothing left to do
  up=$?
  case "$up $(dc logs --no-log-prefix --since "$began" release 2>> "$LOG")" in
    0*|*"release: done"*) put services new runs "$(get to)" ;;
  esac
  [ "$up" = 0 ] || stopped "a service did not start" "docker compose ps, and docker compose logs of the one it names"
}

healthy() {  # healthy: every service of the stack there and running, and well where it says how it is; else `unwell`
  tries=0
  while :; do
    states=$(dc ps -a --format '{{.Service}} {{.State}} {{.Health}}' 2>> "$LOG")
    services=$(dc config --services 2>> "$LOG") || states=''
    unwell=''
    for service in $services; do
      line=$(printf '%s\n' "$states" | sed -n "s/^$service \(.*\)/\1/p" | head -n 1)
      case "$service $line" in "release "*|*" running healthy"|*" running "|*" running") ;; *) unwell="$unwell $service ${line:-not there}," ;; esac
    done
    [ -z "$states" ] || [ -n "$unwell" ] || return 0
    tries=$((tries + 5))
    [ $tries -lt "$WAIT" ] || { unwell=${unwell:- docker compose does not answer,}; unwell=${unwell% }; unwell=${unwell%,}; return 1; }
    sleep 5
  done
}

step_health() {
  begin "7 health" "every service healthy, within $WAIT s"
  healthy || stopped "not healthy after $WAIT s:$unwell" \
    "docker compose logs of the service named; the web server names a setting it refuses"
  say "   every one"
}

step_checks() {
  begin "8 checks" "the superuser's part, the roles, the project's check, the heartbeat"
  todo="the farm is in use meanwhile; go on once it is right, or go back"
  run $PSQL -f /etc/balik/sql/functions.sql -f /etc/balik/sql/limits.sql \
    || stopped "what only the superuser may set could not be set" "$todo (docs/ops/database-roles.md)"
  run_brief sh scripts/check-roles.sh || stopped "a database role holds a right it must not, or lacks one" \
    "$todo (docs/ops/database-roles.md)"
  run dc run --rm --no-deps -T manage python manage.py check --database default --fail-level WARNING \
    || stopped "the project's check is not quiet" "it names the rows and the statement that repairs them; $todo"
  lines_of_heartbeat lines.after
  worse=$(failing lines.after | grep -vxF "$(cat "$DIR/failing.before")")
  if [ -n "$worse" ]; then
    stopped "the heartbeat fails on what it did not before: $(echo "$worse" | paste -sd ',' - | sed 's/,/, /g')" \
      "docs/ops/monitoring.md says what each line means; $todo"
  fi
}

to() {
  if [ -n "$(get kept)" ]; then docker volume rm "$(get kept)" > /dev/null 2>&1; put kept ''; fi   # a way back begun, not taken
  step_backup
  step_code
  step_settings
  step_images
  step_stop
  step_start
  step_health
  step_checks
  put state done ended "$(date -u '+%Y-%m-%d %H:%M UTC')"
  say ""
  say "DONE: the farm runs on $ref."
  [ -z "$(get not_compared)" ] || say_not_compared
  if [ -n "$(get past)" ]; then
    say "There is no going back with this script: the database was changed by hand, and $(get from_name) cannot run on it"
    say "($(get past))."
    say "The way back is $(way_back)."
  else
    if [ "$(get database)" = changed ]; then
      say "Going back loses everything since $(local_time "$(get moment)"), and is possible from here until the next base backup:"
    else say "Going back loses nothing (the release had no migration):"; fi
    say "  sh $DIR/upgrade.sh back"
  fi
  say "Now sign in, look at what the release changed, record one thing, see that new readings arrive, and write the"
  say "release and the date in the farm's record. The log: $LOG"
}

# ---- the way back

say_loss() {
  moment=$(get moment) since=$(local_time "$(get moment)")
  say "Going back to $(get from_name) puts the database back to the moment before the migrations:"
  say ""
  say "    $since   (the farm's clock; $moment)"
  say ""
  say "EVERYTHING RECORDED SINCE THEN IS LOST: feeding, counts, treatments, tasks, messages, alarms, sensor readings."
  entries=$(ask "SELECT count(*) FROM audit_log WHERE created_at > '$moment'") || entries="could not be counted"
  readings=$(ask "SELECT count(*) FROM sensors_reading WHERE ts > '$moment'") || readings="could not be counted"
  say "  entries of the activity log since then: $entries"
  say "  sensor readings since then:             $readings"
  say "Print or write down what people must enter again before you go on. The data it replaces stays on this server, in"
  say "a volume of its own, but no page reads it."
}

swap() {  # the prepared folder takes the farm's place; run again after a stop at any point, it ends the same
  # The prepared one is told by its recovery.signal, never by which folder is there: Docker may have made an empty one anew
  # (which `mv -T` takes the place of; it refuses one that holds anything).
  if [ -e "$ready/recovery.signal" ]; then
    [ -e "$live.replaced" ] || mv -T "$live" "$live.replaced" || return 1
    mv -T "$ready" "$live" || return 1
  fi
  if [ -e "$live.replaced" ]; then
    mv -T "$live.replaced" "$ready" || return 1
  fi
}

prepare() {
  begin "back 2 prepare" "the database of $(get moment), beside the present one, which is not touched"
  todo="the present database is untouched. By hand: docs/ops/upgrade.md, \"When it fails\""
  base=$(get base)
  dc --profile ops run --rm --no-deps -T --entrypoint sh restore -c "test -f $base/base.tar.gz" >> "$LOG" 2>&1 \
    || stopped "the base backup from before the upgrade, $base, is no longer on this server (a newer one took its place)" \
      "it is in the repository off the server: docs/ops/backup-and-restore.md, \"Restore to a moment\""
  old=$(sed -n 's/^DB_IMAGE=//p' "$DIR/images.before" | tail -n 1)
  old=$(holds "${old:-balik-db:local}") || stopped "the database image of before cannot be asked" "is it still here (docker image ls)? $todo"
  [ "$old" = "$(get holds)" ] || stopped "the database image of before holds $old, the database at that moment $(get holds)" \
    "the dump from before the move is the way back: docs/ops/upgrade.md, \"A new TimescaleDB\""
  need=$(du -sk "$live" | cut -f1) free=$(df -Pk "$live" | awk 'NR == 2 {print $4}')
  [ "$free" -gt "$((need + need / 10))" ] || stopped "no room for a second copy of the database: $((need / 1024)) MB and a tenth more are needed, $((free / 1024)) MB are free" \
    "make room; $todo (it deletes the present data first, and needs no more room)"
  # what an interrupted run left in the volume this script made goes first
  docker volume rm "$kept" > /dev/null 2>&1
  docker volume create "$kept" > /dev/null || stopped "the volume $kept could not be made" "$todo"
  run dc --profile ops run --rm --no-deps -T -u root -v "$kept:/pgdata" -v "${project}_wal-archive:/wal-archive:ro" --entrypoint sh restore \
    -c "sh $AGENT prepare-pitr $base /wal-archive /pgdata '$(get moment)' && chown -R postgres:postgres /pgdata" \
    || stopped "the base backup could not be unpacked" "$todo"
}

back_code() {
  run git checkout -q --detach "$(get from)" || stopped "git could not check $(get from_name) out" "read git's words above"
  put_images "$DIR/images.before" || stopped "$ENV_FILE cannot be written" "is the disk full?"
  say "   $(images "$ENV_FILE" | tr '\n' ' ')"
}

back() {
  restores=0
  case "$(get database)" in changed|going) restores=1 ;; esac
  if [ "$(get swap)" = '' ]; then
    past=$(get past)                       # of the moment a restore goes back to; without one it is the database as it is now
    if [ "$restores" = 0 ]; then
      if past=$(past_it); then put past "$past"
      elif grep -q '^past=' "$RECORD"; then  # a database the new release cannot start is a reason to go back
        past=$(get past)
        say "The database or its old image does not answer: gone by what step 4 found."
      else die "whether $(get from_name) can run on the database cannot be asked: is the database running (docker compose up -d db), and the database image of before still here (docker image ls)?"; fi
    fi
    [ -z "$past" ] || die "$(get from_name) cannot run on the database: $past.
The way back is $(way_back)."
  fi
  if [ "$restores" = 1 ] && [ "$(get swap)" = '' ]; then
    say_loss
    since=$(local_time "$(get moment)")
    say ""
    printf 'Type that moment, %s, to go back and lose what came after it: ' "$since"
    read -r typed <&3 || typed=''
    echo
    if [ "$typed" != "$since" ]; then
      say "Not typed: nothing was done. The farm now: $(farm_now)."
      exit 1
    fi
    say "typed: $typed"
  fi
  put state ''
  trap 'stopped "interrupted" "nothing more: it can go on from here"' INT TERM HUP
  begin "back 1 stop" "nothing writes any more"
  project=$(setting COMPOSE_PROJECT_NAME farm)
  if [ "$(get services)" != '' ] && [ "$(get swap)" = '' ]; then
    put services stopped
    run dc stop web jobs alarms ingest || stopped "a service could not be stopped" "see docker compose ps"
  fi
  if [ "$restores" = 1 ]; then
    kept=$(get kept)
    if [ -z "$kept" ]; then kept=${project}_pgdata-replaced-$(stamp); put kept "$kept"; fi
    live=$(docker volume inspect -f '{{.Mountpoint}}' "${project}_pgdata") \
      || stopped "the database's volume ${project}_pgdata is not there" "docker volume ls: docs/ops/upgrade.md, \"When it fails\""
    [ "$(get swap)" != '' ] || prepare
    ready=$(docker volume inspect -f '{{.Mountpoint}}' "$kept") || stopped "the volume $kept is not there" "docker volume ls"
  fi
  begin "back 3 code" "$(get from_name), its code and its images"
  if [ "$restores" = 1 ] && [ "$(get swap)" != done ]; then
    run dc stop || stopped "a service could not be stopped" "see docker compose ps"
    put swap begun database going          # from here on there is no way forward, only back
  fi
  back_code
  if [ "$restores" = 1 ]; then
    begin "back 4 database" "the prepared one takes its place, and replays to the moment"
    todo="docker compose logs db says how far it came; the data it replaced is whole, in the volume $kept"
    if [ "$(get swap)" != done ]; then
      swap || stopped "the folders of the two volumes could not be exchanged ($live, $ready)" "$todo"
      sync
      put swap done
    fi
    # an empty folder would be given a new, empty database by the image's first start
    [ -s "$live/PG_VERSION" ] || stopped "there is no database in $live" "$todo"
    run dc up -d db || stopped "the database did not start" "$todo"
    tries=0
    until [ "$(ask "SELECT pg_is_in_recovery()")" = f ]; do
      tries=$((tries + 5))
      [ $tries -lt "$WAIT" ] || stopped "the database has not opened after $WAIT s" "$todo; still replaying? Run it again"
      sleep 5
    done
    found=$(ask "SELECT count(*) || ' ' || max(id) FROM django_migrations")
    [ "$found" = "$(get migrations)" ] || stopped "the database that opened is not the one of that moment (migrations $found, not $(get migrations))" "$todo"
    say "   open, as it was at $(get moment)"
    put database restored
  fi
  begin "back 5 start" "every service on $(get from_name)"
  run dc up -d --remove-orphans || stopped "a service did not start" "docker compose ps, and docker compose logs of the one it names"
  put services ''
  healthy || stopped "not healthy after $WAIT s:$unwell" "docker compose logs of the service named"
  if [ "$(get swap)" = done ]; then
    run dc exec -T backup sh $AGENT now || stopped "the backup of the database as it now is failed" \
      "the farm runs; until a base backup is made, a later moment cannot be gone back to: docs/ops/backup-and-restore.md"
  fi
  lines_of_heartbeat lines.after
  put state back ended "$(date -u '+%Y-%m-%d %H:%M UTC')"
  say ""
  say "BACK: the farm runs on $(get from_name)."
  if [ "$(get swap)" = done ]; then
    say "Lost: everything recorded after $(local_time "$(get moment)"). Tell the farm, and have it entered again."
    say "The data of the release taken back is in the volume $(get kept), as large as the database. Once nothing"
    say "from it is wanted:  docker volume rm $(get kept)"
  else say "Nothing was lost."; fi
  [ "$heartbeat_status" = 0 ] || say "The heartbeat has failing lines (above): docs/ops/monitoring.md."
  say "The log: $LOG"
}

# ---- the command line

usage() { sed -n '2,/^set -u/p' "$0" | sed '$d; s/^# \{0,1\}//'; exit 2; }
command=${1:-}
case "$command" in to) [ -n "${2:-}" ] || usage ;; state|back) ;; *) usage ;; esac

# Where the farm's deploy/ is: beside this script in a checkout, else as the record says, else where it is run from.
here=$(cd "$(dirname "$0")/.." && pwd)
if [ ! -f "$here/compose.yml" ]; then here=$(get deploy); fi
if [ -z "$here" ]; then here=$PWD; fi
[ -f "$here/compose.yml" ] || die "run it from the farm's deploy/ folder (no compose.yml in $here)"
cd "$here" || exit 1
# the record is read by the script that wrote it: the checkout may be on another release by now, or half-way to one
if [ "$command" != to ] && [ -f "$DIR/upgrade.sh" ] && [ ! "$0" -ef "$DIR/upgrade.sh" ]; then exec sh "$DIR/upgrade.sh" "$command"; fi
exec 3<&0 < /dev/null                      # what is typed is the question's alone: docker compose exec reads all it is given
export ENV_FILE="${ENV_FILE:-farm.env}"
export COMPOSE="${COMPOSE:-docker compose --env-file $ENV_FILE}"
PSQL="dc exec -T db psql -X -At -U postgres -d $(setting DB_NAME balik)"
[ ! -d "$DIR" ] || [ -x "$DIR" ] || die "$DIR cannot be read: run it as root"

if [ "$command" = state ]; then
  if [ -f "$RECORD" ] && [ -z "$(get state)" ]; then
    # the lock ends with the program that holds it, however that ends: free, and nobody is running it
    if flock -n "$DIR/lock" true 2>/dev/null; then held=''; else held=held; fi
    state_line $held && exit 0
    [ -z "$(get why)" ] || say "why: $(get why)"
    say "The farm now: $(farm_now)."
    commands
    exit 1
  fi
  state_line
  exit 0
fi

[ "$(id -u)" = 0 ] || die "run it as root"
[ -f "$ENV_FILE" ] || die "no $ENV_FILE in $here"
for tool in git docker flock; do command -v $tool > /dev/null || die "$tool is not installed"; done
mkdir -p "$DIR" && chmod 0700 "$DIR" || die "$DIR cannot be made"
if [ -z "${UPGRADE_COPY:-}" ]; then
  exec 9>> "$DIR/lock"
  flock -w 5 9 || die "it is running already: $(state_line held)"
fi

if [ "$command" = back ]; then
  [ -n "$(get from)" ] || die "no upgrade is recorded in $DIR: another way back is a restore (docs/ops/backup-and-restore.md)"
  [ "$(get state)" != back ] || die "already gone back to $(get from_name), at $(get ended)"
  LOG=$(get log)
  back
  exit 0
fi

ref=$2 anyway=0 taken_by=''
shift 2
while [ $# -gt 0 ]; do
  case "$1" in
    --anyway) anyway=1; shift ;;
    --withdrawals-end-earlier)
      taken_by=$(printf '%s' "${2:-}" | tr '\n' ' ' | sed 's/^ *//; s/ *$//')
      case "$taken_by" in ''|--*) die "--withdrawals-end-earlier wants who says so, and why, in quotes" ;; esac
      [ -n "$(get ends_shown)" ] && [ -z "$(get state)" ] \
        || die "no list of withdrawals that would end earlier was shown by an upgrade under way: run it without --withdrawals-end-earlier first"
      shift 2 ;;
    *) usage ;;
  esac
done
if [ -z "${UPGRADE_COPY:-}" ]; then
  [ "$(get swap)" = '' ] || [ "$(get state)" = back ] || die "going back to $(get from_name) has begun and must end first: sh $DIR/upgrade.sh back"
  git fetch --tags || die "git could not fetch the releases (is the network there?)"
  # a tag, or a commit by its id: never a branch, which moves (docs/ops/install.md)
  commit=$(git rev-parse --verify --quiet "refs/tags/$ref^{commit}") \
    || case "$ref" in *[!0-9a-f]*|?|??|???|????|?????|??????) commit='' ;; *) commit=$(git rev-parse --verify --quiet "$ref^{commit}") ;; esac
  [ -n "$commit" ] || die "there is no release tag, and no commit, named $ref"
  head=$(git rev-parse HEAD)
  if [ "$commit" = "$head" ] && [ "$(get to)$(get state)" != "$head" ]; then die "the farm is on $ref already"; fi
  if [ "$commit" != "$head" ] && git merge-base --is-ancestor "$commit" "$head"; then
    die "$ref is older than what the farm has: migrations are not run backwards (going back is: sh $DIR/upgrade.sh back)"
  fi
  changed=$(git status --porcelain --untracked-files=no)
  [ -z "$changed" ] || die "files of the checkout were changed by hand, and the release would undo it:
$changed"
  git show "$commit:deploy/scripts/upgrade.sh" > "$DIR/upgrade.sh.new" 2> /dev/null \
    || die "$ref has no deploy/scripts/upgrade.sh: go to it by hand (docs/ops/upgrade.md)"
  mv "$DIR/upgrade.sh.new" "$DIR/upgrade.sh"
  export UPGRADE_COPY="$commit"
  set -- to "$ref"
  [ $anyway = 0 ] || set -- "$@" --anyway
  [ -z "$taken_by" ] || set -- "$@" --withdrawals-end-earlier "$taken_by"
  exec sh "$DIR/upgrade.sh" "$@"
fi

commit=$UPGRADE_COPY
unset UPGRADE_COPY
if [ -n "$(get from)" ] && [ -z "$(get state)" ]; then
  LOG=$(get log)
  say ""
  if [ "$commit" = "$(get to)" ]; then say "Going on with $(state_line held | sed 's/ is under way, in/, which stopped in/')."
  else say "The upgrade to $(get to_name) stopped in step $(get step): going forward to $ref instead."; fi
else
  # nothing is written down before the farm is known to be well: a refusal leaves no upgrade behind
  LOG=$DIR/$(stamp).log
  lines_of_heartbeat lines.before
  if [ "$heartbeat_status" != 0 ] && [ $anyway = 0 ]; then
    die "the farm is not well before the upgrade (the lines above). Put it right first, or go on past them with
  sh scripts/upgrade.sh to $ref --anyway"
  fi
  failing lines.before > "$DIR/failing.before"
  images "$ENV_FILE" > "$DIR/images.before"
  rm -f "$RECORD"
  put log "$LOG" deploy "$here" from "$(git rev-parse HEAD)" \
    from_name "$(git describe --tags --exact-match 2> /dev/null || git rev-parse --short=12 HEAD)" to "$commit" to_name "$ref"
  say "From $(get from_name) to $ref. All of it is written to $LOG"
fi
put to "$commit" to_name "$ref" anyway "$anyway"
# it goes past the lines that were shown, and no others: another release, or another day, asks again
[ -z "$taken_by" ] || put ends_taken_by "$taken_by" ends_taken "$(get ends_shown)" ends_taken_at "$(date -u '+%Y-%m-%d %H:%M UTC')"
trap 'stopped "interrupted" "nothing more: it can go on from here"' INT TERM HUP
to
