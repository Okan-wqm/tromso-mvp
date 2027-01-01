#!/usr/bin/env bash
# security-harness/scan.sh [AREA...]: the security scan (README, Security scan). An agent (Claude Code, headless) looks
# for vulnerabilities in this checkout's committed code and in a running copy of the production stack built from it,
# one area at a time, and writes its findings with a reproduction script each; the scripts are run again on a fresh
# target by the harness, a second agent judges every finding, and the report is put together without a model.
#
#   ANTHROPIC_API_KEY=... security-harness/scan.sh                  every area (prompts/areas/), then verify and report
#   ANTHROPIC_API_KEY=... security-harness/scan.sh authz mqtt       only these areas
#   security-harness/scan.sh --list                                 the areas
#   security-harness/scan.sh --clean                                removes the images the scan built (its tags only)
#
# Settings (environment): SCAN_MODEL (claude-opus-5-5), SCAN_EFFORT (high), SCAN_BUDGET_USD (20, per area: the most one
# area's run may spend), SCAN_LANGUAGE (tr: the findings' and the report's language; en, nb), SCAN_RESET_EACH (1: a
# fresh target for every area; default one target for all areas, a fresh one for the reproductions), KEEP (1: leave
# the target running at the end), SCAN_DIR (the run's folder; default security-harness/runs/<UTC time>, which git
# ignores). ANTHROPIC_API_KEY (or ANTHROPIC_API_KEY_FILE, a file holding it) reaches the gateway container's environment
# only: it is written to no file, and the agent never holds it.
#
# What leaves the machine: the agent's conversation with the model (the code it reads, the pages and answers it gets
# from the target, all synthetic) goes to api.anthropic.com through the gateway, and nothing else. The target and the
# agent have no other way out (security-harness/compose.scan.yml). The build fetches the images and packages the
# project's own Dockerfiles name, and Claude Code from npm.
#
# The run's folder: src/ (the committed tree, read-only to the agent), secrets/ (the target's throwaway secrets, removed
# at the end), scan/ (the test accounts and the certificates the agent uses), work/ (findings, logs, report.md,
# report.sarif, report.json: kept). One scan at a time: the project name is fixed (farm-scan).
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && { pwd -W 2>/dev/null || pwd; })
HARNESS=$ROOT/security-harness
PROJECT=farm-scan
IMAGES=(balik-web:scan balik-db:scan balik-ingest:scan balik-scan-agent:local)
export MSYS_NO_PATHCONV=1

