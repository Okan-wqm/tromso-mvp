#!/bin/sh
# The backup agent (deploy/compose.yml service `backup`, docs/ops/backup-and-restore.md). Runs as postgres in the
# image of deploy/db/Dockerfile (target backup): the database server's own pg_dump, pg_basebackup, pg_archivecleanup,
# pg_restore and psql, and restic.
#
#   agent.sh [run]            the loop: every BACKUP_TICK_SECONDS it does what is due:
#                               dump  pg_dump of the farm's database (custom format), checked by pg_restore --list,
#                                     with the row count of every table beside it, every BACKUP_DUMP_HOURS (24)
#                               base  pg_basebackup (tar, gzip, the WAL it needs streamed in), every BACKUP_BASE_DAYS (7);
#                                     with the WAL the server archives into /wal-archive (archive_command,
#                                     archive_timeout, 15 min) it restores the database to any moment since
#                               ship  restic backup of the dumps, the base backups, the archived WAL and the uploaded
#                                     files (media) to RESTIC_REPOSITORY: encrypted (the repository's password,
#                                     RESTIC_PASSWORD_FILE) and off the server, every BACKUP_SHIP_MINUTES (15)
#                               forget  the retention below, then prune, once a day: only with BACKUP_PRUNE_ON_FARM=1.
#                                     Off by default: the farm's key is append-only (it can add, never delete), so
#                                     a stolen server cannot remove its own backups; the owner prunes from another
#                                     machine with a key of their own (docs/ops/backup-and-restore.md)
#                               check   restic check with a 5 % sample of the data read back, once a week
#                               prunecheck  once a day: red when the owner's monthly prune is overdue (too many
#                                     snapshots older than BACKUP_PRUNE_AGE_DAYS, 35)
#                             each success is written to /backups/state/<job>.ok, each failure to <job>.failed;
#                             `health` (the container's health check) fails when a job is overdue or failed last
#   agent.sh init             makes the restic repository (once, at installation; never automatic: a mistyped
#                             address must not silently become a new, empty repository)
#   agent.sh now              dump, base, ship, in that order, now (installation check, before an upgrade)
#   agent.sh dump|base|ship|forget|check|prunecheck   one job now
#   agent.sh snapshots        the repository's snapshots of this installation
#   agent.sh restic ARGS...   any restic command on the repository (key add, key list, check, ...)
#   agent.sh fetch SNAPSHOT DIR             restores a snapshot (`latest` or an id) from the repository into DIR
#   agent.sh restore-dump FILE              pg_restore of a dump into PGDATABASE (an empty farm database made by the
#                                           database image's first start): as the superuser, `restore` service
#   agent.sh counts           the row count of every table of PGDATABASE, and its chunks, one "name count" a line
#                             (a dump's own are taken in the dump's snapshot: equal to its rows however busy the
#                             database is)
#   agent.sh verify-counts FILE             compares `counts` now with FILE (a dump's .counts): exit 1 on a difference
#   agent.sh proof            the backup proves itself, now: the newest dump of the repository's newest snapshot fetched and
#                             restored into a throwaway database server inside this container, every table's rows
#                             counted against the dump's, all of it removed again. The compose service `proof`: a volume
#                             of its own, no way to the farm's database, the backups on the server not mounted
#   agent.sh proof-run        its loop: every BACKUP_PROOF_DAYS (7; 0: never) at BACKUP_PROOF_HOUR (1, UTC: night at the
#                             farm), the next night again after a failure. Not started without room (the disk stays under
#                             HEARTBEAT_DISK_PERCENT, 80, with it) or memory; stopped when the disk reaches that meanwhile, or
#                             after BACKUP_PROOF_MINUTES (180)
#   agent.sh proof-health     what the last one showed and how long ago; exit 1 when it failed or is overdue
#   agent.sh times            when each job last succeeded, "job seconds since 1970" a line; proof-times: the proof's
#   agent.sh prepare-pitr BASEDIR WALDIR PGDATA [TARGET_TIME]
#                             a data folder for a point-in-time restore: the base backup of BASEDIR, the WAL of WALDIR
#                             replayed up to TARGET_TIME (UTC, "2026-11-23 14:05:00+00") or to the end of the WAL
#
# Environment (deploy/compose.yml, deploy/farm.env): PGHOST, PGPORT, PGDATABASE, PGUSER, PGPASSWORD_FILE;
# RESTIC_REPOSITORY, RESTIC_PASSWORD_FILE and the repository's own credentials (SECRETS_DIR/backup.env);
# BACKUP_HOST_TAG (this installation's name in the repository); the intervals above; the retention
# BACKUP_KEEP_HOURLY (48), BACKUP_KEEP_DAILY (14), BACKUP_KEEP_WEEKLY (8), BACKUP_KEEP_MONTHLY (12);
# BACKUP_LOCAL_DUMPS (3) and BACKUP_LOCAL_BASES (1): how many stay on the server as well. The archived WAL stays on the
# server from the oldest local base backup on, and only until it is shipped: every ship removes what it has shipped
# and the base backups kept here no longer need (docs/ops/backup-and-restore.md, the disk budget).
set -eu

