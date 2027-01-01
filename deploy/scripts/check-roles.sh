#!/bin/sh
# Proves the database roles of an installed farm server (deploy/db/sql/roles.sql, docs/ops/database-roles.md): every
# statement below is run as the role named, from inside the database container to its network address `db` (so the
# password is asked: the image trusts 127.0.0.1 inside the container), with that role's own password, read from its file
# in SECRETS_DIR (the environment, else farm.env) and handed over on stdin, never on a command line: so it holds right
# after a password rotation too, without recreating the database container. Every statement must be refused or allowed
# as stated; every check is reported; exit 1 when one failed. Changes nothing: every allowed write is rolled back.
#
#   cd deploy && sh scripts/check-roles.sh                 (uses farm.env; ENV_FILE=... for another)
#   COMPOSE="docker compose -p x --env-file y" sh scripts/check-roles.sh
set -eu
cd "$(dirname "$0")/.."
ENV_FILE=${ENV_FILE:-farm.env}
COMPOSE=${COMPOSE:-docker compose --env-file $ENV_FILE}
if [ -z "${SECRETS_DIR:-}" ] && [ -f "$ENV_FILE" ]; then
  SECRETS_DIR=$(sed -n 's/^SECRETS_DIR=//p' "$ENV_FILE" | tail -n 1)
fi
DIR=${SECRETS_DIR:-./secrets}
failures=0

as() {  # as ROLE SQL: runs SQL as ROLE; prints psql's output and errors
  role=$1 sql=$2
  case $role in
    balik_app) secret=db_app_password ;;
    balik_owner) secret=db_owner_password ;;
    sensors_ingest) secret=db_ingest_password ;;
    balik_backup) secret=db_backup_password ;;
    *) echo "unknown role $role" >&2; exit 2 ;;
  esac
  [ -r "$DIR/$secret" ] || { echo "$DIR/$secret cannot be read: is SECRETS_DIR right?" >&2; exit 2; }
  head -n 1 "$DIR/$secret" | $COMPOSE exec -T -e ROLE="$role" -e SQL="$sql" db sh -c \
    'read -r password; PGPASSWORD=$password psql -X -h db -U "$ROLE" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -At -c "$SQL"' 2>&1
}

refused() {  # refused ROLE SQL: must fail for want of a right
  if out=$(as "$1" "$2"); then
    echo "FAIL  $1 was allowed: $2"; failures=$((failures + 1))
  elif echo "$out" | grep -qiE 'permission denied|must be owner|must be superuser|must have|not allowed'; then
    echo "ok    $1 refused: $2"
  else
    echo "FAIL  $1 failed for another reason: $2 -> $out"; failures=$((failures + 1))
  fi
}

allowed() {  # allowed ROLE SQL: must succeed
  if out=$(as "$1" "$2"); then
    echo "ok    $1 allowed: $2"
  else
    echo "FAIL  $1 was refused: $2 -> $out"; failures=$((failures + 1))
  fi
}

equals() {  # equals ROLE SQL EXPECTED
  out=$(as "$1" "$2" || true)
  if [ "$out" = "$3" ]; then echo "ok    $1: $2 = $3"; else echo "FAIL  $1: $2 gave '$out', not '$3'"; failures=$((failures + 1)); fi
}

