# Operations: running a farm's server

The go-live package: everything needed to put the fish-farm console on a farm's own server, and to keep it there.
Each farm has **its own server, its own installation and its own database**; nothing is shared between farms.

| Runbook | When |
|---|---|
| [install.md](install.md) | A fresh server, from nothing to the sign-in page |
| [per-farm.md](per-farm.md) | What is different for every farm, and the record kept per farm |
| [first-admin.md](first-admin.md) | The first platform admin, the company's roles, the first invitations |
| [upgrade.md](upgrade.md) | A new release, with its migrations: one command to upgrade (`sh scripts/upgrade.sh to <release tag>`), one to go back |
| [backup-and-restore.md](backup-and-restore.md) | What is backed up, where, how long; restore a dump, restore to a moment |
| [rotate-secrets.md](rotate-secrets.md) | Every secret: where it lives, how it is changed |
| [monitoring.md](monitoring.md) | The outside heartbeat: services, backups, disk, certificates, sensors |
| [incident.md](incident.md) | Something is wrong: the checklist |
| [access.md](access.md) | How people reach the console (Cloudflare Zero Trust or VPN) and how sensors reach the broker |
| [database-roles.md](database-roles.md) | The four database roles and what each may do |
| [GO-LIVE-CHECKLIST.md](GO-LIVE-CHECKLIST.md) | Ticked by a person before a real deployment; `sh scripts/go-live.sh` says in a minute what is missing |

## The pieces

```
              browsers                                                  site sensors
                 |  https (Cloudflare Tunnel, VPN or public)                 |  MQTT over TLS, inside WireGuard
            +----v-----+                                               +-----v-----+
            |  proxy   | nginx: TLS, static files,                     | mosquitto | per-device user + certificate,
            |          | rate limits                                   |           | per-device topics (acl)
            +----+-----+                                               +-----+-----+
                 | http (compose network only)                               | plain MQTT (compose network only)
            +----v-----+   +------+   +--------+   +---------+         +-----v-----+
            |   web    |   | jobs |   | alarms |   | release |         |  ingest   | role sensors_ingest
            | gunicorn |   |      |   | worker |   | one-shot|         |  (Rust)   | (listen only)
            +----+-----+   +--+---+   +---+----+   +----+----+         +-----+-----+
                 | balik_app  | balik_app | balik_app   | balik_owner        |
            +----v------------v-----------v-------------v--------------------v-----+
            |  db: PostgreSQL 17 + TimescaleDB (internal network)                  |
            +----+-----------------------------------------------------------------+
                 | balik_backup: pg_dump, pg_basebackup, archived WAL
            +----v-----+
            |  backup  | restic: encrypted, off the server
            +----+-----+
                 | the repository, over the internet
            +----v-----+
            |  proof   | once a week the newest dump restored into a throwaway database, its rows counted
            +----------+
```

- The files: `deploy/` (compose stack, proxy, broker, database image, backup agent, scripts, templates), the web
  image is the `web` stage of `docker/testrunner.Dockerfile`, the production settings are `config/settings.py`'s
  production block (README, Starting a production server).
- The proof: `.github/workflows/go-live-stack.yml` builds and starts this stack on a throwaway runner and checks it
  from outside (`deploy/ci/stack.sh`): health, database roles, HTTPS and headers, the pages, the heartbeat red for
  real failures and green again, the alarm worker as the app role (stopped and started again), MQTT over TLS, a backup
  shipped and restored with every table's row count, the backup's own proof, what is missing before going live by
  name, a point-in-time restore. Run it before every release:
  `gh workflow run ci.yml --ref <branch> -f stack=true` (or `gh workflow run go-live-stack.yml` once that file is on
  `main`).
- The commands below run from the `deploy/` folder of the checkout on the server, with `--env-file farm.env`; for
  short, `dc` stands for `docker compose --env-file farm.env`.
