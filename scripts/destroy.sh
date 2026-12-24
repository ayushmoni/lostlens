#!/usr/bin/env bash
# Delete everything LostLens created (photos, table, API, function). Asks before deleting.
set -euo pipefail
REGION="${AWS_REGION:-ap-south-1}"
STACK="lostlens"

BUCKET=$(aws cloudformation describe-stacks --stack-name "$STACK" --region "$REGION" \
  --query "Stacks[0].Outputs[?OutputKey=='PhotosBucketName'].OutputValue" --output text)
read -r -p "This deletes all LostLens posts and photos in $REGION. Type DELETE to continue: " ok
[[ "$ok" == "DELETE" ]] || { echo "Cancelled."; exit 1; }

echo "==> Emptying photo bucket $BUCKET"
aws s3 rm "s3://$BUCKET" --recursive --region "$REGION" || true
echo "==> Deleting stack $STACK"
sam delete --stack-name "$STACK" --region "$REGION" --no-prompts
echo "Done. (SAM keeps a small 'aws-sam-cli-managed-default' bucket for deploy artifacts; you can delete it in S3 too.)"