B=/backups
STATE=$B/state
DUMPS=$B/dumps
BASES=$B/base
WAL=/wal-archive
MEDIA=/media-ro
# the proof's own volume: its throwaway database and its marks
PROOF=/proof
MEMINFO=/proc/meminfo
WHY=""                            # a file that keeps why this shell ended (`die`)
case "${1:-}" in proof*|_proof*) STATE=$PROOF/state ;; esac
HOST_TAG=${BACKUP_HOST_TAG:-farm}
export RESTIC_CACHE_DIR=${RESTIC_CACHE_DIR:-$B/.restic-cache}
umask 077

log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) backup: $*"; }
die() { [ -z "$WHY" ] || echo "$*" > "$WHY"; log "ERROR: $*"; exit 1; }
num() {  # num NAME DEFAULT: a whole number of 1 or more from the environment
  value=$(printenv "$1" || true)
  value=${value:-$2}
  case "$value" in ''|*[!0-9]*) die "$1=$value is not a whole number" ;; esac
  [ "$value" -ge 1 ] || die "$1 must be 1 or more"
  echo "$value"
}

TICK=$(num BACKUP_TICK_SECONDS 60)
DUMP_HOURS=$(num BACKUP_DUMP_HOURS 24)
BASE_DAYS=$(num BACKUP_BASE_DAYS 7)
SHIP_MINUTES=$(num BACKUP_SHIP_MINUTES 15)
DUMP_EVERY=$(( DUMP_HOURS * 3600 ))
BASE_EVERY=$(( BASE_DAYS * 86400 ))
SHIP_EVERY=$(( SHIP_MINUTES * 60 ))
FORGET_EVERY=86400
PRUNE_ON_FARM=$(printenv BACKUP_PRUNE_ON_FARM || echo 0)
CHECK_EVERY=604800
LOCAL_DUMPS=$(num BACKUP_LOCAL_DUMPS 3)
LOCAL_BASES=$(num BACKUP_LOCAL_BASES 1)
KEEP_HOURLY=$(num BACKUP_KEEP_HOURLY 48)
KEEP_DAILY=$(num BACKUP_KEEP_DAILY 14)
KEEP_WEEKLY=$(num BACKUP_KEEP_WEEKLY 8)
KEEP_MONTHLY=$(num BACKUP_KEEP_MONTHLY 12)

# No CA of the REST server's own (a public certificate): restic must not be handed an empty one.
if [ -z "${RESTIC_CACERT:-}" ] || [ ! -s "${RESTIC_CACERT:-}" ]; then unset RESTIC_CACERT; fi
PRUNECHECK_EVERY=86400
PRUNE_AGE_DAYS=$(num BACKUP_PRUNE_AGE_DAYS 35)
if [ "${BACKUP_PROOF_DAYS:-}" = 0 ]; then PROOF_DAYS=0; else PROOF_DAYS=$(num BACKUP_PROOF_DAYS 7); fi
PROOF_HOUR=${BACKUP_PROOF_HOUR:-1}
case "$PROOF_HOUR" in
  [0-9]) PROOF_HOUR=0$PROOF_HOUR ;;
  [01][0-9]|2[0-3]) ;;
  *) die "BACKUP_PROOF_HOUR=$PROOF_HOUR is not an hour of the day (0 to 23)" ;;
esac
PROOF_MINUTES=$(num BACKUP_PROOF_MINUTES 180)
DISK_PERCENT=$(num HEARTBEAT_DISK_PERCENT 80)

if [ -n "${PGPASSWORD_FILE:-}" ]; then
  [ -r "$PGPASSWORD_FILE" ] || die "PGPASSWORD_FILE $PGPASSWORD_FILE cannot be read"
  PGPASSWORD=$(head -n 1 "$PGPASSWORD_FILE")
  export PGPASSWORD
fi

