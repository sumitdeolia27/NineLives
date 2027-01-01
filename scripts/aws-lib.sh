# Shared by the aws-*.sh scripts. Uses the account that 'aws login' signed in to.
REGION=ap-south-1
STATE=.ninelives
export AWS_REGION=$REGION AWS_DEFAULT_REGION=$REGION AWS_PAGER=""
MINE="Name=tag:project,Values=ninelives"

for tool in aws terraform; do
  command -v "$tool" >/dev/null || { echo "Install $tool first." >&2; exit 1; }
done
# Terraform cannot read 'aws login' itself, so hand it the short-lived keys. Nothing is saved.
keys=$(aws configure export-credentials --format env) || { echo "Run 'aws login' first." >&2; exit 1; }
eval "$keys"
unset keys

# The lab's servers that still exist, one id per line.
living() {
  aws ec2 describe-instances --output text --query 'Reservations[].Instances[].[InstanceId]' \
    --filters "$MINE" Name=instance-state-name,Values=pending,running,stopping,stopped,shutting-down |
    tr -d '\r'
}
