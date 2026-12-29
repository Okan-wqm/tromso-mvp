-- The app role's rights on what exists, made again after every migration by the release step
-- (deploy/web/release.sh), as the owner role. The default privileges of roles.sql already give it what the owner
-- makes; this is the same set once more, so that a table made another way (by hand, by a restore) is not left out,
-- and whatever else was granted (TRUNCATE, REFERENCES, TRIGGER) is taken back. Idempotent.
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO balik_app;
REVOKE TRUNCATE, REFERENCES, TRIGGER ON ALL TABLES IN SCHEMA public FROM balik_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO balik_app;
REVOKE UPDATE ON ALL SEQUENCES IN SCHEMA public FROM balik_app;
-- The append-only tables (a trigger refuses every UPDATE and DELETE: the activity log, who opened what, the
-- alarms' history and shelving, the withdrawal acknowledgements, the filed reports' snapshots, and the facts of the stock,
-- the store, the withdrawals and the tasks: core.operations.WrittenOnce) lose the rights too, so that the refusal is the
-- database's rights before it is the trigger's (security review S3; core.tests_deploy AppendOnlyRightsTests holds this list
-- to the tables with such a trigger). `alarms` keeps UPDATE: the alarm service locks an alarm's row (SELECT ... FOR
-- UPDATE), which needs it; its trigger still refuses every change.
REVOKE UPDATE, DELETE ON audit_log, core_access_events, alarm_clearances, alarm_notifications, alarm_delivery_attempts,
  alarm_escalations, alarm_acknowledgements, alarm_acknowledgement_notes, alarm_shelves, alarm_shelve_ends,
  withdrawal_acknowledgements, regulatory_report_snapshots, stock_movements, harvest_records, escape_records,
  delivery_records, opening_balances, handling_acknowledgements, probe_day_closings, inventory_lines,
  inventory_treatment_draws, task_notes FROM balik_app;
REVOKE DELETE ON alarms FROM balik_app;
-- Rows written once, of which a few columns may be written later (who voided one, when and why; no name, once an account is
-- removed: the trigger `trg_<table>_written_once` lets those through and no other): the app never deletes one.
REVOKE DELETE ON water_measurements, probe_days, withdrawal_floors, messages, experiment_shares,
  sensors_kept_loss_acks FROM balik_app;
-- What the migrations alone write: which of them ran, and since when a table's versions are kept.
REVOKE INSERT, UPDATE, DELETE ON django_migrations, core_kept_tables FROM balik_app;
-- The rows' versions (core.versions) are written by the kept tables' triggers alone, whose functions run as their
-- owner (core.operations.DefinerTrigger, farm migration 0056: core_row_version, core_row_versions_truncated): the app
-- role reads them and may not insert, change or delete one, nor make a temporary table that would hand one of those
-- functions a table of its choosing (below), so what a row was cannot be rewritten from a page or a script.
REVOKE INSERT, UPDATE, DELETE ON core_row_versions FROM balik_app;
-- The open alarms' queue (alarms 0025) is written by its two triggers only, which run as their owner (SECURITY
-- DEFINER): the app may read it, never write it, so no code can drop a live alarm from it or keep a cleared one in it
-- (review 2, H2). `manage.py check --database default` compares it with the clearances (alarms.W001).
REVOKE INSERT, UPDATE, DELETE ON alarm_open FROM balik_app;
-- The same for the sensor events still to mirror (alarms 0026, review 3, M1): written by its triggers only, so no code
-- can drop an event no alarm mirrors yet; compared with the alarms by alarms.W002.
REVOKE INSERT, UPDATE, DELETE ON alarm_unmirrored_events FROM balik_app;
-- The repairs of those queues (alarms 0027): the app writes one, whose trigger repairs the queues as their owner, and
-- never changes or removes one: they are the history of what passed the triggers by.
REVOKE UPDATE, DELETE ON alarm_queue_repairs FROM balik_app;
-- What the server's heartbeat found last (core 0043, the Server page) is written by the heartbeat alone, which signs in as
-- the backup role: that role writes this one table and no other, never the moment of a line (the database's own), and
-- the app only reads it, so no page or script can make a server look well. The role is there on every farm (roles.sql);
-- where the tests run this file it may not be, and check-roles.sh proves the right on a farm.
REVOKE INSERT, UPDATE, DELETE ON core_server_lines FROM balik_app;
DO $$ BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'balik_backup') THEN
        GRANT DELETE, INSERT (name, state, moment, amount) ON core_server_lines TO balik_backup;
    END IF;
END $$;
-- No temporary tables for the app (roles.sql; a farm made before it was granted TEMPORARY, taken back here): no code
-- makes one, and a trigger of its own on one could hand a SECURITY DEFINER trigger function a table of its choosing
-- (core.operations.DefinerTrigger, which also takes each such function's EXECUTE from PUBLIC).
DO $$ BEGIN
    EXECUTE 'REVOKE TEMPORARY ON DATABASE ' || quote_ident(current_database()) || ' FROM balik_app';
END $$;
-- The app role's transaction limits (idle in a transaction 5 minutes, a transaction an hour: review 3 of
-- production-plan, M1) are role settings, which only a superuser may give another role: limits.sql, run by roles.sql and
-- by every upgrade (scripts/upgrade.sh). This step runs as the owner and cannot; check-roles.sh fails on a farm without them.
