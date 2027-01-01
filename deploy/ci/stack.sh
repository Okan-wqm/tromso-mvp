#!/usr/bin/env bash
# The production stack's proof (.github/workflows/go-live-stack.yml): deploy/compose.yml built and started as a farm's
# server would run it, on a throwaway GitHub runner, with throwaway secrets made here and synthetic data only. Never on
# a farm's server, never with farm data. One step per argument, in this order:
#
#   prepare  throwaway secrets (scripts/make-secrets.sh), the certificates (scripts/certs.sh), the settings file, the
#            host name farm.ci.invalid on 127.0.0.1
#   up       the restic repository made, the stack started; every service healthy (the release step ran to its end)
#   roles    scripts/check-roles.sh: the app role refused DDL and TRUNCATE, the ingest and backup roles their bounds
#   data     synthetic data: the first admin (createsuperuser); a development tool (seed_hr_demo) refused; the database
#            marked as the stack's and the HR demonstration company written by the stack's seeder (seed_stack_proof,
#            the app role, DEBUG off), with a temperature probe bound to a loop; 60 days of its readings written as the
#            ingest role, the old chunks compressed
#   catchup  the jobs stopped for 60 days, as the closing of probe days sees it: the days since closed by one run of
#            close_probe_days, a day per transaction, timed (the number deploy/web/jobs.sh's time limit rests on); its
#            days and baseline written and all removed
#   smoke    deploy/ci/smoke.py: HTTPS, redirects, headers, hashed static files and their cache, the sign-in, every page
#            reachable from the home page answered without a server error, the sign-in rate limit, uploads never finished,
#            no searched word in the proxy's log, a library file whole and in part, the uploads' own address refused
#   heartbeat  scripts/heartbeat.sh green; then red and green again, each for its own real failure: a WAL segment that
#            cannot be archived; a job of the jobs' loop failing (named, then the container unhealthy); a TimescaleDB job
#            that failed, one late with the scheduler stopped, and one running past the late limit (green while it runs
#            within it); a catch-up of the probe days under way for 7 hours (red, by name) and one just begun (green);
#            the ingest's kept and lost messages read from its /healthz
#   alarms   the alarm worker: healthy, as the app role, holding its lock; the stack's own state evaluated (the alarm
#            system's critical alarms of a farm with no channel and no recipient rule open); no dead man said, and red
#            once required; stopped, the heartbeat red; started again after its stale_after, it raises the alarm that
#            names the stretch nobody checked
#   mqtt     the broker's TLS listener: refused without a client certificate, refused with a certificate and a wrong
#            password, accepted with a certificate and the right one
#   backup   a dump whose tables stay locked gives up within its wait and leaves no holder behind; a dump, a base
#            backup and a ship now while a writer adds readings and every service runs (the dump's row counts are its
#            own snapshot's, which the restore compares); then a marker row, its WAL archived and shipped (for the PITR
#            step); that snapshot restored and counted by the service proof, which refuses without room and is red for a
#            row that is missing, each said by the heartbeat; then scripts/go-live.sh: every point of the checklist
#            answered or left for a person, and what this stack lacks (no farm: no monitor, no channel) named, no more
#   restore  a second, empty installation (project farm-restore): the latest snapshot fetched from the repository,
#            the dump restored, every table's row count equal to the backup's, the application's migrations all applied,
#            the stack's mark not carried (its seeder refused there); its alarm worker, named to `run` or to `up -d`,
#            refuses, and is not started again
#   pitr     the base backup and the archived WAL of that snapshot replayed into a third server: the marker row is there
#   network  who reaches whom, outside names, the way out of every service, and no packet out of the proxy's and the
#            broker's networks (a capture on the runner's uplink)
#   rotate   the app role's password rotated, the services signing in as it (web, jobs, alarms) healthy with the new one;
#            then scripts/upgrade.sh on this running stack (`upgrade` below): to a release whose second migration fails
#            (stopped, told as half done, by the heartbeat too), forward to a corrected one, and back to the release before,
#            which is a restore to the moment of the stop: nothing done until that moment is typed, then a row from
#            before it is there, one from after it and the release's table are gone, and what it replaced is kept
#   tsmove, tsback, tshalf, tsearly   the TimescaleDB move of docs/ops/upgrade.md on the project's real schema (below)
#   logs     every service's last lines (on a failure)
#   down     everything removed: containers, volumes, networks (both projects and the PITR server)
set -euo pipefail
cd "$(dirname "$0")/../.."
T=${RUNNER_TEMP:?RUNNER_TEMP: this runs on a CI runner only}
ENV_FILE=$T/ci.env
export SECRETS_DIR=$T/secrets OFFSITE_DIR=$T/offsite
HOST=farm.ci.invalid
ROOT=$PWD
DC=(docker compose --env-file "$ENV_FILE" -f "$ROOT/deploy/compose.yml" -f "$ROOT/deploy/ci/compose.ci.yml")
RC=(env EDGE_SUBNET=172.31.251.0/24 WEB_FRONT_ADDRESS=172.31.251.10 MQTT_EDGE_SUBNET=172.31.253.0/24 docker compose -p farm-restore --env-file "$ENV_FILE" -f "$ROOT/deploy/compose.yml"
    -f "$ROOT/deploy/ci/compose.ci.yml" -f "$ROOT/deploy/restore-test.yml" --profile ops)
SERVICES=(db web jobs alarms proxy mosquitto ingest backup proof)
ADMIN_PASSWORD_FILE=$T/admin_password