echo "== the app role (balik_app): rows only, never the shape of the database"
allowed balik_app "SELECT count(*) FROM django_migrations"
allowed balik_app "BEGIN; INSERT INTO django_session (session_key, session_data, expire_date) VALUES ('check-roles', '', now()); DELETE FROM django_session WHERE session_key = 'check-roles'; ROLLBACK"
refused balik_app "TRUNCATE django_session"
refused balik_app "TRUNCATE audit_log"
refused balik_app "CREATE TABLE check_roles (id int)"
refused balik_app "CREATE SCHEMA check_roles"
refused balik_app "ALTER TABLE django_session ADD COLUMN check_roles int"
refused balik_app "ALTER TABLE audit_log DISABLE TRIGGER ALL"
refused balik_app "DROP TABLE django_session"
refused balik_app "CREATE INDEX check_roles ON django_session (expire_date)"
refused balik_app "CREATE ROLE check_roles"
refused balik_app "UPDATE audit_log SET id = id WHERE false"
refused balik_app "DELETE FROM audit_log WHERE false"
refused balik_app "DELETE FROM alarms WHERE false"
refused balik_app "UPDATE core_access_events SET id = id WHERE false"
refused balik_app "DELETE FROM alarm_shelves WHERE false"
refused balik_app "UPDATE alarm_shelve_ends SET shelve_id = shelve_id WHERE false"
refused balik_app "DELETE FROM alarm_open WHERE false"
refused balik_app "INSERT INTO alarm_open (alarm_id) SELECT id FROM alarms WHERE false"
refused balik_app "DELETE FROM alarm_unmirrored_events WHERE false"
refused balik_app "INSERT INTO alarm_unmirrored_events (event_id) SELECT id FROM sensors_alarm_event WHERE false"
# The queues are kept by their triggers whoever writes, the app included: a sensor event the app writes is queued to
# be mirrored, in a table the app may not write (rolled back).
allowed balik_app "BEGIN; INSERT INTO sensors_alarm_event (rule_id, channel_no, opened_at) SELECT id, -1, now() FROM sensors_alarm_rule ORDER BY id LIMIT 1; SELECT 1 / count(*) FROM alarm_unmirrored_events WHERE event_id = currval(pg_get_serial_sequence('sensors_alarm_event', 'id')); ROLLBACK"
# The worker's repair of the queues (alarms 0027): the app writes a repair row, whose trigger repairs the queues as their
# owner (rolled back); it never changes or removes one.
allowed balik_app "BEGIN; INSERT INTO alarm_queue_repairs (repaired_at, rows_repaired, found) VALUES (now(), 1, 'check-roles'); ROLLBACK"
refused balik_app "UPDATE alarm_queue_repairs SET found = found WHERE false"
refused balik_app "DELETE FROM alarm_queue_repairs WHERE false"
# The lines of the server's heartbeat (the Server page): the app reads them, no page or script writes one.
allowed balik_app "SELECT count(*) FROM core_server_lines"
refused balik_app "INSERT INTO core_server_lines (name, state) VALUES ('check-roles', 'ok')"
refused balik_app "UPDATE core_server_lines SET state = state WHERE false"
refused balik_app "DELETE FROM core_server_lines WHERE false"
# A SECURITY DEFINER function (core.operations.DefinerTrigger) is called by its own trigger only: neither runtime role
# may call one, nor make the temporary table a trigger of its own would need to hand it a table of its choosing.
equals balik_app "SELECT count(*) FROM pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.prosecdef AND (has_function_privilege('balik_app', p.oid, 'EXECUTE') OR has_function_privilege('sensors_ingest', p.oid, 'EXECUTE'))" 0
refused balik_app "CREATE TEMP TABLE check_roles (id int)"
refused sensors_ingest "CREATE TEMP TABLE check_roles (id int)"
refused balik_app "BEGIN; CREATE TEMP TABLE alarms (LIKE public.alarms INCLUDING DEFAULTS); CREATE TRIGGER forged AFTER INSERT ON pg_temp.alarms REFERENCING NEW TABLE AS opened FOR EACH STATEMENT EXECUTE FUNCTION public.alarm_open_opened(); ROLLBACK"
# Every other function stays the app's to call, as its triggers do (core_rev_note and the rest, deferred until the
# commit): a tracked table written as the app, its deferred triggers run at once (rolled back).
allowed balik_app "BEGIN; UPDATE platform_settings SET id = id; SET CONSTRAINTS ALL IMMEDIATE; SELECT 1 / count(*) FROM platform_settings; ROLLBACK"
allowed balik_app "BEGIN; INSERT INTO alarms (source, parameter, severity, opened_at, summary) VALUES ('system', 'check_roles', 'warning', now(), 'check-roles'); ROLLBACK"
refused balik_app "UPDATE alarm_acknowledgements SET id = id WHERE false"
refused balik_app "UPDATE alarm_acknowledgement_notes SET id = id WHERE false"
refused balik_app "DELETE FROM withdrawal_acknowledgements WHERE false"
refused balik_app "UPDATE regulatory_report_snapshots SET content = content WHERE false"
refused balik_app "INSERT INTO core_row_versions (table_name, row_id, valid_from, data) VALUES ('check_roles', '0', now(), '{}')"
refused balik_app "UPDATE core_row_versions SET valid_to = valid_to WHERE false"
refused balik_app "DELETE FROM core_row_versions WHERE false"
allowed balik_app "SELECT count(*) FROM core_row_versions"
# The two ways around the versions' triggers (review 2 of production-plan, H1): a temporary table named as a kept table
# with a trigger of the app's own calling the function (a forged version), and a temporary versions table the
# function would write instead (versions lost). Both are refused, the temporary table already (no TEMPORARY); and the
# app's write of a kept row still keeps its version, through the function run as its owner.
refused balik_app "BEGIN; CREATE TEMP TABLE handling_rules (LIKE public.handling_rules INCLUDING DEFAULTS); CREATE TRIGGER forged AFTER UPDATE ON pg_temp.handling_rules FOR EACH ROW EXECUTE FUNCTION public.core_row_version('id'); ROLLBACK"
refused balik_app "BEGIN; CREATE TEMP TABLE core_row_versions (LIKE public.core_row_versions INCLUDING DEFAULTS); ROLLBACK"
allowed balik_app "BEGIN; DO \$\$ DECLARE before bigint; after bigint; BEGIN SELECT count(*) INTO before FROM public.core_row_versions WHERE table_name = 'handling_rules'; UPDATE public.handling_rules SET version = version + 1 WHERE id = (SELECT id FROM public.handling_rules ORDER BY id LIMIT 1); SELECT count(*) INTO after FROM public.core_row_versions WHERE table_name = 'handling_rules'; IF after <= before THEN RAISE EXCEPTION 'no version kept'; END IF; END \$\$; ROLLBACK"
# The rows written once (core.operations.WrittenOnce, grants.sql): the facts of the stock, the store, the withdrawals and
# the tasks are never changed or deleted by the app; of the others a few columns are written later (its trigger holds
# which), and none is deleted. What the migrations alone write is not the app's either.
for table in stock_movements harvest_records escape_records delivery_records opening_balances handling_acknowledgements \
             probe_day_closings inventory_lines inventory_treatment_draws task_notes; do
  refused balik_app "DO \$\$ BEGIN EXECUTE (SELECT format('UPDATE $table SET %1\$I = %1\$I WHERE false', attname) FROM pg_attribute WHERE attrelid = '$table'::regclass AND attnum = 1); END \$\$"
  refused balik_app "DELETE FROM $table WHERE false"
