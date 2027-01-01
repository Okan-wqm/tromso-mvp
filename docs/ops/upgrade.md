# Upgrade to a new release, with its migrations

One command to upgrade, one to go back, as root in `deploy/` ("The upgrade" below). `dc` is
`docker compose --env-file farm.env` in `deploy/`. One farm at a time ([per-farm.md](per-farm.md)).

## Before

- The release passed CI and the go-live stack (`go-live-stack.yml`) on its commit.
- Read the release's notes for migrations that need the old code stopped first (e.g. `core/0011`, which converts the
  activity log: a server still running the old code would write plain values behind it, README, Security in the
  pages) or a step of their own. When in doubt, stop first (below): it costs a few minutes of downtime.
- Tell the farm: the console is away for 5 to 15 minutes. Sensor readings are not lost meanwhile: the broker keeps
  the ingest's session and its queue (README, Sensors), and the devices keep publishing.
- Pick a quiet hour (not feeding time, not a harvest).
- **A release that raises the sensors contract** (`sensors_contract.schema_version`: sensors 0017 made it 2, sensors
  0021 makes it 3, the ingest's messages kept and lost in its status rows; sensors 0031 makes it 4, a device's newest
  message while somebody listens to it) ties the ingest image to that migration. An
  ingest refuses any other version ("contract schema_version 4, this ingest understands 3") and ingests nothing until
  the two match again; the broker keeps its session only up to its window meanwhile. So build every image of the
  release (step 4), never roll back or pin the ingest image alone (`INGEST_IMAGE`), and never run `migrate` by hand
  with the old ingest left running (it refuses at its next reconnect). The steps below are the order: the ingest is
  stopped before the schema changes, and the release migrates before the new ingest starts. Going back is the
  database as it was at step 5 with the old images (below), which brings the old contract and the old ingest back
  together.

## The upgrade

```
cd /opt/balik/deploy
sh scripts/upgrade.sh to <release tag>      # and the same again after a stop, or a restart of the server
sh scripts/upgrade.sh state                 # none, under way, half done (and what to do), done, gone back
sh scripts/upgrade.sh back                  # to the release before
```

`to` runs the steps of "By hand" below in their order, writes each command it runs to the screen and to a log, and stops at
the first that fails. A stop says which step, what state the farm is in (running on the old release; the console stopped
and the database as it was; the database part-way to the new release) and what to do. The same command goes on from there:
the backup is not made twice, and the moment to go back to is never taken again once a migration has run. Everything that
can be found out with the farm still running comes before the stop of step 5: the images are built, the database's own
version is compared with the new image's, the deploy check and `check_pending_constraints` have passed.

- **Before it begins** it reads the heartbeat (`heartbeat.sh --say`: the same lines, no monitor asked). A line that fails
  already stops it: put it right first, or go on past it with `--anyway`. After the upgrade the lines are read again, and
  only one that did not fail before is the upgrade's.
- **Kept messages**: while the heartbeat says that messages wait to be written, it does not stop the ingest
  ([incident.md](incident.md)); `--anyway` goes on past this too, and loses them.
