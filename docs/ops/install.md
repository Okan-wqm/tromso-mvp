# Install on a fresh server

From an empty server to the sign-in page of one farm. Each farm gets its own server and goes through this once
([per-farm.md](per-farm.md) lists what differs per farm). Commands run as root on the server unless said otherwise;
`dc` is `docker compose --env-file farm.env`, run in the `deploy/` folder.

## 1. The server

- **Size:** 4 vCPU, 8 GB RAM, **200 GB SSD** is the starting point for one farm with two years of sensor readings
  (the disk budget: [backup-and-restore.md](backup-and-restore.md)). The database's memory and CPU limits are in `farm.env` (`DB_MEMORY`, `DB_CPUS`, ...).
- **System:** Ubuntu 24.04 LTS or Debian 12, unattended security upgrades on, the clock synchronised (chrony or
  systemd-timesyncd: sensor times and alarm times depend on it).
- **Docker:** Docker Engine 27 or later with the compose plugin 2.24 or later, from Docker's own repository. Docker's
  data on a disk with room (`/var/lib/docker`).
- **Firewall** (ufw or nftables), default deny inbound:
  - ssh (22) from the operators' addresses only, keys only, no password login, no root login;
  - 51820/udp for WireGuard ([access.md](access.md));
  - nothing else: the database, the web server and the plain MQTT listener are published nowhere.
- **Docker and the firewall:** a port Docker publishes is let in by Docker's own iptables rules, **before ufw sees
  it**: a ufw rule cannot close it. Exposure is therefore chosen where the port is published, in `farm.env`:
  `HTTPS_BIND`/`HTTP_BIND` (default `127.0.0.1`: nobody outside the server) and `MQTT_BIND_ADDRESS` (the WireGuard
  address). Set `HTTPS_BIND` to the WireGuard address for VPN access, and to `0.0.0.0` only for public access
  ([access.md](access.md), C), which the release refuses unless `PUBLIC_ACCESS_ACCEPTED=1` is there too. Rules that must hold whatever Docker does go in the `DOCKER-USER` chain.