done
for table in water_measurements probe_days withdrawal_floors messages experiment_shares sensors_kept_loss_acks; do
  refused balik_app "DELETE FROM $table WHERE false"
done
for table in django_migrations core_kept_tables; do refused balik_app "DELETE FROM $table WHERE false"; done
# Nothing that runs on, or lies there, after the session (functions.sql): no job of TimescaleDB's, no large object.
for role in balik_app sensors_ingest balik_backup; do
  equals "$role" "SELECT string_agg(p.oid::regprocedure::text, ', ') FROM pg_proc p WHERE (p.pronamespace = 'public'::regnamespace AND p.proname IN ('add_job', 'alter_job', 'delete_job', 'run_job') OR p.pronamespace = 'pg_catalog'::regnamespace AND p.proname IN ('lo_create', 'lo_creat', 'lo_from_bytea')) AND has_function_privilege('$role', p.oid, 'EXECUTE')" ""
done
refused balik_app "BEGIN; SELECT add_job('core_rev_flush', '1 hour'); ROLLBACK"
refused balik_app "BEGIN; SELECT lo_from_bytea(0, 'check-roles'); ROLLBACK"
# ... and none was left before the functions were taken (0; else as postgres: delete_job, lo_unlink)
equals balik_app "SELECT (SELECT count(*) FROM timescaledb_information.jobs WHERE owner::text IN ('balik_app', 'sensors_ingest', 'balik_backup')) + (SELECT count(*) FROM pg_largeobject_metadata)" 0
# The app role's transactions are kept short (roles.sql; review 3 of production-plan, M1): a session idle in one is ended
# after 5 minutes, a transaction after an hour.
equals balik_app "SHOW idle_in_transaction_session_timeout" 5min
equals balik_app "SHOW transaction_timeout" 1h
equals balik_app "SELECT count(*) FROM information_schema.table_privileges WHERE grantee = 'balik_app' AND privilege_type IN ('TRUNCATE', 'REFERENCES', 'TRIGGER')" 0

