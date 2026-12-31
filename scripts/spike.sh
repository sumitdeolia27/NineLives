#!/usr/bin/env bash
# Phase 0 proof: a k3d node that dies without warning can be replaced by a new one.
# Each round adds a node, runs a pod on it, kills it, adds another and runs a pod there.
# Uses its own cluster and kubeconfig, and deletes both at the end.
set -euo pipefail
cd "$(dirname "$0")/.."

ROUNDS="${1:-5}"
CLUSTER=ninelives-spike
READY_TIMEOUT=120
IMAGE=rancher/mirrored-pause:3.6
REPORT=docs/spike.md
export KUBECONFIG=.spike/kubeconfig

cleanup() {
  k3d cluster delete "$CLUSTER" >/dev/null 2>&1 || true
  rm -rf .spike
}

now_ms() { echo $((${EPOCHREALTIME/[.,]/} / 1000)); }

seconds() { printf '%d.%d' $(($1 / 1000)) $(($1 % 1000 / 100)); }

# add_node <name>: order a node, wait until it is Ready, set READY_MS.
add_node() {
  local start deadline status
  start=$(now_ms)
  deadline=$((start + READY_TIMEOUT * 1000))
  k3d node create "$1" --cluster "$CLUSTER" --role agent \
    --k3s-node-label pool=spot --k3s-node-label project=ninelives \
    --runtime-label project=ninelives >/dev/null
  while :; do
    status=$(kubectl get node "k3d-$1-0" --ignore-not-found \
      -o 'jsonpath={.status.conditions[?(@.type=="Ready")].status}')
    [ "$status" = True ] && break
    if [ "$(now_ms)" -gt "$deadline" ]; then
      echo "FAIL: k3d-$1-0 not Ready after ${READY_TIMEOUT}s" >&2
      exit 1
    fi
    sleep 0.2
  done
  READY_MS=$(($(now_ms) - start))
}

# run_pod <name>: prove that a pod really runs on that node.
run_pod() {
  kubectl run "pod-$1" --image "$IMAGE" --restart Never \
    --overrides "{\"spec\":{\"nodeSelector\":{\"kubernetes.io/hostname\":\"k3d-$1-0\",\"pool\":\"spot\"}}}" >/dev/null
  kubectl wait "pod/pod-$1" --for condition=Ready --timeout "${READY_TIMEOUT}s" >/dev/null
}

# kill_node <name>: remove the container at once, then clean up Kubernetes.
kill_node() {
  docker rm -f "k3d-$1-0" >/dev/null
  kubectl delete pod "pod-$1" --force --grace-period 0 >/dev/null 2>&1
  kubectl delete node "k3d-$1-0" >/dev/null
}

trap cleanup EXIT
cleanup
mkdir -p .spike docs
k3d cluster create "$CLUSTER" --servers 1 --no-lb --api-port 127.0.0.1:random \
  --kubeconfig-update-default=false --kubeconfig-switch-context=false
k3d kubeconfig get "$CLUSTER" >"$KUBECONFIG"

rows=""
max=0
for round in $(seq 1 "$ROUNDS"); do
  add_node "old-$round"
  first=$READY_MS
  run_pod "old-$round"
  kill_node "old-$round"

  add_node "new-$round"
  second=$READY_MS
  run_pod "new-$round"
  kill_node "new-$round"

  [ "$first" -gt "$max" ] && max=$first
  [ "$second" -gt "$max" ] && max=$second
  echo "round $round/$ROUNDS ok: first $(seconds "$first")s, replacement $(seconds "$second")s"
  rows+="| $round | $(seconds "$first") | $(seconds "$second") |"$'\n'
done

{
  echo "# Spike: can a killed k3d node be replaced?"
  echo
  echo "Written by \`scripts/spike.sh\` on $(date +%F). Do not edit by hand."
  echo
  echo "Yes, $ROUNDS times out of $ROUNDS. Each new node became \`Ready\` and ran a pod."
  echo
  echo "Seconds from ordering a node to \`Ready\`:"
  echo
  echo "| Round | First node | Replacement |"
  echo "| --- | --- | --- |"
  printf '%s' "$rows"
  echo
  echo "Slowest: $(seconds "$max") seconds. Rule 4 waits 10 seconds for a Spot server."
  echo
  echo "Tools: $(k3d version | tr '\n' ' ')"
} >"$REPORT"
echo "PASS: $ROUNDS of $ROUNDS. Times are in $REPORT"
