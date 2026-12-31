#!/usr/bin/env bash
# Build both images and scan them. Fails on a serious hole that already has a fix. Needs trivy.
set -euo pipefail
cd "$(dirname "$0")/.."

docker build --pull --tag ninelives-app:ci --file app/Dockerfile .
docker build --pull --tag ninelives-autopilot:ci .
for image in ninelives-app:ci ninelives-autopilot:ci; do
  trivy image --scanners vuln --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 \
    --no-progress "$image"
done