- **The medicine withdrawals** end where the farm was told, or the upgrade stops. A release can work them out another way
  (a corrected rule, another reading of the water's temperature). So step 5 writes down the end of every open withdrawal as
  the release that ran until now works it out, and step 6, after the migrations and before the console and the jobs start,
  holds the new release's ends against them (README, Landing a change of the withdrawal rule). One that would end earlier
  stops it there: fish the farm was told to hold would be free to harvest. The lines `EARLIER` name the unit, the batch, the
  medicine, until when the fish were held and until when they would be. Ask who answers for the fish's medicines; then
  either keep the longer ends, with the command it prints (`withdrawal_ends compare ... --floor --reason "..."`: each stays
  as it was until a person lifts it, [incident.md](incident.md)), or let them end earlier with
  `to <release tag> --withdrawals-end-earlier "<who says so, and why>"`, which goes past the lines that were shown, no
  others, and is kept in the upgrade's record (`/var/lib/balik/upgrade/record`) and its log. Then the same `to` again. A
  release from before `withdrawal_ends` cannot be asked: the upgrade says `NOT COMPARED`, goes on, and says it again at its
  end; look at the open withdrawals yourselves then.
- **The monitor alerts meanwhile** (the services are stopped, and the heartbeat says so): tell whoever is on call.
- **The server restarts in the middle**: the record (`/var/lib/balik/upgrade`, outside the checkout) says how far it came.
  `state` and the heartbeat's line `upgrade:` say `HALF DONE` when nobody is running it, and `none recorded` when none ever
  began. The stopped services do not start by themselves: run `to` again, or `back`.
- **The first upgrade from a release without this command** takes it from the new release:
  `git fetch --tags && git show <release tag>:deploy/scripts/upgrade.sh > /root/upgrade.sh && sh /root/upgrade.sh to <release tag>`,
  in `deploy/`. Every upgrade runs the new release's own copy, which it puts beside the record.
- **What only the superuser may set** (`deploy/db/sql/functions.sql`, the functions no runtime role may call, and
  `limits.sql`, the two transaction limits) is part of step 8 at every upgrade: both are idempotent, and a farm made before
  a line of them gets it then. Nothing of it is left to be done once by hand.

Going back: "When it fails" below.

## By hand

What `to` runs, in its order (a test holds the two together), for the day the script cannot. `<the commit before>` is what
`git rev-parse HEAD` says before step 2: write it down.

```
cd /opt/balik/deploy
git fetch --tags                                                   # the releases; nothing changes yet
sh scripts/heartbeat.sh --say                                      # the farm is well before it begins
dc exec -T backup sh /usr/local/lib/balik-backup/agent.sh now         # 1. a dump, a base backup and a ship, now
dc exec -T backup sh /usr/local/lib/balik-backup/agent.sh snapshots   #    the new snapshot is there
git checkout -q --detach <new release tag>                         # 2. the new code
git diff <the commit before> <the new commit> -- farm.env.example  # 3. new settings? add them to farm.env; and there
dc config -q                                                       #    WEB_IMAGE, DB_IMAGE, BACKUP_IMAGE, INGEST_IMAGE:
                                                                   #    balik-web:<new release tag> and so on
dc build                                                           # 4. the new images; then, the farm still running:
dc run --rm --no-deps -T release python manage.py check --deploy --fail-level WARNING     # an unsafe setting, and
dc run --rm --no-deps -T manage python manage.py check_pending_constraints    # rows a new CHECK constraint refuses
dc stop web jobs alarms ingest                                     # 5. nothing writes while the schema changes; the ends
mkdir -p /var/lib/balik/upgrade/ends && docker inspect -f 'WEB_IMAGE={{.Image}}' "$(dc ps -aq web)" > /var/lib/balik/upgrade/web.before
                                                                   #    of the withdrawals, by the image that ran until now
dc --env-file /var/lib/balik/upgrade/web.before run --rm --no-deps -T -u root -v /var/lib/balik/upgrade/ends:/ends manage \
  python manage.py withdrawal_ends dump --out /ends/before.json
dc exec -T db psql -X -At -U postgres -d balik -c "SELECT clock_timestamp()"      # the moment to go back to: WRITE IT DOWN
dc exec -T db psql -X -At -U postgres -d balik -c "SELECT pg_current_xact_id()"   # and its WAL goes to the archive,
dc exec -T db psql -X -At -U postgres -d balik -c "SELECT pg_switch_wal()"        # (wait until it is there: ls -l)
dc exec -T backup sh /usr/local/lib/balik-backup/agent.sh ship        # then off the server
dc up -d release                                                   # 6. check --deploy, migrate, rights, static files
docker wait "$(dc ps -aq release)"                                 #    0, and dc logs release says "release: done"
dc run --rm --no-deps -T -u root -v /var/lib/balik/upgrade/ends:/ends:ro manage \
  python manage.py withdrawal_ends compare /ends/before.json       #    an end that moved EARLIER: stop, see below
dc up -d                                                           #    then everything starts
                                                                   # 7. dc ps: every service healthy
dc exec -T db psql -X -At -U postgres -d balik -f /etc/balik/sql/functions.sql -f /etc/balik/sql/limits.sql   # 8.
sh scripts/check-roles.sh                                          #    the roles hold on the new tables
dc run --rm --no-deps -T manage python manage.py check --database default --fail-level WARNING   # quiet: core.W003
                                                                   #    to core.W008, alarms.W001, W002, farm.W001, sensors.W001 to W004
sh scripts/heartbeat.sh --say                                      #    no line that did not fail before
```

**The first release whose proxy sends the library's PDFs** (`DJANGO_MEDIA_PROXY_PATH` in `deploy/compose.yml`) asks nothing
of `farm.env`. Step 6 makes the proxy's container anew with the uploads' volume mounted read-only, and the release makes
every file there readable for nginx, which reads them as a user of its own (files 0644, folders 0755: what the web server
always wrote; a restore or a hand may have left others). A file it cannot make so is named in `dc logs release`
("WARNING the proxy cannot read"): give it back to the web server's user, as step 5 of
[backup-and-restore.md](backup-and-restore.md) does, and run `dc up -d release` again. Then:

```
dc exec -u nginx proxy sh -c 'find /srv/media -type f -exec cat {} + > /dev/null' && echo "every file can be read"
```

and open one PDF of the library. The old images with the new `compose.yml`, or the other way round, still send the files:
the web server sends them itself unless both know the way.

**The first release whose backup proves itself** (the service `proof`, [backup-and-restore.md](backup-and-restore.md)): the
backup image is built anew (`dc build`), `dc up -d` starts the service, and its first proof comes the next night; until then
the heartbeat says `backup proof: none yet`. Better at once, by hand, when the upgrade is done:
`dc exec proof sh /usr/local/lib/balik-backup/agent.sh proof`.

**The first release whose firewall script limits the connections of one address** (`PROXY_CONNECTIONS_PER_ADDRESS`,
[install.md](install.md)): once the code is on the server, `sh scripts/docker-user-rules.sh farm.env` as root puts the rule
in (the unit does it at the next start of Docker). `farm.env` needs a line only for another number than 500.

**The first release that keeps when a tank moved to another system** (farm 0081), where records were brought along from before it:
once, when the upgrade is done, `dc run --rm manage python manage.py loop_changes`. It lists the moves the activity log holds from
before, for fish that are on the farm now; until each is put right on its unit's page (Edit, System: what the line says), the days
before the move are read from the wrong system's water, a medicine withdrawal's among them. It changes nothing; it is
done when it says "0 change(s) from before the moves were kept".

`check --database default` also compares the open alarms' queue (`alarm_open`, kept by database triggers) with the
alarms that have no clearance, both ways (alarms.W001): an open alarm missing from it would never be notified,
escalated or listed. It compares the queue of sensor events still to mirror (`alarm_unmirrored_events`) with the
events no alarm mirrors the same way (alarms.W002): an event missing from it would never become an alarm. Each names
the rows and gives the one statement that repairs its queue, run as the database's owner role (the app role may not
write those tables). The alarm worker runs the same check, on a thread of its own, when it takes the lead and once an
hour, repairs what it finds and raises a critical alarm "The alarm queues were out of step" when it had to: a warning
here that the worker has not yet repaired is repaired within the hour; run the statements by hand only with the worker
stopped.

