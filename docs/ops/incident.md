# Incident checklist

For anything that threatens the fish, the farm's data or the server: the console down, wrong or missing water
values, alarms not arriving, a suspected break-in, a lost laptop with access, a backup that stopped. Work down the
list; write every step with its time in the farm's record as you go. `dc` is `docker compose --env-file farm.env` in
`deploy/`.

## 0. The fish first

- [ ] If water values or alarms may be wrong or missing, tell the farm **now**: the site watches the tanks by hand and
      relies on the local, hard-wired alarms until the console is confirmed right again. The console never shows a
      stale value as current (it says "no recent data"), but a person must know the console is in doubt.

## Break glass (prepared at installation, used only when the normal way is gone)

When ssh, the VPN or the platform admin's own account cannot be used (a lost key, the only admin away, a
forgotten password), these are the way in. They are made at installation and kept sealed in the owner's safe, apart from the
daily credentials:

- an **ssh key** for the server, of its own (`ssh-keygen -t ed25519`), its public half in root's `authorized_keys`
  with a comment naming it the break-glass key; the provider's out-of-band console login as the second way;
- a **WireGuard peer** of its own (a configuration file), not on any daily device;
- the server's `postgres_password` and the repository's `restic_password` (they are in the inventory anyway,
  [rotate-secrets.md](rotate-secrets.md));
- for the console: no standing account. A new platform admin is made when needed:
  `dc run --rm manage python manage.py createsuperuser`.

**Using it:** two people agree (the owner and the person on call), the opening is written in the farm's record with
the time and the reason, and afterwards every item used is replaced (a new key, a new peer, the passwords rotated)
and the temporary admin deactivated. A break-glass key found in daily use is an incident.

## 1. What is happening

- [ ] `dc ps`: which service is not healthy? `dc logs --since 1h <service>`.
- [ ] The proxy's access log (`dc logs proxy`): errors (5xx), refused sign-ins (429), unusual addresses.
      An address stands there without its query (`?...`), so no log holds what a person searched for. After `web=` comes the
      web server's own status and seconds: `502` it was not there, `504` it did not answer in time, `-` the proxy answered.
      A library file with `403` or `404` before a `web=200` is one the proxy cannot read, or that is gone from the uploads
      ([upgrade.md](upgrade.md) has the check).
