#!/usr/bin/env bash
# scripts/upgrade_rehearsal.sh BASE_TREE: the populated upgrade rehearsal (CI's `upgrade` job; MVP-READY 2026-12-13, the
# migration incident: inventory 0003 failed on the rows of the development database, which no CI database ever had).
# A database is upgraded the way a farm's server is upgraded, with rows in it:
#   1. a THROWAWAY TimescaleDB server of its own (the suite's image, scripts/test.sh), on a network of its own, no host
#      port, its data in memory, the database `upgrade_rehearsal`;
#   2. the BASE's code (BASE_TREE, a checkout of main's commit) migrates it in the base's image;
#   3. the base's code fills it with THE test world (scripts/upgrade_rehearsal.py fill: core/test_world.py, committed;
#      never the development database, the repository is public);
#   4. this checkout's code (the head) runs the release's database steps as deploy/web/release.sh does on a farm:
#      check_pending_constraints, then migrate;
#   5. what the head's database checks ask a person to put right once is done as they say (scripts/upgrade_rehearsal.py
#      settle), and then they must be quiet (check --database default --tag database --fail-level WARNING: core.W003 to
#      W008, alarms.W001 and W002, sensors.W003 and W004); the stock's and the store's checks (check_stock,
#      check_inventory), and a crawl of every page as the world's platform admin (scripts/upgrade_rehearsal.py crawl).
# Any failure stops it (exit 1). The deploy check and the static files of release.sh are the go-live stack's to prove
# (deploy/ci/stack.sh): they read settings and files, not rows. Everything it made is removed on every way out.
# Both trees need their browser build (npm run build) for the pages the world posts and the crawl reads.
# HEAD_IMAGE, BASE_IMAGE: the test runner images (scripts/testrunner/image.sh of each tree, built beforehand).
set -euo pipefail
HEAD_TREE=$(cd "$(dirname "$0")/.." && pwd)
BASE_TREE=$(cd "${1:?usage: scripts/upgrade_rehearsal.sh BASE_TREE}" && pwd)
HEAD_IMAGE=${HEAD_IMAGE:-$(sh "$HEAD_TREE/scripts/testrunner/image.sh" | sed -n 's/^tag=//p')}
BASE_IMAGE=${BASE_IMAGE:-$(cd "$BASE_TREE" && sh scripts/testrunner/image.sh | sed -n 's/^tag=//p')}
# The suite's database server image, as scripts/test.sh pins it.
PG_IMAGE=${TEST_PG_IMAGE:-$(sed -n 's/^PG_IMAGE=\${TEST_PG_IMAGE:-\(.*\)}$/\1/p' "$HEAD_TREE/scripts/test.sh")}
[ -n "$PG_IMAGE" ] || { echo "no database image read from scripts/test.sh" >&2; exit 1; }
RUN=upgrade-$$
NET=balik-$RUN DB=balik-$RUN-db
PASSWORD=$(openssl rand -hex 16)
cleanup() {
  trap '' INT TERM HUP
  docker rm -f -v "$DB" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP
export MSYS_NO_PATHCONV=1

echo "base:  $(git -C "$BASE_TREE" rev-parse --short=8 HEAD) in $BASE_IMAGE"
echo "head:  $(git -C "$HEAD_TREE" rev-parse --short=8 HEAD) in $HEAD_IMAGE"
echo "migrations that differ:"
git -C "$HEAD_TREE" diff --name-status "$(git -C "$BASE_TREE" rev-parse HEAD)" HEAD -- '*/migrations/*.py' | sed 's/^/  /'

docker network create "$NET" >/dev/null
docker run -d --name "$DB" --network "$NET" --tmpfs /var/lib/postgresql/data:rw,size=4g \
  -e POSTGRES_USER=balik -e POSTGRES_PASSWORD="$PASSWORD" -e POSTGRES_DB=upgrade_rehearsal "$PG_IMAGE" \
  postgres -c timescaledb.telemetry_level=off -c timescaledb.max_background_workers=0 >/dev/null
for _ in $(seq 1 120); do
  docker exec "$DB" pg_isready -q -h 127.0.0.1 -U balik 2>/dev/null && break
  sleep 1
done
docker exec "$DB" pg_isready -q -h 127.0.0.1 -U balik || { docker logs --tail 30 "$DB"; exit 1; }

# run_in(tree, image, command...): the command in that tree's code and image, against the rehearsal's database
run_in() {
  local tree=$1 image=$2
  shift 2
  docker run --rm --network "$NET" -v "$tree:/app" -v "$HEAD_TREE/scripts/upgrade_rehearsal.py:/rehearsal.py:ro" \
    -w /app -e PYTHONDONTWRITEBYTECODE=1 -e DB_HOST="$DB" -e DB_PORT=5432 -e DB_NAME=upgrade_rehearsal \
    -e DB_USER=balik -e DB_PASSWORD="$PASSWORD" "$image" "$@"
}

echo "== 1. the base's migrations"
run_in "$BASE_TREE" "$BASE_IMAGE" python manage.py migrate --no-input
echo "== 2. the test world, by the base's code"
run_in "$BASE_TREE" "$BASE_IMAGE" python /rehearsal.py fill
echo "== 3. the base's stock and store checks, before"
run_in "$BASE_TREE" "$BASE_IMAGE" sh -c 'python manage.py check_stock && python manage.py check_inventory'
echo "== 4. the tables this head's migrations change hold rows; its release steps (deploy/web/release.sh): the pending constraints, then migrate"
run_in "$HEAD_TREE" "$HEAD_IMAGE" python /rehearsal.py touched
run_in "$HEAD_TREE" "$HEAD_IMAGE" sh -c 'python manage.py check_pending_constraints && python manage.py migrate --no-input'
echo "== 5. what the head's checks ask a person to put right, done as they say; then its database, stock and store checks"
run_in "$HEAD_TREE" "$HEAD_IMAGE" python /rehearsal.py settle
run_in "$HEAD_TREE" "$HEAD_IMAGE" sh -c 'python manage.py check --database default --tag database --fail-level WARNING \
  && python manage.py check_stock && python manage.py check_inventory'
echo "== 6. every page, as the world's platform admin"
run_in "$HEAD_TREE" "$HEAD_IMAGE" python /rehearsal.py crawl
echo "the upgrade rehearsal passed"
