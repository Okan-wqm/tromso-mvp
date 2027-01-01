# Database roles

Made by `deploy/db/sql/roles.sql` at the database's first start (as the superuser), kept by
`deploy/db/sql/grants.sql` after every migration (the release step), proved by `deploy/scripts/check-roles.sh` (on a
farm's server after install and after every upgrade; on every run of the go-live stack workflow).

| Role | Signs in from | May | May not |
|---|---|---|---|
| `postgres` | nothing that runs; the `restore` service, a person's maintenance | everything (superuser) | (not used by any service in normal running) |
| `balik_owner` | the `release` step | own the database, the schema and every table: migrate | create roles or databases; it is no superuser |
| `balik_app` | `web`, `jobs`, `alarms` (the alarm worker) | `SELECT`, `INSERT`, `UPDATE`, `DELETE` on the tables (but `UPDATE`/`DELETE` on the append-only ones, below), use the sequences | `TRUNCATE`, `CREATE` (tables, indexes, schemas), `ALTER`, `DROP`, `REFERENCES`, `TRIGGER`, disable a trigger, grant |
| `sensors_ingest` | `ingest` | what migrations `sensors/0001`, `0002`, `0006`, `0031` grant: read its contract (`sensors_ingest_config`, `sensors_contract`, `sensors_quality_flag`), insert readings, read and write its runtime tables | read any other table, delete or update readings, any DDL |
| `balik_backup` | `backup`, the server's heartbeat | read every row (`pg_read_all_data`), stream the WAL (`REPLICATION`), replace the rows of `core_server_lines` (below) | write any other table, date those rows itself, any DDL. It can read the roles' password verifiers (`pg_authid`): a physical backup copies the whole server, them included, so whoever holds this role or the backups holds them too; the repository is encrypted and append-only for the farm |

What follows from it:

- A flaw in a page cannot drop, empty or reshape a table: the role the web server signs in as has no such right.
  The activity log's append-only trigger cannot be set aside by the app either (only the owner may).
- **Commands that need the owner** run in the release service's container (it signs in as `balik_owner`):
  ```
  dc run --rm --no-deps release python manage.py core_rev_repair
  dc run --rm --no-deps release python manage.py core_rev_drop_hypertable_triggers
  dc run --rm --no-deps release python manage.py private_log_values
  dc run --rm --no-deps release python manage.py erase_stranger_address <address> --apply ...
  ```
  They change triggers, or set the activity log's aside, which only the tables' owner may. Run as another role each says so
  before it begins, with the line to type (`core/management/owner.py`), and so do the checks whose cure they are (core.W004,
  core.W005); what the last two only say (`--dry-run`, without `--apply`) any role may read. A **statement** a check names for
  the owner (core.W008, alarms.W001 and W002, sensors.W002) is typed the same way, as the owner:
  ```
  dc exec db psql -X -U postgres -d balik -c "SET ROLE balik_owner" -c "<the statement>"
  ```
  (`erase_stranger_address` sets the log's trigger aside inside its transaction, which needs the table's owner;
  `docs/erasure.md`. So does migration farm 0066, which the release runs as the owner: it seals the withdrawal warnings
  the log kept as plain words, setting the trigger aside in a transaction of its own before its updates and back in
  one of its own after them, whatever happened; on a database with no such entry it touches nothing.) Every other product command (README, Management commands) runs as the app role:
  `dc run --rm manage python manage.py <command>`.
- `manage.py sensors_ingest_role` is not for a farm's server: it is for development and a server without this stack. Here the
  ingest's role signs in with the password `roles.sql` gave it, its secret file's, and `scripts/rotate-db-password.sh` changes
  it; the app role may not change roles, and the command says so and does nothing.
- **The append-only tables** (the activity log, who opened what, the alarms' history and shelving, the withdrawal
  acknowledgements, the filed reports' snapshots, and the facts of the stock, the store, the withdrawals and the tasks:
  README, Written once) are refused `UPDATE` and `DELETE` by the app role's rights as well
  as by their triggers (grants.sql). One exception: `alarms` keeps `UPDATE`, because the alarm service locks an
  alarm's row (`SELECT ... FOR UPDATE`, which needs it); its trigger still refuses every change. The rows
  written once that a few columns are added to later (who voided a water sample, when and why) keep `UPDATE`, which
  their trigger holds to those columns, and lose `DELETE`. `django_migrations` and `core_kept_tables` are the
  migrations' to write, not the app's. `check-roles.sh` tries them.
- **What the Server page shows** (`core_server_lines`: the state of each of the heartbeat's checks, README, Server page) is
  written by the heartbeat alone, as `balik_backup`: `INSERT` on four columns and `DELETE` (the moment of a row is the
  database's own), its one right to write. The app reads the table and may not write it. `check-roles.sh` tries both, and
  that this is the only table the role writes and the role the only one that writes it.
- **Nothing that goes on without a session**: a job of TimescaleDB's (`add_job`, `alter_job`, `delete_job`, `run_job`) and a large
  object (`lo_create` and its like) are open to every role by default, and would stay after the program that made them was
  put right. `deploy/db/sql/functions.sql` takes them from every role and gives the jobs to `balik_owner`, whose migrations
  make them. roles.sql runs it at the first start, `upgrade.sh` at every upgrade (a farm made before it gets it then), and
  `timescaledb-move.sh` after an update of TimescaleDB. `check-roles.sh` fails until then.
- **The alarms' queues** (`alarm_open`, the open alarms; `alarm_unmirrored_events`, the sensor events still to mirror)
  are written only by their triggers, whose functions run as the owner (SECURITY DEFINER,
  `core.operations.DefinerTrigger`); the app role may read them, never write them (grants.sql). So that
  no other role can call such a function with a table of its choosing, the operation that makes one takes its EXECUTE
  from PUBLIC (firing a trigger needs none), the app role may not make temporary tables (no `TEMPORARY`: roles.sql,
  grants.sql), and the function refuses to run for any table but its own, with the temporary schema last in its search
  path, so a table it names is always the public one. Every other function keeps PUBLIC's EXECUTE: the app calls them,
  itself (`core_rev_flush`) or through its own triggers (`core_rev_note`), with its own rights. `check-roles.sh` proves
  that neither runtime role may call a SECURITY DEFINER function or make a temporary table, and that the app writes a
  tracked table with its deferred triggers run, and that a sensor event the app writes is queued to be mirrored.
  The alarm worker repairs the queues itself (when it takes the lead and once an hour) without a right on them: it
  writes a row of `alarm_queue_repairs`, whose ROW trigger (the same kind of function) repairs both from what they
  stand for; the app may add such a row, never change or delete one (grants.sql, and a trigger refuses both), and
  `check-roles.sh` tries all three.
  Raw SQL that writes alarms, clearances or sensor events by an explicit id (a repair, a hand-made restore) runs with
  the alarm worker stopped: a row written while the one it names is still uncommitted in another transaction (the
  foreign keys are checked only at the commit) is not seen by that one's trigger, so a cleared alarm stays in the open
  alarms' queue (alarms 0025), and a mirrored event in the queue to mirror (0026). `manage.py check --database default`
  names such a row, with its repair (alarms.W001, W002), and the alarm worker repairs it at its next check and says so
  by a critical alarm.
- **The rows' versions** (`core_row_versions`, core.versions: what a kept row was at any moment, which a production
  plan from a past start reads) are written only by the kept tables' triggers, whose functions run as the owner
  (`core_row_version`, `core_row_versions_truncated`: `core.operations.DefinerTrigger`, farm migration 0056), with the
  same hardening as the alarms' queues above: EXECUTE taken from PUBLIC, no temporary tables for the runtime roles,
  each function refusing any table but the kept ones of the public schema, the temporary schema last in its search
  path and the versions table named by its schema. The app role may read them, never insert, change or delete one
  (grants.sql), so every write of the app still keeps its version and no page or script rewrites one. A version is
  stamped with its transaction's start but never more than 5 minutes before its statement (the function's own bound,
  `core.operations.VERSION_LAG`, which no session can lift), so no writer dates a change further into the past however
  long it holds its transaction (review 3, M1).
  `check-roles.sh` tries the direct writes, both ways around the triggers (a temporary table of a kept table's name
  with a trigger of the app's own calling the function, and a temporary versions table to divert the writes: both
  refused, the first temporary table already), and that an app write of a kept row still adds a version.
- **The app role's transactions are kept short** (roles.sql): a session idle inside a transaction is ended after 5
  minutes (`idle_in_transaction_session_timeout`), a transaction after an hour (`transaction_timeout`). Nothing the app
  runs needs more: a request is one short transaction, a scheduled job (deploy/web/jobs.sh) one at a time, the longest
  the probe days' closing after an outage (the daily checks of the records take longer on an old farm and hold no transaction); the alarm worker sets shorter bounds of its own. The migrations (the owner),
  the backups (balik_backup) and the ingest (sensors_ingest) are not bound by them. They are role settings, which only a
  superuser may give (grants.sql, run as the owner, cannot): `deploy/db/sql/limits.sql`, run at the first start and at every
  upgrade (`scripts/upgrade.sh`, step 8), so a farm made before them has them after its next one.
  `check-roles.sh` reads both. They are against a mistake in the program: PostgreSQL
  lets every role change its own settings and its own password, and no right takes that away.

## After a break-in

Whoever ran statements as `balik_app` could have changed that role's own settings and password, and nothing else that lasts
outside the tables. From `deploy/`: `sh scripts/rotate-db-password.sh balik_app` (a new password, set from outside), then
`dc exec -T db psql -U postgres -d "$DB_NAME" -c "ALTER ROLE balik_app RESET ALL" -f /etc/balik/sql/limits.sql` (the limits
above again), and `sh scripts/check-roles.sh`. The same with `sensors_ingest`, which has no limits to set again.
