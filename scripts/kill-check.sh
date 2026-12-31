#!/usr/bin/env bash
# One kill with the autopilot on, under traffic. Fails if a single request fails.
# Needs 'make up' and k6.
set -euo pipefail
cd "$(dirname "$0")/.."
export KUBECONFIG=.ninelives/kubeconfig

LOG=.ninelives/kill-check.log
notice=$(sed -n 's/^notice_seconds *= *//p' ninelives.toml)
ready_spot() { kubectl get nodes -l pool=spot --no-headers | awk '$2 == "Ready" {print $1}'; }

uv run --locked ninelives autopilot on
before=$(ready_spot)
victim=$(head -1 <<<"$before")

# 20 seconds before the kill, and 40 after the server is gone.
k6 run --quiet -e "DURATION=$((20 + notice + 40))s" load/steady.js >"$LOG" 2>&1 &
k6=$!
trap 'kill $k6 2>/dev/null || true' EXIT
sleep 20
uv run --locked ninelives kill "$victim"

result=0
wait "$k6" || result=$?
grep -E '^ *(failed_requests|dropped_iterations|http_reqs)\.' "$LOG" || true
if [ "$result" -ne 0 ]; then
  grep -m 5 FAILED "$LOG" || tail -20 "$LOG"
  echo "FAIL: requests failed or were never sent. See $LOG" >&2
  exit 1
fi

# No failures prove nothing if the server is still there.
after=$(ready_spot)
if docker inspect "$victim" >/dev/null 2>&1 || grep -qxF "$victim" <<<"$after"; then
  echo "FAIL: $victim was never taken away" >&2
  exit 1
fi
if [ "$(wc -l <<<"$after")" -ne "$(wc -l <<<"$before")" ]; then
  echo "FAIL: $victim was not replaced" >&2
  exit 1
fi
echo "OK: $victim was taken away and replaced, and no request failed"
