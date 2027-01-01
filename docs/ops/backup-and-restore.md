# Backup and restore

`dc` is `docker compose --env-file farm.env` in `deploy/`. The agent is `deploy/backup/agent.sh` (its head lists
every command); it runs in the `backup` service as the role `balik_backup`, which reads
every table and writes none of the farm's ([database-roles.md](database-roles.md)).

## What is backed up, how often, how long

| What | How | When | Kept on the server | Kept off the server |
|---|---|---|---|---|
| The database, logically | `pg_dump` (custom format), checked by `pg_restore --list`, with every table's row count beside it (`.counts`) and a sha256 | every `BACKUP_DUMP_HOURS` (24) | the last 3 | by the retention below |
| The database, physically | `pg_basebackup` (tar, gzip, the WAL it needs streamed in) | every `BACKUP_BASE_DAYS` (7) | the last one (`BACKUP_LOCAL_BASES`, 1) | by the retention |
| Every change since | the WAL, archived by the database (`archive_command`, at most every `DB_ARCHIVE_TIMEOUT`, 15 minutes) | continuously | from the base backup kept on the server on; what is older is removed after the ship that took it | by the retention (every snapshot holds the WAL from its base backup on) |
| Uploaded files | the `media` volume (the library's PDFs) | with every ship | (the volume itself) | by the retention |
| Shipped | `restic backup` of all of the above to `RESTIC_REPOSITORY`: encrypted (AES-256, the repository's password), deduplicated | every `BACKUP_SHIP_MINUTES` (15) | | |

**Retention off the server** (`restic forget --prune`): 48 hourly, 14 daily, 8 weekly, 12 monthly snapshots
(`BACKUP_KEEP_*`), applied **by the owner, not by the farm's server** (below). **A weekly `restic check`** on the
farm's server reads 5 % of the data back (reading only).

**What can be lost (RPO):** a crash of the database alone loses nothing committed (the WAL on the server's disk). A
server lost with its disks loses at most `DB_ARCHIVE_TIMEOUT` + `BACKUP_SHIP_MINUTES`: **30 minutes** by default
(the WAL not yet archived, plus the archive not yet shipped). Lower both for less (each halving of `DB_ARCHIVE_TIMEOUT`
doubles the quiet database's WAL, below).

## The disk budget

What the server holds besides the database itself (D: the database's size on disk; its dumps and base backups are
compressed to roughly a third to a half of D):

| What | Size |
|---|---|
| The database | D (two years of readings, compressed after 14 days: README, Sensors) |
| WAL in the database (`pg_wal`) | about 1 GB |
| Archived WAL on the server | from the last base backup on: at most `BACKUP_BASE_DAYS` × (86400 / `DB_ARCHIVE_TIMEOUT` × 16 MB + the day's writes). A quiet database: 1.5 GB a day, **10.5 GB** a week; each GB the database writes a day adds 7 GB |
| Dumps | 3 × about D / 3 |
| Base backup | 1 × about D / 2 |
| The restic cache | about 5 % of the repository (and as much again for the proof's own) |
| The backup's proof | nothing between two; while it runs about 4 × a dump, never over the heartbeat's limit |
| Images, build cache, logs | about 15 GB (logs are rotated: 50 MB a service) |

For one farm in its first two years (D up to about 40 GB): 40 + 1 + 20 + 40 + 20 + 3 + 15 ≈ 140 GB, so **200 GB** of
SSD, with the heartbeat alerting at 80 % ([monitoring.md](monitoring.md)). Measure D and the WAL a day after the first
month (`docker system df -v`, `du -sh` of the volumes) and write them in the farm's record.

**Not backed up, on purpose:** the broker's users and topics (written again from the database every minute), the
broker's queue (devices resend), the static files (in the image), the secrets (`SECRETS_DIR`: kept by the owner, see
[rotate-secrets.md](rotate-secrets.md); **without `restic_password` no backup can be read**).

## Is it working?

- `dc ps`: `backup` is healthy only when the last dump, base backup and ship succeeded and none is overdue
  (`agent.sh health`).
- `dc exec backup sh /usr/local/lib/balik-backup/agent.sh snapshots`: the newest snapshot is minutes old.
- `dc logs backup`: one line per job; `ERROR:` lines say what failed. A failed job is tried again after 15 minutes.
  On a full disk too: a failed dump or base backup removes what it had written of itself, so nothing half-written takes
  the room, and once there is room again the next try succeeds by itself.
- The database's own side: `SELECT * FROM pg_stat_archiver` (`failed_count` stays 0, `last_archived_time` is recent).
- **A ship refused** ("archived WAL segment(s) not 16 MiB, nothing shipped: <name>"): a file in `/wal-archive` that is
  not a whole WAL segment (a short copy, or any stray file or folder, e.g. `lost+found` if the archive is ever put on a
  mount of its own: keep it a plain volume). Nothing is shipped while it is there. Look at it
  (`dc exec -u root db ls -l /wal-archive`), remove it (`dc exec -u root db rm /wal-archive/<name>`), then take a new
  base backup at once (`dc exec backup sh /usr/local/lib/balik-backup/agent.sh base`, then `... ship`): a short segment
  breaks the point-in-time chain from that segment on, and only a base backup after it starts a whole one again.

## The backup proves itself

Once a week (`BACKUP_PROOF_DAYS`, 7; 0 switches it off), at night (`BACKUP_PROOF_HOUR`, 1 UTC), the service `proof` fetches the
newest dump of the repository's newest snapshot, restores it into a throwaway database inside its own container as step 4
below does, compares every table's row count with the dump's own, and removes all of it. The heartbeat says what it showed and
how long ago (`backup proof: the dump of 2026-12-27 01:02 UTC, from the repository, was restored and held every row (214
tables, 1234567 rows), 9 h ago`), and fails when the last one failed or is more than two days overdue; after a failure it is
tried again the next night. Now, and at any time by hand:

```
dc exec proof sh /usr/local/lib/balik-backup/agent.sh proof
```

- **It never touches the farm:** it holds the repository's keys and no password of the database, sits on no network with
  it, and does not mount the backups on the server. It has 1 GB of memory and one processor at the lowest priority.
- **It never fills the disk:** it needs about four times the dump and 1 GB for as long as it runs. It is not started when that
  would bring the disk to the heartbeat's limit (`HEARTBEAT_DISK_PERCENT`, 80 %) or with less than 1.5 GB of memory free,
  and it is stopped, and its room given back, when the disk reaches the limit meanwhile or after `BACKUP_PROOF_MINUTES`
  (180). Each is a failure that says so: a server too small for it is known before the day it is needed.
- **What it does not show:** the uploaded files, the base backup with its WAL (a restore to a moment), and that a person can do
  it on another machine with the keys from the safe. The restore test below stays: at installation, and once a year.

## The target, and who may delete (one design)

**The farm's server can add backups, never delete them.** Whoever takes the server (or its root) takes its backup key
too; if that key could delete, the attacker could destroy the backups with the data. So:

- **The repository:** a restic REST server (`rest-server`, BSD-2-Clause), run by the owner on a machine elsewhere (the
  backup machine, below), started append-only with private repositories: each farm's user may add to its own
  repositories and remove its own lock files, nothing else. MinIO is banned (AGPL).
- **On the farm's server:** `BACKUP_PRUNE_ON_FARM=0` (the default): the agent backs up, ships and checks; it never runs
  `forget`/`prune` (they would be refused anyway). Its daily `prunecheck` turns the backup's health, and with it the
  heartbeat, red when the owner's prune is overdue: more snapshots older than `BACKUP_PRUNE_AGE_DAYS` (35) than the
  retention keeps (`BACKUP_KEEP_WEEKLY` + `BACKUP_KEEP_MONTHLY` + 5).

### The backup machine (the owner's)

One small server for all farms, at another provider or data centre than any farm, in the EU/EEA, run by the owner.

1. **Its disk:** a volume of its own for `/srv/restic` (encrypted at rest where the provider offers it), sized for every
   farm's repository with a year's growth (a farm's repository: about its dumps and base backups of a month, plus the
   WAL: measure after the first month), an alert at 80 %.
2. **rest-server** (the release binary, its sha256 checked, as the backup image checks restic's), as a systemd service
   of a user of its own, `/etc/systemd/system/rest-server.service`:
   ```
   [Unit]
   Description=restic REST server (append-only, private repositories)
   After=network-online.target
   Wants=network-online.target

   [Service]
   User=rest-server
   Group=rest-server
   ExecStart=/usr/local/bin/rest-server --path /srv/restic --listen :8000 --append-only --private-repos \
     --htpasswd-file /srv/restic/.htpasswd --tls --tls-cert /etc/rest-server/server.crt \
     --tls-key /etc/rest-server/server.key --max-size <bytes for all farms>
   # re-reads .htpasswd (a farm's user added or removed) without dropping a backup under way
   ExecReload=/bin/kill -HUP $MAINPID
   Restart=on-failure
   NoNewPrivileges=yes
   ProtectSystem=strict
   ReadWritePaths=/srv/restic
   PrivateTmp=yes

   [Install]
   WantedBy=multi-user.target
   ```
   then `systemctl daemon-reload && systemctl enable --now rest-server`.
   `--private-repos`: the user `farm-a` reaches `/farm-a/...` only, so a farm's repository is
   `RESTIC_REPOSITORY=rest:https://<backup host>:8000/farm-a/main/` (the path starts with the farm's user name, which is
   the farm's `COMPOSE_PROJECT_NAME`). `--max-size` stops a runaway farm before it fills the disk.
   Its firewall lets in 8000 from the farms' servers' addresses only (and ssh from the owner's).
3. **TLS:** a public certificate (Let's Encrypt, then remove `RESTIC_CACERT` from the farms' `farm.env`), or one from the
   owner's own CA (`sh scripts/certs.sh proxy-internal <backup host>` on the owner's machine makes both): its CA
   certificate goes into each farm's `SECRETS_DIR/backup-ca.crt`, which compose hands to the backup, proof and restore services
   as `/run/secrets/backup_ca`, and `RESTIC_CACERT=/run/secrets/backup_ca` in `farm.env`.
4. **A farm's user:** on the backup machine, `htpasswd -B /srv/restic/.htpasswd farm-a` (bcrypt: rest-server refuses
   an `$apr1$` line; `htpasswd` is in the `apache2-utils` package; the `create_user` script does the same but ships only
   in rest-server's Docker image, not with the release binary), then
   `systemctl reload rest-server` (SIGHUP: the server reads `.htpasswd` again). The farm gets that user and password as
   `RESTIC_REST_USERNAME`/`RESTIC_REST_PASSWORD` in its `backup.env`; then `dc run --rm backup init` on the farm.
5. **Its own backup:** the repositories are encrypted (each farm's restic password, which the backup machine never holds
   but the owner's safe), so they can be copied anywhere: weekly, `rclone sync /srv/restic <a second, cold location>`
   (object storage with versioning), and its own monitoring (disk, the service, the certificate's expiry).
6. **The owner prunes, monthly**, on the backup machine itself, directly on the repository's folder (never through the
   append-only server), with the farm's repository password from the owner's safe:
   ```
   export RESTIC_REPOSITORY=/srv/restic/farm-a/main RESTIC_PASSWORD_FILE=<the farm's restic_password, from the safe>
   restic forget --host farm-a --tag balik --keep-hourly 48 --keep-daily 14 --keep-weekly 8 --keep-monthly 12 --prune
   restic check --read-data-subset=10%
   restic snapshots --host farm-a --latest 3          # the newest is minutes old
   ```
   and writes the date in the farm's record. Until it runs the repository only grows; after 35 days the farm's
   `prunecheck` turns its backup health red (the heartbeat alerts) until the prune has been done.
- **Not used, not tested:** S3 object lock (immutable versions for a period). If a provider's object lock is chosen
  instead, it must be tested before go-live (a delete with the farm's key must fail).

The go-live stack workflow dates 30 snapshots two months back (a month without the owner's prune): the farm's
`prunecheck` turns red; then it runs the owner's `forget --prune` and `check` from a second machine stand-in (the
restore project), checks the latest snapshot is still there and the `prunecheck` green again. The REST server itself
(append-only refusals, `--private-repos`, its TLS) is not part of the workflow: test it once on the backup machine with
a farm's user (a `restic forget` with that user must be refused) and write the result in the owner's record.

## Restore a dump (the usual restore)

Onto a new or rebuilt server, or into a throwaway server to test (do this at installation and then on schedule).

**On the farm's own server, in place of its database** (nothing newer than a dump is left; else "Restore to a moment"
keeps more): a new database numbers its WAL from the start again and cannot archive over the old one's, so nothing
would be backed up (`pg_stat_archiver`: `failed_count` grows, the backup turns unhealthy). Ship first
(`agent.sh ship`), then `dc down` and remove BOTH volumes, `docker volume rm <project>_pgdata <project>_wal-archive`;
the snapshots keep the old WAL. After step 6, at once, `agent.sh now`: the new database's first base backup, which the
loop would otherwise take only when the old one's 7 days are over.

1. Install the server as in [install.md](install.md) steps 1 to 5, with the same `COMPOSE_PROJECT_NAME`, or set
   `RESTORE_FROM_HOST_TAG` to the original's name. Before `make-secrets.sh` and `certs.sh` run, **put everything the owner's safe
   holds of this farm into `SECRETS_DIR`**: every row of the one table in [rotate-secrets.md](rotate-secrets.md), "What must also
   live off the server", that says yes. The two scripts keep what is there and make only what is missing, and say when it is one
   of these. Made anew, `restic_password` opens no backup; `django_audit_digest_key` ends the comparing of the activity log's
   private values with every one written before, for good; a new MQTT CA leaves every device refused, and its readings away,
   until somebody has visited it.
2. Start only the database (an empty farm database is made by its first start, with the roles):
   ```
   dc up -d db
   ```
3. Fetch the snapshot (`latest`, or an id from `agent.sh snapshots`) and pick the dump:
   ```
   dc --profile ops run --rm restore snapshots
   dc --profile ops run --rm restore fetch latest /backups/restore
   dc --profile ops run --rm --entrypoint sh restore -c 'ls -l /backups/restore/backups/dumps/'
   ```
4. Restore it (as the superuser: `timescaledb_pre_restore()`, `pg_restore`, `timescaledb_post_restore()`, `ANALYZE`; refused
   unless the database is empty; any error of `pg_restore` stops it, but the one row of TimescaleDB's own that the
   database's first start had already written), then compare every table's row count with the backup's:
   ```
   dc --profile ops run --rm restore restore-dump /backups/restore/backups/dumps/balik-<time>.dump
   dc --profile ops run --rm restore verify-counts /backups/restore/backups/dumps/balik-<time>.dump.counts
   ```
5. The uploaded files, owned by the web server's user (uid 10002):
   ```
   dc --profile ops run --rm -u root --entrypoint sh restore -c \
     'cp -a /backups/restore/media-ro/. /srv/media/ && chown -R 10002:10002 /srv/media'
   ```
   The proxy sends them and reads them as another user: the release (step 6) makes them readable and names any it cannot.
6. Start it: `dc up -d`. On **a throwaway server that tests the restore**, its `farm.env` first gets
   ```
   COMPOSE_FILE=compose.yml:restore-test.yml
   ```
   (and no `ALARM_DEADMAN_URL`), from step 1 on: every `dc` there then reads `deploy/restore-test.yml` too, which
   keeps the alarm worker out of the stack for good (a plain `dc up -d` leaves it out; one that names it starts a
   container that refuses at once, saying why) and empties the dead man. A copy's
   worker would ask the farm's dead man and keep it quiet while the farm's own worker is dead, and, once a transport is
   connected, tell the people on call of a copy's stale data ("The alarms were not checked from ... to ..."). The farm's
   own server, rebuilt, has no such line. The release step finds every migration applied (or applies the newer
   release's), and has every stored figure built again ("after a restore, the stored figures": step 4 left a mark for it). Then `sh scripts/check-roles.sh`, `dc run --rm manage python manage.py check --database default`
   (quiet: the alarms' two queues, alarms.W001 and W002, among the others), sign in, look at the newest records.

The counts are taken in the dump's own snapshot (`agent.sh dump`: one session holds a read-only transaction and exports
its snapshot, the counts and `pg_dump --snapshot` both read it), so they are the dump's rows exactly, however busy the
farm was meanwhile: any difference `verify-counts` prints is a loss, never noise.

## Restore to a moment (point in time)

When the dump is too old (a fault an hour ago, a deletion this morning): the newest base backup before the moment,
plus the archived WAL up to it.

1. Steps 1 to 3 above, with a snapshot taken **after** the moment (its WAL reaches past it).
2. A data folder replaying to the moment (UTC), in a volume of its own (it also sets `max_connections` to the farm's
   `DB_MAX_CONNECTIONS`: recovery refuses a server with fewer connections than the one the WAL came from):
   ```
   docker volume create farm-pitr
   dc --profile ops run --rm -u root -v farm-pitr:/pitr --entrypoint sh restore -c '
     sh /usr/local/lib/balik-backup/agent.sh prepare-pitr /backups/restore/backups/base/balik-<time> \
       /backups/restore/wal-archive /pitr/data "2026-11-23 09:55:00+00" && chown -R postgres:postgres /pitr/data'
   ```
3. Start a database server on it, with the restored WAL at the same path:
   ```
   docker run -d --name farm-pitr -e PGDATA=/var/lib/postgresql/data/data \
     -v farm-pitr:/var/lib/postgresql/data -v <project>_backups:/backups:ro balik-db:local
   docker logs -f farm-pitr      # "recovery stopping before ..." then "database system is ready to accept connections"
   ```
4. Check the data at that moment (`docker exec farm-pitr psql -U postgres -d balik ...`), then either take a dump of it
   (`pg_dump -Fc`) and restore that dump as above into the farm's empty database, or, for a whole server, stop the
   stack and make this data folder the `pgdata` volume's content.
5. Remove the helpers: `docker rm -f farm-pitr`, `docker volume rm farm-pitr`.

## Proved

`.github/workflows/go-live-stack.yml` does all of this on every run, with synthetic data: a backup taken while every
service runs and a writer adds readings, shipped to a repository folder, restored into a second installation with every
table's row count equal to the dump's and every migration applied, and a point-in-time restore that finds a row written
after the base backup (`deploy/ci/stack.sh`, steps `backup`, `restore`, `pitr`). The restore installation never starts
an alarm worker.
