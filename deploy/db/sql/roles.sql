-- The farm database's roles (docs/ops/database-roles.md). Run once, by the database image's first start
-- (deploy/db/init/100-balik-roles.sh), as the superuser, in the farm's database; the same on the server a backup is
-- restored to (docs/ops/backup-and-restore.md, step 2). Each password is the first line of its Docker secret: nothing is typed here.
--
--   balik_owner     owns the database, its schema and every table: the release step migrates as it. Not a superuser,
--                   may not create roles or databases.
--   balik_app       the web server and its jobs: reads and writes rows (SELECT, INSERT, UPDATE, DELETE) and nothing
--                   else: no CREATE, ALTER, DROP or TRUNCATE, no REFERENCES or TRIGGER (deploy/scripts/check-roles.sh).
--   sensors_ingest  the MQTT ingest: what migrations sensors/0001, 0002 and 0006 grant it (reads its contract, writes
--                   the readings and its runtime tables), nothing more. Made here so that it can sign in; the
--                   migration finds it and only grants.
--   balik_backup    pg_dump and pg_basebackup (deploy/backup): reads every row (pg_read_all_data) and streams the WAL
--                   (REPLICATION); writes nothing.
\set ON_ERROR_STOP on
-- A failed statement is written to the server's log with its text, and these hold passwords: this session logs none.
SET log_min_error_statement = panic;
SET log_statement = 'none';
\set owner_password `head -n 1 /run/secrets/db_owner_password`
\set app_password `head -n 1 /run/secrets/db_app_password`
\set ingest_password `head -n 1 /run/secrets/db_ingest_password`
\set backup_password `head -n 1 /run/secrets/db_backup_password`
SELECT current_database() AS dbname \gset

CREATE ROLE balik_owner LOGIN PASSWORD :'owner_password'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE balik_app LOGIN PASSWORD :'app_password'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE sensors_ingest LOGIN PASSWORD :'ingest_password'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE balik_backup LOGIN REPLICATION PASSWORD :'backup_password'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
GRANT pg_read_all_data TO balik_backup;

-- The extensions the migrations ask for (core/0001 timescaledb, hr/0002 btree_gist): TimescaleDB may be created by a
-- superuser only, so both are made here; the migrations' CREATE EXTENSION IF NOT EXISTS then finds them.
CREATE EXTENSION IF NOT EXISTS timescaledb;
CREATE EXTENSION IF NOT EXISTS btree_gist;
-- What would run on, or lie there, after a runtime role's session has ended is not theirs to make.
\ir functions.sql
-- No usage reports to Timescale (also a server setting in deploy/compose.yml).
ALTER DATABASE :"dbname" SET timescaledb.telemetry_level = off;

-- The database and its schema belong to the owner role: every table the migrations make is its.
ALTER DATABASE :"dbname" OWNER TO balik_owner;
ALTER SCHEMA public OWNER TO balik_owner;
REVOKE ALL ON DATABASE :"dbname" FROM PUBLIC;
-- No temporary tables for any role but the owner: no code makes one, and one is where a trigger of the app's own could
-- hand a SECURITY DEFINER trigger function a table of its choosing (core.operations.DefinerTrigger; grants.sql takes
-- TEMPORARY back from a farm made before).
GRANT CONNECT ON DATABASE :"dbname" TO balik_app;
GRANT CONNECT ON DATABASE :"dbname" TO sensors_ingest, balik_backup;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO balik_app, sensors_ingest;

-- What the owner makes from now on is the app's to read and write, never to change the shape of.
ALTER DEFAULT PRIVILEGES FOR ROLE balik_owner IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO balik_app;
ALTER DEFAULT PRIVILEGES FOR ROLE balik_owner IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO balik_app;

-- The app role's transactions are kept short (review 3 of production-plan, M1): a session idle inside a transaction is
-- ended after 5 minutes, and a transaction after an hour, so no session of the app holds one open for days (a row's
-- version is stamped with its transaction's start, at most 5 minutes before its statement besides: core.operations.
-- VERSION_LAG). Nothing the app runs needs more: a request is one short transaction; a scheduled job (deploy/web/jobs.sh)
-- one at a time, the longest the probe days' closing after an outage (minutes for a week offline); the alarm worker sets
-- shorter bounds of its own. The migrations run as the owner, the backups as balik_backup and the ingest as its own
-- role: none is bound by these. Only a superuser may set them for another role (the owner may not), so a farm made before
-- this runs the two lines once as postgres (docs/ops/database-roles.md); check-roles.sh reads them. They are for a mistake
-- in the program, not against an intruder: PostgreSQL lets every role change its own settings and its own password, and no
-- right takes that away. After a break-in into the web server the roles' settings and passwords are put back from outside
-- (docs/ops/database-roles.md, After a break-in).
ALTER ROLE balik_app SET idle_in_transaction_session_timeout = '5min';
ALTER ROLE balik_app SET transaction_timeout = '1h';
