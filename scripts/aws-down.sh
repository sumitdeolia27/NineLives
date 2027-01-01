#!/usr/bin/env bash
# Delete the whole AWS lab, and prove that nothing is left.
set -euo pipefail
cd "$(dirname "$0")/.."
. scripts/aws-lib.sh

# All at once, and again if the autopilot ordered one more just before it died itself.
for _ in $(seq 1 60); do
  servers=$(living)
  [ -n "$servers" ] || break
  # shellcheck disable=SC2086
  aws ec2 terminate-instances --instance-ids $servers --output text >/dev/null
  echo "Waiting for $(wc -w <<<"$servers") servers to go..."
  sleep 10
done

if [ -f "$STATE/aws.tfstate" ]; then
  terraform -chdir=infra init -input=false >/dev/null
  terraform -chdir=infra destroy -input=false -auto-approve -var my_ip=127.0.0.1 -var ssh_public_key=-
fi
rm -f "$STATE/aws.json" "$STATE/aws-kubeconfig" "$STATE/aws-key" "$STATE/aws-key.pub" "$STATE/aws-hosts"

left=$(bash scripts/aws-status.sh)
if [ -n "$left" ]; then
  printf 'STILL THERE, and it may cost money:\n%s\n' "$left" >&2
  exit 1
fi
echo "Nothing is left."