now() { date -u +%s; }
stamp() { date -u +%Y%m%dT%H%M%SZ; }
marked() {  # marked FILE: when the mark was made. On a full disk it is made without its text: then the file's own time
  said=$(cat "$1")
  case "$said" in ''|*[!0-9]*) stat -c %Y "$1" ;; *) echo "$said" ;; esac
}
last() { if [ -f "$STATE/$1.ok" ]; then marked "$STATE/$1.ok"; else echo 0; fi; }
mark() {  # mark JOB ok|failed: written in place (a full disk still makes the empty file, which `marked` reads)
  mkdir -p "$STATE"
  now > "$STATE/$1.$2" || log "the mark $1.$2 could not be written in full (is the disk full?)"
  if [ "$2" = ok ]; then rm -f "$STATE/$1.failed"; fi
}
unfinished=""                     # what this shell is still writing: removed however it ends (a failure, a full disk)
writing() {  # writing PATH...: named before it is written; once whole and moved into place there is nothing to remove
  unfinished="$unfinished $*"
  trap 'rm -rf $unfinished' EXIT
  trap 'exit 1' INT TERM
}
keep_newest() {  # keep_newest DIR COUNT SUFFIX: removes all but the COUNT newest finished balik-<time>Z<SUFFIX>
  ls -1d "$1"/balik-*Z"$3" 2>/dev/null | sort -r | tail -n +"$(( $2 + 1 ))" | while read -r old; do
    rm -rf "$old" "$old.counts" "$old.sha256"
    log "removed the local copy $old (the repository keeps it by its own retention)"
  done
}

counts() {  # counts [SNAPSHOT]: read now, or in SNAPSHOT (an id pg_export_snapshot gave, held open by its exporter)
  # Every table of the application (a hypertable counts the rows of all its chunks), then each hypertable's chunks.
  # Not compared: what TimescaleDB's own jobs change on their schedule without changing a row (a chunk compressed, a
  # continuous aggregate refreshed into its internal table), which a restored database's jobs may do at once.
  {
    if [ -n "${1:-}" ]; then
      echo "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;"
      echo "SET TRANSACTION SNAPSHOT '$1';"
    fi
    cat <<'SQL'
SELECT format('SELECT %L, count(*) FROM %I.%I', c.relname, n.nspname, c.relname)
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
ORDER BY c.relname
\gexec
SELECT 'chunks:' || hypertable_name, count(*) FROM timescaledb_information.chunks
WHERE hypertable_schema = 'public' GROUP BY hypertable_name ORDER BY hypertable_name;
SQL
    if [ -n "${1:-}" ]; then echo "COMMIT;"; fi
  } | psql -X -q -v ON_ERROR_STOP=1 -At -F ' '
}

snapshot_open() {  # opens the holder: a session in a read-only repeatable-read transaction; sets `snapshot`, its id
  # The holder reads its statements from a pipe (fd 3 of this shell, closed by snapshot_close or by this shell's end,
  # which ends the session and its transaction with it) and must stay open until every reader has imported the snapshot.
  # Right after the export it takes ACCESS SHARE on every table and chunk, as pg_dump does: a chunk the retention drops
  # or a compression rewrites while the counts run then waits for the dump instead of failing it. The whole lock block
  # has 50 s (statement_timeout, inside the 60 s wait below): tables it could not lock by then fail it, so it never
  # outlives the dump that gave up on it, holding the locks it had. A lock_timeout alone bounded each LOCK, not the
  # block: one table had after 40 s and the next waited for, the holder lived on past the wait (review 4, R4-1;
  # deploy/ci/stack.sh, backup_locked). Its files in /tmp go with this shell, whatever ends it.
  holder_in=/tmp/dump-holder.$$ holder_out=/tmp/dump-holder.$$.out
  writing "$holder_in" "$holder_out"
  rm -f "$holder_in" "$holder_out"
  mkfifo "$holder_in"
  psql -X -q -At -v ON_ERROR_STOP=1 < "$holder_in" > "$holder_out" 2>&1 &
  holder=$!
  exec 3> "$holder_in"
  rm -f "$holder_in"
  cat >&3 <<'SQL'
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT pg_export_snapshot();
SET LOCAL statement_timeout = '50s';
DO $$ DECLARE t text; BEGIN
  FOR t IN SELECT format('%I.%I', n.nspname, c.relname) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
           WHERE n.nspname IN ('public', '_timescaledb_internal') AND c.relkind IN ('r', 'p') LOOP
    EXECUTE 'LOCK TABLE ' || t || ' IN ACCESS SHARE MODE';
  END LOOP;
END $$;
SET LOCAL statement_timeout = 0;
SELECT 'locked';
SQL
  snapshot="" locked=""
  for _ in $(seq 1 600); do                       # 60 s for a session, the export and the locks
    snapshot=$(sed -n 1p "$holder_out" 2>/dev/null || true)
    locked=$(sed -n 2p "$holder_out" 2>/dev/null || true)
    if [ "$locked" = locked ] || ! kill -0 "$holder" 2>/dev/null; then break; fi
    sleep 0.1
  done
  case "$snapshot" in
    *[!0-9A-F-]*|'') die "no snapshot to dump in: $(cat "$holder_out" 2>/dev/null)" ;;
  esac
  [ "$locked" = locked ] || die "the snapshot's tables could not be locked: $(cat "$holder_out" 2>/dev/null)"
}