- [ ] The web server's log (`dc logs web`): `ERROR`, `django.security` lines (a refused host, a bad signature).
- [ ] The database: `dc exec db pg_isready`; disk space `df -h`; `docker system df` (never prune).
- [ ] Sensors: the ingest's health (`dc exec ingest` has no shell: `docker inspect --format '{{json .State.Health}}'
      <project>-ingest-1`), the Sensors overview page, dead letters. Its log says more with `INGEST_LOG=debug` in
      farm.env and `dc up -d ingest` (not while kept messages wait to be written, below).
- [ ] Messages lost while only the ingest held them (the heartbeat's `kept loss:` line, or its own monitor check, and the Sensors overview's tile): its log
      names each loss and when (`dc logs ingest | grep kept_lost`). Note the gap in the readings for the farm's record,
      then acknowledge the total (the tile's page, Connections: Edit, or `dc run --rm manage python manage.py
      ack_kept_loss --by <user>`): the heartbeat's kept-loss check (or, without one, the heartbeat) fails until then,
      and again when more are lost. Never restart the ingest while the heartbeat's `kept waiting:` line says kept
      messages wait to be written, or says its status unknown: those messages are their only copy. To stop it for an
      upgrade, wait until the line says `no kept message waiting to be written` (the ingest reporting), or `no status
      from the ingest for N min, none waiting at its last` (no connection reports, said only while the ingest is
      healthy: nothing it kept waits). When it says the ingest `has not reported for N min (M waited then)`, M 0 or
      more (an hour on, the "status unknown, do not stop or restart" warning gives way to it), the ingest is down or
      hangs: they are lost if it was stopped or died (its next start counts them), written only if a hung one
      recovers. Its health (above) and `dc logs ingest` say which; a stopped one is started (`dc up -d ingest`), a hung
      one that does not recover is restarted (`dc restart ingest`), and its start counts what it kept as lost (the
      `kept loss:` line then, to be acknowledged as above).
- [ ] Backups: `dc exec backup sh /usr/local/lib/balik-backup/agent.sh health`, `... snapshots`.
- [ ] The activity log (Company › Administration › Activity log): who did what, since when.

## A check of the records is red

Once a day the jobs read everything the farm wrote, part by part, and compare it with itself ([monitoring.md](monitoring.md), "The
daily checks of the records"). A red one is about records, not about the server. `dc logs jobs | grep -B 20 'ERROR: check_'` has
what it found, or run it now, `dc exec jobs python manage.py <check>`: it only reads, and names each record. "Timed out" or
"killed" in the heartbeat's line is the server's: it did not finish, and says nothing of the records.

| Check | What it names | Who puts it right, and where |
|---|---|---|
| `check_stock` | numbers of fish that do not follow from what was recorded, a feeding or a treatment in a unit without fish | the production manager, on the batch's page: the wrong record voided and recorded again |
| `check_inventory` | the store's receipts, use and counts that do not follow from each other | whoever keeps the store, in the store: the wrong record voided, or a count |
| `check_withdrawal --check` | fish that left for food, or may have, inside a medicine withdrawal, and nobody was asked when it came to that (a probe's day closed late, a release that counts otherwise) | the vet and the responsible manager **at once**: where the fish went, whether the buyer and the authority are told. Then, below |
| `check_hr` | people, contracts, leave and attendance that do not agree | the HR manager, under Company › HR |
| `check_reports` | a filed report that is no longer what was filed, or a correction that fits no report | whoever files the reports, with the copy that was sent in. A filed content that does not match its own key was changed past the program: look for a break-in (2, below) |
| `check_experiments` | a started experiment that does not agree with its design | its lead, on the experiment's page |

A record no page can put right is a fault of the program: report it with the line. When it is put right, `dc restart jobs` runs every
check again at once; else it is green after the next day's run.

**Fish that left inside a withdrawal** stand as a case on the harvest, on both overviews and in the Control centre until a person who
may change treatments has written who was told (the slaughterhouse or the receiver, the vet, Mattilsynet), when, and what became of the
fish: Production units › Stock records › Found inside a withdrawal › What was done. The check opens the case itself; its own red line is
answered by a named person too. The command shows each and asks;
run again with the `--acknowledge` it prints, it stores the answer as the pages do and logs it as critical on the harvest. It changes
no withdrawal:

```
dc run --rm manage python manage.py withdrawal_acknowledge --by <user> --reason "<what was decided, and by whom>"
```

## A withdrawal kept longer, or counted from a wrong probe day

Both are done on a page, with a reason, and the page asks the withdrawal question before anything is saved:

- **A floor lifted.** A withdrawal kept from ending earlier than it was shown to ("Held to ... by a floor") ends by itself on its day.
  Before that day whoever may edit treatments may lift it, when the earlier end is known to be the right one (the vet says so):
  Operations › Treatments, Show "Held by a floor", "Lift the floor of ...".
- **A closed probe day corrected.** A day of a temperature probe that is over does not change by itself. When the probe turns out to
  have hung somewhere else, that day counts wrongly in the medicine withdrawals: first put the device's place or the channel's range
  right on its page, then Operations › Water chemistry › Temperature days, "Work out again" on that day. It is worked out from the
  readings as they are stored, and a new calibration does not change them: a probe that **read wrong** is first taken out of the
  water on its page, since the moment it began to. Its days from then on, worked out again, are voided and not replaced: they count by
  the water samples of those days, or by the species' assumed temperature.

The same from the server when the pages cannot be reached: `dc run --rm manage python manage.py withdrawal_floors list`, then `...
withdrawal_floors lift --id <number> --by <user> --reason "..."`; and `... probe_days list --units <unit>`, then `... probe_days
correct --id <number> --by <user> --reason "..."`.

## What only a command does

- **Probe days from before the program closed them.** `dc run --rm manage python manage.py probe_days backfill` works out the past days
  of the units and the period it is given, many at once, and asks the withdrawal question first.
- **An experiment nobody leads.** Its lead left, or their time on it ended: nobody can share it or change who reads it. The platform
  admin takes it over, with a reason that stands in its log, and names a new lead on its team page afterwards: `dc run --rm manage
  python manage.py experiments_take_lead <number, e.g. E-2026-001> --as <the platform admin> --reason "..."`. Refused while it has a
  lead, and for anybody else.

## 2. Contain (a suspected break-in or a leaked secret)

- [ ] Cut access at the edge: disable the Cloudflare Access application or the person's access (or stop
      `cloudflared`), or remove the VPN peer. On a public server: `dc stop proxy`.
- [ ] Deactivate the affected accounts (Users). A platform admin account: deactivate it from another admin, or with
      `dc run --rm manage python manage.py shell` (`User.objects.filter(username=...).update(is_active=False)`).
- [ ] Sign everyone out: rotate `django_secret_key` ([rotate-secrets.md](rotate-secrets.md)).
- [ ] Rotate every secret the attacker may have read (server access: all of `SECRETS_DIR`; a device: its credential
      and certificate). The digest key and the backup password only if they may have left the server.
- [ ] The web server was broken into: put the database role it signs in as right again
      ([database-roles.md](database-roles.md), After a break-in).
- [ ] Keep the evidence before changing more: `dc logs --since 72h > /root/incident-<date>.log` (copy it off the
      server), the activity log (Administration › Database › `audit_log` › Export CSV: at most 50,000 rows, and without what
      changed, so keep the newest dump too), the list of accounts and their last sign-in (Users).
- [ ] Do not restore over the evidence: restore into a new server if the data must be checked.

## 3. Recover

- [ ] A service down: `dc up -d <service>`; a release gone wrong: `sh scripts/upgrade.sh state` says
      where it stopped, `sh scripts/upgrade.sh back` goes to the release before ([upgrade.md](upgrade.md), "When it fails").
- [ ] Data damaged or deleted: restore into a **new** installation first, compare, then decide
      ([backup-and-restore.md](backup-and-restore.md); to a moment before the damage: "Restore to a moment").
- [ ] The server lost: a new server ([install.md](install.md)), the secrets from the owner's safe, restore.
- [ ] After any restore: `sh scripts/check-roles.sh`, `check --database default`, the newest records checked against
      the farm's paper or the devices' own logs; sensor readings are re-sent by devices that queue (QoS 1).

## 4. Tell

- [ ] The farm's contact and the owner, from the first step.
- [ ] Personal data involved (accounts, the HR area, contact details): the data-protection officer **at once**. Under
      the GDPR (Art. 33) a breach is reported to the supervisory authority (in Norway Datatilsynet) within 72 hours of
      becoming aware of it, unless it is unlikely to result in a risk; the people affected are told when the risk is
      high (Art. 34). The DPO decides; the record of what happened and when is the evidence.
- [ ] Regulatory reports affected (e.g. a filing based on wrong numbers): the farm decides on a correction (Reports).

## 5. Afterwards

- [ ] What failed, why, what changes (a check, an alarm, a runbook line); the change made and tested.
- [ ] The incident, its timeline and its end in the farm's record.
