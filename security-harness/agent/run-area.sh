#!/bin/bash
# run-area.sh AREA: one part of the scan in the agent's container (security-harness/scan.sh runs it):
#   an area   prompts/common.md + prompts/areas/AREA.md: the agent looks for vulnerabilities of that kind and writes
#             its findings to /work/findings/AREA-NN/ and what it covered to /work/areas/AREA.json
#   verify    prompts/verify.md: a fresh agent judges every finding against its reproduction's output and the code
# Claude Code runs headless (-p), with only the tools named below, no web tools, no subagents, nothing that asks a
# person: anything not allowed is refused. Its whole transcript goes to /work/logs/AREA.jsonl; how the run ended (its
# result, turns and cost) to /work/areas/AREA.run.json. The container has no way out but the gateway.
set -euo pipefail
area=${1:?usage: run-area.sh AREA}
case "$area" in
  verify) prompt=/harness/prompts/verify.md ;;
  *[!a-z0-9-]*) echo "not an area name: $area" >&2; exit 2 ;;
  *) prompt=/harness/prompts/areas/$area.md ;;
esac
[ -f "$prompt" ] || { echo "no such area: $area (prompts/areas/)" >&2; exit 2; }
mkdir -p /work/findings /work/areas /work/logs
log=/work/logs/$area.jsonl
language=${SCAN_LANGUAGE:-tr}
case "$language" in
  tr) language_name=Turkish ;;
  nb) language_name="Norwegian bokmål" ;;
  *) language_name=English ;;
esac

{
  cat /harness/prompts/common.md
  echo
  cat "$prompt"
  echo
  echo "## This run"
  echo
  echo "- Area: \`$area\`."
  echo "- Write the people-facing text of every file you write (titles, descriptions, impact, fixes, verdict reasons,"
  echo "  coverage notes) in $language_name; code, paths, identifiers, HTTP and CWE names stay as they are."
  echo "- The source is the commit \`$(cat /src/.scan-commit 2>/dev/null || echo unknown)\`."
} > /tmp/prompt.md

tools=Bash,Read,Grep,Glob,Write,Edit,TodoWrite
set +e
claude -p --bare \
  --model "${SCAN_MODEL:-claude-opus-5-5}" \
  --effort "${SCAN_EFFORT:-high}" \
  --max-budget-usd "${SCAN_BUDGET_USD:-20}" \
  --tools "$tools" \
  --allowedTools "$tools" \
  --disallowedTools WebFetch WebSearch Agent \
  --permission-mode dontAsk \
  --permission-prompts none \
  --add-dir /src \
  --no-session-persistence \
  --output-format stream-json --verbose \
  < /tmp/prompt.md > "$log" 2> "/work/logs/$area.stderr"
status=$?
set -e

# The run's end, from the transcript's last result line: how it ended, its turns and cost. A run that left none (the
# CLI failed to start, the gateway refused) is said so, never taken for a clean one.
python3 - "$area" "$log" "$status" <<'EOF'
import json, sys
area, log, status = sys.argv[1], sys.argv[2], int(sys.argv[3])
result = None
with open(log, encoding='utf-8', errors='replace') as handle:
    for line in handle:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get('type') == 'result':
            result = event
ended = {'area': area, 'exit_status': status}
if result is None:
    ended.update(ended_as='no_result', complete=False)
else:
    ended.update(ended_as=result.get('subtype'), complete=result.get('subtype') == 'success' and not result.get('is_error'),
                 turns=result.get('num_turns'), cost_usd=result.get('total_cost_usd'),
                 stop_reason=result.get('stop_reason'), duration_ms=result.get('duration_ms'))
with open(f'/work/areas/{area}.run.json', 'w', encoding='utf-8') as handle:
    json.dump(ended, handle, indent=2)
print(json.dumps(ended))
EOF
