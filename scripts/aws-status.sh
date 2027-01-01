#!/usr/bin/env bash
# List everything of the lab that exists on AWS. Prints nothing if nothing is left.
set -euo pipefail
cd "$(dirname "$0")/.."
. scripts/aws-lib.sh

show() { # show <what> <aws command...>: one line for each thing found
  local what=$1 found
  shift
  found=$(aws "$@" --output text | tr -d '\r' | tr '\t' '\n') # A failed look must not look empty.
  for name in $found; do
    [ "$name" = None ] || echo "$what $name"
  done
}

living | sed '/^$/d; s/^/server /'
show "disk" ec2 describe-volumes --filters "$MINE" --query 'Volumes[].VolumeId'
show "template" ec2 describe-launch-templates --filters "$MINE" --query 'LaunchTemplates[].LaunchTemplateId'
show "network" ec2 describe-vpcs --filters "$MINE" --query 'Vpcs[].VpcId'
show "address" ec2 describe-addresses --filters "$MINE" --query 'Addresses[].AllocationId'
show "key" ec2 describe-key-pairs --filters "$MINE" --query 'KeyPairs[].KeyName'
show "queue" sqs list-queues --queue-name-prefix ninelives --query 'QueueUrls[]'
show "rule" events list-rules --name-prefix ninelives --query 'Rules[].Name'
show "interruption" fis list-experiment-templates \
  --query "experimentTemplates[?tags.project=='ninelives'].id"
show "role" iam list-roles --query "Roles[?starts_with(RoleName, 'ninelives')].RoleName"