say() { echo "== $*"; }
psql_as() {  # psql_as ROLE SECRET SQL: in the database container, as ROLE with its own password
  "${DC[@]}" exec -T -e ROLE="$1" -e SECRET="$2" -e SQL="$3" db sh -c \
    'PGPASSWORD=$(head -n 1 "/run/secrets/$SECRET") psql -X -h db -U "$ROLE" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -At -c "$SQL"'
}
refused() {  # refused REASON COMMAND...: COMMAND must fail and say REASON; its output is printed as expected, not a failure
  local reason=$1 out
  shift
  if out=$("$@" 2>&1); then echo "$out"; echo "FAIL: it ran; expected a refusal saying: $reason"; exit 1; fi
  case "$out" in
    *"$reason"*) echo "$out" | grep -v '^$' | tail -n 3 | sed 's/^/expected: /'; echo "ok    refused: $reason" ;;
    *) echo "$out"; echo "FAIL: it failed, but not with a refusal saying: $reason"; exit 1 ;;
  esac
}
health() { docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$1" 2>/dev/null || echo missing; }

prepare() {
  say "settings"
  cat > "$ENV_FILE" <<EOF
COMPOSE_PROJECT_NAME=farm-ci
SITE_HOST=$HOST
SECRETS_DIR=$SECRETS_DIR
OFFSITE_DIR=$OFFSITE_DIR
DB_NAME=balik
WEB_IMAGE=balik-web:ci
DB_IMAGE=balik-db:ci
BACKUP_IMAGE=balik-backup:ci
INGEST_IMAGE=balik-ingest:ci
EMAIL_HOST=smtp.ci.invalid
DEFAULT_FROM_EMAIL=console@farm.ci.invalid
DJANGO_HSTS_SECONDS=3600
HTTPS_BIND=127.0.0.1
HTTP_BIND=127.0.0.1
MQTT_BIND_ADDRESS=127.0.0.1
RESTIC_REPOSITORY=/offsite/repo
RESTORE_FROM_HOST_TAG=farm-ci
BACKUP_SHIP_MINUTES=600
BACKUP_PROOF_HOUR=$(( (10#$(date -u +%H) + 12) % 24 ))
DB_MEMORY=2g
DB_SHARED_BUFFERS=256MB
WEB_MEMORY=1g
GUNICORN_WORKERS=2
EOF
  mkdir -p "$OFFSITE_DIR"
  chmod 0777 "$OFFSITE_DIR"            # the backup agent writes it as postgres (uid 70)
  say "throwaway secrets and certificates"
  sh deploy/scripts/make-secrets.sh
  sh deploy/scripts/certs.sh proxy-internal "$HOST"
  sh deploy/scripts/certs.sh mqtt-ca
  sh deploy/scripts/certs.sh mqtt-server localhost 127.0.0.1
  sh deploy/scripts/certs.sh mqtt-device sensor-ci
  openssl rand -hex 16 > "$ADMIN_PASSWORD_FILE"
  echo "127.0.0.1 $HOST" | sudo tee -a /etc/hosts > /dev/null
}

up() {
  say "the backup repository (restic init)"
  "${DC[@]}" run --rm -T backup init
  say "start"
  "${DC[@]}" up -d
  say "wait for every service to be healthy (10 minutes at most)"
  for _ in $(seq 1 120); do
    states=""
    all=1
    for service in "${SERVICES[@]}"; do
      state=$(health "farm-ci-$service-1")
      states="$states $service=$state"
      [ "$state" = healthy ] || all=0
    done
    if [ "$all" = 1 ]; then echo "$states"; break; fi
    sleep 5
  done
  echo "$states"
  [ "$all" = 1 ] || { "${DC[@]}" ps -a; exit 1; }
  release=$(docker inspect -f '{{.State.ExitCode}}' farm-ci-release-1)
  [ "$release" = 0 ] || { echo "the release step ended with $release"; exit 1; }
  "${DC[@]}" logs release | tail -n 8
}

roles() {
  COMPOSE="${DC[*]}" sh deploy/scripts/check-roles.sh
  # What people typed is in the program's statements: none of it may be in the server's log (deploy/compose.yml, `db`).
  say "a refused and a slow statement: the error is in the database's log, no value of either is; the slow one is counted"
  psql_as balik_app db_app_password "INSERT INTO django_session (session_key, session_data) VALUES ('stack-canary', 'stack-canary')" \
    > /dev/null 2>&1 && { echo "FAIL: a session without its date was taken"; exit 1; }
  psql_as balik_app db_app_password "SELECT pg_sleep(2.5) FROM (SELECT 'stack-canary') AS said" > /dev/null
  "${DC[@]}" logs db 2>&1 | grep -F 'null value in column "expire_date"' > /dev/null || { echo "FAIL: the refusal is not in the database's log"; exit 1; }
  if "${DC[@]}" logs db 2>&1 | grep -F stack-canary; then echo "FAIL: a value is in the database's log"; exit 1; fi
  local slow
  slow=$(COMPOSE="${DC[*]}" sh deploy/scripts/slow-queries.sh)
  echo "$slow"
  case "$slow" in *stack-canary*) echo "FAIL: a value is in the list of slow queries"; exit 1 ;; *"pg_sleep(\$1)"*) ;;
    *) echo "FAIL: the slow query is not counted"; exit 1 ;; esac
}

network() {
  say "who reaches whom: a probe in each service's own network namespace (a throwaway container sharing it)"
  say "open: answered; closed: the host is reached, nothing listens; unreachable: no route, no name, no answer"
  local failures=0
  ask() {  # ask SERVICE tcp|udp|tcp6|name HOST PORT [DNS_ID]: prints open, closed ... or unreachable ...
    docker run --rm --network "container:farm-ci-$1-1" --entrypoint python balik-web:ci -c '
import socket, sys
kind, host, port = sys.argv[1], sys.argv[2], int(sys.argv[3])
question_id = sys.argv[4] if len(sys.argv) > 4 else "abcd"
try:
    if kind == "name":                                    # a name, answered by the resolver of the service
        socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
        print("open")
    elif kind == "udp":                                   # a DNS question (example.com, A) with its own id
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(4)
        s.sendto(bytes.fromhex(question_id + "01000001000000000000076578616d706c6503636f6d0000010001"), (host, port))
        s.recvfrom(512)
        print("open")
    else:
        family = socket.AF_INET6 if kind == "tcp6" else socket.AF_INET
        address = socket.getaddrinfo(host, port, family, socket.SOCK_STREAM)[0][4]
        s = socket.socket(family, socket.SOCK_STREAM)
        s.settimeout(5)
        s.connect(address)
        print("open")
except ConnectionRefusedError:
    print("closed ConnectionRefusedError")
except OSError as error:                                  # no name, no route, no answer
    print("unreachable", type(error).__name__, getattr(error, "errno", ""))' "$2" "$3" "$4" ${5:+"$5"} 2>&1
  }
  probe() {  # probe SERVICE tcp|udp|tcp6|name HOST PORT open|closed|unreachable
    local got
    got=$(ask "$1" "$2" "$3" "$4")
    if [ "${got%% *}" = "$5" ]; then echo "ok    $1 -> $2 $3:$4 $got"
    else echo "FAIL  $1 -> $2 $3:$4 $got (expected $5)"; failures=$((failures + 1)); fi
  }
  # The UDP way out of a service that has one. An answer proves it, but whether one comes is up to the runner's own
  # network: on some GitHub hosts no answer from a public resolver comes back at all (run 45626819379, web and backup
  # alike, while TCP to the same address was answered). So the proof that does not hang on the world outside is the
  # question itself, seen leaving by the runner's uplink, picked out by a DNS id of its own (masqueraded, it carries
  # the runner's address). way=answered, sent (no answer, but the question left) or shut (no answer, nothing left).
  udp_way() {  # udp_way SERVICE HOST; sets way and way_line
    local id got cap=$T/udp-way.pcap pid sent
    id=$(od -An -N2 -tx1 /dev/urandom | tr -d ' \n')
    sudo tcpdump -i "$uplink" -n -U -w "$cap" "udp and dst host $2 and dst port 53 and udp[8:2] = 0x$id" \
      > "$cap.log" 2>&1 &
    pid=$!
    for _ in $(seq 1 20); do grep -q 'listening on' "$cap.log" && break; sleep 0.5; done
    grep -q 'listening on' "$cap.log" || { cat "$cap.log"; echo "FAIL: the capture of the UDP question did not start"; exit 1; }
    got=$(ask "$1" udp "$2" 53 "$id")
    sleep 1
    sudo kill -INT "$pid"
    wait "$pid" || true
    sent=$(sudo tcpdump -r "$cap" -n 2>/dev/null | wc -l)
    if [ "${got%% *}" = open ]; then way=answered
    elif [ "$sent" -gt 0 ]; then way=sent
    else way=shut; fi
    way_line="$1 -> udp $2:53 $way ($got; question id $id, $sent packet(s) of it left by $uplink)"
  }
  # The DOCKER-USER rules, put in by deploy/scripts/docker-user-rules.sh as docs/ops/install.md has the host do it
  # (from the farm's settings; twice, as every Docker start does: never a duplicate; --check fails before, passes after),
  # then a capture on the runner's own uplink of everything sent from the proxy's and the broker's networks while every
  # probe runs. Those networks are not masqueraded, so a packet of theirs would leave with its own source address:
  # "unreachable" below says no answer came back, the empty capture says no packet even left.
  local uplink front edge capture=$T/egress.pcap
  uplink=$(ip -4 route show default | awk '{print $5; exit}')
  front=$(docker network inspect -f '{{(index .IPAM.Config 0).Subnet}}' farm-ci_front)
  edge=$(docker network inspect -f '{{(index .IPAM.Config 0).Subnet}}' farm-ci_mqtt-edge)
  # A fresh runner has none of them, so --check must fail here and name both subnets and the limit of connections: its
  # "FAIL" lines are the expected outcome, printed as such; a --check that passes, or names other than these three, fails
  # the step.
  say "--check before the rules are in: refused, naming both networks and the limit (expected)"
  local before
  if before=$(sudo sh deploy/scripts/docker-user-rules.sh --check "$ENV_FILE" 2>&1); then
    echo "$before"; echo "FAIL: --check passed with no rule"; exit 1
  fi
  echo "$before" | sed 's/^/expected: /'
  local missing="FAIL  DOCKER-USER has no rule for %s: the way out of its network is open"
  local unlimited="FAIL  DOCKER-USER has no limit of 500 connections for one address to the proxy (%s)"
  # compared as text, word for word (no pattern): exactly these three lines, in the script's order (front, edge, the limit)
  [ "$before" = "$(printf "$missing\n$missing\n$unlimited" "$front" "$edge" "$front")" ] \
    || { echo "FAIL: --check did not name exactly $front, $edge and the limit"; exit 1; }
  echo "ok    --check refused with no rule in, naming $front, $edge and the limit"
  say "the rules put in twice (as every Docker start does), then --check passes"
  sudo sh deploy/scripts/docker-user-rules.sh "$ENV_FILE"
  sudo sh deploy/scripts/docker-user-rules.sh "$ENV_FILE"
  sudo sh deploy/scripts/docker-user-rules.sh --check "$ENV_FILE"
  sudo iptables -S DOCKER-USER
  for net in "$front" "$edge"; do
    [ "$(sudo iptables -S DOCKER-USER | grep -c -- "^-A DOCKER-USER -s $net ")" = 1 ] || { echo "FAIL: the rule for $net is not there once"; exit 1; }
  done
  [ "$(sudo iptables -S DOCKER-USER | grep -c -- "-d $front .*--connlimit-above 500 ")" = 1 ] || { echo "FAIL: the limit of connections is not there once"; exit 1; }
  sudo tcpdump -i "$uplink" -n -U -w "$capture" "src net $front or src net $edge" > "$T/tcpdump.log" 2>&1 &
  local capturing=$!
  for _ in $(seq 1 20); do grep -q 'listening on' "$T/tcpdump.log" && break; sleep 0.5; done
  cat "$T/tcpdump.log"
  # between the services
  probe web tcp db 5432 open
  probe web tcp ingest 8080 closed
  probe web tcp mosquitto 1883 unreachable
  probe jobs tcp db 5432 open
  probe jobs tcp ingest 8080 closed
  probe jobs tcp web 8000 closed
  probe alarms tcp db 5432 open
  probe alarms tcp ingest 8080 closed
  probe alarms tcp web 8000 closed
  probe alarms tcp mosquitto 1883 unreachable
  probe proxy tcp web 8000 open
  probe proxy tcp db 5432 unreachable
  probe proxy tcp ingest 8080 unreachable
  probe proxy tcp mosquitto 1883 unreachable
  probe mosquitto tcp db 5432 unreachable
  probe mosquitto tcp web 8000 unreachable
  probe ingest tcp mosquitto 1883 open
  probe ingest tcp db 5432 open
  probe ingest tcp web 8000 closed
  probe backup tcp db 5432 open
  probe backup tcp mosquitto 1883 unreachable
  probe backup tcp web 8000 closed
  probe proof tcp db 5432 unreachable
  probe proof tcp ingest 8080 unreachable
  probe proof tcp mosquitto 1883 unreachable
  # outside names: answered for the four with a way out; for the others, not even a name (DNS is a way out too)
  probe proxy name web 8000 open
  for service in web backup alarms proof; do probe "$service" name example.com 443 open; done
  for service in db jobs proxy mosquitto ingest; do probe "$service" name example.com 443 unreachable; done
  # the way out, TCP, UDP and IPv6, for every running service: only the web server (mail), the backup agent and its
  # proof (the repository) and the alarm worker (its dead man, the notifications) have one
  for service in web backup alarms proof; do
    probe "$service" tcp 1.1.1.1 443 open
    udp_way "$service" 1.1.1.1
    if [ "$way" = shut ]; then echo "FAIL  $way_line (expected a way out)"; failures=$((failures + 1))
    else echo "ok    $way_line"; fi
    probe "$service" tcp6 2606:4700:4700::1111 443 unreachable
  done
  # udp_way itself, both ways, on the web server's network: with the answer dropped on its way back (what such a
  # runner's network does) it still finds the way out by the question that left; with the question dropped on its
  # way out, it finds none. Each rule is taken off again at once.
  local egress
  egress=$(docker network inspect -f '{{(index .IPAM.Config 0).Subnet}}' farm-ci_egress)
  sudo iptables -I DOCKER-USER -s 1.1.1.1 -d "$egress" -p udp --sport 53 -j DROP
  udp_way web 1.1.1.1
  sudo iptables -D DOCKER-USER -s 1.1.1.1 -d "$egress" -p udp --sport 53 -j DROP
  if [ "$way" = sent ]; then echo "ok    the answer dropped on its way back: $way_line"
  else echo "FAIL  the answer dropped on its way back: $way_line (expected sent)"; failures=$((failures + 1)); fi
  sudo iptables -I DOCKER-USER -s "$egress" -d 1.1.1.1 -p udp --dport 53 -j DROP
  udp_way web 1.1.1.1
  sudo iptables -D DOCKER-USER -s "$egress" -d 1.1.1.1 -p udp --dport 53 -j DROP
  if [ "$way" = shut ]; then echo "ok    the question dropped on its way out: $way_line"
  else echo "FAIL  the question dropped on its way out: $way_line (expected shut)"; failures=$((failures + 1)); fi
  for service in db jobs proxy mosquitto ingest; do
    probe "$service" tcp 1.1.1.1 443 unreachable
    probe "$service" udp 1.1.1.1 53 unreachable
    probe "$service" tcp6 2606:4700:4700::1111 443 unreachable
  done
  sleep 2
  sudo kill -INT "$capturing"
  wait "$capturing" || true
  local left
  left=$(sudo tcpdump -r "$capture" -n 2>/dev/null | wc -l)
  sudo tcpdump -r "$capture" -n 2>/dev/null | head -n 10
  if [ "$left" = 0 ]; then echo "ok    no packet from $front (proxy) or $edge (broker) left by $uplink"
  else echo "FAIL  $left packet(s) from $front (proxy) or $edge (broker) left by $uplink"; failures=$((failures + 1)); fi
  sudo iptables -L DOCKER-USER -v -n -x
  for net in "$front" "$edge"; do
    dropped=$(sudo iptables -L DOCKER-USER -v -n -x | awk -v net="$net" '$3 == "DROP" && $8 == net {print $1}')
    if [ "${dropped:-0}" -gt 0 ]; then echo "ok    the rule for $net dropped $dropped packet(s): the probes did try"
    else echo "FAIL  the rule for $net dropped nothing: the probes did not try"; failures=$((failures + 1)); fi
  done
  [ "$failures" = 0 ] || { echo "network: $failures probe(s) failed"; exit 1; }
  echo "network: every probe as expected"
}

data() {
  say "the first admin (createsuperuser, as the app role)"
  "${DC[@]}" run --rm -T -e DJANGO_SUPERUSER_PASSWORD="$(cat "$ADMIN_PASSWORD_FILE")" manage \
    python manage.py createsuperuser --no-input --username ci-admin --email ci-admin@farm.ci.invalid
  # The synthetic data is the product's own, written as a farm's server writes (the app role, DEBUG off, through the
  # services) by the stack's seeder (manage.py seed_stack_proof, kind stack in README, Management commands), which runs
  # only on a database carrying the stack's mark. No development tool runs here: the stack is the production stack,
  # and the dev guard refusing on it is part of the proof.
  say "a development tool refused on the production stack: seed_hr_demo with DEBUG on, as the app role (no superuser)"
  refused "the database role is not a superuser" "${DC[@]}" run --rm -T -e DJANGO_DEBUG=1 manage python manage.py seed_hr_demo
  say "the stack's seeder refused on a database without the stack's mark"
  refused "does not carry the stack's mark" "${DC[@]}" run --rm -T manage python manage.py seed_stack_proof --by ci-admin
  say "the database marked as the stack's (its comment, core/management/stackproof.py): the app role may not, the owner may"
  local mark mark_sql
  mark=$(sed -n "s/^MARK = '\([^']*\)'$/\1/p" core/management/stackproof.py)
  [ -n "$mark" ] || { echo "FAIL: no MARK in core/management/stackproof.py"; exit 1; }
  mark_sql="DO \$\$ BEGIN EXECUTE format('COMMENT ON DATABASE %I IS %L', current_database(), '$mark'); END \$\$"
  refused "must be owner of database" psql_as balik_app db_app_password "$mark_sql"
  psql_as balik_owner db_owner_password "$mark_sql"
  say "synthetic data: the HR demonstration company, no sign-in (seed_stack_proof, as the app role, DEBUG off)"
  "${DC[@]}" run --rm -T manage python manage.py seed_stack_proof --by ci-admin
  say "synthetic readings of the seeded probe, written as the ingest role (new chunks made by a role that owns nothing)"
  local probe
  probe=$(psql_as balik_backup db_backup_password "SELECT channel_no FROM sensors_channel WHERE code = 'STACK-TEMP'")
  [ -n "$probe" ] || { echo "FAIL: the seeder made no probe STACK-TEMP"; exit 1; }
  psql_as sensors_ingest db_ingest_password "INSERT INTO sensors_reading (channel_no, ts, value)
    SELECT $probe, ts, 7 + random() FROM generate_series(now() - interval '60 days', now(), interval '1 minute') AS ts"
  say "the chunks older than 14 days compressed, as the owner (the compression policy's job, run now)"
  psql_as balik_owner db_owner_password "SELECT count(compress_chunk(c, if_not_compressed => true))
    FROM show_chunks('sensors_reading', older_than => interval '14 days') AS c"
  psql_as balik_owner db_owner_password "SELECT count(*), count(*) FILTER (WHERE is_compressed)
    FROM timescaledb_information.chunks WHERE hypertable_name = 'sensors_reading'"
  say "the sensor data's storage on a new installation (sensors/storage.py): no job deletes it by age, the readings and"
  say "every rollup compressed per channel, set explicitly (TimescaleDB 2.25 and later segment nothing by default)"
  psql_as balik_owner db_owner_password "SELECT job_id, proc_name, coalesce(hypertable_name, '') FROM timescaledb_information.jobs
    ORDER BY job_id"
  psql_as balik_owner db_owner_password "SELECT coalesce(c.view_name, s.hypertable_name), s.attname,
    coalesce(s.segmentby_column_index::text, '-'), coalesce(s.orderby_column_index::text, '-')
    FROM timescaledb_information.compression_settings s LEFT JOIN timescaledb_information.continuous_aggregates c
      ON c.materialization_hypertable_name = s.hypertable_name ORDER BY 1, 2"
  "${DC[@]}" run --rm -T manage python manage.py sensors_storage --check
  say "the pilot's week-1 measurement runs and reads (manage.py sensors_storage, the go-live checklist)"
  "${DC[@]}" run --rm -T manage python manage.py sensors_storage --days 7
}

catchup() {
  # The days the probe's loop was not closed for: its clock's last closing set 61 days back (as a stop of the jobs that
  # long leaves it; raw SQL as the owner, which the withdrawal gate does not see), then one run, as the jobs run it.
  say "the closing of probe days after 60 days without one: one run, a day per transaction, timed"
  psql_as balik_owner db_owner_password "INSERT INTO probe_day_closings (created_at, timezone, day, hours_needed,
    hold_seconds, probe_days) VALUES (now(), 'Europe/Oslo', (now() AT TIME ZONE 'Europe/Oslo')::date - 61, 20, 3600, 0)"
  local began ended took closed
  began=$(date +%s%N)
  "${DC[@]}" run --rm -T manage python manage.py close_probe_days --budget 240 | tee "$T/catchup.out" | tail -n 3
  ended=$(date +%s%N)
  took=$(( (ended - began) / 1000000 ))
  closed=$(sed -n 's/^\([0-9]*\) days\{0,1\} closed, .*/\1/p' "$T/catchup.out")
  echo "catch-up: ${closed:-?} days closed in $took ms (the run's own start included), $(( took / ${closed:-1} )) ms a day"
  [ "${closed:-0}" -ge 59 ] || { echo "FAIL: expected the 60 days closed in one run"; exit 1; }
  if grep -q 'left for the next run' "$T/catchup.out"; then echo "FAIL: days left: the run did not fit its budget"; exit 1; fi
  psql_as balik_backup db_backup_password "SELECT count(*), count(*) FILTER (WHERE counts), min(day), max(day)
    FROM probe_days WHERE how = 'closed'"
  psql_as balik_backup db_backup_password "SELECT hours, readings, covered_seconds, ranged, mean_c, counts
    FROM probe_days WHERE how = 'closed' ORDER BY day DESC LIMIT 1"
  local counting
  counting=$(psql_as balik_backup db_backup_password "SELECT count(*) FILTER (WHERE counts) FROM probe_days
    WHERE how = 'closed'")
  [ "$counting" -ge 58 ] || { echo "FAIL: only $counting of the closed days count (the probe's days should)"; exit 1; }
  say "the catch-up judged the course in force on the probed loop; its days and its baseline written, then gone with its last day"
  psql_as balik_backup db_backup_password "SELECT count(*) FROM treatments" | sed 's/^/courses: /'
  # written and removed: the tables' own counts of rows inserted and deleted (the run's session has ended, so its
  # counts are in), at least one each, every one removed (review 4, R4-2)
  local table written
  for table in probe_day_catch_ups probe_day_baselines; do
    written=$(psql_as balik_backup db_backup_password "SELECT n_tup_ins || ' ' || n_tup_del || ' ' || n_live_tup
      FROM pg_stat_user_tables WHERE relname = '$table'")
    echo "$table: inserted, deleted, live: $written"
    case "$written" in
      0\ *|'') echo "FAIL: the catch-up wrote no row to $table"; exit 1 ;;
    esac
    [ "${written%% *}" = "$(echo "$written" | cut -d ' ' -f 2)" ] \
      || { echo "FAIL: the catch-up left rows in $table"; exit 1; }
    [ "$(psql_as balik_backup db_backup_password "SELECT count(*) FROM $table")" = 0 ] \
      || { echo "FAIL: the catch-up left rows in $table after its last day"; exit 1; }
  done
  psql_as balik_backup db_backup_password "SELECT count(*) FROM withdrawal_floors" | sed 's/^/floors: /'
}

smoke() {
  say "the proxy as nginx has it: in every location a body is counted, or refused where none is expected"
  "${DC[@]}" exec -T proxy nginx -T 2> /dev/null | python3 deploy/ci/proxy_bodies.py
  python3 deploy/ci/smoke.py --host "$HOST" --ca "$SECRETS_DIR/proxy-ca/ca.crt" --user ci-admin \
    --password-file "$ADMIN_PASSWORD_FILE"
  say "the proxy's log: what was asked for, without the words that were searched for"
  local lines
  lines=$("${DC[@]}" logs --no-color proxy 2>&1)
  grep -q 'GET /knowledge/library/?\.\.\. HTTP' <<< "$lines" || { echo "FAIL: the search is not in the proxy's log"; exit 1; }
  if grep -q 'smoke-words-no-log-keeps' <<< "$lines"; then echo "FAIL: the proxy's log holds the words of a search"; exit 1; fi
  say "the proxy's own address of the uploads answers nobody, for a file that is there and that it can read"
  local stored status
  stored=$("${DC[@]}" exec -T -u nginx proxy sh -c 'cd /srv/media && find . -type f -name "*.pdf" | head -n 1 && cat $(find . -type f) > /dev/null')
  [ -n "$stored" ] || { echo "FAIL: the proxy sees no uploaded file"; exit 1; }
  status=$(curl -s --cacert "$SECRETS_DIR/proxy-ca/ca.crt" -o /dev/null -w '%{http_code}' "https://$HOST/media/${stored#./}")
  [ "$status" = 404 ] || { echo "FAIL: /media/ answered $status"; exit 1; }
  if "${DC[@]}" exec -T proxy sh -c 'touch /srv/media/x' 2> /dev/null; then echo "FAIL: the proxy may write the uploads"; exit 1; fi
}

server_lines() {  # what the heartbeat's last run wrote for the console's Server page: name|state|the kind of fact
  psql_as balik_app db_app_password "SELECT name, state, CASE WHEN moment IS NOT NULL THEN 'a moment'
    WHEN amount IS NOT NULL THEN 'an amount' ELSE '' END FROM core_server_lines ORDER BY name"
}

heartbeat() {
  say "the heartbeat's checks (scripts/heartbeat.sh): services, disk, certificates, backup, sensors"
  COMPOSE="${DC[*]}" ENV_FILE="$ENV_FILE" sh deploy/scripts/heartbeat.sh
  say "what it found is in the table of the console's Server page, a run by hand (--say) writes nothing there"
  local lines said_at name
  lines=$(server_lines); echo "$lines"
  if echo "$lines" | grep -E '\|(failing)\|'; then echo "FAIL: a green heartbeat wrote a failing line"; exit 1; fi
  for name in 'service web|ok' 'service proof|ok' 'jobs|ok' 'backup|ok' 'upgrade|ok' 'disk|ok' 'certificate mqtt/server.crt|ok' \
      'last dump||a moment' 'last ship||a moment' 'disk used||an amount'; do
    echo "$lines" | grep -q "^$name" || { echo "FAIL: no line '$name' for the Server page"; exit 1; }
  done
  said_at=$(psql_as balik_app db_app_password "SELECT max(said_at) FROM core_server_lines")
  COMPOSE="${DC[*]}" ENV_FILE="$ENV_FILE" sh deploy/scripts/heartbeat.sh --say > /dev/null
  [ "$(psql_as balik_app db_app_password "SELECT max(said_at) FROM core_server_lines")" = "$said_at" ] \
    || { echo "FAIL: --say wrote the Server page's lines"; exit 1; }
  say "a WAL segment that cannot be archived turns the backup unhealthy and the heartbeat red"
  "${DC[@]}" exec -T -u root db chmod 0500 /wal-archive
  "${DC[@]}" exec -T db sh -c 'PGPASSWORD=$(head -n 1 /run/secrets/postgres_password) psql -X -h 127.0.0.1 -U postgres -d "$POSTGRES_DB" -At -c "CREATE TEMP TABLE heartbeat_wal AS SELECT 1" -c "SELECT pg_switch_wal()"' > /dev/null
  out=""
  for _ in $(seq 1 60); do
    out=$("${DC[@]}" exec -T backup sh /usr/local/lib/balik-backup/agent.sh health 2>&1 || true)
    case "$out" in *"archiver is failing"*) break ;; esac
    sleep 2
  done
  echo "backup health: $out"
  case "$out" in *"archiver is failing"*) ;; *) echo "FAIL: a failing archiver was not seen"; exit 1 ;; esac
  heartbeat_red "^FAIL  backup: the WAL archiver is failing" "the archiver"
  server_lines | grep -q '^backup|failing|' || { echo "FAIL: the Server page's line of the backup is not failing"; exit 1; }
  say "the archive writable again: the archiver catches up and the heartbeat is green"
  "${DC[@]}" exec -T -u root db chmod 0700 /wal-archive
  for _ in $(seq 1 60); do
    out=$("${DC[@]}" exec -T backup sh /usr/local/lib/balik-backup/agent.sh health 2>&1 || true)
    [ "$out" = ok ] && break
    sleep 3
  done
  echo "backup health: $out"
  [ "$out" = ok ] || { echo "FAIL: the archiver did not recover"; exit 1; }
  for _ in $(seq 1 60); do [ "$(health farm-ci-backup-1)" = healthy ] && break; sleep 5; done
  COMPOSE="${DC[*]}" ENV_FILE="$ENV_FILE" sh deploy/scripts/heartbeat.sh

  # The jobs' loop (deploy/web/jobs.sh): a real job failing for a real reason, the folder it writes the broker's files
  # to made read-only (as the jobs' own user, who owns it), then writable again.
  say "a job that fails (sensor_broker_sync, every minute: its folder read-only) is named by the jobs' health at once"
  local mode
  mode=$("${DC[@]}" exec -T jobs stat -c %a /broker-auth)
  "${DC[@]}" exec -T jobs chmod 0555 /broker-auth
  for _ in $(seq 1 60); do
    out=$("${DC[@]}" exec -T jobs sh /app/deploy/web/jobs.sh health 2>&1 || true)
    case "$out" in *"sensor_broker_sync: exit "*) break ;; esac
    sleep 3
  done
  echo "jobs health: $out"
  case "$out" in *"sensor_broker_sync: exit 1, at "*) ;; *) echo "FAIL: the failing job was not named"; exit 1 ;; esac
  heartbeat_red "^FAIL  jobs sensor_broker_sync: exit 1, at " "the failing job, by name"
  say "while it keeps failing, the container turns unhealthy (three looks of its health check, a minute apart)"
  for _ in $(seq 1 72); do [ "$(health farm-ci-jobs-1)" = unhealthy ] && break; sleep 5; done
  [ "$(health farm-ci-jobs-1)" = unhealthy ] || { echo "FAIL: jobs is $(health farm-ci-jobs-1), not unhealthy"; exit 1; }
  heartbeat_red "^FAIL  service jobs: running unhealthy" "the jobs service unhealthy"
  grep -q "^FAIL  jobs sensor_broker_sync: exit 1, at " "$T/heartbeat.out" \
    || { echo "FAIL: the unhealthy jobs service was not said with its failing job"; exit 1; }
  say "the folder writable again: the next run passes, its marker goes, jobs is healthy, the heartbeat green"
  "${DC[@]}" exec -T jobs chmod "$mode" /broker-auth
  for _ in $(seq 1 60); do
    out=$("${DC[@]}" exec -T jobs sh /app/deploy/web/jobs.sh health 2>&1 || true)
    [ "$out" = ok ] && break
    sleep 3
  done
  echo "jobs health: $out"
  [ "$out" = ok ] || { echo "FAIL: the job did not recover"; exit 1; }
  for _ in $(seq 1 60); do [ "$(health farm-ci-jobs-1)" = healthy ] && break; sleep 5; done
  [ "$(health farm-ci-jobs-1)" = healthy ] || { echo "FAIL: jobs is $(health farm-ci-jobs-1), not healthy again"; exit 1; }
  COMPOSE="${DC[*]}" ENV_FILE="$ENV_FILE" sh deploy/scripts/heartbeat.sh

  # TimescaleDB's own jobs (compression, retention, the rollups' refresh), read by the heartbeat as the backup role.
  say "a TimescaleDB job whose last run failed (one made to fail, as the owner) is named by the heartbeat"
  local job
  psql_as balik_owner db_owner_password "CREATE PROCEDURE stack_job_fails(job_id int, config jsonb) LANGUAGE plpgsql
    AS \$\$ BEGIN RAISE EXCEPTION 'made to fail by the go-live stack'; END \$\$"
  job=$(psql_as balik_owner db_owner_password "SELECT add_job('stack_job_fails', '1 hour', initial_start => now())")
  for _ in $(seq 1 60); do
    [ "$(psql_as balik_backup db_backup_password "SELECT last_run_status FROM timescaledb_information.job_stats
      WHERE job_id = $job")" = Failed ] && break
    sleep 2
  done
  heartbeat_red "^FAIL  timescaledb: .*job $job stack_job_fails: its last run failed" "the failed job, by name"
  psql_as balik_owner db_owner_password "SELECT delete_job($job)" > /dev/null
  psql_as balik_owner db_owner_password "DROP PROCEDURE stack_job_fails(int, jsonb)"
  COMPOSE="${DC[*]}" ENV_FILE="$ENV_FILE" sh deploy/scripts/heartbeat.sh
  # The readings' own policy job (sensor data is never dropped by age: its compression), past its start with the
  # scheduler stopped.
  say "the scheduler stopped and the readings' policy job past its start: named late; started again, it runs and it is green"
  local proc
  read -r job proc <<EOF
