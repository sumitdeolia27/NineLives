#!/usr/bin/env bash
# Keep the front door and the DNS on the On-Demand server. Used on the laptop and on AWS.
set -euo pipefail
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
