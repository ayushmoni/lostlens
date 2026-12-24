#!/usr/bin/env bash
# Deploy LostLens. Made for AWS CloudShell (SAM CLI and AWS CLI are preinstalled there).
# Usage:  bash scripts/deploy.sh "Your College Name" [desk-alerts@email.com]
set -euo pipefail
cd "$(dirname "$0")/.."

REGION="${AWS_REGION:-ap-south-1}"
STACK="lostlens"
CAMPUS="${1:-My Campus}"
CAMPUS="${CAMPUS//\"/}"          # strip quotes so the parameter string stays valid
DESK_EMAIL="${2:-}"

echo "==> Deploying LostLens for \"$CAMPUS\" to $REGION (takes about 3 minutes)"
OVERRIDES="CampusName=\"$CAMPUS\""
if [[ -n "$DESK_EMAIL" ]]; then OVERRIDES="$OVERRIDES DeskEmail=\"$DESK_EMAIL\""; fi

# No `sam build` needed: the function has no third-party dependencies (boto3 ships with Lambda),
# so `sam deploy` zips src/ directly. This also avoids Python version mismatches in CloudShell.
sam deploy \
  --template-file template.yaml \
  --stack-name "$STACK" \
  --region "$REGION" \
  --capabilities CAPABILITY_IAM \
  --resolve-s3 \
  --no-confirm-changeset \
  --no-fail-on-empty-changeset \
  --parameter-overrides "$OVERRIDES"

URL=$(aws cloudformation describe-stacks --stack-name "$STACK" --region "$REGION" \
  --query "Stacks[0].Outputs[?OutputKey=='AppUrl'].OutputValue" --output text)

echo
echo "============================================================"
echo "  LostLens is live:  $URL"
echo "  Open it on your phone and post a found item to test it."
echo "============================================================"
if [[ -n "$DESK_EMAIL" ]]; then
  echo "  Check $DESK_EMAIL for an 'AWS Notification - Subscription Confirmation' email and click Confirm."
fi