$(psql_as balik_backup db_backup_password "SELECT job_id || ' ' || proc_name FROM timescaledb_information.jobs
    WHERE proc_name LIKE 'policy_%' AND hypertable_name = 'sensors_reading' ORDER BY job_id LIMIT 1")
EOF
  [ -n "$job" ] || { echo "FAIL: no policy job on sensors_reading"; exit 1; }
  psql_as postgres postgres_password "SELECT _timescaledb_functions.stop_background_workers()"
  psql_as balik_owner db_owner_password "SELECT alter_job($job, next_start => now() - interval '2 hours')" > /dev/null
  heartbeat_red "^FAIL  timescaledb: .*job $job $proc on sensors_reading: not run since its start" \
    "the late job, by name"
  psql_as postgres postgres_password "SELECT _timescaledb_functions.start_background_workers()"
  for _ in $(seq 1 60); do
    [ "$(psql_as balik_backup db_backup_password "SELECT next_start > now() FROM timescaledb_information.job_stats
      WHERE job_id = $job")" = t ] && break
    sleep 2
  done
  psql_as balik_backup db_backup_password "SELECT job_id, last_run_status, last_run_started_at, next_start
    FROM timescaledb_information.job_stats WHERE job_id = $job"
  COMPOSE="${DC[*]}" ENV_FILE="$ENV_FILE" sh deploy/scripts/heartbeat.sh

  # A job running: its next start reads -infinity, and the backup role cannot see that it runs (review 1, F1). A run
  # within the late limit is no failure; one past it (a hang, or a run cut off without a word) is.
  say "a TimescaleDB job running (150 s): green while within the late limit, red once it runs past it"
  psql_as balik_owner db_owner_password "CREATE PROCEDURE stack_job_runs(job_id int, config jsonb) LANGUAGE plpgsql
    AS \$\$ BEGIN PERFORM pg_sleep(150); END \$\$"
  job=$(psql_as balik_owner db_owner_password "SELECT add_job('stack_job_runs', '1 hour', initial_start => now())")
  for _ in $(seq 1 30); do
    [ "$(psql_as balik_backup db_backup_password "SELECT next_start = '-infinity' FROM timescaledb_information.job_stats
      WHERE job_id = $job")" = t ] && break
    sleep 1
  done
  [ "$(psql_as balik_backup db_backup_password "SELECT next_start = '-infinity' FROM timescaledb_information.job_stats
    WHERE job_id = $job")" = t ] || { echo "FAIL: the job is not running (no -infinity)"; exit 1; }
  COMPOSE="${DC[*]}" ENV_FILE="$ENV_FILE" sh deploy/scripts/heartbeat.sh
  for _ in $(seq 1 60); do [ "$(psql_as balik_backup db_backup_password "SELECT now() - last_run_started_at > interval '61 seconds'
      FROM timescaledb_information.job_stats WHERE job_id = $job")" = t ] && break; sleep 2; done
  if COMPOSE="${DC[*]}" ENV_FILE="$ENV_FILE" HEARTBEAT_JOB_LATE_MINUTES=1 sh deploy/scripts/heartbeat.sh \
      > "$T/heartbeat.out"; then
    cat "$T/heartbeat.out"; echo "FAIL: a run past the late limit was not said"; exit 1
  fi
  grep "^FAIL  " "$T/heartbeat.out" | sed "s/^/expected: /"
  grep -q "^FAIL  timescaledb: .*job $job stack_job_runs: running, or cut off without a word, since " "$T/heartbeat.out" \
    || { cat "$T/heartbeat.out"; echo "FAIL: the heartbeat was red, but not for the long run"; exit 1; }
  psql_as postgres postgres_password "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity
    WHERE application_name LIKE '%[$job]'" > /dev/null
  psql_as balik_owner db_owner_password "SELECT delete_job($job)" > /dev/null
  psql_as balik_owner db_owner_password "DROP PROCEDURE stack_job_runs(int, jsonb)"
  COMPOSE="${DC[*]}" ENV_FILE="$ENV_FILE" sh deploy/scripts/heartbeat.sh

  # A catch-up of the probe days under way (farm.ClosingCatchUp; review 4, R4-2: the stack's own catch-up is over before
  # any heartbeat, so only "none" had been seen): one begun 7 hours ago is red by name, past HEARTBEAT_CATCHUP_HOURS (6);
  # one begun now is said, green; none again once it is gone.
  say "a catch-up of the probe days under way for 7 hours turns the heartbeat red, by name; one just begun is said, green"
  catchup_heartbeat "now() - interval '7 hours'" red
  catchup_heartbeat "now()" green
  psql_as balik_owner db_owner_password "DELETE FROM probe_day_catch_ups" > /dev/null
  COMPOSE="${DC[*]}" ENV_FILE="$ENV_FILE" sh deploy/scripts/heartbeat.sh > "$T/heartbeat.out" \
    || { cat "$T/heartbeat.out"; echo "FAIL: the heartbeat red once the catch-up was gone"; exit 1; }
  grep "^ok    probe days: no catch-up under way$" "$T/heartbeat.out" \
    || { cat "$T/heartbeat.out"; echo "FAIL: the heartbeat did not say no catch-up is under way"; exit 1; }
  # the ingest's kept messages, read from its status rows (REVIEW-impl-7 I7-1, REVIEW-followups-1 F1-1): none lost; the
  # stack's ingest has no broker connection, so no status row: said as no status, never as nothing waiting
  # (REVIEW-followups-3 F3-4; its FAIL lines are run on canned answers by core/tests_heartbeat.py)
  grep "^ok    kept loss: no message kept from a discarded broker session lost (0 since the installation)$" \
    "$T/heartbeat.out" || { cat "$T/heartbeat.out"; echo "FAIL: the heartbeat did not read the ingest's counts"; exit 1; }
  grep "^ok    kept waiting: no status of the ingest yet$" "$T/heartbeat.out" \
    || { cat "$T/heartbeat.out"; echo "FAIL: the heartbeat did not say the ingest has no status yet"; exit 1; }
  say "the kept messages waiting, read from status rows the ingest's role writes: waiting, unknown when old, none"
  kept_waiting "now()" 3 "^ok    kept waiting: WARNING 3 messages kept from a discarded broker session wait to be written "
  kept_waiting "now() - interval '5 minutes'" 3 \
    "^ok    kept waiting: WARNING the ingest's status is 3[0-9][0-9] s old (status unknown; 3 waited then): do not stop "
  kept_waiting "now()" 0 "^ok    kept waiting: no kept message waiting to be written$"
  # a status left behind by a connection switched off (REVIEW-followups-4 F4-6): past an hour, none waiting at its last,
  # the warning ends
  kept_waiting "now() - interval '2 hours'" 0 \
    "^ok    kept waiting: no status from the ingest for 1[12][0-9] min, none waiting at its last: no connection reports, "
  psql_as balik_owner db_owner_password "DELETE FROM sensors_ingest_status
    WHERE connection_id = '00000000-0000-4000-8000-00000000c1e7'" > /dev/null
}

