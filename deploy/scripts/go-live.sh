#!/bin/sh
# What is missing before this server goes live, in about a minute (longer where years of records were brought in). As root,
# once the stack runs:
#
#   cd /opt/balik/deploy && sh scripts/go-live.sh
#
# The list is docs/ops/GO-LIVE-CHECKLIST.md, read here point by point; there is no second one. A point that a command can
# answer ends in a mark nobody sees on the page, <!-- machine: NAME WORDS; NAME WORDS -->, each a say_NAME below; `person`
# among them says that something is left to look at all the same. A point without a mark is a person's. One line each:
#   ok     as it must be
#   FAIL   missing or wrong, and what to do; what could not be asked is missing too, never passed over
#   look   to be looked at by a person: the checklist has the whole of it
# The missing ones again at the end. It exits 1 when one is missing. It only asks: nothing is started, changed or written on
# the server, and no monitor is pinged. It asks what is there already (scripts/heartbeat.sh, scripts/check-roles.sh,
# scripts/docker-user-rules.sh --check, manage.py check, the records' daily checks of web/jobs.sh); only what none of them sees, the
# host itself and the settings' own files, is looked at here.
set -u
cd "$(dirname "$0")/.." || exit 1
export ENV_FILE="${ENV_FILE:-farm.env}"
export COMPOSE="${COMPOSE:-docker compose --env-file $ENV_FILE}"
LIST=../docs/ops/GO-LIVE-CHECKLIST.md
[ -r "$ENV_FILE" ] || { echo "$ENV_FILE cannot be read: is this deploy/, and are you root?" >&2; exit 2; }
setting() {  # setting NAME DEFAULT: farm.env's, else the default
  value=$(sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1)
  echo "${value:-$2}"
}
SITE=$(setting SITE_HOST '')
SECRETS=$(setting SECRETS_DIR ./secrets)
T=$(mktemp -d) || exit 1
trap 'rm -rf "$T"' EXIT
trap 'exit 1' INT TERM
tab=$(printf '\t')
RECORDS=$(sed -n 's/^CHECKS="\(.*\)"$/\1/p' web/jobs.sh)           # what the jobs check every day (deploy/web/jobs.sh)
ok() { echo "ok    $*"; }
bad() { echo "FAIL  $*"; }
manage() { timeout -k 5 "${LIMIT:-120}" $COMPOSE exec -T jobs python manage.py "$@" 2>&1; }

# The slow questions, side by side. From go-live on a dead man and the kept loss's own check are asked for.
HEARTBEAT_REQUIRE_DEADMAN=1 HEARTBEAT_REQUIRE_KEPT_LOSS_CHECK=1 sh scripts/heartbeat.sh --say > "$T/heartbeat" 2>&1 &
sh scripts/check-roles.sh > "$T/roles" 2>&1 && : > "$T/roles.ok" &
# the records' checks, one after the other as the jobs run them every day, each with the time it has there
for name in $RECORDS; do
  case "$name" in check_withdrawal) set -- "$name" --check ;; *) set -- "$name" ;; esac
  if LIMIT=$(setting JOBS_CHECK_TIMEOUT_SECONDS 1800) manage "$@" > "$T/$name"; then : > "$T/$name.ok"; fi
done &
{ manage check --database default --fail-level WARNING > "$T/database" && : > "$T/database.ok"; } &
manage shell -v 0 -c "
from django.contrib.auth import get_user_model
from alarms.transports import connected_channels
print('admins', get_user_model().objects.filter(is_superuser=True, is_active=True).count())
print('channels', *connected_channels())" > "$T/facts" &
wait

# answered FILE WHAT: a command's outcome: `ok WHAT`, or its own words
answered() {
  if [ -e "$T/$1.ok" ]; then ok "$2"; else bad "$1: $(grep -v '^ *$' "$T/$1" | tail -n 4 | tr '\n' ' ')"; fi
}

# say_heartbeat PREFIX: the heartbeat's own lines that begin so; `rest`: those that no point of the list asks for
say_heartbeat() {
  if [ "$*" = rest ]; then
    sed -n "s/^P$tab\([^$tab]*\)$tab.*/\1/p" "$T/list" | tr ';' '\n' | sed -n 's/^ *heartbeat //p' | grep -vx 'rest *' > "$T/asked"
    lines=$(awk 'NR == FNR { asked[$0]; next } /^(ok    |FAIL  )/ { for (a in asked) if (index(substr($0, 7), a) == 1) next; print }' \
      "$T/asked" "$T/heartbeat")
  else
    lines=$(awk -v prefix="$*" '/^(ok    |FAIL  )/ && index(substr($0, 7), prefix) == 1' "$T/heartbeat")
  fi
  if [ -n "$lines" ]; then echo "$lines"; else bad "$*: scripts/heartbeat.sh says nothing of it ($(tail -n 1 "$T/heartbeat"))"; fi
}
say_roles() {
  if [ -e "$T/roles.ok" ]; then ok "database roles: every role holds"
  else grep '^FAIL' "$T/roles" || bad "database roles: $(tail -n 1 "$T/roles")"; fi
}
say_records() {
  for name in $RECORDS; do answered "$name" "$name: $(grep -v '^ *$' "$T/$name" | tail -n 1)"; done
}
say_database() { answered database "manage.py check --database default: quiet"; }
say_admins() {
  count=$(sed -n 's/^admins //p' "$T/facts")
  case "$count" in
    1|2) ok "$count platform admin(s)" ;;
    ''|*[!0-9]*) bad "the platform admins could not be asked ($(tail -n 1 "$T/facts"))" ;;
    *) bad "$count platform admins: one or two (first-admin.md)" ;;
  esac
}
say_channels() {
  if ! grep -q '^channels' "$T/facts"; then bad "the alarms' channels could not be asked ($(tail -n 1 "$T/facts"))"; return; fi
  channels=$(sed -n 's/^channels *//p' "$T/facts")
  if [ -n "$channels" ]; then ok "alarms leave by: $channels"
  else bad "no notification channel is connected: the console tells nobody of an alarm"; fi
}

