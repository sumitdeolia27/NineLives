#!/usr/bin/env bash
# Measure what one kill costs without the autopilot. Needs a fresh 'make up'.
set -euo pipefail
cd "$(dirname "$0")/.."
export KUBECONFIG=.ninelives/kubeconfig

AFTER_SECONDS=180 # How long to watch after the server is gone.
LOG=.ninelives/baseline.log
REPORT=docs/baseline.md
VICTIM="${1:-k3d-ninelives-agent-0}"
notice=$(sed -n 's/^notice_seconds *= *//p' ninelives.toml)

now() { date +%s; }
ready_spot() { kubectl get nodes -l pool=spot --no-headers | awk '$2 == "Ready" {print $1}'; }

uv run --locked ninelives autopilot off
pods=$(kubectl get pods -l app=app -o wide --no-headers | grep -c "$VICTIM")
old=$(ready_spot)
k6 run --quiet -e "DURATION=$((20 + notice + AFTER_SECONDS))s" load/steady.js >"$LOG" 2>&1 &
k6=$!
trap 'kill $k6 2>/dev/null || true; uv run --locked ninelives autopilot on' EXIT
sleep 20

uv run --locked ninelives kill "$VICTIM"
sent=$(now)
while docker inspect "$VICTIM" >/dev/null 2>&1; do sleep 0.5; done
gone=$(now)
echo "$VICTIM is gone, $((gone - sent)) seconds after its notice"

until new=$(ready_spot | grep -vxF "$old"); do sleep 0.5; done
replaced=$(now)
echo "$new is Ready, $((replaced - gone)) seconds after that"

wait "$k6" || true # k6 reports failed requests with a non-zero exit code.
total=$(sed -n 's/^ *http_reqs\.*: *\([0-9]*\).*/\1/p' "$LOG")
failed=$(grep -c 'FAILED' "$LOG" || true)
times=$(sed -n 's/.*FAILED at \([0-9]*\).*/\1/p' "$LOG" | sort -n)
if [ "$failed" -gt 0 ]; then
  first="$(($(head -1 <<<"$times") / 1000 - sent)) seconds after the notice"
  last="$(($(tail -1 <<<"$times") / 1000 - sent)) seconds after the notice"
else
  first=none last=none
fi

cat >"$REPORT" <<END
# Baseline: one kill without the autopilot

Written by \`scripts/baseline.sh\` on $(date +%F). Do not edit by hand.
This is a single kill, not the experiment. It only shows the damage NineLives has to prevent.

| Measure | Value |
| --- | --- |
| Failed requests | $failed of $total |
| First failure | $first |
| Last failure | $last |
| App pods on the killed server | $pods of 8 |
| Notice to server gone | $((gone - sent)) seconds |
| Server gone to replacement \`Ready\` | $((replaced - gone)) seconds |
END
cat "$REPORT"