Two warnings of the sensors are for a person to put right, once, before the readings can be trusted to arrive:
sensors.W004 names the connections whose password file is not called `mqtt_...` (the ingest no longer reads such a file, so
their devices send nothing: name the Docker secret so and write that name in Sensors › Connections), and sensors.W003 the
devices whose topics can name the same message although they sign in differently (change one of the two topics, then
`manage.py sensor_broker_sync`). The upgrade rehearsal (`scripts/upgrade_rehearsal.py settle`) does the first as it says
and then asks for quiet. `scripts/upgrade.sh` stops at step 8 while one of them is there: put it right and run the same
command again.

Then sign in, open the pages of what the release changed, record one thing and look at it, and check that new sensor
readings arrive (Sensors). Write the release and the date in the farm's record.

## When it fails

`sh scripts/upgrade.sh back` goes to the release before, from wherever the upgrade stopped, and after it is done too, for
as long as step 1's base backup is on the server (until the next one, `BACKUP_BASE_DAYS`):

- **No migration ran** (a stop before step 6, a release step that refused, a release without one): the old code and images
  again. Nothing is lost, and it asks nothing. It looks at the database first: one that was moved to another TimescaleDB, or
  migrated, by hand is none the old release can run on. Then it refuses, before it touches anything, and says what the database
  holds; the way back is the restore by hand below.
- **A migration ran**: going back is a restore, to the moment of step 5. **Everything recorded since is lost**: it says from
  when, by the farm's clock, counts the entries of the activity log and the sensor readings since (or says that they could
  not be counted), and does nothing until that moment is typed. It prepares the database of that moment beside the present
  one first; a base backup that is gone or a disk without room for a second copy stops it there, with the present data
  untouched. Then the two change places. The data of the release taken back stays on the server, in a volume named at the
  end: remove it once nothing from it is wanted (`docker volume rm`), it is as large as the database and holds the same
  personal data. The uploaded files are not put back: one uploaded since stays on the disk without its record; one removed
  since is in the snapshot of step 1.
- A database password changed since then ([rotate-secrets.md](rotate-secrets.md)) is the old one again in the database: a service
  that cannot sign in after going back wants it rotated once more (`sh scripts/rotate-db-password.sh <role>`).
- A stop on the way back, or a restart of the server, is gone on with by the same command.

The same by hand, and why:

- **`release` exits with an error before `migrate`**: the deploy check (a setting is unsafe or missing, its id says
  which: fix `farm.env` or the secret), or `check_pending_constraints` (rows that a new CHECK constraint would refuse,
  named by migration and constraint: correct them with the old release running, or as the release notes say; two accounts
  or two roles whose names differ by their letters alone, named: rename one on Users or Roles). Then
  `dc up -d` again. Nothing has changed in the database.