kept_waiting() {  # kept_waiting HEARTBEAT_AT WAITING LINE: one status row so, then the heartbeat green and saying LINE
  psql_as sensors_ingest db_ingest_password "INSERT INTO sensors_ingest_status (connection_id, heartbeat_at,
      kept_unwritten) VALUES ('00000000-0000-4000-8000-00000000c1e7', $1, $2) ON CONFLICT (connection_id)
      DO UPDATE SET heartbeat_at = EXCLUDED.heartbeat_at, kept_unwritten = EXCLUDED.kept_unwritten" > /dev/null
  COMPOSE="${DC[*]}" ENV_FILE="$ENV_FILE" sh deploy/scripts/heartbeat.sh > "$T/heartbeat.out" \
    || { cat "$T/heartbeat.out"; echo "FAIL: the heartbeat red for kept messages waiting"; exit 1; }
  grep "$3" "$T/heartbeat.out" || { cat "$T/heartbeat.out"; echo "FAIL: the heartbeat did not say: $3"; exit 1; }
}

catchup_heartbeat() {  # catchup_heartbeat BEGUN red|green: a catch-up begun at BEGUN (SQL), and what the heartbeat says
  # Its row is written as the owner. The jobs' hourly closing ends a catch-up whose days are all closed (as this one's
  # are): should it run during the heartbeat and remove the row, the heartbeat is asked again.
  local try verdict=""
  for try in 1 2 3; do
    psql_as balik_owner db_owner_password "DELETE FROM probe_day_catch_ups; INSERT INTO probe_day_catch_ups
      (created_at, timezone, through) VALUES ($1, 'Europe/Oslo', (now() AT TIME ZONE 'Europe/Oslo')::date - 1)" > /dev/null
    if COMPOSE="${DC[*]}" ENV_FILE="$ENV_FILE" sh deploy/scripts/heartbeat.sh > "$T/heartbeat.out"; then
      verdict=green
    else
      verdict=red
    fi
    [ "$(psql_as balik_backup db_backup_password "SELECT count(*) FROM probe_day_catch_ups")" = 1 ] && break
    echo "the jobs' closing ended the catch-up during heartbeat $try: asked again"
    verdict=""
  done
  case "$2" in
    red)
      [ "$verdict" = red ] || { cat "$T/heartbeat.out"; echo "FAIL: the heartbeat passed; expected it red for a catch-up of 7 h"; exit 1; }
      grep "^FAIL  " "$T/heartbeat.out" | sed "s/^/expected: /"
      grep -q "^FAIL  probe days: a catch-up under way since [0-9-]* [0-9:]* UTC, more than 6 h: its withdrawals wait$" \
        "$T/heartbeat.out" || { cat "$T/heartbeat.out"; echo "FAIL: the heartbeat was red, but not for the catch-up"; exit 1; } ;;
    green)
      [ "$verdict" = green ] || { cat "$T/heartbeat.out"; echo "FAIL: the heartbeat red for a catch-up just begun"; exit 1; }
      grep "^ok    probe days: a catch-up under way since [0-9-]* [0-9:]* UTC (its withdrawals wait meanwhile)$" \
        "$T/heartbeat.out" || { cat "$T/heartbeat.out"; echo "FAIL: the catch-up under way was not said"; exit 1; } ;;
  esac
}

heartbeat_red() {  # heartbeat_red LINE WHAT: the heartbeat must fail, with a line matching LINE among its FAIL lines
  if COMPOSE="${DC[*]}" ENV_FILE="$ENV_FILE" sh deploy/scripts/heartbeat.sh > "$T/heartbeat.out"; then
    cat "$T/heartbeat.out"; echo "FAIL: the heartbeat passed; expected it red for $2"; exit 1
  fi
  # the red heartbeat is the expected outcome here: its FAIL lines printed as such
  grep "^FAIL  " "$T/heartbeat.out" | sed "s/^/expected: /"
  grep -q "$1" "$T/heartbeat.out" || { cat "$T/heartbeat.out"; echo "FAIL: the heartbeat was red, but not for $2"; exit 1; }
}