snapshot_close() {  # ends the holder's transaction and its session; a holder already gone is said, not a broken pipe
  trap '' PIPE
  if kill -0 "$holder" 2>/dev/null; then echo "COMMIT;" >&3 2>/dev/null || true; fi
  exec 3>&-
  trap - PIPE
  wait "$holder" || die "the snapshot's session ended before the dump was done with it: $(cat "$holder_out" 2>/dev/null)"
  rm -f "$holder_out"
}

dump() {
  mkdir -p "$DUMPS"
  name=$DUMPS/balik-$(stamp).dump
  log "dump of $PGDATABASE into $name"
  # The counts and the dump read one snapshot (snapshot_open): the counts are the dump's rows, row for row, however busy
  # the database is meanwhile (the ingest, the alarm worker, people), so a restore whose counts differ lost something.
  writing "$name.part" "$name.counts.part" "$name.sha256.part"
  snapshot_open
  counts "$snapshot" > "$name.counts.part"
  pg_dump --snapshot="$snapshot" --format=custom --compress=6 --file="$name.part" "$PGDATABASE"
  snapshot_close
  pg_restore --list "$name.part" > /dev/null
  mv "$name.counts.part" "$name.counts"
  mv "$name.part" "$name"
  (cd "$DUMPS" && sha256sum "$(basename "$name")" > "$name.sha256.part")
  mv "$name.sha256.part" "$name.sha256"
  keep_newest "$DUMPS" "$LOCAL_DUMPS" .dump
  log "dump done: $(du -h "$name" | cut -f1)"
}

base() {
  mkdir -p "$BASES"
  name=$BASES/balik-$(stamp)
  log "base backup into $name"
  writing "$name.part"
  pg_basebackup --pgdata="$name.part" --format=tar --gzip --wal-method=stream --checkpoint=fast \
    --label="$(basename "$name")" --no-password
  mv "$name.part" "$name"
  keep_newest "$BASES" "$LOCAL_BASES" ""
  cleanup_wal
  log "base backup done: $(du -sh "$name" | cut -f1)"
}

start_wal() {  # start_wal BASEDIR: the first WAL file a base backup needs (its backup_label)
  tar -xzOf "$1/base.tar.gz" backup_label | sed -n 's/^START WAL LOCATION: .*(file \([0-9A-F]*\))$/\1/p'
}

cleanup_wal() {  # cleanup_wal [SHIPPED]: SHIPPED the time of a ship that just succeeded (default: the last recorded)
  # The archived WAL older than the oldest base backup kept here is no longer needed on the server, once it has been
  # shipped: never while the last ship is older than that base backup.
  oldest=$(ls -1d "$BASES"/balik-*Z 2>/dev/null | sort | head -n 1)
  [ -n "$oldest" ] || return 0
  shipped=${1:-$(last ship)}
  made=$(stat -c %Y "$oldest")
  if [ "$shipped" -le "$made" ]; then
    log "archived WAL kept: the last ship is older than the oldest base backup $oldest"
    return 0
  fi
  first=$(start_wal "$oldest")
  [ -n "$first" ] || die "no START WAL LOCATION in $oldest/base.tar.gz"
  pg_archivecleanup "$WAL" "$first"
  log "archived WAL before $first removed from the server"
}

