#!/usr/bin/env bash
# Create the local cluster (1 On-Demand and 3 Spot servers), the app, the fake cloud, the autopilot,
# Prometheus and Grafana.
set -euo pipefail
cd "$(dirname "$0")/.."

CLUSTER=ninelives
REGISTRY_PORT=5111
WEB_PORT=8080
PROMETHEUS=prom/prometheus:v3.17.0
GRAFANA=grafana/grafana:13.4.1
export KUBECONFIG=.ninelives/kubeconfig

if k3d cluster get "$CLUSTER" >/dev/null 2>&1; then
  echo "The cluster already exists. Run 'make down' first." >&2
  exit 1
fi

# Everything listens on 127.0.0.1 only. New servers pull the app from the local registry.
k3d cluster create "$CLUSTER" --servers 1 --agents 3 --no-lb \
  --api-port 127.0.0.1:random \
  --port "127.0.0.1:$WEB_PORT:80@server:0:direct" \
  --port "127.0.0.1:9090:30090@server:0:direct" \
  --port "127.0.0.1:3000:30300@server:0:direct" \
  --registry-create "ninelives-registry:127.0.0.1:$REGISTRY_PORT" \
  --k3s-node-label "pool=on-demand@server:0" \
  --k3s-node-label "pool=spot@agent:*" \
  --k3s-node-label "project=ninelives@server:0;agent:*" \
  --runtime-label "project=ninelives@server:0;agent:*" \
  --runtime-label "pool=on-demand@server:0" \
  --runtime-label "pool=spot@agent:*" \
  --kubeconfig-update-default=false --kubeconfig-switch-context=false
mkdir -p .ninelives
k3d kubeconfig get "$CLUSTER" >"$KUBECONFIG"

echo "Pinning Traefik to the On-Demand server..."
kubectl wait --for create crd/helmchartconfigs.helm.cattle.io --timeout 120s >/dev/null
kubectl wait --for condition=Established crd/helmchartconfigs.helm.cattle.io --timeout 60s >/dev/null
kubectl apply -f deploy/cluster/traefik.yaml
kubectl -n kube-system wait --for create deployment/traefik --timeout 300s >/dev/null
kubectl -n kube-system wait deployment/traefik --timeout 300s \
  --for 'jsonpath={.spec.template.spec.nodeSelector.pool}=on-demand' >/dev/null
kubectl -n kube-system rollout status deployment/traefik --timeout 300s

echo "Pinning the cluster's DNS to the On-Demand server..." # Prometheus finds the autopilot by name.
kubectl -n kube-system patch deployment coredns \
  --patch '{"spec": {"template": {"spec": {"nodeSelector": {"pool": "on-demand"}}}}}'
kubectl -n kube-system rollout status deployment/coredns --timeout 120s

echo "Building and installing the app..."
docker build --quiet --file app/Dockerfile --tag "localhost:$REGISTRY_PORT/app:dev" .
docker push --quiet "localhost:$REGISTRY_PORT/app:dev"
helm install app deploy/app --wait --timeout 5m >/dev/null

echo "Starting the fake cloud and the autopilot..."
laptop=$(kubectl --namespace kube-system get configmap coredns -o 'jsonpath={.data.NodeHosts}' |
  awk '$2 == "host.k3d.internal" {print $1}')
uv run --locked python -m ninelives.fakecloud start --cluster-ip "$laptop"
docker build --quiet --tag "localhost:$REGISTRY_PORT/autopilot:dev" .
docker push --quiet "localhost:$REGISTRY_PORT/autopilot:dev"
kubectl create namespace ninelives
kubectl --namespace ninelives create secret generic cloud-token --from-file=token=.ninelives/token
helm install autopilot deploy/autopilot --namespace ninelives \
  --set replicas=0 --set-string "cloudIP=$laptop" --set-file settings=ninelives.toml >/dev/null
uv run --locked ninelives autopilot on

echo "Installing Prometheus and Grafana..."
for image in "$PROMETHEUS" "$GRAFANA"; do # Downloaded once, then kept by Docker.
  docker image inspect "$image" >/dev/null 2>&1 || docker pull --quiet "$image"
  docker tag "$image" "localhost:$REGISTRY_PORT/${image#*/}"
  docker push --quiet "localhost:$REGISTRY_PORT/${image#*/}"
done
helm install monitoring deploy/monitoring --namespace ninelives --wait --timeout 5m \
  --set "prometheus=${PROMETHEUS#*/}" --set "grafana=${GRAFANA#*/}" >/dev/null

for _ in $(seq 1 60); do
  if curl --silent --fail --output /dev/null "http://127.0.0.1:$WEB_PORT/"; then
    echo "Ready: http://127.0.0.1:$WEB_PORT/"
    exit 0
  fi
  sleep 1
done
echo "The app did not answer on http://127.0.0.1:$WEB_PORT/" >&2
exit 1