# The alarm worker (deploy/compose.yml service `alarms`), on the stack's own state: a farm just installed has no
# notification channel connected and no recipient rule, each a critical alarm of the alarm system (alarms/routing.py).
alarms() {
  local lock no_channel no_rules unchecked users stopped
  lock=$(sed -n 's/^LOCK = \([0-9_]*\) .*/\1/p' alarms/worker.py | tr -d _)
  no_channel=$(sed -n "s/^NO_CHANNEL = '\([a-z_]*\)'$/\1/p" alarms/routing.py)
  no_rules=$(sed -n "s/^NO_RULES = '\([a-z_]*\)'$/\1/p" alarms/routing.py)
  unchecked=$(sed -n "s/^ALARMS_UNCHECKED = '\([a-z_]*\)'$/\1/p" alarms/sources.py)
  [ -n "$lock" ] && [ -n "$no_channel" ] && [ -n "$no_rules" ] && [ -n "$unchecked" ] \
    || { echo "FAIL: the worker's lock or the alarm parameters were not found in alarms/"; exit 1; }
  say "the worker healthy, its verdict ok, its sessions the app role's, one of them holding the worker's lock"
  [ "$(health farm-ci-alarms-1)" = healthy ] || { echo "FAIL: alarms is $(health farm-ci-alarms-1)"; exit 1; }
  "${DC[@]}" exec -T alarms python manage.py alarm_worker_health
  users=$(psql_as postgres postgres_password "SELECT string_agg(DISTINCT usename, ',') FROM pg_stat_activity
    WHERE application_name = 'alarm-worker' AND datname = current_database()")
  echo "the alarm worker's sessions sign in as: $users"
  [ "$users" = balik_app ] || { echo "FAIL: the alarm worker is not the app role alone ($users)"; exit 1; }
  [ "$(psql_as postgres postgres_password "SELECT a.usename FROM pg_locks l JOIN pg_stat_activity a USING (pid)
      WHERE l.locktype = 'advisory' AND l.granted AND l.classid = 0 AND l.objid::bigint = $lock AND l.objsubid = 1
        AND a.application_name = 'alarm-worker'")" = balik_app ] \
    || { echo "FAIL: no alarm-worker session of the app role holds the worker's lock ($lock)"; exit 1; }
  psql_as postgres postgres_password "SELECT state, last_pass_at, last_ok_pass_at, last_pass_ms, failed_steps,
    stale_after_seconds FROM alarm_worker_status WHERE name = 'alarms'"
  say "the stack's own state evaluated: the farm's missing channel and recipient rules raised, open, critical"
  open_alarms() {  # the open alarms of the alarm system with these parameters, one "parameter severity" a line
    psql_as postgres postgres_password "SELECT parameter || ' ' || severity FROM alarms a WHERE source = 'system'
      AND parameter IN ($1) AND NOT EXISTS (SELECT 1 FROM alarm_clearances c WHERE c.alarm_id = a.id)
      ${2:-} ORDER BY parameter"
  }
  found=$(open_alarms "'$no_channel', '$no_rules'")
  echo "$found"
  [ "$found" = "$(printf '%s critical\n%s critical' "$no_channel" "$no_rules")" ] \
    || { echo "FAIL: expected both open and critical: $no_channel, $no_rules"; exit 1; }
  say "no dead man set on the stack: said, and a failure once go-live requires one"
  COMPOSE="${DC[*]}" ENV_FILE="$ENV_FILE" sh deploy/scripts/heartbeat.sh | tee "$T/heartbeat.out"
  grep -q "^ok    alarms dead man: none yet" "$T/heartbeat.out" || { echo "FAIL: the missing dead man was not said"; exit 1; }
  if COMPOSE="${DC[*]}" ENV_FILE="$ENV_FILE" HEARTBEAT_REQUIRE_DEADMAN=1 sh deploy/scripts/heartbeat.sh \
      > "$T/heartbeat.out"; then
    cat "$T/heartbeat.out"; echo "FAIL: a required dead man missing was not a failure"; exit 1
  fi
  grep "^FAIL  " "$T/heartbeat.out" | sed "s/^/expected: /"
  grep -q "^FAIL  alarms dead man: none" "$T/heartbeat.out" || { echo "FAIL: red, but not for the dead man"; exit 1; }
  say "the worker stopped: its service and its verdict red in the heartbeat"
  stopped=$(psql_as postgres postgres_password "SELECT now()")
  "${DC[@]}" stop alarms
  heartbeat_red "^FAIL  service alarms: exited" "the alarm worker stopped"
  grep -q "^FAIL  alarms worker: " "$T/heartbeat.out" || { echo "FAIL: the alarm worker's verdict was not said"; exit 1; }
  say "no pass for longer than its stale_after; started again, its first pass raises the alarm naming the stretch"
  for _ in $(seq 1 60); do
    [ "$(psql_as postgres postgres_password "SELECT now() - last_pass_at > make_interval(secs => stale_after_seconds)
      FROM alarm_worker_status WHERE name = 'alarms'")" = t ] && break
    sleep 2
  done
  "${DC[@]}" start alarms
  # raised by the first pass; it clears after the critical off-delay (30 s) on the passes that follow, so it is looked
  # for open or cleared
  raised() {
    psql_as postgres postgres_password "SELECT severity FROM alarms WHERE source = 'system' AND parameter = '$unchecked'
      AND opened_at > '$stopped'"
  }
  for _ in $(seq 1 60); do [ -n "$(raised)" ] && break; sleep 2; done
  [ "$(raised)" = critical ] || { echo "FAIL: no critical $unchecked alarm after the restart ($(raised))"; exit 1; }
  psql_as postgres postgres_password "SELECT a.opened_at, a.summary, c.cleared_at, c.cause FROM alarms a
    LEFT JOIN alarm_clearances c ON c.alarm_id = a.id WHERE a.parameter = '$unchecked' AND a.opened_at > '$stopped'"
  for _ in $(seq 1 60); do [ "$(health farm-ci-alarms-1)" = healthy ] && break; sleep 5; done
  [ "$(health farm-ci-alarms-1)" = healthy ] || { echo "FAIL: alarms is $(health farm-ci-alarms-1) after its start"; exit 1; }
  COMPOSE="${DC[*]}" ENV_FILE="$ENV_FILE" sh deploy/scripts/heartbeat.sh
}

mqtt() {
  local image=eclipse-mosquitto:2.0.23@sha256:6a332cc7a8dbe011cbc076180cbb76b37c6f0f55809682ea08e7980ef0112ad9
  local device=$SECRETS_DIR/mqtt-devices/sensor-ci
  sub() {  # sub NAME USER PASSWORD [--cert ... --key ...]: what mosquitto_sub says in 3 s
    local name=$1 user=$2 password=$3
    shift 3
    docker run --rm --network host -v "$SECRETS_DIR/mqtt:/ca:ro" -v "$device:/device:ro" "$image" \
      mosquitto_sub -h 127.0.0.1 -p 8883 --cafile /ca/ca.crt -u "$user" -P "$password" -t "ci/$name" -C 1 -W 3 "$@" \
      2>&1 || true
  }
  local good
  good=$(cat "$SECRETS_DIR/mqtt_ingest")
  say "no client certificate: refused at the TLS handshake"
  out=$(sub nocert ingest "$good")
  echo "$out"
  if echo "$out" | grep -qi 'timed out'; then echo "FAIL: a client without a certificate was let in"; exit 1; fi
  say "a client certificate and a wrong password: refused by the broker"
  out=$(sub wrongpw ingest wrong-password --cert /device/client.crt --key /device/client.key)
  echo "$out"
  echo "$out" | grep -qi 'not authori' || { echo "FAIL: a wrong password was not refused"; exit 1; }
  say "a client certificate and the right password: connected (then 3 s of silence)"
  out=$(sub good ingest "$good" --cert /device/client.crt --key /device/client.key)
  echo "$out"
  echo "$out" | grep -qi 'timed out' || { echo "FAIL: a device with a certificate and its password was not let in"; exit 1; }
}

backup() {
  say "the archive_command flushes each segment and its folder (sync) before the database counts it archived"
  "${DC[@]}" exec -T db sh -c 'PGPASSWORD=$(head -n 1 /run/secrets/postgres_password) psql -X -h 127.0.0.1 -U postgres -d "$POSTGRES_DB" -At -c "SHOW archive_command"' \
    | tee "$T/archive_command"
  grep -q 'sync /wal-archive/%f.tmp && mv' "$T/archive_command" && grep -q '&& sync /wal-archive;' "$T/archive_command" \
    || { echo "FAIL: the archive_command does not flush"; exit 1; }
  say "a WAL segment shorter than 16 MiB in the archive: the ship refuses it and ships nothing"
  "${DC[@]}" exec -T -u root db sh -c 'head -c 1000 /dev/zero > /wal-archive/0000000100000000000000FE && chown postgres /wal-archive/0000000100000000000000FE'
  if "${DC[@]}" exec -T backup sh /usr/local/lib/balik-backup/agent.sh ship > "$T/short.out" 2>&1; then
    cat "$T/short.out"; echo "FAIL: a short segment was shipped"; exit 1
  fi
  grep 'not 16 MiB' "$T/short.out"
  "${DC[@]}" exec -T -u root db rm -f /wal-archive/0000000100000000000000FE
  backup_locked
  # The dump's row counts are taken in the dump's own snapshot (deploy/backup/agent.sh dump), so they are its rows
  # however busy the database is: every service runs, and a writer adds a reading every few milliseconds meanwhile.
  # The restore step compares them with the restored rows; counts taken beside the snapshot would differ there.
  say "dump, base backup and ship now, every service running and a writer adding readings meanwhile"
  local written before
  "${DC[@]}" exec -T -e PGAPPNAME=stack-writer db sh -c 'PGPASSWORD=$(head -n 1 /run/secrets/db_ingest_password) \
    psql -X -q -h db -U sensors_ingest -d "$POSTGRES_DB" -c "DO \$\$ BEGIN FOR i IN 1..200000 LOOP
      INSERT INTO sensors_reading (channel_no, ts, value) VALUES (777, now(), i); COMMIT; PERFORM pg_sleep(0.005);
    END LOOP; END \$\$"' > "$T/writer.out" 2>&1 &
  local writer=$!
  for _ in $(seq 1 30); do
    [ "$(psql_as balik_backup db_backup_password "SELECT count(*) > 0 FROM sensors_reading WHERE channel_no = 777")" = t ] \
      && break
    sleep 1
  done
  before=$(psql_as balik_backup db_backup_password "SELECT count(*) FROM sensors_reading WHERE channel_no = 777")
  "${DC[@]}" exec -T backup sh /usr/local/lib/balik-backup/agent.sh now
  written=$(psql_as balik_backup db_backup_password "SELECT count(*) FROM sensors_reading WHERE channel_no = 777")
  psql_as postgres postgres_password "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity
    WHERE application_name = 'stack-writer'" > /dev/null
  wait "$writer" || true
  echo "the writer added $(( written - before )) readings while the dump, the base backup and the ship ran"
  [ "$(( written - before ))" -gt 0 ] || { cat "$T/writer.out"; echo "FAIL: nothing was written during the dump"; exit 1; }
  "${DC[@]}" exec -T backup sh -c 'grep "^sensors_reading " "$(ls -1 /backups/dumps/balik-*Z.dump | tail -n 1).counts"'
  say "a marker row after the base backup, its WAL archived, shipped (the point-in-time step looks for it)"
  psql_as sensors_ingest db_ingest_password "INSERT INTO sensors_reading (channel_no, ts, value) VALUES (424242, now(), 42)"
  segment=$("${DC[@]}" exec -T db sh -c 'PGPASSWORD=$(head -n 1 /run/secrets/postgres_password) psql -X -h 127.0.0.1 -U postgres -d "$POSTGRES_DB" -At -c "SELECT pg_walfile_name(pg_switch_wal())"')
  echo "switched out of $segment"
  for _ in $(seq 1 60); do
    archived=$("${DC[@]}" exec -T db sh -c 'PGPASSWORD=$(head -n 1 /run/secrets/postgres_password) psql -X -h 127.0.0.1 -U postgres -d "$POSTGRES_DB" -At -c "SELECT last_archived_wal FROM pg_stat_archiver"')
    if [ -n "$archived" ] && [[ ! "$archived" < "$segment" ]]; then break; fi
    sleep 2
  done
  echo "last archived: $archived"
  [[ ! "$archived" < "$segment" ]] || { echo "FAIL: $segment was not archived"; exit 1; }
  "${DC[@]}" exec -T backup sh /usr/local/lib/balik-backup/agent.sh ship
  "${DC[@]}" exec -T backup sh /usr/local/lib/balik-backup/agent.sh snapshots
  "${DC[@]}" exec -T backup sh /usr/local/lib/balik-backup/agent.sh health
  backup_proof
  go_live
}

go_live() {
  # The one command before going live, on a stack that is no farm's: what it lacks must be named, each once and nothing
  # else. The runner's own host (its clock, updates, ssh and Docker) is asked and shown, and may be whatever it is.
  say "what is missing before going live (scripts/go-live.sh): this stack's own gaps, by name, and no other"
  local out=$T/go-live.out begun
  begun=$(date +%s)
  if sudo env COMPOSE="${DC[*]}" ENV_FILE="$ENV_FILE" sh deploy/scripts/go-live.sh > "$out" 2>&1; then
    cat "$out"; echo "FAIL: nothing missing on a stack without a monitor and a channel"; exit 1
  fi
  sed 's/^FAIL  /expected: missing: /' "$out"
  echo "answered in $(( $(date +%s) - begun )) s"
  sed '/^== Missing/,$d' "$out" | grep '^FAIL  ' \
    | grep -vE '^FAIL  (the clock is|unattended security|sshd? |ssh lets|Docker Engine )' | cut -c7- \
    | sed 's/ is not enabled (.*/ is not enabled/' | sort > "$T/go-live.missing"
  sort > "$T/go-live.expected" <<EOF
$ENV_FILE is readable for others: chmod 600 $ENV_FILE
DJANGO_HSTS_SECONDS is 3600: 31536000 once https is confirmed
HEARTBEAT_URL is not set in $ENV_FILE
HEARTBEAT_FAIL_URL is not set in $ENV_FILE
HEARTBEAT_REQUIRE_DEADMAN=1 is not in $ENV_FILE
HEARTBEAT_REQUIRE_KEPT_LOSS_CHECK=1 is not in $ENV_FILE
alarms dead man: none (ALARM_DEADMAN_URL unset): nobody is called when the server or the worker dies
kept loss check: none (HEARTBEAT_KEPT_LOSS_URL and HEARTBEAT_KEPT_LOSS_FAIL_URL unset): a loss not acknowledged is said on the main check, and holds it down
no notification channel is connected: the console tells nobody of an alarm
the MQTT CA's ca.key is still on this server: move it off
balik-docker-user is not enabled
balik-heartbeat.timer is not enabled
EOF
  diff "$T/go-live.expected" "$T/go-live.missing" || { echo "FAIL: not what this stack lacks (< expected, > said)"; exit 1; }
}

backup_proof() {
  local agent=/usr/local/lib/balik-backup/agent.sh rows said
  say "the backup proves itself: that snapshot's dump restored by the service proof in a database of its own, and counted"
  "${DC[@]}" exec -T proof sh $agent proof
  said=$("${DC[@]}" exec -T proof sh $agent proof-health)
  rows=$("${DC[@]}" exec -T backup sh -c 'cat "$(ls -1 /backups/dumps/balik-*Z.dump | tail -n 1).counts"' \
    | awk '!/^chunks:/ {n++; s += $2} END {print "(" n " tables, " s " rows)"}')
  echo "$said"
  case "$said" in "ok the dump of "*"$rows"*) ;; *) echo "FAIL: expected ok, with $rows"; exit 1 ;; esac
  "${DC[@]}" exec -T proof sh -c '[ ! -e /proof/work ] && ! pgrep -x postgres' || { echo "FAIL: the proof left something behind"; exit 1; }
  say "no room for it: not started, and the heartbeat says so"
  refused "not started: the disk is" "${DC[@]}" exec -T -e HEARTBEAT_DISK_PERCENT=1 proof sh $agent proof
  heartbeat_red "^FAIL  backup proof: failed at .*: not started: the disk is" "a proof without room"
  say "a snapshot whose dump lacks a row of its counts: the proof fails and names the table"
  "${DC[@]}" exec -T backup sh -c 'cd /backups/dumps && f=$(ls -1 balik-*Z.dump | tail -n 1).counts && cp "$f" /tmp/counts.kept \
    && awk '"'"'$1 == "sensors_reading" {$2 += 1} {print}'"'"' /tmp/counts.kept > "$f" && sh '"$agent"' ship'
  refused "+sensors_reading " "${DC[@]}" exec -T proof sh $agent proof
  heartbeat_red "^FAIL  backup proof: failed at .*: row counts differ from .*+sensors_reading " "a proof that found a row missing"
  "${DC[@]}" exec -T backup sh -c 'cd /backups/dumps && cp /tmp/counts.kept "$(ls -1 balik-*Z.dump | tail -n 1).counts" && sh '"$agent"' ship'
  "${DC[@]}" exec -T proof sh $agent proof
  for _ in $(seq 1 70); do [ "$(health farm-ci-proof-1)" = healthy ] && break; sleep 5; done
  COMPOSE="${DC[*]}" ENV_FILE="$ENV_FILE" sh deploy/scripts/heartbeat.sh | grep "^ok    backup proof: the dump of "
}