- **`migrate` fails half-way**: a migration runs in a transaction unless it says `atomic = False`, and then the
  failed one left nothing; the ones before it are applied. A migration that is not atomic runs each of its steps on
  its own, and a step that failed may have left what it made: `sensors/migrations/0003_rollups.py` is one (its
  continuous aggregate and its policies, each its own step). No migration here builds an index CONCURRENTLY, but an
  administrator's CREATE INDEX CONCURRENTLY or REINDEX CONCURRENTLY that failed leaves the index invalid, and a
  migration that makes an index of that name stops at "already exists": `dc run --rm manage python manage.py check
  --database default` names each invalid index (core.W008) with the `DROP INDEX ...` that removes it (CONCURRENTLY,
  except on a partitioned table's index). Do not start the old code on the new schema. Either fix forward (a corrected
  release), or go back:
  1. `dc down` (volumes stay);
  2. `git checkout <old tag>`, and the four image lines of `farm.env` (`WEB_IMAGE`, `DB_IMAGE`, `BACKUP_IMAGE`,
     `INGEST_IMAGE`) back to the old tag; `dc build` when those images are no longer on the server;
  3. put the database back to the moment of step 5: step 1's base backup and the archived WAL up to it, both still on
     the server. Not step 1's dump: what was recorded between steps 1 and 5 is not in it, and its counts would agree.
     ```
     dc --profile ops run --rm --no-deps --entrypoint sh restore -c 'ls -d /backups/base/*'      # step 1's: the newest
     dc --profile ops run --rm --no-deps -u root -v <project>_pgdata:/pgdata -v <project>_wal-archive:/wal-archive:ro \
       --entrypoint sh restore -c '
         test -f /backups/base/balik-<time>/base.tar.gz && rm -rf /pgdata/..?* /pgdata/.[!.]* /pgdata/* &&
         sh /usr/local/lib/balik-backup/agent.sh prepare-pitr /backups/base/balik-<time> /wal-archive /pgdata \
           "<the moment of step 5>" && chown -R postgres:postgres /pgdata'
     dc up -d db && dc logs -f db      # "recovery stopping before commit ...", then "ready to accept connections"
     ```
     The database goes on in the same WAL archive, on a new timeline of its own.
  4. `dc up -d`, look at the newest records, then `dc exec backup sh /usr/local/lib/balik-backup/agent.sh now`: a base
     backup of the new timeline.
  Without the moment of step 5 (it was not written down, or the server is a new one): the dump of step 1, into a new
  database ([backup-and-restore.md](backup-and-restore.md), "Restore a dump"), and what was recorded after it is lost:
  tell the farm from when. Migrations are not run backwards on a farm's database: going back is always a restore.
- **A service stays unhealthy**: `dc logs <service>`; the web server's start runs the deploy check too and names
  what it refuses.

## Afterwards

- Old images: `docker image ls 'balik-*'` and remove the release before last, all four of it
  (`docker image rm balik-web:<tag> balik-db:<tag> balik-backup:<tag> balik-ingest:<tag>`);
  never `docker system prune` or `docker volume prune` on a farm's server: they remove what nobody named, and a
  stopped service's volume can be the database's.
- The old static files stay in the `static` volume (pages still open in a browser load their own); they are small.
- **Caches, when a release's notes ask for it.** Some Django security releases say to clear caches after the upgrade,
  as what was cached before it may be wrong. Django 6.1.4 does (CVE-2026-125673): `build_absolute_uri()` collapsed `.`
  and `..` segments of a request's path, so `cache_page()` and `UpdateCacheMiddleware` could have stored a response
  under another URL. The console uses neither, and nginx caches no page (only the hashed static files carry a long
  `Cache-Control`, for the browser). Its one cache is the attention reading (`alarms/read.py`, `snapshot`, kept
  `ATTENTION_CACHE_SECONDS`, 15 s by default) in Django's default local-memory cache, inside each process: step 5
  stops web, jobs and alarms and step 6 starts them with an empty cache, so after this release there is nothing left
  to clear. A shared cache (`CACHES` with Redis or Memcached) or a page cache added later outlives the restart: after
  such a release, clear it before step 6 starts web again (`cache.clear()` for each of `CACHES`), and say so here.

## Patch cadence

What is patched, by whom, how often. Every patch that reaches a farm goes through CI and the go-live stack workflow
first, like a release.