all_areas() { for file in "$HARNESS"/prompts/areas/*.md; do basename "$file" .md; done; }

case "${1:-}" in
  --list) all_areas; exit 0 ;;
  --clean)
    for image in "${IMAGES[@]}"; do docker image rm "$image" 2>/dev/null && echo "removed $image" || true; done
    exit 0 ;;
  -*) sed -n '2,12p' "$0"; exit 2 ;;
esac

areas=("$@")
[ ${#areas[@]} -gt 0 ] || mapfile -t areas < <(all_areas)
for area in "${areas[@]}"; do
  [ -f "$HARNESS/prompts/areas/$area.md" ] || { echo "no such area: $area (security-harness/scan.sh --list)" >&2; exit 2; }
done
if [ -z "${ANTHROPIC_API_KEY:-}" ] && [ -n "${ANTHROPIC_API_KEY_FILE:-}" ]; then
  ANTHROPIC_API_KEY=$(head -n 1 "$ANTHROPIC_API_KEY_FILE")
fi
[ -n "${ANTHROPIC_API_KEY:-}" ] || { echo "set ANTHROPIC_API_KEY (or ANTHROPIC_API_KEY_FILE): the gateway's key" >&2; exit 2; }
export ANTHROPIC_API_KEY
for tool in docker git openssl; do command -v "$tool" >/dev/null || { echo "$tool is needed" >&2; exit 2; }; done
if [ -n "$(docker ps -aq --filter "label=com.docker.compose.project=$PROJECT")" ]; then
  echo "a scan is already running or left behind (project $PROJECT): docker compose -p $PROJECT down -v first" >&2
  exit 1
fi

STARTED=$(date -u +%Y%m%dT%H%M%SZ)
SCAN_DIR=${SCAN_DIR:-$HARNESS/runs/$STARTED}
export SCAN_DIR
SCAN_LANGUAGE=${SCAN_LANGUAGE:-tr}
mkdir -p "$SCAN_DIR"/{src,scan/mqtt,work}
ENV_FILE=$SCAN_DIR/scan.env
DC=(docker compose -p "$PROJECT" --profile scan --env-file "$ENV_FILE" -f "$ROOT/deploy/compose.yml"
    -f "$HARNESS/compose.scan.yml")

say() { echo "== $(date -u +%H:%M:%S) $*"; }

cleanup() {
  trap '' INT TERM HUP
  if [ "${KEEP:-0}" = 1 ]; then
    say "the target is left running (KEEP=1): ${DC[*]} down -v"
  else
    "${DC[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
    rm -rf "$SCAN_DIR/secrets" "$SCAN_DIR/src"
  fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP

prepare() {
  say "the committed tree (git archive HEAD) into $SCAN_DIR/src"
  git -C "$ROOT" archive --format=tar HEAD | tar -x -C "$SCAN_DIR/src"
  git -C "$ROOT" rev-parse HEAD > "$SCAN_DIR/src/.scan-commit"
  if [ -n "$(git -C "$ROOT" status --porcelain)" ]; then
    say "NOTE: the checkout has uncommitted changes; they are not scanned (only $(cut -c1-12 "$SCAN_DIR/src/.scan-commit"))"
  fi
  say "throwaway secrets and certificates (deploy/scripts/make-secrets.sh, certs.sh)"
  export SECRETS_DIR=$SCAN_DIR/secrets
  sh "$ROOT/deploy/scripts/make-secrets.sh" >/dev/null
  sh "$ROOT/deploy/scripts/certs.sh" proxy-internal farm.scan.invalid >/dev/null
  sh "$ROOT/deploy/scripts/certs.sh" mqtt-ca >/dev/null
  sh "$ROOT/deploy/scripts/certs.sh" mqtt-server mqtt.scan.invalid >/dev/null
  sh "$ROOT/deploy/scripts/certs.sh" mqtt-device scan-device >/dev/null
  cp "$SECRETS_DIR/proxy-ca/ca.crt" "$SCAN_DIR/scan/proxy-ca.crt"
  cp "$SECRETS_DIR/mqtt/ca.crt" "$SCAN_DIR/scan/mqtt/ca.crt"
  cp "$SECRETS_DIR/mqtt-devices/scan-device/client.crt" "$SCAN_DIR/scan/mqtt/device.crt"
  cp "$SECRETS_DIR/mqtt-devices/scan-device/client.key" "$SCAN_DIR/scan/mqtt/device.key"
  chmod -R a+rX "$SCAN_DIR/scan" "$SCAN_DIR/src"
  chmod 0777 "$SCAN_DIR/work"
  cat > "$ENV_FILE" <<EOF
COMPOSE_PROJECT_NAME=$PROJECT
SITE_HOST=farm.scan.invalid
SECRETS_DIR=$SECRETS_DIR
SCAN_DIR=$SCAN_DIR
DB_NAME=security_scan
EMAIL_HOST=mail
EMAIL_PORT=1025
EMAIL_TLS=off
DEFAULT_FROM_EMAIL=farm@farm.scan.invalid
COMPANY_NAME=Scan Farm
MQTT_BIND_ADDRESS=127.0.0.1
RESTIC_REPOSITORY=/nowhere
EDGE_SUBNET=${SCAN_EDGE_SUBNET:-172.31.254.0/24}
WEB_FRONT_ADDRESS=${SCAN_WEB_FRONT_ADDRESS:-172.31.254.10}
MQTT_EDGE_SUBNET=${SCAN_MQTT_EDGE_SUBNET:-172.31.255.0/24}
WEB_IMAGE=balik-web:scan
DB_IMAGE=balik-db:scan
INGEST_IMAGE=balik-ingest:scan
BACKUP_IMAGE=balik-backup:scan
DB_MEMORY=2g
DB_SHARED_BUFFERS=256MB
WEB_MEMORY=1g
GUNICORN_WORKERS=2
SCAN_MODEL=${SCAN_MODEL:-claude-opus-5-5}
SCAN_EFFORT=${SCAN_EFFORT:-high}
SCAN_BUDGET_USD=${SCAN_BUDGET_USD:-20}
SCAN_LANGUAGE=$SCAN_LANGUAGE
EOF
}

build() {
  say "the images (the production stack's web, database and ingest, and the agent)"
  "${DC[@]}" build web db ingest agent
}

target_up() {
  say "the target: the production stack without a way out, and the gateway"
  "${DC[@]}" up -d --no-build --wait --wait-timeout 900 \
    db web jobs alarms proxy mosquitto ingest mail llm-gateway
  say "the test world and the scan's accounts (security-harness/seed.py)"
  chmod 0777 "$SCAN_DIR/scan"
  "${DC[@]}" run --rm -T --no-deps -e DJANGO_DEBUG=1 \
    -v "$HARNESS/seed.py:/harness/seed.py:ro" \
    -v "$ROOT/scripts/upgrade_rehearsal.py:/harness-lib/upgrade_rehearsal.py:ro" \
    -v "$SCAN_DIR/scan:/out" \
    release python /harness/seed.py
  chmod 0755 "$SCAN_DIR/scan"
  chmod 0444 "$SCAN_DIR/scan/accounts.json"
  say "the broker's users and topics written now (manage.py sensor_broker_sync; the jobs do it every minute)"
  "${DC[@]}" exec -T jobs python manage.py sensor_broker_sync
}

target_reset() {
  say "a fresh target"
  "${DC[@]}" down -v --remove-orphans
  rm -f "$SCAN_DIR/scan/accounts.json"
  target_up
}

agent() { "${DC[@]}" run --rm -T agent "$@"; }

prepare
build
target_up
printf '{"started": "%s", "commit": "%s", "areas": "%s", "model": "%s", "effort": "%s", "budget_usd_per_area": "%s"}\n' \
  "$STARTED" "$(cat "$SCAN_DIR/src/.scan-commit")" "${areas[*]}" "${SCAN_MODEL:-claude-opus-5-5}" \
  "${SCAN_EFFORT:-high}" "${SCAN_BUDGET_USD:-20}" > "$SCAN_DIR/work/scan.json"
first=1
for area in "${areas[@]}"; do
  if [ "${SCAN_RESET_EACH:-0}" = 1 ] && [ "$first" = 0 ]; then target_reset; fi
  first=0
  say "area $area"
  agent /harness/run-area.sh "$area" || say "area $area: the run failed (its record says how)"
done
target_reset
say "the reproduction scripts, on the fresh target (run by the harness, not by a model)"
agent /harness/run-repros.sh
say "the verification (a fresh agent judges every finding)"
agent /harness/run-area.sh verify || say "the verification run failed (its record says how)"
say "the report"
agent python3 /harness/report.py /work --language "$SCAN_LANGUAGE"
say "done: $SCAN_DIR/work/report.md"