backup_locked() {
  # The dump's holder (deploy/backup/agent.sh snapshot_open) takes ACCESS SHARE on every table in one DO block, within
  # the 60 s the dump waits for it. A table it cannot have ends the block, and the whole block, not each LOCK alone,
  # must end inside that wait, so a holder never outlives the dump that gave up on it, holding the locks it had
  # (review 4, R4-1). Two tables of the stack's own, the first the holder's loop meets held by another session for
  # 40 s and the second for 100 s: the holder has the first at 40 s and then waits for the second. The dump fails, its
  # holder cut by the block's time limit (named in the failure), and no session of the holder is left behind.
  say "a dump whose tables stay locked gives up within its wait, and leaves no session holding their locks"
  psql_as balik_owner db_owner_password "CREATE TABLE stack_lock_one (id int); CREATE TABLE stack_lock_two (id int)" > /dev/null
  local first second one two took left
  # in the order the holder's loop meets them: pg_class's own order (its rows' places), which its scan follows
  first=$(psql_as postgres postgres_password "SELECT relname FROM pg_class
    WHERE relname IN ('stack_lock_one', 'stack_lock_two') ORDER BY ctid LIMIT 1")
  second=$(psql_as postgres postgres_password "SELECT relname FROM pg_class
    WHERE relname IN ('stack_lock_one', 'stack_lock_two') ORDER BY ctid OFFSET 1")
  echo "held: $first for 40 s, then $second for 100 s"
  psql_as balik_owner db_owner_password "BEGIN; LOCK TABLE $first IN ACCESS EXCLUSIVE MODE; SELECT pg_sleep(40); COMMIT" \
    > /dev/null 2>&1 &
  one=$!
  psql_as balik_owner db_owner_password "BEGIN; LOCK TABLE $second IN ACCESS EXCLUSIVE MODE; SELECT pg_sleep(100); COMMIT" \
    > /dev/null 2>&1 &
  two=$!
  for _ in $(seq 1 30); do
    [ "$(psql_as postgres postgres_password "SELECT count(*) FROM pg_locks l JOIN pg_class c ON c.oid = l.relation
      WHERE c.relname IN ('stack_lock_one', 'stack_lock_two') AND l.mode = 'AccessExclusiveLock' AND l.granted")" = 2 ] \
      && break
    sleep 1
  done
  took=$(date +%s)
  if "${DC[@]}" exec -T backup sh /usr/local/lib/balik-backup/agent.sh dump > "$T/locked-dump.out" 2>&1; then
    cat "$T/locked-dump.out"; echo "FAIL: a dump ran while its tables stayed locked"; exit 1
  fi
  took=$(( $(date +%s) - took ))
  left=$(psql_as postgres postgres_password "SELECT count(*) FROM pg_stat_activity
    WHERE pid <> pg_backend_pid() AND query LIKE 'DO \$\$ DECLARE t text;%' AND state = 'active'")
  sed 's/^/expected: /' "$T/locked-dump.out"
  echo "the dump gave up after $took s; holder sessions left: $left"
  psql_as postgres postgres_password "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity
    WHERE pid <> pg_backend_pid() AND (query LIKE '%pg_sleep(100)%' OR query LIKE 'DO \$\$ DECLARE t text;%')" > /dev/null
  wait "$one" || true
  wait "$two" || true
  psql_as balik_owner db_owner_password "DROP TABLE stack_lock_one, stack_lock_two" > /dev/null
  [ "$left" = 0 ] || { echo "FAIL: the dump's holder outlived the dump, holding its locks"; exit 1; }
  grep -q "the snapshot's tables could not be locked" "$T/locked-dump.out" \
    && grep -q "canceling statement due to statement timeout" "$T/locked-dump.out" \
    || { echo "FAIL: the holder was not ended by its block's time limit"; exit 1; }
  [ "$took" -le 75 ] || { echo "FAIL: the dump took $took s to give up (its wait is 60 s)"; exit 1; }
}

restore() {
  say "a server that tests a restore (deploy/restore-test.yml laid over): no alarm worker to start, ever"
  if "${RC[@]}" config --services | grep -x alarms > /dev/null; then echo "FAIL: a restore-test server would start the alarm worker"; exit 1; fi
  "${RC[@]}" config --services | tr '\n' ' '; echo
  say "the way a test server takes it: COMPOSE_FILE in its settings file, from deploy/; a worker named anyway refuses"
  sed -e 's/^COMPOSE_PROJECT_NAME=.*/COMPOSE_PROJECT_NAME=farm-restore/' "$ENV_FILE" > "$T/restore-test.env"
  echo "COMPOSE_FILE=compose.yml:ci/compose.ci.yml:restore-test.yml" >> "$T/restore-test.env"
  if (cd deploy && docker compose --env-file "$T/restore-test.env" config --services) | grep -x alarms > /dev/null; then
    echo "FAIL: COMPOSE_FILE in the settings file did not keep the worker out"; exit 1
  fi
  local refused_out
  if refused_out=$(cd deploy && docker compose --env-file "$T/restore-test.env" run --rm -T --no-deps alarms 2>&1); then
    echo "$refused_out"; echo "FAIL: the alarm worker ran on a restore-test server"; exit 1
  fi
  echo "$refused_out" | grep "runs no alarm worker" | sed 's/^/expected: /'
  echo "$refused_out" | grep -q "runs no alarm worker" || { echo "$refused_out"; echo "FAIL: not refused as such"; exit 1; }
  # and started the way the docs start it (`dc up -d alarms`): `run` never reads `restart:`, `up` does; the container
  # refuses, ends with 1 and is not started again (review 4, R4-6)
  say "a worker started with up -d on a restore-test server refuses, ends with 1 and is not started again"
  (cd deploy && docker compose --env-file "$T/restore-test.env" up -d --no-deps alarms)
  local state=""
  for _ in $(seq 1 30); do
    state=$(docker inspect -f '{{.State.Status}} {{.State.ExitCode}} {{.RestartCount}}' farm-restore-alarms-1 2>/dev/null \
      || echo missing)
    case "$state" in exited\ *) break ;; esac
    sleep 1
  done
  sleep 10                                     # time for a restart policy to start it again, were there one
  state=$(docker inspect -f '{{.State.Status}} {{.State.ExitCode}} {{.RestartCount}}' farm-restore-alarms-1)
  echo "the worker container: status, exit code, restarts: $state"
  [ "$state" = "exited 1 0" ] || { echo "FAIL: expected it exited with 1 and never restarted"; exit 1; }
  docker logs farm-restore-alarms-1 2>&1 | grep "runs no alarm worker" | sed 's/^/expected: /'
  docker logs farm-restore-alarms-1 2>&1 | grep "runs no alarm worker" > /dev/null || { echo "FAIL: it did not say why"; exit 1; }
  docker rm -f farm-restore-alarms-1 > /dev/null
  say "a second, empty installation: its database made by the image's first start"
  "${RC[@]}" up -d --wait db
  say "the latest snapshot fetched from the repository (decrypted with the repository's password)"
  "${RC[@]}" run --rm -T --no-deps restore fetch latest /backups/restore
  dump=$("${RC[@]}" run --rm -T --no-deps --entrypoint sh restore -c 'ls -1 /backups/restore/backups/dumps/balik-*Z.dump | tail -n 1')
  echo "dump: $dump"
  say "the dump restored as the superuser, then every table's row count compared with the backup's"
  "${RC[@]}" run --rm -T --no-deps restore restore-dump "$dump"
  "${RC[@]}" run --rm -T --no-deps restore verify-counts "$dump.counts"
  say "the application on the restored database: every migration applied (migrate --check)"
  "${RC[@]}" run --rm -T manage python manage.py migrate --check
  say "what the release does after a restore: every stored figure built again, once"
  "${RC[@]}" run --rm -T --no-deps release python manage.py core_rev_rebuild --after-restore > "$T/rebuilt.out"
  "${RC[@]}" run --rm -T --no-deps release python manage.py core_rev_rebuild --after-restore >> "$T/rebuilt.out"
  cat "$T/rebuilt.out"
  grep -q '^Every revision is now' "$T/rebuilt.out" || { echo "FAIL: the restore left no mark for the release"; exit 1; }
  grep -q '^No restored dump waits for it' "$T/rebuilt.out" || { echo "FAIL: the mark is still there after the rebuild"; exit 1; }
  say "the stack's mark not carried by the restore (pg_restore without --create applies no database comment): seeder refused"
  refused "does not carry the stack's mark" "${RC[@]}" run --rm -T manage python manage.py seed_stack_proof --by ci-admin
  say "a repository that cannot be read fails the prune check and records no success: missing, wrong password, no network"
  local agent=/usr/local/lib/balik-backup/agent.sh case_env
  for case_env in "RESTIC_REPOSITORY=/offsite/no-such-repository" "RESTIC_PASSWORD_FILE=/tmp/wrong-password" \
                  "RESTIC_REPOSITORY=rest:http://backup.invalid:8000/farm-ci/main/"; do
    before_ok=$("${DC[@]}" exec -T backup sh -c 'cat /backups/state/prunecheck.ok 2>/dev/null || echo none')
    if "${DC[@]}" exec -T -e "$case_env" -e BACKUP_LIST_TIMEOUT=60 backup sh -c \
        "echo wrong > /tmp/wrong-password && sh $agent prunecheck" > "$T/prunecase.out" 2>&1; then
      cat "$T/prunecase.out"; echo "FAIL: the prune check passed with $case_env"; exit 1
    fi
    grep -q "could not be read" "$T/prunecase.out" || { cat "$T/prunecase.out"; echo "FAIL: no reason with $case_env"; exit 1; }
    after_ok=$("${DC[@]}" exec -T backup sh -c 'cat /backups/state/prunecheck.ok 2>/dev/null || echo none')
    [ "$before_ok" = "$after_ok" ] || { echo "FAIL: $case_env recorded a success"; exit 1; }
    "${DC[@]}" exec -T backup test -f /backups/state/prunecheck.failed || { echo "FAIL: $case_env left no failure"; exit 1; }
    echo "ok    $case_env: refused, no success recorded ($(grep -o 'could not be read.*' "$T/prunecase.out" | head -c 120))"
  done
  "${DC[@]}" exec -T backup sh "$agent" prunecheck                           # readable again: green
  say "a month without the owner's prune: 30 snapshots dated two months back; the farm's prune check turns red"
  "${RC[@]}" run --rm -T --no-deps --entrypoint sh restore -c \
    'unset RESTIC_CACERT; for minute in $(seq 10 39); do restic backup -q --host farm-ci --tag balik --time "2026-09-01 00:$minute:00" /etc/hostname; done'
  if "${DC[@]}" exec -T backup sh /usr/local/lib/balik-backup/agent.sh prunecheck > "$T/prune.out" 2>&1; then
    cat "$T/prune.out"; echo "FAIL: an overdue prune was not seen"; exit 1
  fi
  grep "prune is overdue" "$T/prune.out"
  say "the owner's maintenance from another machine: the retention applied (forget --prune), the repository checked"
  "${RC[@]}" run --rm -T --no-deps restore restic forget --host farm-ci --tag balik --keep-hourly 48 --keep-daily 14 \
    --keep-weekly 8 --keep-monthly 12 --prune
  "${RC[@]}" run --rm -T --no-deps restore restic check --read-data-subset=10%
  latest=$("${RC[@]}" run --rm -T --no-deps restore restic snapshots --host farm-ci --latest 1 --json)
  echo "$latest" | grep -q '"short_id"' || { echo "FAIL: no snapshot left after the owner's prune"; exit 1; }
  "${DC[@]}" exec -T backup sh /usr/local/lib/balik-backup/agent.sh prunecheck
  "${DC[@]}" exec -T backup sh /usr/local/lib/balik-backup/agent.sh health
}

pitr() {
  base=$("${RC[@]}" run --rm -T --no-deps --entrypoint sh restore -c 'ls -1d /backups/restore/backups/base/balik-*Z | tail -n 1')
  echo "base backup: $base"
  docker volume create farm-pitr-data > /dev/null
  say "a data folder from the base backup, replaying the archived WAL of the snapshot"
  docker run --rm -u root --entrypoint sh -v farm-restore_backups:/backups:ro -v farm-pitr-data:/pitr balik-backup:ci \
    -c "sh /usr/local/lib/balik-backup/agent.sh prepare-pitr '$base' /backups/restore/wal-archive /pitr/data \
        && chown -R postgres:postgres /pitr/data"
  docker run -d --name farm-pitr -e PGDATA=/var/lib/postgresql/data/data -v farm-pitr-data:/var/lib/postgresql/data \
    -v farm-restore_backups:/backups:ro balik-db:ci > /dev/null
  for _ in $(seq 1 90); do
    if docker exec farm-pitr psql -X -U postgres -d balik -At -c 'SELECT pg_is_in_recovery()' 2>/dev/null | grep -qx f; then
      break
    fi
    sleep 2
  done
  docker logs --tail 15 farm-pitr
  found=$(docker exec farm-pitr psql -X -U postgres -d balik -At -c 'SELECT count(*) FROM sensors_reading WHERE channel_no = 424242')
  echo "marker rows after the point-in-time restore: $found"
  [ "$found" = 1 ] || { echo "FAIL: the marker written after the base backup is not there"; exit 1; }
  total=$(docker exec farm-pitr psql -X -U postgres -d balik -At -c 'SELECT count(*) FROM sensors_reading')
  echo "readings: $total"
}

rotate() {
  say "the app role's password rotated (scripts/rotate-db-password.sh): verifier only, no old copy, services recreated"
  old=$(cat "$SECRETS_DIR/db_app_password")
  COMPOSE="${DC[*]}" ENV_FILE="$ENV_FILE" sh deploy/scripts/rotate-db-password.sh balik_app
  new=$(cat "$SECRETS_DIR/db_app_password")
  [ "$old" != "$new" ] || { echo "FAIL: the secret file did not change"; exit 1; }
  for leftover in "$SECRETS_DIR"/db_app_password.old "$SECRETS_DIR"/.db_app_password.new; do
    if [ -e "$leftover" ]; then echo "FAIL: $leftover was left"; exit 1; fi
  done
  # over the network, from the backup container (inside the database container 127.0.0.1 is trusted by the image's
  # pg_hba, so a password is never asked there)
  signin() { printf '%s\n' "$1" | "${DC[@]}" exec -T backup sh -c \
    'read -r p; PGPASSWORD=$p psql -X -h db -U balik_app -d "$PGDATABASE" -At -c "SELECT 1"' 2>&1; }
  [ "$(signin "$new")" = 1 ] || { echo "FAIL: the new password does not sign in"; exit 1; }
  if [ "$(signin "$old")" = 1 ]; then echo "FAIL: the old password still signs in"; exit 1; fi
  echo "the new password signs in, the old one is refused"
  if "${DC[@]}" logs db 2>&1 | grep -F "$new" > /dev/null; then echo "FAIL: the new password is in the database's log"; exit 1; fi
  for _ in $(seq 1 40); do
    [ "$(health farm-ci-web-1)" = healthy ] && [ "$(health farm-ci-jobs-1)" = healthy ] \
      && [ "$(health farm-ci-alarms-1)" = healthy ] && break
    sleep 5
  done
  echo "web $(health farm-ci-web-1), jobs $(health farm-ci-jobs-1), alarms $(health farm-ci-alarms-1)"
  for service in web jobs alarms; do
    [ "$(health "farm-ci-$service-1")" = healthy ] || { echo "FAIL: $service is not healthy with the new password"; exit 1; }
  done
  [ "$(psql_as postgres postgres_password "SELECT count(*) FROM pg_stat_activity WHERE application_name = 'alarm-worker'
    AND usename = 'balik_app'")" -ge 1 ] || { echo "FAIL: the alarm worker is not signed in with the new password"; exit 1; }
  say "check-roles right after the rotation, with the database container as it was (no recreation)"
  COMPOSE="${DC[*]}" sh deploy/scripts/check-roles.sh
  upgrade
}

upgrade() {
  # The farm's own checkout, with three releases: `now` is this one, `broken` adds a migration that works and one that
  # fails, `next` keeps the first alone. Their images are built by `docker compose build`, as a farm builds them, from the
  # images of this run and the release's migrations (build.yml): the real Dockerfiles are the workflow's.
  local origin=$T/upgrade/origin farm=$T/upgrade/farm record=$T/upgrade/record env=$T/upgrade/farm.env out=$T/upgrade.out
  local last moment kept
  rm -rf "$T/upgrade"
  mkdir -p "$origin"
  tar --exclude=./.git --exclude=./node_modules -cf - . | tar -C "$origin" -xf -
  release() { git -C "$origin" add -A && git -C "$origin" -c user.name=ci -c user.email=ci@farm.ci.invalid commit -q -m "$1" && git -C "$origin" tag "$1"; }
  migration() {  # migration NAME AFTER SQL
    printf "from django.db import migrations\n\n\nclass Migration(migrations.Migration):\n    dependencies = [('core', '%s')]\n    operations = [migrations.RunSQL('%s')]\n" \
      "$2" "$3" > "$origin/core/migrations/$1.py"
  }
  git -C "$origin" init -q
  release now
  last=$(cd core/migrations && printf '%s\n' [0-9]*.py | sort | tail -n 1)
  migration 9998_stack "${last%.py}" "CREATE TABLE stack_upgrade (id int)"
  migration 9999_stack 9998_stack "SELECT 1 / 0"
  release broken
  rm "$origin/core/migrations/9999_stack.py"
  release next
  git clone -q "$origin" "$farm"
  git -C "$farm" checkout -q --detach now
  cp "$ENV_FILE" "$env"
  cat > "$T/upgrade/build.yml" <<'EOF'
x-web: &web
  build: !override
    context: ..
    dockerfile_inline: |
      FROM balik-web:ci
      COPY core/migrations/ /app/core/migrations/
services:
  release: *web
  web: *web
  manage: *web
  jobs: *web
  alarms: *web
  db: {build: !override {context: ., dockerfile_inline: "FROM balik-db:ci"}}
  backup: {build: !override {context: ., dockerfile_inline: "FROM balik-backup:ci"}}
  ingest: {build: !override {context: ., dockerfile_inline: "FROM balik-ingest:ci"}}
EOF
  # BUILDX_BUILDER: the runner's own docker, which has the images of this run (the workflow's builder has not)
  on_the_farm() {
    (cd "$farm/deploy" && sudo env SECRETS_DIR="$SECRETS_DIR" OFFSITE_DIR="$OFFSITE_DIR" UPGRADE_DIR="$record" ENV_FILE="$env" BUILDX_BUILDER=default \
      COMPOSE="docker compose --env-file $env -f compose.yml -f ci/compose.ci.yml -f $T/upgrade/build.yml" "$@")
  }
  there() { psql_as balik_backup db_backup_password "$1"; }
  psql_as sensors_ingest db_ingest_password "INSERT INTO sensors_reading (channel_no, ts, value) VALUES (515150, now(), 1)"

  # An upgrade is refused on a farm that is not well. The steps before this one turned the backup red on purpose (the prune
  # check), and its container says so until its next look, up to a minute after it was put right.
  for _ in $(seq 1 60); do [ -z "$(docker ps -q --filter name=farm-ci- --filter health=unhealthy)" ] && break; sleep 5; done
  say "an upgrade to a release whose second migration fails: it stops there, says what state the farm is in, and is half done"
  if on_the_farm sh scripts/upgrade.sh to broken > "$out" 2>&1; then cat "$out"; echo "FAIL: it went through"; exit 1; fi
  sed 's/^/expected: /' "$out"
  grep -q "withdrawals and [0-9]* fasts written to /ends/before.json" "$out" || { echo "FAIL: the withdrawals' ends were not written down by the image that ran"; exit 1; }
  grep -q "^STOPPED in step 6 start: the release step failed at the migrations" "$out" \
    && grep -q "^The farm now: .* are STOPPED: .*the release before must not be started on it" "$out" || { echo "FAIL: not told so"; exit 1; }
  if on_the_farm sh scripts/upgrade.sh state > "$out"; then cat "$out"; echo "FAIL: not told as half done"; exit 1; fi
  grep "^the upgrade from now to broken is HALF DONE since .*step 6 start" "$out"
  on_the_farm sh scripts/heartbeat.sh --say > "$out" || true
  grep "^FAIL  upgrade: the upgrade from now to broken is HALF DONE" "$out" | sed 's/^/expected: /'
  grep -q "^FAIL  upgrade: " "$out" || { cat "$out"; echo "FAIL: the heartbeat does not say it"; exit 1; }
  moment=$(sudo sed -n 's/^moment=//p' "$record/record")

  say "forward to the corrected release: the same moment to go back to, every check passed"
  on_the_farm sh scripts/upgrade.sh to next | tee "$out"
  grep -q "^DONE: the farm runs on next" "$out" && grep -q "withdrawals compared: 0 would end earlier" "$out" \
    || { echo "FAIL: not done, or the withdrawals' ends were not compared before the start"; exit 1; }
  [ "$(sudo sed -n 's/^moment=//p' "$record/record")" = "$moment" ] || { echo "FAIL: the moment to go back to was taken anew"; exit 1; }
  [ "$(there "SELECT to_regclass('stack_upgrade') IS NOT NULL")" = t ] || { echo "FAIL: the release's migration did not run"; exit 1; }
  docker inspect -f '{{.Config.Image}}' farm-ci-web-1 | grep -x balik-web:next
  on_the_farm sh scripts/upgrade.sh state

  say "a row after the upgrade; going back wants the moment typed, and does nothing without it"
  psql_as sensors_ingest db_ingest_password "INSERT INTO sensors_reading (channel_no, ts, value) VALUES (515151, now(), 1)"
  if echo yes | on_the_farm sh scripts/upgrade.sh back > "$out" 2>&1; then cat "$out"; echo "FAIL: it went back unasked"; exit 1; fi
  sed 's/^/expected: /' "$out"
  grep -q "Not typed: nothing was done." "$out" && [ "$(there "SELECT count(*) FROM sensors_reading WHERE channel_no = 515151")" = 1 ] \
    || { echo "FAIL: something was done"; exit 1; }
  say "typed: the database of that moment on the release before"
  sed -n 's/^Type that moment, \(.*\), to go back.*/\1/p' "$out" | on_the_farm sh scripts/upgrade.sh back
  [ "$(there "SELECT string_agg(DISTINCT channel_no::text, ' ') FROM sensors_reading WHERE channel_no IN (515150, 515151)")" = 515150 ] \
    || { echo "FAIL: not the rows of that moment"; exit 1; }
  [ "$(there "SELECT to_regclass('stack_upgrade') IS NULL")" = t ] || { echo "FAIL: the release's table is still there"; exit 1; }
  docker inspect -f '{{.Config.Image}}' farm-ci-web-1 | grep -x balik-web:ci
  grep "^WEB_IMAGE=balik-web:ci$" "$env"
  kept=$(sudo sed -n 's/^kept=//p' "$record/record")
  docker run --rm -v "$kept:/kept:ro" --entrypoint cat balik-db:ci /kept/PG_VERSION
  on_the_farm sh scripts/heartbeat.sh --say | grep "^ok    upgrade: none half done (the upgrade from now to next was taken back"
}

# docs/ops/upgrade.md's move of the shared development database, on a copy of it made the way it was made: the old
# image as docker-compose.yml starts it (role, database and password balik), every migration of the project run on it
# by the project's own image, as the development server ran them, and real data: readings with compressed chunks, the
# hour rollup refreshed, water samples (a hypertable whose chunks carry the revision triggers, core/rev.py). Steps:
#   tsmove  another database with a water chunk refused by name; a failed dump left as .partial; the move exactly as
#           upgrade.md runs it; a second move refused, nothing written
#   tsback  the way back: refused without room on Docker's disk; a failing one cleans up after itself; the real one
#           restores the roles first and leaves a cluster the development stack signs in to with its own password
#   tshalf  a move stopped half-way (on a copy taken before the move): the next move refuses and says how to go on,
#           `resume` finishes it; a stop at the jobs' wait is closed by `close`
#   tsearly the server recreated on the new image before the move (another copy): the move takes the dump on the
#           extension's own release, and the way back restores that dump on the old image
TS_OLD=timescale/timescaledb:2.17.2-pg17@sha256:3324f81ca7f84cdc2dc4497863b3798ababa8ce130c5b59d73f0b40e3a34148e
TS_NEW=timescale/timescaledb:2.32.1-pg17@sha256:2f5e6969faa5cd7f4b075d65f124e30dc50d456b7b807e5c1acd9d51ba7df51c
TS_MOVE=deploy/scripts/timescaledb-move.sh
ts_run() {  # ts_run NAME VOLUME IMAGE: the command that starts a database container as docker-compose.yml does
  echo "docker run -d --name $1 --network tsmove-net -e POSTGRES_USER=balik -e POSTGRES_DB=balik" \
    "-e POSTGRES_PASSWORD=balik -v $2:/var/lib/postgresql/data $3 postgres -c timescaledb.telemetry_level=off > /dev/null"
}
ts_manage() {  # ts_manage HOST: manage.py of the project's image against the database container HOST, as balik
  echo "docker run --rm -i --network tsmove-net -e DB_HOST=$1 -e DB_PORT=5432 -e DJANGO_DEBUG=1 balik-web:ci python manage.py"
}
ts_wait() {  # ts_wait NAME [first]: the server answers (a first start makes the database on a server of its own first)
  if [ "${2:-}" = first ]; then
    for _ in $(seq 1 120); do docker logs "$1" 2>&1 | grep 'init process complete' > /dev/null && break; sleep 2; done
  fi
  for _ in $(seq 1 60); do docker exec "$1" pg_isready -q -U balik && return 0; sleep 2; done
  echo "FAIL: $1 did not start"; docker logs --tail 30 "$1"; exit 1
}
ts_sql() { docker exec -i "$1" psql -X -q -U balik -d balik -v ON_ERROR_STOP=1 -At "${@:2}"; }
ts_files() { (cd "$1" && sha256sum -- * | sort); }

tsmove() {
  say "the development database as it is: the old image (2.17.2), every migration of the project, real data"
  docker network create tsmove-net > /dev/null
  docker volume create tsmove-data > /dev/null
  sh -c "$(ts_run tsmove tsmove-data "$TS_OLD")"
  ts_wait tsmove first
  sh -c "$(ts_manage tsmove) \"\$@\"" manage migrate --no-input -v 0
  say "water samples on two days (a chunk of a hypertable with the revision triggers), by the write path"
  sh -c "$(ts_manage tsmove) \"\$@\"" manage shell -c '
from datetime import timedelta
from decimal import Decimal as D
from django.contrib.auth import get_user_model
from django.utils import timezone
from farm.models import ProductionDepartment, Site
from farm.tests.helpers import point_of
from farm.tests.test_stock import make_unit
from farm.water import services
# the writer may record (farm/water/services.py asks who may since a039d48c): an account with every right, no password
user = get_user_model().objects.create_superuser("tsmove", "tsmove@farm.ci.invalid", None)
hall = ProductionDepartment.objects.create(site=Site.objects.create(name="Move", code="MV"), name="Hall A", code="HA")
point = point_of(make_unit("T-01", hall))
for days in (1, 20):
    services.record(user, point=point, measured_at=timezone.now() - timedelta(days=days), source="manual",
                    values={"temperature_c": D("12.0")})
'
  say "readings for 60 days, the chunks older than 14 days compressed, every continuous aggregate refreshed"
  ts_sql tsmove <<'SQL'
INSERT INTO sensors_reading (channel_no, ts, value)
  SELECT 1, ts, 7 + random() FROM generate_series(now() - interval '60 days', now(), interval '10 minutes') AS ts;
SELECT count(compress_chunk(c, if_not_compressed => true)) FROM show_chunks('sensors_reading', older_than => interval '14 days') AS c;
SELECT format('CALL refresh_continuous_aggregate(%L, NULL, NULL)', format('%I.%I', view_schema, view_name))
  FROM timescaledb_information.continuous_aggregates
\gexec
SQL
  ts_sql tsmove -c "SELECT 'chunk triggers', count(*) FROM pg_trigger t JOIN pg_inherits i ON i.inhrelid = t.tgrelid
    WHERE i.inhparent = 'water_measurements'::regclass AND t.tgname LIKE 'core\_rev\_%'"
  say "two copies of it, taken before the move: the stopped move (tshalf), the server recreated first (tsearly)"
  docker stop tsmove > /dev/null
  for copy in tsmove-half tsmove-early; do
    docker volume create "$copy" > /dev/null
    docker run --rm -v tsmove-data:/from:ro -v "$copy:/to" --entrypoint sh "$TS_OLD" -c 'cp -a /from/. /to/'
  done
  docker start tsmove > /dev/null
  ts_wait tsmove
  mkdir -p "$T/tsmove"
  local before
  export DB_EXEC="docker exec -i tsmove" MANAGE
  export RECREATE="docker rm -f tsmove > /dev/null && $(ts_run tsmove tsmove-data "$TS_NEW")"
  MANAGE=$(ts_manage tsmove)

  say "another database of the server with a water chunk (a stale copy): the move refuses it by name, writing nothing"
  # a template has no other session: none may come in (the job scheduler would), the ones there are ended
  ts_sql tsmove -d postgres -c 'ALTER DATABASE balik WITH ALLOW_CONNECTIONS false' \
    -c "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE datname = 'balik'" \
    -c 'CREATE DATABASE stale_copy TEMPLATE balik' -c 'ALTER DATABASE balik WITH ALLOW_CONNECTIONS true' > /dev/null
  if sh "$TS_MOVE" move "$T/tsmove" dev > "$T/tsmove-other.out" 2>&1; then
    cat "$T/tsmove-other.out"; echo "FAIL: a move ran with another database holding revision triggers"; exit 1
  fi
  cat "$T/tsmove-other.out"
  grep -q 'stale_copy' "$T/tsmove-other.out" || { echo "FAIL: the refusal does not name the database"; exit 1; }
  [ -z "$(ls "$T/tsmove")" ] || { echo "FAIL: the refused move wrote a file"; ls -l "$T/tsmove"; exit 1; }
  ts_sql tsmove -d postgres -c 'DROP DATABASE stale_copy WITH (FORCE)' > /dev/null

  say "a dump that fails half-way: its file is named .partial, no dump or facts that look whole, no record"
  printf '%s\n' 'if [ "$1" = pg_dump ]; then docker exec -i tsmove "$@" | head -c 100000; exit 1; fi' \
    'exec docker exec -i tsmove "$@"' > "$T/dump-fails.sh"
  if DB_EXEC="sh $T/dump-fails.sh" sh "$TS_MOVE" move "$T/tsmove" dev > "$T/tsmove-dump.out" 2>&1; then
    cat "$T/tsmove-dump.out"; echo "FAIL: a move ran over a failed dump"; exit 1
  fi
  tail -n 5 "$T/tsmove-dump.out"
  ls -l "$T/tsmove"
  ls "$T"/tsmove | grep -q '\.dump\.partial$' || { echo "FAIL: no .partial dump"; exit 1; }
  if ls "$T"/tsmove | grep -Eq '\.(dump|facts|roles\.sql)$|unfinished'; then
    echo "FAIL: a failed dump left a whole-looking file or a record"; exit 1
  fi
  rm -f "$T"/tsmove/*.partial

  say "the move, exactly as docs/ops/upgrade.md runs it (with this runner's container names)"
  sh "$TS_MOVE" move "$T/tsmove" dev
  ls -l "$T/tsmove"
  [ "$(ts_sql tsmove -c "SELECT extversion FROM pg_extension WHERE extname = 'timescaledb'")" = 2.32.1 ] \
    || { echo "FAIL: not on 2.32.1"; exit 1; }
  ls "$T"/tsmove | grep -Eq '^dev-before-[0-9]{8}-[0-9]{6}\.dump$' || { echo "FAIL: the dump is not named to the second"; exit 1; }
  for kind in facts roles.sql; do
    ls "$T"/tsmove | grep -Eq "^dev-before-[0-9]{8}-[0-9]{6}\.$kind\$" || { echo "FAIL: no $kind beside the dump"; exit 1; }
  done
  ls "$T"/tsmove | grep -Eq '^dev-after-[0-9]{8}-[0-9]{6}\.dump$' || { echo "FAIL: no dump on the new release"; exit 1; }
  if ls "$T"/tsmove | grep -q unfinished; then echo "FAIL: a finished move left its record"; exit 1; fi
  say "the move again, on the moved database: refused, nothing written"
  local before
  before=$(ts_files "$T/tsmove")
  if DB_EXEC="docker exec -i tsmove" RECREATE=false MANAGE="$(ts_manage tsmove)" \
      sh "$TS_MOVE" move "$T/tsmove" dev > "$T/tsmove-again.out" 2>&1; then
    cat "$T/tsmove-again.out"; echo "FAIL: a second move ran"; exit 1
  fi
  cat "$T/tsmove-again.out"
  grep -q 'already' "$T/tsmove-again.out" || { echo "FAIL: the refusal does not say why"; exit 1; }
  [ "$before" = "$(ts_files "$T/tsmove")" ] || { echo "FAIL: the refused move wrote or changed a file"; exit 1; }
}

tsback() {
  local dump facts
  dump=$(ls "$T"/tsmove/dev-before-*.dump)
  facts="${dump%.dump}.facts"
  say "the way back, as upgrade.md says: the database stopped first"
  docker stop tsmove > /dev/null
  say "a way back without room for its copy on Docker's disk: refused first, no volume, no container"
  if DB_EXEC=unused MANAGE="$(ts_manage tsmove)" BACK_NETWORK=tsmove-net BACK_ALIAS=tsmove BACK_ROOM_FACTOR=100000000 \
      sh "$TS_MOVE" back "$dump" "$facts" "$TS_OLD" "$TS_NEW" tsmove-back-room > "$T/tsback-room.out" 2>&1; then
    cat "$T/tsback-room.out"; echo "FAIL: a way back ran without the room it needs"; exit 1
  fi
  cat "$T/tsback-room.out"
  grep -q 'room' "$T/tsback-room.out" || { echo "FAIL: the refusal does not say why"; exit 1; }
  if docker volume inspect tsmove-back-room > /dev/null 2>&1 || [ -n "$(docker ps -aq --filter name='^timescaledb-back$')" ]; then
    echo "FAIL: the refused way back made a volume or a container"; exit 1
  fi
  say "a way back that fails (a dump cut short) removes its container and says how to remove the new volume"
  mkdir -p "$T/tsback-bad"
  head -c 200000 "$dump" > "$T/tsback-bad/cut.dump"
  cp "${dump%.dump}.roles.sql" "$T/tsback-bad/cut.roles.sql" 2>/dev/null || true
  cp "$facts" "$T/tsback-bad/cut.facts"
  if DB_EXEC=unused MANAGE="$(ts_manage tsmove)" BACK_NETWORK=tsmove-net BACK_ALIAS=tsmove \
      sh "$TS_MOVE" back "$T/tsback-bad/cut.dump" "$T/tsback-bad/cut.facts" "$TS_OLD" "$TS_NEW" tsmove-back-bad \
      > "$T/tsback-bad.out" 2>&1; then
    cat "$T/tsback-bad.out"; echo "FAIL: a cut dump was restored"; exit 1
  fi
  tail -n 15 "$T/tsback-bad.out"
  [ -z "$(docker ps -aq --filter name='^timescaledb-back$')" ] || { echo "FAIL: timescaledb-back was left"; exit 1; }
  grep -q 'docker volume rm tsmove-back-bad' "$T/tsback-bad.out" || { echo "FAIL: no word on the new volume"; exit 1; }
  docker volume rm tsmove-back-bad > /dev/null
  say "the way back from the old release's dump: the roles first, the restore, the new image, the update, the checks"
  DB_EXEC=unused MANAGE="$(ts_manage tsmove)" BACK_NETWORK=tsmove-net BACK_ALIAS=tsmove \
    sh "$TS_MOVE" back "$dump" "$facts" "$TS_OLD" "$TS_NEW" tsmove-back
  say "the restored volume under the development stack's own settings: balik signs in with its own password"
  sh -c "$(ts_run tsmove-restored tsmove-back "$TS_NEW")"
  ts_wait tsmove-restored
  sh -c "$(ts_manage tsmove-restored) \"\$@\"" manage migrate --check
  sh -c "$(ts_manage tsmove-restored) \"\$@\"" manage check --database default --fail-level WARNING
  [ "$(ts_sql tsmove-restored -c "SELECT count(*) FROM pg_roles WHERE rolname = 'sensors_ingest'")" = 1 ] \
    || { echo "FAIL: sensors_ingest is not there"; exit 1; }
  echo "water samples: $(ts_sql tsmove-restored -c 'SELECT count(*) FROM water_measurements')"
  [ "$(ts_sql tsmove-restored -c 'SELECT count(*) FROM water_measurements')" = 2 ] || { echo "FAIL: samples lost"; exit 1; }
}

tshalf() {
  local manage broken before
  sh -c "$(ts_run tsmove-half tsmove-half "$TS_OLD")"
  ts_wait tsmove-half
  manage=$(ts_manage tsmove-half)
  broken="case \"\$1\" in core_rev_repair) echo 'injected: the repair stops here' >&2; exit 1;; esac; $manage"
  export DB_EXEC="docker exec -i tsmove-half"
  export RECREATE="docker rm -f tsmove-half > /dev/null && $(ts_run tsmove-half tsmove-half "$TS_NEW")"
  say "a move that stops half-way (after the update, at the repair of the revision triggers)"
  mkdir -p "$T/tshalf"
  if MANAGE="$broken" sh "$TS_MOVE" move "$T/tshalf" half > "$T/tshalf-1.out" 2>&1; then
    cat "$T/tshalf-1.out"; echo "FAIL: the injected stop did not stop the move"; exit 1
  fi
  tail -n 12 "$T/tshalf-1.out"
  grep -q "resume $T/tshalf half" "$T/tshalf-1.out" || { echo "FAIL: the stop does not say how to go on"; exit 1; }
  say "the next move sees the half-moved database, says how to go on, and writes nothing"
  before=$(ts_files "$T/tshalf")
  if MANAGE="$manage" sh "$TS_MOVE" move "$T/tshalf" half > "$T/tshalf-2.out" 2>&1; then
    cat "$T/tshalf-2.out"; echo "FAIL: a move ran over a half-moved database"; exit 1
  fi
  cat "$T/tshalf-2.out"
  grep -q "resume $T/tshalf half" "$T/tshalf-2.out" || { echo "FAIL: the refusal does not say how to go on"; exit 1; }
  [ "$before" = "$(ts_files "$T/tshalf")" ] || { echo "FAIL: the refused move wrote or changed a file"; exit 1; }
  say "resume, with no time for the jobs (JOB_WAIT_SECONDS=0): the move is done but its step 8 stops it"
  if JOB_WAIT_SECONDS=0 MANAGE="$manage" sh "$TS_MOVE" resume "$T/tshalf" half > "$T/tshalf-4.out" 2>&1; then
    cat "$T/tshalf-4.out"; echo "FAIL: the jobs were not waited for and the move passed"; exit 1
  fi
  tail -n 12 "$T/tshalf-4.out"
  grep -q "close $T/tshalf half" "$T/tshalf-4.out" || { echo "FAIL: the stop at the checks does not name close"; exit 1; }
  say "close: the checks again, with time; they pass, the record is removed and the closing is logged"
  MANAGE="$manage" sh "$TS_MOVE" close "$T/tshalf" half
  if ls "$T"/tshalf | grep -q unfinished; then echo "FAIL: a finished move left its record"; exit 1; fi
  ls "$T"/tshalf | grep -Eq '^half-before-[0-9]{8}-[0-9]{6}\.closed-[0-9]{8}-[0-9]{6}\.log$' \
    || { echo "FAIL: the closing is not logged"; ls -l "$T/tshalf"; exit 1; }
  sh -c "$manage \"\$@\"" manage check --database default --fail-level WARNING
  if MANAGE="$manage" sh "$TS_MOVE" resume "$T/tshalf" half > "$T/tshalf-3.out" 2>&1; then
    cat "$T/tshalf-3.out"; echo "FAIL: a second resume ran"; exit 1
  fi
  cat "$T/tshalf-3.out"
}

tsearly() {
  local manage dump
  say "the server recreated on the new image before the move (a docker compose up after the merge): old extension, no record"
  sh -c "$(ts_run tsmove-early tsmove-early "$TS_NEW")"
  ts_wait tsmove-early
  manage=$(ts_manage tsmove-early)
  [ "$(ts_sql tsmove-early -c "SELECT extversion FROM pg_extension WHERE extname = 'timescaledb'")" = 2.17.2 ] \
    || { echo "FAIL: the setup is not the case"; exit 1; }
  say "the move handles it: the dump on the extension's own release, then the rest"
  mkdir -p "$T/tsearly"
  DB_EXEC="docker exec -i tsmove-early" MANAGE="$manage" \
    RECREATE="docker rm -f tsmove-early > /dev/null && $(ts_run tsmove-early tsmove-early "$TS_NEW")" \
    sh "$TS_MOVE" move "$T/tsearly" early | tee "$T/tsearly.out"
  grep -q 'already runs' "$T/tsearly.out" || { echo "FAIL: the case is not named"; exit 1; }
  if ls "$T"/tsearly | grep -q unfinished; then echo "FAIL: a finished move left its record"; exit 1; fi
  say "its dump is an old-release dump: the way back restores it on the old image"
  docker stop tsmove-early > /dev/null
  dump=$(ls "$T"/tsearly/early-before-*.dump)
  DB_EXEC=unused MANAGE="$manage" BACK_NETWORK=tsmove-net BACK_ALIAS=tsmove-early \
    sh "$TS_MOVE" back "$dump" "${dump%.dump}.facts" "$TS_OLD" "$TS_NEW" tsmove-early-back
}

logs() {
  "${DC[@]}" ps -a || true
  "${DC[@]}" logs --tail 60 || true
  "${RC[@]}" logs --tail 40 2>/dev/null || true
  docker logs --tail 40 farm-pitr 2>/dev/null || true
}

down() {
  docker rm -f -v tsmove tsmove-half tsmove-early tsmove-restored timescaledb-back > /dev/null 2>&1 || true
  docker volume rm tsmove-data tsmove-half tsmove-early tsmove-early-back tsmove-back tsmove-back-bad tsmove-back-room > /dev/null 2>&1 || true
  docker network rm tsmove-net > /dev/null 2>&1 || true
  docker rm -f -v farm-pitr > /dev/null 2>&1 || true
  docker volume rm farm-pitr-data > /dev/null 2>&1 || true
  "${RC[@]}" down -v --remove-orphans || true
  "${DC[@]}" --profile ops --profile cloudflare down -v --remove-orphans || true
  docker volume ls -q | grep '^farm-ci_pgdata-replaced-' | xargs -r docker volume rm > /dev/null || true
  docker image ls --format '{{.Repository}}:{{.Tag}}' | grep -E '^balik-(web|db|backup|ingest):(broken|next)$' | xargs -r docker image rm > /dev/null || true
}

for step in "$@"; do
  "$step"
done