- **No way out for the proxy and the broker.** Their networks (`front`, `mqtt-edge`) are not masqueraded
  (`deploy/compose.yml`), so a packet from them to the internet has no return path; the web server's mail, the
  backup and the alarm worker's dead man and notifications leave by `egress`. **No masquerade alone stops only the
  return path, not the sending:** their packets still leave the server with their private source address (seen in
  the go-live stack: DNS questions from both reached the uplink), so one-way exfiltration is stopped only by the provider's filtering. Two `DOCKER-USER` rules are what stops
  their egress; they are not optional. `deploy/scripts/docker-user-rules.sh` puts them in, with the subnets of
  `farm.env` (`EDGE_SUBNET`, `MQTT_EDGE_SUBNET`):
  ```
  iptables -C DOCKER-USER -s <subnet> ! -d <subnet> -m conntrack --ctstate NEW -j DROP \
    || iptables -I DOCKER-USER -s <subnet> ! -d <subnet> -m conntrack --ctstate NEW -j DROP     # front, then mqtt-edge
  ```
  The same script puts in a third rule, **how many connections one address may hold open to the proxy at once**
  (`PROXY_CONNECTIONS_PER_ADDRESS` in `farm.env`, 500 unless it says otherwise). nginx counts a connection for its own
  limits only once it has read the request's header; until then only the firewall can. The number: a browser here holds one
  connection whatever its tabs (HTTP/2), an old one or one behind a filter that speaks HTTP/1.1 six (seven for a moment),
  so 40 people with a console and a phone each hold 80, and 480 at the most, all behind the farm's one public address. The
  proxy holds about 4,000 on a server of four processors (1,024 each). Over the number a new connection is not answered; the
  browser tries again by itself and gets in when another has ended. A site with more people behind one address raises the
  number and runs the script again: the new rule takes the old one's place. On the VPN every person has an address of their
  own; behind Cloudflare's tunnel the connections come from the proxy's own network and are not counted (Cloudflare holds
  them). Tried between network namespaces with a real nginx: with one address holding every connection it could get, a farm
  of 480 at another lost most of them without the rule and none with it.

  Answers to connections coming in are not NEW, so the published ports keep working. `-C` before `-I`: a rule that is
  there is never put in twice, so the script runs at every Docker start. After step 3 (`farm.env` is filled in: the
  script refuses to guess its networks), as a unit that runs after Docker and again whenever Docker restarts:
  ```
  # /etc/systemd/system/balik-docker-user.service
  [Unit]
  Description=DOCKER-USER rules of the farm stack (docs/ops/install.md)
  After=docker.service
  Requires=docker.service
  PartOf=docker.service
  [Service]
  Type=oneshot
  RemainAfterExit=yes
  ExecStart=/bin/sh /opt/balik/deploy/scripts/docker-user-rules.sh /opt/balik/deploy/farm.env
  [Install]
  WantedBy=docker.service
  ```
  then `systemctl daemon-reload && systemctl enable --now balik-docker-user`, and
  `sh scripts/docker-user-rules.sh --check farm.env` names each rule, the limit below among them (it is in the reboot test, [upgrade.md](upgrade.md),
  and the [GO-LIVE-CHECKLIST.md](GO-LIVE-CHECKLIST.md)). Why not `iptables-persistent`: `netfilter-persistent save` stores
  the whole ruleset of that moment (`iptables-save`: ufw's chains, Docker's chains with that day's container addresses,
  and DOCKER-USER) in `/etc/iptables/rules.v4` and loads it at boot before ufw and Docker start, which then put their own
  chains in again over it; and installing it can remove ufw (Ubuntu may mark the two as conflicting: `apt-get -s install
  iptables-persistent` shows it first). The unit holds only
  the stack's rules and needs neither. A Docker restart keeps DOCKER-USER (Docker never flushes it); a reboot empties it,
  and the unit puts the rules back. The networks have no IPv6. Their names: the proxy and the broker
  ask Docker's resolver, which answers the stack's own names and sends the rest to `dns: [192.0.2.1]`, an address that
  answers nobody, from their own network: no outside name resolves for them. The go-live stack workflow runs the script
  twice (no duplicate; `--check` fails before and passes after), then probes every service's way out (TCP, UDP, IPv6 and
  outside names: only the web server and the backup agent have one) while it captures the runner's uplink: no packet
  from `front` or `mqtt-edge` leaves, and the rules' counters show the drops. A UDP way out counts when the DNS question
  is answered or, since some runners' networks never answer a public resolver, when that question (its own id) is
  seen leaving by the uplink; the probe is itself tested both ways (answer dropped: still a way out; question
  dropped: none).
- **Check from outside** after the start (another machine, not on the VPN):
  `nmap -Pn -p 22,80,443,1883,5432,8000,8080,8883 <public address>`: only 22 (from the operators' addresses) is
  open, and 80/443 only when public access was chosen.
- **Disk encryption** of the server's volumes where the hosting offers it (the database holds personal data).

## 2. The code

```
git clone <the repository's URL> /opt/balik                         # a read-only deploy key if the repository is private
cd /opt/balik
git checkout <release tag>                                          # never an unreleased branch
cd deploy
```

## 3. The farm's settings

```
cp farm.env.example farm.env
chmod 600 farm.env
```

Fill in every value (they are placeholders): the installation's name, `SITE_HOST`, `SECRETS_DIR` (outside the
checkout, e.g. `/etc/balik/<farm>/secrets`), the mail server, `MQTT_BIND_ADDRESS` (the server's WireGuard address),
`RESTIC_REPOSITORY` (the off-server backup target), the sizes. On a first installation set `DJANGO_HSTS_SECONDS=3600`
and raise it to `31536000` once https is confirmed (browsers remember it).

## 4. The secrets

```
export SECRETS_DIR=/etc/balik/<farm>/secrets
sh scripts/make-secrets.sh
```

It makes every password and key (random, never printed) and leaves four files for a person:

- `email_password`: the SMTP account's password (leave it empty and remove `EMAIL_HOST_PASSWORD_FILE` from `farm.env`
  when the mail server takes no sign-in);