| What | Where it is pinned | Watched by | Applied |
|---|---|---|---|
| The server's OS (kernel, OpenSSL, Docker Engine) | the host | unattended-upgrades (security), the provider's notices | security updates daily by themselves; a reboot in the monthly window (the reboot test below) |
| PostgreSQL and TimescaleDB | `deploy/db/Dockerfile` (`timescale/timescaledb:<version>-pg17@sha256:...`) | Dependabot (docker, `/deploy/db`), the PostgreSQL quarterly minor releases, TimescaleDB's releases | a minor/patch within the month; a TimescaleDB release needs `ALTER EXTENSION timescaledb UPDATE` (below) |
| nginx, Mosquitto, cloudflared | `deploy/compose.yml` | Dependabot (docker-compose, `/deploy`) | within the month; a security fix within the week. nginx stays on its stable branch (even minor, 1.30.x): Dependabot proposes its patches only, a new stable branch (each April) is a planned move, the mainline (odd minor) is never taken |
| Python packages (Django, gunicorn, psycopg, ...) | `requirements.txt`, `docker/requirements.lock` | Dependabot (pip) for `requirements.txt` only, the `security` CI job (pip-audit) for both | as for the images; a Django security release within the week. Dependabot never makes the lock again, so its pull request is red until a person does, on its branch (README, chemcore, Upgrading): that is part of the week |
| Rust crates (ingest, chemistry core) | `Cargo.lock` | Dependabot (cargo), cargo deny advisories in CI | with the next release |
| restic | `deploy/db/Dockerfile` (version and sha256) | restic's releases (not covered by Dependabot) | checked monthly by a person |

**Monthly window** (one per farm, the farm's quiet day): apply what CI has passed, reboot the host if the OS asks for
it, then the checks of "By hand" 7 and 8 above and `sh scripts/heartbeat.sh`.

**A new TimescaleDB:** the image carries the new extension files, and each database's extension moves to them with
`deploy/scripts/timescaledb-move.sh` (below), after the backup of step 1 and with web, jobs, alarms and ingest
stopped. Never with a bare `ALTER EXTENSION timescaledb UPDATE`: an update step renames the constraints of every hypertable chunk and
cannot rename a constraint trigger, which every revision trigger's `_apply` is (`water_measurements`, README,
Revisions); the update stops with `constraint "..." does not exist` and leaves the database half-moved (seen from
2.17.2 to 2.32.1). The script takes those triggers off with the project's own
`manage.py core_rev_drop_hypertable_triggers` (found from `core/rev.py`'s registry), updates every database, makes
them again with `manage.py core_rev_repair` and needs `manage.py check --database default` quiet; a stop half-way is
recorded and is finished with `resume`. On a farm's server `upgrade.sh to` stops in step 4 with "move it first, by hand":
the release is checked out, its images are built, and the farm still runs on the old one. Then, from `deploy/`, steps 1 and 5
of "By hand" (a backup; the services stopped, the moment written down and its WAL shipped), and (the superuser `postgres`;
`manage.py` as the owner role, in the `release` service; the script refuses while a migration is not applied, and
`TARGET_VERSION` is the release it moves to, 2.32.1 when it is not said):

```
dc="docker compose --env-file farm.env"
$dc run --rm -T --no-deps release python manage.py migrate
DB_EXEC="$dc exec -T db" DB_USER=postgres RECREATE="$dc up -d db" MANAGE="$dc run --rm -T --no-deps release python manage.py" \
  TARGET_VERSION=<the new TimescaleDB release, e.g. 2.33.0> \
  sh scripts/timescaledb-move.sh move /var/backups/balik-timescaledb <a name for this move>
sh scripts/upgrade.sh to <release tag>        # goes on from step 4
```

Its way back on a farm is a restore on the old images, by hand, as in "When it fails" above, to the moment written down
before the move. `upgrade.sh back` sees what was moved or migrated by hand, refuses with nothing touched, and says so. The
go-live stack workflow tests the script on the development database's setup (below), not yet on a farm's stack: the first farm to move does it on a restored copy first.

**One release everywhere:** TimescaleDB **2.32.1**, the same image by the same digest
(`timescale/timescaledb:2.32.1-pg17@sha256:2f5e6969...`), in production (`deploy/db/Dockerfile`), development
(`docker-compose.yml`), the tests (`scripts/test.sh`) and every CI job that starts a database;
`sensors.tests.test_timescale` fails when any of them pins another image. What
changed from 2.17.2, found by running the whole suite on each release with CI's `pg_image` input (kept for the next
bisect): a conflicting row of a multi-row `INSERT ... ON CONFLICT DO NOTHING` into a compressed chunk no longer drops
the rest of the statement (the ingest keeps writing one row per statement); a continuous aggregate's jobs are listed
under the aggregate's own name. The tests pin 2.32.1's behaviour only.

