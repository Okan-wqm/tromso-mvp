#!/bin/sh
# Which queries were slow on the farm's server (docs/ops/monitoring.md): the database counts every statement
# (pg_stat_statements, deploy/compose.yml) with $1 in place of each value, so this list, unlike a log of slow statements,
# holds nothing anybody typed. Those whose slowest run took SLOW_MS (2000) milliseconds or more, the most time in all
# first: how often it ran, its mean, its slowest, the rows it gave, who sent it. Changes nothing of the farm's: the view it
# reads is made once in the server's own database `postgres`, not in the farm's.
#
#   cd deploy && sh scripts/slow-queries.sh                (uses farm.env; ENV_FILE=... for another)
#   SLOW_MS=500 LIMIT=50 sh scripts/slow-queries.sh        (from half a second, 50 of them)
#   RESET=1 sh scripts/slow-queries.sh                     (shows them, then starts the count again: before a change)
set -eu
cd "$(dirname "$0")/.."
COMPOSE=${COMPOSE:-docker compose --env-file ${ENV_FILE:-farm.env}}
SLOW_MS=${SLOW_MS:-2000}
LIMIT=${LIMIT:-20}
case "$SLOW_MS$LIMIT" in *[!0-9]*) echo "SLOW_MS and LIMIT are whole numbers" >&2; exit 2 ;; esac

$COMPOSE exec -T db psql -X -q -U postgres -d postgres -v ON_ERROR_STOP=1 -v slow="$SLOW_MS" -v most="$LIMIT" <<'SQL'
SET client_min_messages = warning;
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
SELECT 'counted since ' || to_char(stats_reset, 'DD.MM.YYYY HH24:MI TZ') AS "slow queries" FROM pg_stat_statements_info;
SELECT s.calls, round(s.mean_exec_time) AS mean_ms, round(s.max_exec_time) AS slowest_ms,
       round(s.total_exec_time / 1000) AS total_s, s.rows, r.rolname AS role,
       left(regexp_replace(s.query, '\s+', ' ', 'g'), 300) AS query
FROM pg_stat_statements s JOIN pg_roles r ON r.oid = s.userid JOIN pg_database d ON d.oid = s.dbid
WHERE s.max_exec_time >= :slow AND d.datname <> 'postgres'
ORDER BY s.total_exec_time DESC LIMIT :most;
SQL
if [ "${RESET:-}" = 1 ]; then
  $COMPOSE exec -T db psql -X -q -U postgres -d postgres -v ON_ERROR_STOP=1 -c 'SELECT pg_stat_statements_reset()' > /dev/null
  echo "the count starts again now"
fi