- `backup.env`: the backup repository's access keys (a REST server: `RESTIC_REST_USERNAME`, `RESTIC_REST_PASSWORD`; S3:
  `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`);
- `backup-ca.crt`: the CA certificate of the backup server, when its certificate is the owner's own
  ([backup-and-restore.md](backup-and-restore.md)); left empty when it is a public one;
- `cloudflared.env`: only with Cloudflare Tunnel (`TUNNEL_TOKEN=`).

**Copy `restic_password` and `django_audit_digest_key` into the owner's password safe now.** Without the first no
backup can ever be read; without the second the activity log's private values can no longer be compared.

## 5. Certificates

- The console's certificate, `SECRETS_DIR/tls/fullchain.pem` and `privkey.pem`, one of ([access.md](access.md)):
  - Cloudflare Tunnel: a Cloudflare origin certificate for `SITE_HOST` (or `sh scripts/certs.sh proxy-internal
    <SITE_HOST>` with the tunnel's `caPool`);
  - public DNS without Cloudflare: Let's Encrypt with a DNS-01 challenge (certbot on the host, renewal hook copies the
    two files and runs `dc exec proxy nginx -s reload`);
  - VPN only: `sh scripts/certs.sh proxy-internal <SITE_HOST>` and install `proxy-ca/ca.crt` in the browsers.
- The MQTT broker:
  ```
  sh scripts/certs.sh mqtt-ca
  sh scripts/certs.sh mqtt-server <vpn address> <vpn host name>
  sh scripts/certs.sh mqtt-device <device user>        # one per device or gateway (MQTT_DEVICE_AUTH=clientcert)
  ```
  Move `SECRETS_DIR/mqtt-ca/ca.key` off the server once the devices have their certificates.

## 6. Build, then start

```
dc build                         # the first time 20-30 minutes (the chemistry core and the ingest are compiled)
dc run --rm backup init          # the backup repository, once
dc up -d
dc ps -a                         # every service "healthy"; release "exited (0)" (without -a it is not listed)
dc logs release                  # check --deploy, migrate, rights, static files: "release: done"
```

`release` stops the start when a production setting is unsafe or missing (it names the check, e.g. `core.E009`):
fix `farm.env` or the secret, then `dc up -d` again.

## 7. Check the installation

```
sh scripts/check-roles.sh                                     # every database role holds
dc exec backup sh /usr/local/lib/balik-backup/agent.sh now    # a dump, a base backup and a ship now
dc exec backup sh /usr/local/lib/balik-backup/agent.sh snapshots
dc exec proof sh /usr/local/lib/balik-backup/agent.sh proof   # that backup restored into a throwaway database, and counted
curl -sI https://<SITE_HOST>/accounts/login/                  # 200, Strict-Transport-Security, Content-Security-Policy
```

Over the VPN only, with the certificate of the farm's own CA (section 5), curl prints nothing until it is told to trust it:
add `--cacert <SECRETS_DIR>/proxy-ca/ca.crt`.

Then open `https://<SITE_HOST>` in a browser: the sign-in page.

## 8. Then

1. The first admin and the first invitations: [first-admin.md](first-admin.md).
2. Access for people and sensors: [access.md](access.md). The sensors' broker connection is made on the Sensors
   pages: host `mosquitto`, port `1883`, no TLS (inside the stack), user `ingest` (`MQTT_INGEST_USER`), secret file
   `mqtt_ingest`. Each device gets its own credential there; the broker's users and topics follow within a minute.
3. A restore test into a throwaway server ([backup-and-restore.md](backup-and-restore.md)) before real data arrives.
4. `sh scripts/go-live.sh`: what is still missing, in about a minute. It answers the points of the checklist that a command
   can answer and names the ones left for a person.
5. The [GO-LIVE-CHECKLIST.md](GO-LIVE-CHECKLIST.md), ticked and kept with the farm's record.