**Moving a development database that is still on 2.17.2** (the shared one is moved by the coordinator, nobody else; a
farm's database, above). `<branch>` is the branch that brings the new image. The same PostgreSQL major, so the data volume moves as it is: only the container (the new image) and the extension change.
`deploy/scripts/timescaledb-move.sh` holds the exact steps. The go-live stack workflow runs the same script, with the
same settings, on the development database's setup (steps `tsmove`, `tsback`, `tshalf`, `tsearly`): the 2.17.2 image as
`docker-compose.yml` starts it (role, database and password `balik`), every migration of the project run on it by the
project's own image, readings for 60 days with compressed chunks, every continuous aggregate refreshed, and water
samples by the write path (a hypertable whose chunks carry the revision triggers). So the sequence is tested on the real
schema, not only written.

**The day before (read only, the dev server still up).** From the main checkout (`F:\dev\balik-ciftligi`, Git Bash):

```
export MSYS_NO_PATHCONV=1
IMG=$(sh scripts/testrunner/image.sh build)                   # this checkout's image, built now, never :latest
MANAGE="docker run --rm -i --network balik-ciftligi_default -e DB_HOST=db -e DB_PORT=5432 -v F:/dev/balik-ciftligi:/app -w /app $IMG python manage.py"
$MANAGE check --database default --fail-level WARNING        # quiet, as the move will ask
docker compose exec -T db psql -X -U balik -d postgres -At -c "SELECT datname, pg_size_pretty(pg_database_size(datname)) FROM pg_database WHERE datallowconn"
docker compose exec -T db psql -X -U balik -d balik -At -c "SELECT job_id, last_run_status, last_successful_finish FROM timescaledb_information.job_stats"
docker compose exec -T db psql -X -U balik -d postgres -At -c "SHOW timescaledb.max_background_workers"
docker pull timescale/timescaledb:2.32.1-pg17@sha256:2f5e6969faa5cd7f4b075d65f124e30dc50d456b7b807e5c1acd9d51ba7df51c
docker system df; df -h /c /f                                 # room (below)
```

- The jobs must be running. Every database with the extension takes one background worker for its scheduler, plus one
  launcher: with `timescaledb.max_background_workers` 16 and 15 leftover `test_*` databases no worker is left for a job,
  the jobs never run (the db log says `out of background workers`), and the move's step 8 can never pass. Drop the
  leftover databases (or raise the limit) and let the job backlog (compression, aggregates) finish on 2.17.2 first.
- The new image is pulled by its digest the day before, so the move never pulls it with the revision triggers off.
- Nothing else may touch the server on the day: no agent's test run (`sensors-ingest/tests/run.sh` drops and
  recreates `sensors_ingest_test` on this server), no other container on `balik-ciftligi_default`
  (`docker network inspect balik-ciftligi_default`), and `pg_stat_activity` shows no client but the move's.

- The check must be quiet. core.W003 (a role that holds Read only from the old matrix rule), core.W004 (plain private
  values in the activity log), core.W007 (accounts whose username is an e-mail address: renamed in Users) and farm.W001 (water samples whose pH was put on NBS by an older formula) depend on the
  data: each needs its own decision (a role review, `private_log_values`, `rederive_ph`), possibly the owner's, before
  the day. core.W002 and core.W001 (catalogs and scripts older than their sources) are expected until the landing's
  build below.
- The databases: `postgres`, `template1` and `balik`. Any other (a `test_balik...` left by a killed test run) holds the
  revision triggers too: the move refuses while it is there, naming it. Drop it the day before.

**Room, and where everything goes.** Per move, in the backup folder (the script's first argument; for the development
database `F:/dev/balik-backups/timescaledb`, outside iCloud, so a sync never takes half a dump): two dumps, each about
the size of the landing backup (`pg_dump -Fc`; the dev `balik` database itself is several GB,
almost all `sensors_reading`), the facts and check records (a few KB) and
the roles (a few KB, with password hashes: mode 600, never committed or synced). The way back needs more: a second whole
copy of the database in a new Docker volume (about `pg_database_size('balik')` above) and the old image (about 1 GB)
on Docker's disk, which on this PC is the WSL disk image on drive C. `back` measures Docker's disk, and with
`DOCKER_HOST_DRIVE=/c` drive C too, and refuses, making nothing, when there is less free than `BACK_ROOM_FACTOR` (10)
times the dump. That factor can pass without room for the database's whole size: check `pg_database_size` against the
free room yourself. `back` restores onto 2.32.1, it is not a return to 2.17.2: an exact way back is a cold copy of the
data volume taken before the merge (`docker compose stop db`, copy the volume, `docker compose start db`, never `up`).

