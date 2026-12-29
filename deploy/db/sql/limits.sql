-- The app role's transactions are kept short (review 3 of production-plan, M1): a session idle inside a transaction is
-- ended after 5 minutes, and a transaction after an hour, so no session of the app holds one open for days (a row's
-- version is stamped with its transaction's start, at most 5 minutes before its statement besides: core.operations.
-- VERSION_LAG). Nothing the app runs needs more: a request is one short transaction; a scheduled job (deploy/web/jobs.sh)
-- one at a time, the longest the probe days' closing after an outage (minutes for a week offline); the alarm worker sets
-- shorter bounds of its own. The migrations run as the owner, the backups as balik_backup and the ingest as its own
-- role: none is bound by these. They are for a mistake in the program, not against an intruder: PostgreSQL lets every role
-- change its own settings and its own password, and no right takes that away. After a break-in into the web server the
-- roles' settings and passwords are put back from outside (docs/ops/database-roles.md, After a break-in).
--
-- As a superuser (the owner may not set them for another role): roles.sql runs it at the first start, and
-- deploy/scripts/upgrade.sh at every upgrade, so a farm made before a line here gets it. deploy/scripts/check-roles.sh reads
-- both. Idempotent.
\set ON_ERROR_STOP on
ALTER ROLE balik_app SET idle_in_transaction_session_timeout = '5min';
ALTER ROLE balik_app SET transaction_timeout = '1h';