say_set() {  # say_set NAME...: farm.env gives each a value
  for name in "$@"; do
    if [ -n "$(setting "$name" '')" ]; then ok "$name is set"; else bad "$name is not set in $ENV_FILE"; fi
  done
}
say_required() {  # say_required NAME...: 1 in farm.env, so that the heartbeat fails should what it asks for ever be gone
  for name in "$@"; do
    if [ "$(setting "$name" 0)" = 1 ]; then ok "$name=1"; else bad "$name=1 is not in $ENV_FILE"; fi
  done
}
say_settings() {
  left=$(grep -n '^[^#].*example' "$ENV_FILE" | cut -d= -f1 | tr '\n' ' ')
  if [ -z "$left" ]; then ok "$ENV_FILE has no example left"; else bad "$ENV_FILE still has an example's value: $left"; fi
  if [ "$(stat -c %a "$ENV_FILE")" = 600 ]; then ok "$ENV_FILE is for root alone (600)"
  else bad "$ENV_FILE is readable for others: chmod 600 $ENV_FILE"; fi
}
say_secrets() {
  mode=$(stat -c %a "$SECRETS" 2> /dev/null)
  if [ "$mode" = 700 ]; then ok "the secrets' folder is 0700"; else bad "the secrets' folder $SECRETS is not 0700 (${mode:-not there})"; fi
  case "$(cd "$SECRETS" 2> /dev/null && pwd)/" in
    /) ;;
    "$(cd .. && pwd)"/*) bad "the secrets' folder $SECRETS is inside the checkout" ;;
    *) ok "the secrets' folder is outside the checkout" ;;
  esac
}
say_files() {
  for name in email_password backup.env; do
    if [ -s "$SECRETS/$name" ]; then ok "$name is filled in"
    elif [ "$name" = email_password ] && ! grep -q '^EMAIL_HOST_PASSWORD_FILE=' "$ENV_FILE" && [ -e "$SECRETS/$name" ]; then
      ok "$name is empty: the mail server takes no sign-in"
    else bad "$SECRETS/$name is empty or not there"; fi
  done
}
say_hsts() {
  seconds=$(setting DJANGO_HSTS_SECONDS 3600)
  if [ "$seconds" = 31536000 ]; then ok "DJANGO_HSTS_SECONDS is a year"
  else bad "DJANGO_HSTS_SECONDS is $seconds: 31536000 once https is confirmed"; fi
}
say_address() {  # say_address NAME: this server's own or a private network's
  value=$(setting "$1" '')
  case "$value" in
    127.*|10.*|192.168.*|172.1[6-9].*|172.2[0-9].*|172.3[01].*|100.6[4-9].*|100.[7-9][0-9].*|100.1[01][0-9].*|100.12[0-7].*)
      ok "$1 is $value, a private address" ;;
    *) bad "$1 is ${value:-not set}: a private address, the VPN's" ;;
  esac
}
say_private() {
  if [ "$(setting PUBLIC_ACCESS_ACCEPTED 0)" = 1 ]; then
    bad "PUBLIC_ACCESS_ACCEPTED=1: anyone may reach the sign-in page (access.md, C): on purpose?"
  else ok "no public access is accepted"; fi
  say_address HTTPS_BIND
  say_address HTTP_BIND
}
say_cakey() {
  if [ -e "$SECRETS/mqtt-ca/ca.key" ]; then bad "the MQTT CA's ca.key is still on this server: move it off"
  else ok "the MQTT CA's key is not on this server"; fi
}

# asked over the network, at the address the proxy listens on, believing the console's own certificate and no other
ask_page() {  # ask_page PORT BIND URL [CURL OPTIONS...]
  port=$1 bind=$2 url=$3
  shift 3
  [ "$bind" != 0.0.0.0 ] || bind=127.0.0.1
  curl -s -m 20 --noproxy '*' --cacert "$SECRETS/tls/fullchain.pem" --resolve "$SITE:$port:$bind" "$@" "$url" 2>&1
}
say_page() {
  head=$(ask_page 443 "$(setting HTTPS_BIND 127.0.0.1)" "https://$SITE/accounts/login/" -I | tr -d '\r')
  status=$(echo "$head" | sed -n '1s/^HTTP[^ ]* \([0-9]*\).*/\1/p')
  if [ "$status" != 200 ]; then bad "https://$SITE/accounts/login/ answers ${status:-nothing (its certificate and its name?)}, not 200"; return; fi
  for name in Strict-Transport-Security Content-Security-Policy; do
    echo "$head" | grep -qi "^$name:" || { bad "https://$SITE/accounts/login/ comes without $name"; return; }
  done
  ok "https://$SITE/accounts/login/ answers 200 under its own certificate, with its security headers"
}
say_redirect() {
  answer=$(ask_page 80 "$(setting HTTP_BIND 127.0.0.1)" "http://$SITE/" -o /dev/null -w '%{http_code} %{redirect_url}')
  if [ "$answer" = "301 https://$SITE/" ]; then ok "http://$SITE/ leads to https"
  else bad "http://$SITE/ answers '$answer', not 301 to https"; fi
}

