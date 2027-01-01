#!/usr/bin/env bash
# Prove on real AWS that the lab's role cannot destroy a server without the project's tag.
# Starts one tiny server without the tag for about a minute.
set -euo pipefail
cd "$(dirname "$0")/.."
. scripts/aws-lib.sh
read_lab() { tr -d '\r\n' <"$STATE/aws.json" | sed 's/.*"'"$1"'":"\([^"]*\)".*/\1/'; }

other=$(aws ec2 run-instances --instance-type t3.micro --image-id "$(read_lab image)" \
  --subnet-id "$(read_lab subnet)" --query 'Instances[0].InstanceId' --output text \
  --instance-initiated-shutdown-behavior terminate --user-data '#!/bin/bash
shutdown -h +30' \
  --tag-specifications 'ResourceType=instance,Tags=[{Key=Name,Value=not-ours}]' | tr -d '\r')
trap 'aws ec2 terminate-instances --instance-ids "$other" --output text >/dev/null; echo "Deleted $other."' EXIT
echo "Started $other, without the tag."

as_lab() { # The AWS CLI on the On-Demand server uses the lab's role.
  ssh -i "$STATE/aws-key" -o BatchMode=yes -o UserKnownHostsFile="$STATE/aws-hosts" \
    "ec2-user@$(read_lab address)" "AWS_DEFAULT_REGION=$REGION aws $*" 2>&1 || true
}
own=$(living | grep -v "$(read_lab home)" | head -1)
refused=$(as_lab ec2 terminate-instances --instance-ids "$other")
allowed=$(as_lab ec2 terminate-instances --dry-run --instance-ids "$own")
home=$(as_lab ec2 terminate-instances --dry-run --instance-ids "$(read_lab home)")
echo "Without the tag:       $(grep -o 'UnauthorizedOperation\|TerminatingInstances' <<<"$refused" | head -1)"
echo "With it (dry run):     $(grep -o 'DryRunOperation\|UnauthorizedOperation' <<<"$allowed" | head -1)"
echo "The home server (dry): $(grep -o 'DryRunOperation\|UnauthorizedOperation' <<<"$home" | head -1)"
grep -q UnauthorizedOperation <<<"$refused" && grep -q DryRunOperation <<<"$allowed" &&
  grep -q UnauthorizedOperation <<<"$home" && echo "OK" || { echo "FAIL" >&2; exit 1; }