**The day: order.** No `docker compose up` (of anything) between the merge into `main` and the move: it would recreate
`db` on the new image (the merge changes its image line) with the old extension. The move still handles that (the image
carries the old release's library, so its dump is still one of the old release; `tsearly` shows it, the way back
included), but nothing gains from it. In this order, in Git Bash, from the main checkout:

```
git merge-base --is-ancestor main <branch>                    # main must fast-forward: merge main into the branch first
docker stop balik-dev-web                                     # nothing writes from here to the end of the move:
docker compose --profile alarms stop alarms                   #   between its steps 3 and 6 the revision triggers are off
docker compose --profile sensors stop sensors-ingest node-red # (mosquitto and db stay up; step 4 recreates db)
git merge --ff-only <branch>                                  # main holds the branch (CLAUDE.md, How work lands)
export MSYS_NO_PATHCONV=1
IMG=$(sh scripts/testrunner/image.sh build)                   # built the day before
MANAGE="docker run --rm -i --network balik-ciftligi_default -e DB_HOST=db -e DB_PORT=5432 -v F:/dev/balik-ciftligi:/app -w /app $IMG python manage.py"
$MANAGE migrate && $MANAGE compile_catalogs && npm run build  # before the move: its check is refused by core.W002
                                                              # (catalogs older than the merged .po files) otherwise
export DB_EXEC="docker compose exec -T db" RECREATE="docker compose up -d db" MANAGE DOCKER_HOST_DRIVE=/c JOB_WAIT_SECONDS=1800
sh deploy/scripts/timescaledb-move.sh move F:/dev/balik-backups/timescaledb balik-timescaledb-2.32.1
```

It lists every database that holds the extension, then refuses, doing and writing nothing, when `balik` is already on
2.32.1, when another database has revision triggers on hypertable chunks (named, as above), when the folder holds an
unfinished move of that label, when a migration is not applied, or when the check is not quiet. Then, stopping at the
first failure:

1. the facts before: the version, every hypertable's rows, chunks and compressed chunks, the jobs
   (`...-before-<time>.facts`, `<time>` to the second);
2. `pg_dump` of `balik` on 2.17.2 (`...-before-<time>.dump`), and the cluster's roles with their password hashes
   (`pg_dumpall --roles-only`, `...-before-<time>.roles.sql`). Each is written as `.partial` and renamed only when all
   three are whole: a dump that failed is left as `.partial` (remove it), never under a name that looks whole. No file
   is ever overwritten. From here until the end `<label>.unfinished` in the folder records the move and its step;
3. `manage.py core_rev_drop_hypertable_triggers`: the revision triggers off `water_measurements` (every tracked
   hypertable, from `core/rev.py`): the update below renames every chunk's constraints and cannot rename a constraint
   trigger;
4. `docker compose up -d db`: the same volume on the new image (passed over when it already runs it);
5. in every database that holds the extension (`postgres`, `template1` and `balik`: the image makes it in
   `template1`, so every database has it), the plain statement as the **first command of a new session**:
   `psql -X -U balik -d <database> -c "ALTER EXTENSION timescaledb UPDATE"`. Not inside a `DO` block and not after
   any other statement: once the old library is loaded in the session, PostgreSQL refuses the update;
6. `manage.py core_rev_repair` (the triggers made again as their migrations made them, every revision rebuilt: every
   stored figure is built again on its next read); the project's check comes last, in step 8;
7. a second `pg_dump`, now on 2.32.1 (`...-after-<time>.dump`): from here on a way back restores on the same release;
8. the checks:
   - the version is 2.32.1 in each of those databases;
   - every hypertable has the rows and chunks it had and at least as many compressed chunks (a compression job may run
     meanwhile), and every compressed chunk is read;
   - every job is still there, and every continuous aggregate's refresh job is listed under the aggregate's own name;
   - **each scheduled job fails once at the update** (`cannot drop portal "" while it is being set up`, SQLSTATE
     24000, in `timescaledb_information.job_errors`): that is expected. The script then makes every job due now and
     waits until each has run again with `Success` (`timescaledb_information.job_stats`), up to `JOB_WAIT_SECONDS`
     (300): that is the recovery. None of them deletes data: sensors 0017 removed the readings' retention policy, and
     `manage.py sensors_storage --check` fails on one.
   - then `manage.py check --database default` must be quiet. It waits for the jobs: a job whose last run failed (each
     fails once at the update) is a warning of its own, `sensors.W002`, and a check run before they recover would
     stop the move for the expected failure.