say_clock() {
  if [ "$(timedatectl show -p NTPSynchronized --value 2> /dev/null)" = yes ]; then ok "the clock is synchronised"
  else bad "the clock is not synchronised, or timedatectl could not say (install.md, 1)"; fi
}
say_updates() {
  if apt-config dump APT::Periodic::Unattended-Upgrade 2> /dev/null | grep -q '"1"'; then ok "unattended security upgrades are on"
  else bad "unattended security upgrades are not on: dpkg-reconfigure unattended-upgrades"; fi
}
say_ssh() {
  if ! rules=$(sshd -T 2> /dev/null) || [ -z "$rules" ]; then bad "sshd could not be asked (sshd -T, as root)"; return; fi
  wrong=$(echo "$rules" | grep -E '^(permitrootlogin|passwordauthentication|kbdinteractiveauthentication) ' | grep -v ' no$' | tr '\n' ' ')
  if [ -z "$wrong" ]; then ok "ssh: no root, no password"; else bad "ssh lets in more than keys: $wrong"; fi
}
at_least() { [ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | head -n 1)" = "$1" ]; }  # at_least WANTED HAS
say_docker() {
  engine=$(docker version --format '{{.Server.Version}}' 2>&1 | tail -n 1)
  compose=$(docker compose version --short 2>&1 | tail -n 1)
  if at_least 27 "$engine" && at_least 2.24 "${compose#v}"; then ok "Docker Engine $engine, compose $compose"
  else bad "Docker Engine $engine, compose $compose: 27 and 2.24 or later (install.md, 1)"; fi
}
say_unit() {
  for name in "$@"; do
    state=$(systemctl is-enabled "$name" 2>&1)
    if [ "$state" = enabled ]; then ok "$name is enabled"; else bad "$name is not enabled (${state:-systemctl could not say})"; fi
  done
}
say_firewall() { sh scripts/docker-user-rules.sh --check "$ENV_FILE" 2>&1; }

# The list, a line a point: "H<tab>heading" or "P<tab>commands<tab>its first words"
awk -v tab="$tab" '
  function out() {
    if (point == "") return
    commands = "person"
    if (match(point, /<!-- machine: .* -->/)) {
      commands = substr(point, RSTART + 14, RLENGTH - 18); point = substr(point, 1, RSTART - 1)
    }
    gsub(/\]\([^)]*\)/, "", point); gsub(/\*\*|[][`]/, "", point); gsub(/ +/, " ", point); sub(/ $/, "", point)
    if (length(point) > 150) { point = substr(point, 1, 150); sub(/ [^ ]*$/, " ...", point) }
    print "P" tab commands tab point; point = ""
  }
  /^## / { out(); print "H" tab substr($0, 4); next }
  /^- \[ \] / { out(); point = substr($0, 7); next }
  /^ *$/ { out(); next }
  point != "" { sub(/^ +/, ""); point = point " " $0 }
  END { out() }' "$LIST" > "$T/list"
while IFS="$tab" read -r kind first text; do
  if [ "$kind" = H ]; then echo; echo "== $first"; continue; fi
  while [ -n "$first" ]; do
    command=$(echo "${first%%;*}" | sed 's/^ *//; s/ *$//')
    case "$first" in *';'*) first=${first#*;} ;; *) first='' ;; esac
    # shellcheck disable=SC2086 # a name and its words, split on purpose
    if [ "$command" = person ]; then echo "look  $text"; else say_$command < /dev/null; fi
  done
done < "$T/list" | tee "$T/said"

missing=$(grep -c '^FAIL  ' "$T/said")
look=$(grep -c '^look  ' "$T/said")
echo
if [ "$missing" = 0 ]; then
  echo "go-live: nothing missing that a command can see, $look points left for a person (docs/ops/GO-LIVE-CHECKLIST.md)"
else
  echo "== Missing"
  grep '^FAIL  ' "$T/said"
  echo "go-live: $missing missing, $look points left for a person (docs/ops/GO-LIVE-CHECKLIST.md)"
  exit 1
fi
