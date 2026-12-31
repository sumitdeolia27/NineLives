#!/usr/bin/env bash
# Start traffic, open the dashboard and wait for a kill. Needs 'make up' first.
set -euo pipefail
cd "$(dirname "$0")/.."

K6=127.0.0.1:6565 # Where k6 tells the dashboard its counts.
LOG=.ninelives/demo.log

if ! curl --silent --fail --output /dev/null http://127.0.0.1:8080/; then
  echo "The app does not answer. Run 'make up' first." >&2
  exit 1
fi

[ -d dashboard/node_modules ] || npm --prefix dashboard ci
npm --prefix dashboard run build --silent

export K6_PROMETHEUS_RW_SERVER_URL=http://127.0.0.1:9090/api/v1/write
k6 run --quiet --address "$K6" --out experimental-prometheus-rw \
  -e DURATION=2h load/steady.js >"$LOG" 2>&1 &
k6=$!
stop() {
  # Ask nicely, so that k6 still writes its summary.
  curl --silent --output /dev/null --max-time 5 --request PATCH "http://$K6/v1/status" \
    --header "Content-Type: application/json" \
    --data '{"data":{"type":"status","id":"default","attributes":{"stopped":true}}}' || true
  wait "$k6" || true
  echo "Traffic stopped. k6's own report is in $LOG"
}
trap stop EXIT

echo "Traffic is on for 2 hours. Press Ctrl+C to stop."
uv run --locked python -m ninelives.dashboard "$@"