Then `docker compose up -d db` is no longer harmful; start the dev server (CLAUDE.md), `docker compose --profile
sensors up -d`, `manage.py check --database default` quiet, and **the ingest writing**: after two minutes
`SELECT max(ts) FROM sensors_reading` is within the last minutes and the ingest's health is ok
(`docker inspect --format '{{json .State.Health}}' balik-ciftligi-sensors-ingest-1`); then the crawl of the pages
(`F:\dev\balik-notes\tools\crawl.py`) in EN, NB and TR. Time: the stack's copy (a few thousand readings, two samples)
moves in a minute or two; on the development database the dumps (about 7 minutes each), the rebuild of the revisions
in step 6 (one `UPDATE` of every `core_rev` row) and up to 5 minutes of step 8 come on top.

**A move that stops** after step 2 prints the step and the command that goes on, and every later `move` refuses and
prints it again until the move is finished:

```
sh deploy/scripts/timescaledb-move.sh resume F:/dev/balik-backups/timescaledb balik-timescaledb-2.32.1
```

with the same settings. `resume` runs steps 3 to 8 again from the start, each of them safe to repeat, and checks
against that move's own facts from before. Mend the cause first (the output above the stop names it); do not start
the dev server while a move is unfinished (the revision triggers may be off). **A stop in step 8** (the database is
moved; a job had not run again with `Success` in time, or failed for its own reasons, or the project's check was
not quiet) is closed instead, once the cause is clear (`close` needs `MANAGE`, as `move` does, and fails at once
without it): `sh deploy/scripts/timescaledb-move.sh close F:/dev/balik-backups/timescaledb
balik-timescaledb-2.32.1` runs the checks again (`JOB_WAIT_SECONDS` for more time) and removes the record only when
they pass, logging it beside the facts (`...-before-<time>.closed-<time>.log`). The other way out is the way back
(below), from that move's `...-before-<time>.dump`.

**The way back** (the development stack only: a farm restores its backup on the old images, "When it fails" above), if
the update or a check fails and `resume` cannot mend it. A dump restores only into its own release (restored into
2.32.1, the 2.17.2 dump fails on the catalog and leaves the data partial), so: the 2.17.2 dump onto a **new** volume
running the **old** image, the roles first (from the `.roles.sql` beside the dump: the dump's grants name
`sensors_ingest`, and `balik` keeps its password, so the development stack signs in as before), the restore, then the
new image on that volume, steps 3, 5 and 6, and the same checks. It first checks the room (above). Its container
`timescaledb-back` joins the compose network as `db`, where `MANAGE` finds it, so the compose database is stopped first:

```
docker compose stop db
BACK_NETWORK=balik-ciftligi_default BACK_ALIAS=db DOCKER_HOST_DRIVE=/c DB_EXEC=unused \
  sh deploy/scripts/timescaledb-move.sh back <the ...-before-<time>.dump> <the ...-before-<time>.facts> \
  timescale/timescaledb:2.17.2-pg17@sha256:3324f81ca7f84cdc2dc4497863b3798ababa8ce130c5b59d73f0b40e3a34148e \
  timescale/timescaledb:2.32.1-pg17@sha256:2f5e6969faa5cd7f4b075d65f124e30dc50d456b7b807e5c1acd9d51ba7df51c \
  balik-ciftligi_pgdata-restored
```

(`MANAGE` and `MSYS_NO_PATHCONV` as for the move). The log of the roles and the restore goes beside the dump. A way back
that fails removes its container and leaves the new volume, which it names: `docker volume rm
balik-ciftligi_pgdata-restored` before another try (the old volume is never touched). When it succeeds, point the
compose project at the restored volume (`docker-compose.override.yml`, not committed:
`volumes: {pgdata: {external: true, name: balik-ciftligi_pgdata-restored}}`), `docker compose up -d db`, and keep the
old volume until the dev server and the crawl are right on the restored one; then remove the volume that is not used,
since drive C is short of room. The stack workflow runs this way back too, a refused and a failing one included, and
then signs in to the restored cluster as `balik` with the development stack's password.

After that, a TimescaleDB release moves like any image: Dependabot, the whole suite with `pg_image`, then every pin
together in one change.

**The reboot test** (at installation, then after every kernel update): `reboot`, then without touching anything:
WireGuard up (`wg show`), every service healthy (`dc ps`), the broker listening on the VPN address
(`ss -ltn | grep 8883`), the heartbeat green, the DOCKER-USER rules back (`sh scripts/docker-user-rules.sh --check
farm.env`: three "ok" lines; a reboot empties the chain and the `balik-docker-user` unit puts them in again, install.md).
The broker publishes its port on the WireGuard address, which exists
only once WireGuard is up: Docker must start after it. On the host:

```
# /etc/systemd/system/docker.service.d/after-wireguard.conf
[Unit]
Wants=wg-quick@wg0.service
After=wg-quick@wg0.service
```

then `systemctl daemon-reload`.
