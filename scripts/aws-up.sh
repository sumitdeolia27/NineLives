#!/usr/bin/env bash
# Create the lab on real AWS. It costs money until 'make aws-down'.
set -euo pipefail
cd "$(dirname "$0")/.."
. scripts/aws-lib.sh
export MSYS_NO_PATHCONV=1 # Git Bash would turn the name of the image into a Windows path.

IMAGES=${IMAGES:-ghcr.io/sumitdeolia27}
VERSION=$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml | head -1)

# Accounts from the new AWS sign-up may not order Spot servers, even on the paid plan. A dry run creates nothing.
answer=$(aws ec2 run-instances --dry-run --instance-type t3.small \
  --image-id "$(aws ssm get-parameter --query Parameter.Value --output text \
    --name /aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64 2>/dev/null | tr -d '\r')" \
  --instance-market-options MarketType=spot 2>&1 || true)
grep -q DryRunOperation <<<"$answer" || { echo "This account may not order Spot servers: $answer" >&2; exit 1; }
aws fis list-experiment-templates >/dev/null ||
  { echo "This account may not use Fault Injection Service." >&2; exit 1; }
account=$(aws sts get-caller-identity --query Account --output text | tr -d '\r')
budgets=$(aws budgets describe-budgets --region us-east-1 --account-id "$account" --query 'length(Budgets || `[]`)' --output text | tr -d '\r')
[ "$budgets" -gt 0 ] || { echo "Set a budget alert in the AWS console first." >&2; exit 1; }

left=$(bash scripts/aws-status.sh)
[ -z "$left" ] || { printf 'The lab already exists. Run make aws-down first.\n%s\n' "$left" >&2; exit 1; }
for name in ninelives-app ninelives-autopilot; do # Servers pull without a login.
  docker logout ghcr.io >/dev/null 2>&1 || true
  docker manifest inspect "$IMAGES/$name:$VERSION" >/dev/null ||
    { echo "$IMAGES/$name:$VERSION is not public. Publish version $VERSION first." >&2; exit 1; }
done

mkdir -p "$STATE"
rm -f "$STATE/aws-key" "$STATE/aws-key.pub" "$STATE/aws-hosts"
ssh-keygen -q -t ed25519 -N "" -C ninelives -f "$STATE/aws-key"
my_ip=$(curl --silent --fail https://checkip.amazonaws.com)
terraform -chdir=infra init -input=false
terraform -chdir=infra plan -input=false -out=../$STATE/aws.plan \
  -var "my_ip=$my_ip" -var "ssh_public_key=$(cat "$STATE/aws-key.pub")"
if terraform -chdir=infra show -no-color ../$STATE/aws.plan | grep -E 'aws_(nat_gateway|lb|elb|eip)\b'; then
  echo "The plan has something expensive in it. Nothing was created." >&2
  exit 1
fi
if [ "${YES:-}" != 1 ]; then
  read -rp "This costs money (about 140 rupees for 3 hours). Type yes to create it: " answer
  [ "$answer" = yes ] || { echo "Nothing was created."; exit 1; }
fi
# Spot needs this role once per account. AWS keeps it, and it is free.
aws iam get-role --role-name AWSServiceRoleForEC2Spot >/dev/null 2>&1 ||
  aws iam create-service-linked-role --aws-service-name spot.amazonaws.com >/dev/null
terraform -chdir=infra apply -input=false ../$STATE/aws.plan
rm -f "$STATE/aws.plan"
terraform -chdir=infra output -json lab >"$STATE/aws.json"
read_lab() { terraform -chdir=infra output -json lab | tr -d '\r' | sed 's/.*"'"$1"'":"\([^"]*\)".*/\1/'; }
address=$(read_lab address)

echo "Waiting for k3s on $address..."
remote() {
  ssh -i "$STATE/aws-key" -o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=accept-new \
    -o UserKnownHostsFile="$STATE/aws-hosts" "ec2-user@$address" "$@"
}
for _ in $(seq 1 60); do
  remote sudo test -s /etc/rancher/k3s/k3s.yaml 2>/dev/null && break
  sleep 5
done
remote sudo cat /etc/rancher/k3s/k3s.yaml | sed "s/127\.0\.0\.1/$address/" >"$STATE/aws-kubeconfig"
export KUBECONFIG=$STATE/aws-kubeconfig
for _ in $(seq 1 30); do kubectl get nodes >/dev/null 2>&1 && break; sleep 2; done

bash scripts/pin-system.sh
echo "Installing the app and the autopilot..."
helm install app deploy/app --set "image=$IMAGES/ninelives-app:$VERSION" >/dev/null
kubectl create namespace ninelives
helm install autopilot deploy/autopilot --namespace ninelives \
  --set "image=$IMAGES/ninelives-autopilot:$VERSION" --set-file settings=ninelives.toml \
  --set "aws.queue=$(read_lab queue)" --set "aws.template=$(read_lab template)" \
  --set "aws.region=$REGION" >/dev/null
kubectl --namespace ninelives rollout status statefulset/autopilot --timeout 180s

echo "The autopilot now orders 3 Spot servers..."
for _ in $(seq 1 60); do
  ready=$(kubectl get nodes --no-headers | grep -c ' Ready ' || true)
  [ "$ready" -ge 4 ] && break
  sleep 5
done
kubectl get nodes
[ "$ready" -ge 4 ] || { echo "Only $ready of 4 servers joined. Look, or run 'make aws-down'." >&2; exit 1; }
kubectl rollout status deployment/app --timeout 180s
echo "Ready: http://$address/   Run 'make aws-down' today. The servers delete themselves after 5 hours."