echo "== the ingest role (sensors_ingest): its contract and its rows, nothing else"
allowed sensors_ingest "SELECT count(*) FROM sensors_ingest_config"
allowed sensors_ingest "BEGIN; INSERT INTO sensors_reading (channel_no, ts, value) VALUES (-1, now(), 1); ROLLBACK"
refused sensors_ingest "SELECT count(*) FROM auth_user"
refused sensors_ingest "DELETE FROM sensors_reading"
refused sensors_ingest "UPDATE sensors_reading SET value = 0"
refused sensors_ingest "TRUNCATE sensors_reading"
allowed sensors_ingest "UPDATE sensors_device_listening SET received_at = NULL WHERE false"
refused sensors_ingest "UPDATE sensors_device_listening SET until = now() WHERE false"
refused sensors_ingest "CREATE TABLE check_roles (id int)"
refused sensors_ingest "DROP TABLE sensors_reading"

echo "== the backup role (balik_backup): reads everything, writes the heartbeat's lines and nothing else"
allowed balik_backup "SELECT count(*) FROM auth_user"
allowed balik_backup "SELECT count(*) FROM sensors_reading"
refused balik_backup "INSERT INTO django_session (session_key, session_data, expire_date) VALUES ('check-roles', '', now())"
refused balik_backup "TRUNCATE django_session"
refused balik_backup "CREATE TABLE check_roles (id int)"
allowed balik_backup "BEGIN; DELETE FROM core_server_lines; INSERT INTO core_server_lines (name, state) VALUES ('check-roles', 'ok'); ROLLBACK"
refused balik_backup "INSERT INTO core_server_lines (name, state, said_at) VALUES ('check-roles', 'ok', now())"
refused balik_backup "UPDATE core_server_lines SET state = state WHERE false"
equals balik_backup "SELECT string_agg(c.relname, ',') FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p', 'v', 'm', 'f') AND (has_any_column_privilege('balik_backup', c.oid, 'INSERT, UPDATE') OR has_table_privilege('balik_backup', c.oid, 'DELETE, TRUNCATE'))" core_server_lines
equals balik_backup "SELECT string_agg(rolname, ',' ORDER BY rolname) FROM pg_roles WHERE NOT rolsuper AND rolcanlogin AND rolname <> 'balik_owner' AND (has_any_column_privilege(rolname, 'core_server_lines', 'INSERT, UPDATE') OR has_table_privilege(rolname, 'core_server_lines', 'DELETE'))" balik_backup

echo "== the owner role (balik_owner): owns the tables, is no superuser"
equals balik_owner "SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND tableowner <> 'balik_owner'" 0
equals balik_owner "SELECT string_agg(rolname || ':' || rolsuper || rolcreaterole || rolcreatedb, ',' ORDER BY rolname) FROM pg_roles WHERE rolname IN ('balik_owner', 'balik_app', 'sensors_ingest', 'balik_backup')" \
  "balik_app:falsefalsefalse,balik_backup:falsefalsefalse,balik_owner:falsefalsefalse,sensors_ingest:falsefalsefalse"
allowed balik_owner "BEGIN; CREATE PROCEDURE check_roles(job_id int, config jsonb) LANGUAGE SQL AS 'SELECT 1'; SELECT delete_job(add_job('check_roles', '1 hour')); ROLLBACK"
refused balik_owner "CREATE ROLE check_roles"
refused balik_owner "ALTER ROLE balik_app SUPERUSER"

if [ "$failures" -gt 0 ]; then
  echo "check-roles: $failures check(s) failed"
  exit 1
fi
echo "check-roles: every role holds"
