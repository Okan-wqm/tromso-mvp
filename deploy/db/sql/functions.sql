-- The functions PostgreSQL and TimescaleDB let everyone call that leave something in the database for good: a job of
-- TimescaleDB's, which runs on with nobody signed in, and a large object, a file in no table. The runtime roles (balik_app,
-- sensors_ingest, balik_backup) use neither, so neither is theirs; the owner's migrations make the jobs (sensors/0003).
--
-- As a superuser, in the farm's database: roles.sql runs it at the first start, deploy/scripts/timescaledb-move.sh after an
-- update of TimescaleDB (which makes its functions anew, open again), and a farm made before it once by hand
-- (docs/ops/database-roles.md). deploy/scripts/check-roles.sh fails where it was not run. Idempotent.
\set ON_ERROR_STOP on
REVOKE EXECUTE ON ROUTINE public.add_job, public.alter_job, public.delete_job, public.run_job FROM PUBLIC;
GRANT EXECUTE ON ROUTINE public.add_job, public.alter_job, public.delete_job, public.run_job TO balik_owner;
REVOKE EXECUTE ON FUNCTION pg_catalog.lo_create(oid), pg_catalog.lo_creat(integer), pg_catalog.lo_from_bytea(oid, bytea)
  FROM PUBLIC;
