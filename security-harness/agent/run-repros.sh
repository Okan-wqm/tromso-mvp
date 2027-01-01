#!/bin/bash
# run-repros.sh: every finding's reproduction script run again, by the harness and not by a model, against a target
# reset and seeded anew (security-harness/scan.sh resets it first), one after the other. The contract (prompts/
# common.md): exit 0 when the vulnerability is there, 1 when it is not, anything else when the script could not tell.
# Each result is kept beside its finding: repro.out (what it printed) and repro.json (exit status, seconds).
set -uo pipefail
shopt -s nullglob
for finding in /work/findings/*/finding.json; do
  dir=$(dirname "$finding")
  script=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("repro_script") or "")' "$finding")
  if [ -z "$script" ]; then
    echo "$(basename "$dir"): no reproduction script (code-only)"
    continue
  fi
  case "$script" in */*|..*) echo "$(basename "$dir"): refused script name $script"; continue ;; esac
  [ -f "$dir/$script" ] || { echo "$(basename "$dir"): $script is missing"; \
    printf '{"exit_status": null, "missing": true}\n' > "$dir/repro.json"; continue; }
  began=$(date +%s)
  (cd "$dir" && timeout 300 python3 "$script") > "$dir/repro.out" 2>&1
  status=$?
  printf '{"exit_status": %s, "seconds": %s}\n' "$status" "$(( $(date +%s) - began ))" > "$dir/repro.json"
  case "$status" in
    0) said="reproduced" ;;
    1) said="not reproduced" ;;
    124) said="timed out" ;;
    *) said="could not tell (exit $status)" ;;
  esac
  echo "$(basename "$dir"): $said"
done