wal_whole() {
  # Every archived WAL segment is a whole one (16 MiB): a shorter file is a copy cut short, and shipped it would end a
  # point-in-time restore there. The history and backup-label files (.history, .backup) and the copies under way
  # (.tmp) are other files.
  short=""
  for segment in "$WAL"/*; do
    name=$(basename "$segment")
    case "$name" in *.history|*.backup|*.tmp|'*') continue ;; esac
    size=$(stat -c %s "$segment")
    if [ "$size" != 16777216 ]; then short="$short $name ($size bytes)"; fi
  done
  if [ -n "$short" ]; then die "archived WAL segment(s) not 16 MiB, nothing shipped:$short"; fi
}

ship() {
  mkdir -p "$DUMPS" "$BASES"
  started=$(now)
  wal_whole
  log "ship to the repository (host $HOST_TAG)"
  restic backup --retry-lock 10m --no-scan --host "$HOST_TAG" --tag balik --exclude '*.part' --exclude '*.tmp' \
    "$DUMPS" "$BASES" "$WAL" "$MEDIA"
  log "ship done"
  cleanup_wal "$started"
}

forget() {
  log "retention: hourly $KEEP_HOURLY, daily $KEEP_DAILY, weekly $KEEP_WEEKLY, monthly $KEEP_MONTHLY"
  restic forget --retry-lock 10m --host "$HOST_TAG" --tag balik --prune --keep-hourly "$KEEP_HOURLY" --keep-daily "$KEEP_DAILY" \
    --keep-weekly "$KEEP_WEEKLY" --keep-monthly "$KEEP_MONTHLY"
}

check() {
  log "repository check (5 % of the data read back)"
  restic check --retry-lock 10m --read-data-subset=5%
}

prunecheck() {
  # The owner prunes the repository monthly from another machine (the farm's key may only add). Whether it happened is
  # seen from here: a pruned repository keeps at most the weekly and monthly snapshots (and a few more) older than
  # BACKUP_PRUNE_AGE_DAYS (35); an unpruned one keeps every ship's, about a hundred a day.
  cutoff=$(date -u -d "@$(( $(now) - PRUNE_AGE_DAYS * 86400 ))" +%Y-%m-%dT%H:%M:%S)
  limit=$(( KEEP_WEEKLY + KEEP_MONTHLY + 5 ))
  # restic's own answer first: a repository that cannot be read (missing, a wrong password, no network) is a failure
  # here, never "no old snapshots"
  listing=$(timeout "$(num BACKUP_LIST_TIMEOUT 600)" restic snapshots --retry-lock 10m --host "$HOST_TAG" --tag balik \
    --json 2> /tmp/prunecheck.err) \
    || die "the repository could not be read: $(tail -n 3 /tmp/prunecheck.err | tr '\n' ' ')"
  case "$listing" in '['*) ;; *) die "the repository answered no snapshot list: $(echo "$listing" | head -c 200)" ;; esac
  old=$(echo "$listing" | grep -o '"time":"[^"]*"' | cut -d'"' -f4 | cut -c1-19 \
    | awk -v cutoff="$cutoff" '$0 < cutoff' | wc -l)
  if [ "$old" -gt "$limit" ]; then
    die "the owner's prune is overdue: $old snapshots older than $PRUNE_AGE_DAYS days (a pruned repository keeps $limit at most; docs/ops/backup-and-restore.md)"
  fi
  log "prune check: $old snapshot(s) older than $PRUNE_AGE_DAYS days, $limit allowed"
}

job() {  # job NAME: runs it in a shell of its own, so that its first failing command ends it (inside a condition a
         # function would run on past a failure: errexit is off there), and records the outcome
  if sh "$0" "_$1"; then mark "$1" ok; else mark "$1" failed; log "ERROR: $1 failed"; return 1; fi
}

due() {  # due JOB EVERY
  [ ! -f "$STATE/$1.failed" ] || [ "$(marked "$STATE/$1.failed")" -le "$(( $(now) - 900 ))" ] || return 1  # retry after 15 min
  [ "$(( $(now) - $(last "$1") ))" -ge "$2" ]
}

health() {
  # Unhealthy when a job failed last (each is retried after 15 minutes), when one is overdue, or when the database's
  # WAL archiver is failing: a WAL segment that cannot be archived is a backup that silently stops.
  slack=3600
  for job in forget check prunecheck; do
    if [ -f "$STATE/$job.failed" ]; then echo "$job failed last"; exit 1; fi
  done
  if [ "$(( $(now) - $(last check) ))" -gt "$(( CHECK_EVERY + 86400 ))" ] && [ -f "$STATE/ship.ok" ]; then
    echo "check overdue"; exit 1
  fi
  for spec in "dump $DUMP_EVERY" "ship $SHIP_EVERY" "base $BASE_EVERY"; do
    set -- $spec
    if [ -f "$STATE/$1.failed" ]; then echo "$1 failed last"; exit 1; fi
    age=$(( $(now) - $(last "$1") ))
    if [ "$age" -gt "$(( $2 + slack ))" ]; then echo "$1 overdue ($age s since the last success)"; exit 1; fi
  done
  archiver=$(psql -X -At -c "SELECT CASE WHEN last_failed_time IS NOT NULL AND (last_archived_time IS NULL
      OR last_failed_time > last_archived_time) THEN 'failing: ' || last_failed_wal ELSE 'ok' END FROM pg_stat_archiver") \
    || { echo "the database cannot be asked for its WAL archiver"; exit 1; }
  if [ "$archiver" != ok ]; then echo "the WAL archiver is $archiver (pg_stat_archiver)"; exit 1; fi
  echo ok
}

restore_dump() {
  file=$1
  [ -f "$file" ] || die "$file does not exist"
  if [ -f "$file.sha256" ]; then (cd "$(dirname "$file")" && sha256sum -c "$(basename "$file").sha256"); fi
  tables=$(psql -X -At -c "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")
  [ "$tables" = 0 ] || die "$PGDATABASE already holds $tables tables: restore into an empty farm database only"
  log "restore of $file into $PGDATABASE"
  psql -X -v ON_ERROR_STOP=1 -c 'SELECT timescaledb_pre_restore()' > /dev/null
  status=0
  pg_restore --dbname="$PGDATABASE" "$file" 2> /tmp/restore.log || status=$?
  psql -X -v ON_ERROR_STOP=1 -c 'SELECT timescaledb_post_restore()' > /dev/null
  # Every statement pg_restore could not run is an error here, but one: the database's first start already wrote
  # TimescaleDB's own installation row (metadata, key exported_uuid), which the dump holds too. Anything else stops.
  grep '^pg_restore: error' /tmp/restore.log | grep -v 'unique constraint "metadata_pkey"' > /tmp/restore.errors || true
  if [ -s /tmp/restore.errors ] || { [ "$status" != 0 ] && ! grep -q 'metadata_pkey' /tmp/restore.log; }; then
    cat /tmp/restore.log
    die "pg_restore failed ($status)"
  fi
  if [ "$status" != 0 ]; then log "pg_restore: TimescaleDB's installation row was already there (kept the new one)"; fi
  # the release step, before anything serves, then has every stored figure built again and takes the mark off (core/rev.py
  # RESTORED); a dump from before the revisions has no such table, and no stored figure
  psql -X -v ON_ERROR_STOP=1 -c "DO \$\$ BEGIN IF to_regclass('public.core_rev') IS NOT NULL THEN
    COMMENT ON TABLE public.core_rev IS 'restored: every stored figure is to be built again'; END IF; END \$\$" > /dev/null
  psql -X -v ON_ERROR_STOP=1 -c 'ANALYZE' > /dev/null
  log "restore done"
}

verify_counts() {
  expected=$1
  [ -f "$expected" ] || die "$expected does not exist"
  counts > /tmp/counts.now
  diff -u "$expected" /tmp/counts.now > /tmp/counts.diff || true
  cat /tmp/counts.diff
  if cmp -s "$expected" /tmp/counts.now; then
    log "row counts agree: $(wc -l < /tmp/counts.now) tables and chunk counts, $(awk '{s += $2} END {print s}' /tmp/counts.now) rows and chunks"
  else
    die "row counts differ from $(basename "$expected") (- in the backup, + restored):" \
      "$(grep '^[-+][^-+]' /tmp/counts.diff | head -n 6 | tr '\n' ' ')"
  fi
}

succeeded() {  # every job's name and when it last succeeded, for the heartbeat's Server page
  for made in "$STATE"/*.ok; do [ ! -f "$made" ] || echo "$(basename "$made" .ok) $(marked "$made")"; done
}
said_at() { date -u -d "@$1" '+%Y-%m-%d %H:%M UTC'; }

disk_with() {  # disk_with KB: how full, in %, the disk of the proof is with KB more on it
  df -P -k "$PROOF" | awk -v more="$1" 'NR == 2 {printf "%d", ($3 + more) * 100 / ($3 + $4)}'
}

proof_work() {  # the proof itself, in a process group of its own; `proof` watches over it and cleans up after it
  WHY=$STATE/proof.why
  step() { log "proof: $1"; echo "$2" > "$WHY"; }                 # what it does now, and why it ended should it end here
  work=$PROOF/work
  step "the repository's newest dump looked up" "the repository could not be asked for its newest dump"
  restic ls --retry-lock 10m --host "$HOST_TAG" --tag balik --long latest /backups/dumps/ > "$work/list" 2> "$work/errors" \
    || die "the repository could not be read: $(tail -n 3 "$work/errors" | tr '\n' ' ')"
  snapshot=$(sed -n 's/^snapshot \([0-9a-f]*\) of .*/\1/p' "$work/list" | head -n 1)
  newest=$(awk '$NF ~ /\/balik-[0-9TZ]*\.dump$/ {print $NF, $4}' "$work/list" | sort | tail -n 1)
  picked=${newest% *} bytes=${newest##* }
  if [ -z "$snapshot" ] || [ -z "$newest" ]; then die "the repository's newest snapshot holds no dump"; fi

  # A dump is a third to a half of its database (docs/ops/backup-and-restore.md): three times itself and itself, with a
  # GB for the server's own log. An estimate: `proof` stops the restore before the disk is full, whatever it comes to.
  need=$(( bytes / 1024 * 4 + 1048576 ))
  with=$(disk_with "$need")
  [ "$with" -lt "$DISK_PERCENT" ] || die "not started: it needs about $(( need / 1048576 )) GB and would leave the disk $with % full (limit $DISK_PERCENT %)"
  free=$(awk '/^MemAvailable:/ {print $2}' "$MEMINFO")
  [ "$free" -ge 1572864 ] || die "not started: $(( free / 1024 )) MB of memory free, it waits for 1536 (it may take 1024)"

  step "$picked fetched" "the dump could not be fetched from the repository"
  restic restore --retry-lock 10m "$snapshot" --target "$work/files" --include "$picked" --include "$picked.counts" --include "$picked.sha256"
  step "a throwaway database started" "the throwaway database did not start"
  # The database image's own first start, as a new server's: its roles, its extensions. Nobody reaches it over a network.
  # It need not survive a crash, so it writes less; the restored jobs of TimescaleDB have nothing to do here.
  PGDATA=$work/data POSTGRES_USER=postgres POSTGRES_DB=$PGDATABASE POSTGRES_HOST_AUTH_METHOD=trust NO_TS_TUNE=1 \
    docker-entrypoint.sh postgres -c listen_addresses= -c fsync=off -c full_page_writes=off -c synchronous_commit=off \
    -c wal_level=minimal -c max_wal_senders=0 -c max_wal_size=512MB -c autovacuum=off -c max_parallel_workers=0 \
    -c max_parallel_maintenance_workers=0 -c timescaledb.telemetry_level=off > "$work/server.log" 2>&1 &
  server=$!
  for _ in $(seq 1 240); do
    kill -0 "$server" 2> /dev/null || die "the throwaway database did not start: $(tail -n 3 "$work/server.log" | tr '\n' ' ')"
    if grep -qs 'init process complete' "$work/server.log" && pg_isready -q; then break; fi
    sleep 0.5
  done
  step "the dump restored into it" "the dump could not be restored"
  restore_dump "$work/files$picked"
  step "its rows counted" "the restored rows could not be counted"
  verify_counts "$work/files$picked.counts"

  made=$(basename "$picked" | sed -E 's/^balik-(....)(..)(..)T(..)(..).*/\1-\2-\3 \4:\5 UTC/')
  echo "the dump of $made, from the repository, was restored and held every row" \
    "($(awk '!/^chunks:/ {n++; s += $2} END {print n " tables, " s " rows"}' /tmp/counts.now))" > "$STATE/proof.said.part"
  mv "$STATE/proof.said.part" "$STATE/proof.said"
}

proof_clean() {  # proof_clean [GROUP]: the throwaway database ended, then whatever GROUP still runs, and all its files gone
  if [ -f "$PROOF/work/data/postmaster.pid" ]; then
    server=$(head -n 1 "$PROOF/work/data/postmaster.pid")
    kill -QUIT "$server" 2> /dev/null || true
    for _ in $(seq 1 100); do kill -0 "$server" 2> /dev/null || break; sleep 0.1; done
  fi
  [ -z "${1:-}" ] || kill -KILL "-$1" 2> /dev/null || true
  rm -rf "$PROOF/work"
}

proof_alone() {  # held by this shell and what it starts, to its end: never two at once, and a second one marks nothing
  mkdir -p "$STATE"
  exec 9> "$PROOF/lock"
  flock -n 9 || die "a proof is under way already"
}

proof() {
  WHY=$STATE/proof.why
  proof_clean
  full=$(disk_with 0)
  [ "$full" -lt "$DISK_PERCENT" ] || die "not started: the disk is $full % full already (limit $DISK_PERCENT %)"
  mkdir -p "$PROOF/work"
  started=$(now) stopped=""
  setsid nice -n 19 sh "$0" _proof_work 9>&- &
  worker=$!
  trap 'proof_clean "$worker"' EXIT
  trap 'exit 1' INT TERM
  while kill -0 "$worker" 2> /dev/null; do
    if [ "$(disk_with 0)" -ge "$DISK_PERCENT" ]; then stopped="the disk reached $DISK_PERCENT %"
    elif [ "$(( $(now) - started ))" -gt "$(( PROOF_MINUTES * 60 ))" ]; then stopped="not done after $PROOF_MINUTES min"; fi
    [ -z "$stopped" ] || die "stopped: $stopped"
    sleep 1
  done
  wait "$worker"
  log "proof done in $(( ($(now) - started) / 60 )) min: $(cat "$STATE/proof.said")"
}

proof_due() {  # at its hour, once a night; when the last good one is BACKUP_PROOF_DAYS old (half a day less, for the hour) or failed
  [ "$PROOF_DAYS" != 0 ] && [ "$(date -u +%H)" = "$PROOF_HOUR" ] || return 1
  [ "$(( $(now) - $(marked "$STATE/proof.since") ))" -gt 7200 ] || return 1          # a new server's first backup is not there yet
  if [ -f "$STATE/proof.failed" ]; then [ "$(( $(now) - $(marked "$STATE/proof.failed") ))" -gt 43200 ]
  else [ "$(( $(now) - $(last proof) ))" -gt "$(( PROOF_DAYS * 86400 - 43200 ))" ]; fi
}

proof_health() {
  if [ "$PROOF_DAYS" = 0 ]; then
    echo "ok WARNING switched off (BACKUP_PROOF_DAYS=0): only a restore by hand shows that the backups can be read"
    return 0
  fi
  if [ -f "$STATE/proof.said" ]; then
    at=$(stat -c %Y "$STATE/proof.said")                                 # what it showed and when, of one and the same proof
    proven="$(cat "$STATE/proof.said"), $(( ($(now) - at) / 3600 )) h ago"
  else
    proven="never proven" at=$(now)
    [ ! -f "$STATE/proof.since" ] || at=$(marked "$STATE/proof.since")
  fi
  if [ -f "$STATE/proof.failed" ]; then
    echo "failed at $(said_at "$(marked "$STATE/proof.failed")"): $(cat "$STATE/proof.why"); before it: $proven"
    return 1
  fi
  if [ "$proven" = "never proven" ]; then
    if [ "$(( $(now) - at ))" -gt 172800 ]; then echo "overdue: $proven since $(said_at "$at")"; return 1; fi
    echo "ok none yet: the first comes at $PROOF_HOUR:00 UTC (now: agent.sh proof)"
  elif [ "$(( $(now) - at ))" -gt "$(( (PROOF_DAYS + 2) * 86400 ))" ]; then echo "overdue: $proven"; return 1
  else echo "ok $proven"; fi
}

prepare_pitr() {
  basedir=$1 waldir=$2 pgdata=$3 target=${4:-}
  [ -f "$basedir/base.tar.gz" ] || die "$basedir/base.tar.gz does not exist"
  [ ! -e "$pgdata/PG_VERSION" ] || die "$pgdata already holds a database"
  mkdir -p "$pgdata"
  chmod 0700 "$pgdata"
  tar -xzf "$basedir/base.tar.gz" -C "$pgdata"
  mkdir -p "$pgdata/pg_wal"
  tar -xzf "$basedir/pg_wal.tar.gz" -C "$pgdata/pg_wal"
  touch "$pgdata/recovery.signal"
  {
    echo "restore_command = 'cp $waldir/%f %p'"
    # Recovery refuses a server with fewer connections than the one the WAL came from: the farm's server sets it on
    # its command line (DB_MAX_CONNECTIONS in farm.env, 100), which the base backup does not carry.
    echo "max_connections = $(num DB_MAX_CONNECTIONS 100)"
    # Said without a target too ('': to the end): a base backup of a server that once went back to a moment carries that
    # moment in this file, and would stop at it again, every later row left out without a word.
    echo "recovery_target_time = '$target'"
    echo "recovery_target_action = 'promote'"
  } >> "$pgdata/postgresql.auto.conf"
  log "data folder $pgdata ready: start the database image on it; it replays the WAL of $waldir${target:+ up to $target} and opens"
}

case "${1:-run}" in
  run)
    log "started: dump every $DUMP_EVERY s, base every $BASE_EVERY s, ship every $SHIP_EVERY s"
    # what a killed container left half-written. Only here: later, one may be a dump somebody runs by hand (`now`)
    rm -rf "$DUMPS"/*.part "$BASES"/*.part
    while :; do
      if due dump "$DUMP_EVERY"; then job dump || true; fi
      if due base "$BASE_EVERY"; then job base || true; fi
      if due ship "$SHIP_EVERY"; then job ship || true; fi
      if [ "$PRUNE_ON_FARM" = 1 ] && due forget "$FORGET_EVERY"; then job forget || true; fi
      if due prunecheck "$PRUNECHECK_EVERY"; then job prunecheck || true; fi
      if due check "$CHECK_EVERY"; then job check || true; fi
      sleep "$TICK" &
      wait $! || true
    done ;;
  proof-run)
    if [ "$PROOF_DAYS" = 0 ]; then log "the proof is switched off (BACKUP_PROOF_DAYS=0)"
    else log "started: a proof every $PROOF_DAYS days at $PROOF_HOUR:00 UTC"; fi
    mkdir -p "$STATE"
    [ -f "$STATE/proof.since" ] || now > "$STATE/proof.since"
    rm -rf "$PROOF/work"                                                              # what a killed container left
    while :; do
      if proof_due; then (proof_alone && job proof) || true; fi
      sleep "$TICK" &
      wait $! || true
    done ;;
  proof) proof_alone; job proof ;;
  _proof) proof ;;
  _proof_work) proof_work ;;
  proof-health) proof_health ;;
  times|proof-times) succeeded ;;
  init) restic init ;;
  now) job dump && job base && job ship ;;
  dump|base|ship|forget|check|prunecheck) job "$1" ;;
  _dump|_base|_ship|_forget|_check|_prunecheck) "${1#_}" ;;
  health) health ;;
  snapshots) restic snapshots --host "$HOST_TAG" ;;
  restic) shift; exec restic "$@" ;;
  fetch) [ $# = 3 ] || die "usage: agent.sh fetch SNAPSHOT DIR"; restic restore "$2" --host "$HOST_TAG" --target "$3" ;;
  restore-dump) [ $# = 2 ] || die "usage: agent.sh restore-dump FILE"; restore_dump "$2" ;;
  counts) counts ;;
  verify-counts) [ $# = 2 ] || die "usage: agent.sh verify-counts FILE"; verify_counts "$2" ;;
  prepare-pitr) [ $# -ge 4 ] || die "usage: agent.sh prepare-pitr BASEDIR WALDIR PGDATA [TARGET_TIME]"
    prepare_pitr "$2" "$3" "$4" "${5:-}" ;;
  *) die "unknown command $1 (see the head of this file)" ;;
esac
