# Go-live checklist

Ticked by a person, for one farm, before the console is used with live fish. Copy it into the farm's record, tick
each line with the date and initials, and do not go live with a line open (write why if a line does not apply).

`sh scripts/go-live.sh` (in `deploy/`, as root, once the stack runs) reads this list and says in about a minute what is
missing: every point a command can answer is answered, and the others are named as left for a person (`look`). It only
asks; it changes nothing and pings no monitor.

Farm: ____________________  Server: ____________________  Release: ____________  Date: __________

## Owner decisions (once, for all farms)

- [ ] Hosting target chosen (provider, country, size) and recorded.
- [ ] Backup destination chosen (provider, country, another location than the server, object lock or append-only key).
- [ ] Access method chosen per farm: WireGuard for people and sensors (recommended), or Cloudflare Tunnel + Access
      with a second factor ([access.md](access.md)); for Cloudflare, the owner accepted that Cloudflare ends TLS.

## The release

- [ ] CI green on the release's commit (the whole suite).
- [ ] The go-live stack workflow green on the same commit (`gh workflow run ci.yml --ref <tag> -f stack=true`).
- [ ] The release's notes read: migrations that need the old code stopped, new settings.

## Server

- [ ] Size as planned; OS supported and patched; unattended security upgrades on; clock synchronised. The database runs on this host, in the stack (deploy/compose.yml `db`): a trial's cells are judged on the app's clock and a share's window and the booking guard on the database's, which are one clock only on one host (README, the seal's rule owners; H2-9 of REVIEW-2 of core-fixes-3).
      <!-- machine: updates; clock; person -->
- [ ] ssh: keys only, no root, no password login, from the operators' addresses only; who has access recorded.
      <!-- machine: ssh; person -->
- [ ] Firewall: only 22 (restricted) and 51820/udp; `HTTPS_BIND`/`HTTP_BIND` are 127.0.0.1 or the VPN address
      and `PUBLIC_ACCESS_ACCEPTED` is not set, unless public access was chosen on purpose (Docker publishes past ufw).
      <!-- machine: private; person -->
- [ ] Checked from outside with `nmap -Pn -p 22,80,443,1883,5432,8000,8080,8883 <public address>`: only 22, and
      80/443 only for public access.
- [ ] Disk encryption where the hosting offers it.
- [ ] Docker Engine and compose versions as in [install.md](install.md). <!-- machine: docker -->

## Settings and secrets

- [ ] `farm.env` filled in, no placeholder left (`grep -n '^[^#].*example' farm.env` shows nothing), mode 600.
      <!-- machine: settings -->
- [ ] `SECRETS_DIR` outside the checkout, folder 0700, made by `make-secrets.sh` on this server.
      <!-- machine: secrets -->
- [ ] `restic_password` and `django_audit_digest_key` in the owner's password safe (checked by opening them there).
- [ ] `DJANGO_HSTS_SECONDS` raised to `31536000` after https was confirmed. <!-- machine: hsts -->
- [ ] `email_password` and `backup.env` filled in; `cloudflared.env` only with Cloudflare, and then the heartbeat's
      `client address` line says "as the Cloudflare Tunnel passes it on" ([access.md](access.md), A).
      <!-- machine: files; heartbeat client address -->

## Running

- [ ] `dc ps -a`: every service healthy; `release` exited 0 with "release: done".
      <!-- machine: heartbeat service; heartbeat release -->
- [ ] The farm knows the harvest rule of this release (11-G4): a harvest for food inside a medicine withdrawal is refused;
      only a harvest whose fish are destroyed or sent to ensilage goes ahead, logged as critical. The facility a
      destruction or an ensilage goes to, when it goes to one, is entered under Slaughter facilities. A live delivery of held fish is still
      warned and ticked (the owner's decision 12): confirm that with the owner and the vet.
- [ ] `sh scripts/check-roles.sh`: "every role holds". <!-- machine: roles -->
- [ ] The records add up on this release, after any data was brought in: the six checks that the jobs run every day from now on
      (`dc exec jobs python manage.py check_stock`, `check_inventory`, `check_withdrawal --check`, `check_hr`, `check_reports`,
      `check_experiments`; what to do with what they name: [incident.md](incident.md), "A check of the records is red"). The
      release never rewrites history: every store operation written before it is read exactly as before (inventory 0004 places them in main's order:
      a day's moves, then its counts, in the order typed; their feeding before their counts), so `check_inventory`'s
      comparison of the old and the new reading (rows placed on the other side of a count, balances, variances,
      feeding beyond the book) lists nothing for them; anything it lists is a fault to report, not a correction to
      make. Entries made after the release on a day with such a count say on which side of it they happened, asked
      in their dialog. An item whose old shortfall is past the correction window no longer stops later writes (only
      a write that makes a shortfall, or deepens one, is refused), so it is noted in the farm's record rather than
      repaired. The owner's decision on entries back-dated after a count (Q-S7) is recorded in the farm's record.
      <!-- machine: records -->
- [ ] Where experiments were brought in: `dc run --rm manage python manage.py experiments_sealing_preflight --announcement` read
      with the owner before their people sign in. Experiments are confidential from the first day: it says which have no lead
      (nobody can share them; [incident.md](incident.md), What only a command does), which hold a whole system without booking it,
      whose approval has ended, who still has a share with an account switched off, and how many entries of the activity log name
      a confidential tank; each is put right on the experiment's page. Its last paragraph is the message to send the people.
- [ ] `curl -sI https://<SITE_HOST>/accounts/login/`: 200, `Strict-Transport-Security`, `Content-Security-Policy`.
      <!-- machine: page -->
- [ ] `http://<SITE_HOST>/` answers 301 to https (or is closed, with Cloudflare). <!-- machine: redirect -->
- [ ] The certificate's name and expiry checked; its renewal set up (Let's Encrypt) or its date in the record.
      <!-- machine: heartbeat certificate; person -->

## People

- [ ] The platform admin made for a named person (at most two) ([first-admin.md](first-admin.md)).
      <!-- machine: admins; person -->
- [ ] Before the first real account: no username is an e-mail address (REVIEW-12b M1, 12b-G1). `dc exec jobs python
      manage.py check --database default` names no core.W007; each account it counts is renamed in Company ›
      Administration › Users first (every record a person saves keeps their username in the activity log for good:
      [docs/erasure.md](../erasure.md)). The Users form and `createsuperuser` refuse "@" from this release on.
      <!-- machine: database -->
- [ ] An invitation and a password reset tested end to end; both mails arrived, not in spam (SPF/DKIM).
- [ ] Roles made; every user invited with their own account; no shared account.
- [ ] Access: the Cloudflare Access policy (staff, guests) or the VPN peers set, each person tested.
- [ ] Sign-in rate limit seen working (429 after repeated tries).
- [ ] The session times confirmed with the owner and set in `farm.env` (README, Security in the pages,
      How long a session lasts): `SESSION_IDLE_MINUTES` (default 480: a session ends 8 hours after its last use, a
      shift) and `SESSION_MAX_DAYS` (default 14: and in any case 14 days after its sign-in; a monitoring wall stays up
      until then and is signed in again). A server refuses to start on an idle time under 5 minutes or longer than the
      maximum, or a maximum past 90 days (`core.E010`). Seen working: a page left open over its idle time goes to the
      sign-in page.
- [ ] Every monitoring wall signed in with an account of its own that may only read (a wall's polls keep the wall up,
      never the person: leaving the wall after 8 hours without use asks for the sign-in, REVIEW-1 M2), and a person named
      who signs the walls in again every `SESSION_MAX_DAYS`.
- [ ] Told to everyone before the release: each person signs in once after it (a session from before the session
      rules is ended, REVIEW-1 L7).

## Sensors

- [ ] WireGuard up between the server and each site gateway; the broker reachable on the VPN address only.
      <!-- machine: address MQTT_BIND_ADDRESS; person -->
- [ ] The MQTT CA made for this farm; the CA key moved off the server. <!-- machine: cakey; person -->
- [ ] Each device: its own Credential and (clientcert) its own certificate; a device tested publishing; a device
      without its certificate refused.
- [ ] The broker connection on the Sensors pages (host `mosquitto`, port 1883, user `ingest`, secret `mqtt_ingest`);
      readings arriving for every channel; no dead letters piling up.
      <!-- machine: heartbeat sensors silence; person -->
- [ ] `dc exec jobs python manage.py sensors_storage --check` prints "ok": no job deletes sensor data by age, the
      readings and every rollup compressed per channel. <!-- machine: heartbeat sensors storage -->
- [ ] **Pilot week 1** (seven whole days after the first readings): `dc exec jobs python manage.py sensors_storage
      --days 7` (it only reads) saved into the farm's record: the stored rows per channel and day, each channel's mean,
      the bytes on disk and a row. From them, in the record: the rows a day of the whole farm, the readings' bytes a
      row, the growth a day, and the days until the disk reaches 80 % (README, Sensors, Storage). Every channel storing
      far more than its heartbeat says (one storing `every value` at 1 Hz keeps 86,400 rows a day) is named there, for
      the owner's decision on the channels that store every value.

## Alarms

- [ ] The alarm worker running: `dc ps` shows `alarms` healthy, `dc exec alarms python manage.py alarm_worker_health`
      says ok, the Alarms page shows its last pass seconds ago and no "NOT being checked" notice.
      <!-- machine: heartbeat alarms worker; person -->
- [ ] **Go-live gate (the owner, 2026-12-28): the console does not go into the field without the mobile app.** Alarms
      reach people through the app's push and nothing else (no e-mail, README, F-091). The worker raises the alarms on
      the pages, but no transport is connected yet (`ALARM_TRANSPORTS`), so the console tells nobody: the Alarms page
      and the "No notification channel is connected" alarm say so. Until the app is there, an installation is for
      trying out and training, never what a farm with live fish relies on. This line is ticked when the app is in use
      and the next line holds. <!-- machine: channels; person -->
- [ ] A transport connected and a test alarm's notification reaching each person on call, at each escalation level.
- [ ] The dead-man check reaching people by a path that does not depend on the proxy or Cloudflare:
      `ALARM_DEADMAN_URL` in `farm.env` (the https address of a service off this server that calls on-call when the
      asks stop), applied (`dc up -d alarms`); `HEARTBEAT_REQUIRE_DEADMAN=1` in `farm.env`, so the heartbeat fails
      should it ever be unset again; tested: `dc stop alarms`, the call comes within the service's grace;
      `dc up -d alarms`. <!-- machine: heartbeat alarms dead man; required HEARTBEAT_REQUIRE_DEADMAN; person -->
- [ ] The site's local hard-wired alarms tested independently of the console.

## Monitoring

- [ ] An outside monitor (not on this server, not behind its Cloudflare) holds a heartbeat check for this farm, period
      5 minutes, grace 10, alerting two people by two channels ([monitoring.md](monitoring.md)).
- [ ] `HEARTBEAT_URL` and `HEARTBEAT_FAIL_URL` in `farm.env`; the systemd timer enabled; `sh scripts/heartbeat.sh`
      prints every check ok, and the monitor shows the ping.
      <!-- machine: set HEARTBEAT_URL HEARTBEAT_FAIL_URL; unit balik-heartbeat.timer; heartbeat rest; person -->
- [ ] The kept loss's own check: a second check on the same monitor (for the pilot, healthchecks.io: `<farm> kept
      loss`), its `HEARTBEAT_KEPT_LOSS_URL` and `HEARTBEAT_KEPT_LOSS_FAIL_URL` both in `farm.env` (with only one, or none,
      an unacknowledged loss holds the main check down and hides every later failure). `sh scripts/heartbeat.sh` says
      `ok    kept loss check: set (...)`, pings it, and the monitor shows that ping ([monitoring.md](monitoring.md), the
      monitors that work: UptimeRobot's heartbeat has no failure address and cannot be this check). Its failure address
      tested once by hand, as the heartbeat asks it: healthchecks.io
      `curl -fsS --data-binary 'go-live test of the failure address' "<HEARTBEAT_KEPT_LOSS_FAIL_URL>"`; Uptime Kuma
      `curl -fsS "<HEARTBEAT_KEPT_LOSS_FAIL_URL>"` (a GET: Kuma 1.23 takes nothing else on `/api/push`). The check goes
      down and alerts its people, and the next heartbeat run brings it up. Then
      `HEARTBEAT_REQUIRE_KEPT_LOSS_CHECK=1` in `farm.env`, so the heartbeat fails should the check ever be unset again.
      <!-- machine: heartbeat kept loss check; required HEARTBEAT_REQUIRE_KEPT_LOSS_CHECK; person -->
- [ ] The too-old readings' own check (recommended): a third check (`<farm> too old`), `HEARTBEAT_TOO_OLD_URL` and
      `HEARTBEAT_TOO_OLD_FAIL_URL` in `farm.env`, `too old check: set` said, its failure address tested as above.
      <!-- machine: heartbeat too old check; person -->
- [ ] Repeated notifications while a check is down, on every check (healthchecks.io: Settings, Email Reports, hourly
      reminders; Uptime Kuma: resend while down): a failure held on the main check hides every later one
      ([monitoring.md](monitoring.md), a failure held on the main check).
- [ ] Tested: stop one service (`dc stop jobs`), the monitor alerts within 15 minutes; start it again. The same with
      `dc stop alarms`: the alert's lines name the alarm worker.

## Backups

- [ ] The repository initialised; `agent.sh now` ran; `agent.sh snapshots` shows it; `backup` healthy.
      <!-- machine: heartbeat backup: -->
- [ ] The backup proves itself: `dc exec proof sh /usr/local/lib/balik-backup/agent.sh proof` ran once, and the heartbeat's
      `backup proof` line says the dump "was restored and held every row". <!-- machine: heartbeat backup proof -->
- [ ] A **restore test** done into a throwaway server from the repository (not from the server's disk): row counts
      equal, the console opens on it ([backup-and-restore.md](backup-and-restore.md)); started without the alarm
      worker and with no dead man (its `farm.env` has `COMPOSE_FILE=compose.yml:restore-test.yml`); date and
      result recorded.
- [ ] Retention as decided (`BACKUP_KEEP_*`); the repository's storage alarms (quota) set at the provider.

## The farm's rules

- [ ] Each handling rule's minimum and maximum fast confirmed with the farm's vet (Setup › Reference data › Handling
      rules). The starting rules' maxima are their minimum and 24 h (migration farm 0064) until the vet says otherwise.
- [ ] The minimum withdrawal without one in the product text confirmed with the farm's vet (Company › Administration ›
      Platform settings; 500 degree-days, restkontrollforskriften § 9b), and each withdrawal row of the medicines saying
      where it is from, the product text or the vet (Setup › Reference data › Medicines lists those that do not say).

## Records and people on call

- [ ] The off-server secret inventory in the owner's safe, each entry opened once to check it
      ([rotate-secrets.md](rotate-secrets.md)); the break-glass items prepared and sealed ([incident.md](incident.md)).
- [ ] The reboot test passed: WireGuard, every service, the heartbeat and the DOCKER-USER rules
      (`sh scripts/docker-user-rules.sh --check farm.env`) back by themselves ([upgrade.md](upgrade.md)).
- [ ] `balik-docker-user` enabled (`systemctl is-enabled balik-docker-user`), and `iptables -S DOCKER-USER` shows each
      of the three rules once ([install.md](install.md)); `PROXY_CONNECTIONS_PER_ADDRESS` fits the people behind the
      site's one public address (500 is 40 people at their worst).
      <!-- machine: unit balik-docker-user; firewall; person -->
- [ ] The MQTT certificates' end dates in the farm's record, with a reminder a month before.

- [ ] The farm's record complete ([per-farm.md](per-farm.md)).
- [ ] Who is called when the console is down, day and night; the [incident.md](incident.md) checklist printed on site.
- [ ] The data-protection officer named; the processing record covers this server and the backup location.

Signed: ____________________  Date: __________
