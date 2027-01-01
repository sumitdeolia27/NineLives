#!/bin/bash
# A server that the autopilot ordered. It joins the cluster under its instance id.
set -euo pipefail
shutdown -h +${lifetime} # Shutting down deletes the server.

imds=http://169.254.169.254/latest
ticket=$(curl -sf -X PUT "$imds/api/token" -H "X-aws-ec2-metadata-token-ttl-seconds: 300")
about() { curl -sf -H "X-aws-ec2-metadata-token: $ticket" "$imds/meta-data/$1"; }
id=$(about instance-id)
pool=$(about instance-life-cycle) # "spot" or "on-demand"

curl -sfL --retry 5 "https://raw.githubusercontent.com/k3s-io/k3s/${replace(k3s_version, "+", "%2B")}/install.sh" -o /root/k3s.sh
INSTALL_K3S_VERSION="${k3s_version}" INSTALL_K3S_SKIP_SELINUX_RPM=true K3S_TOKEN="${token}" \
  K3S_URL="https://${home_ip}:6443" \
  sh /root/k3s.sh agent --node-name "$id" \
  --node-label "pool=$pool" --node-label project=ninelives
