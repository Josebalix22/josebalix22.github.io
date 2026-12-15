#!/usr/bin/env bash
# Deploy the telemetry table, the hourly analytics Lambda, and its schedule.
# NOT executed or tested by the author; read it, then run it in a sandbox AWS account first.
# Usage: REGION=us-east-1 ./deploy.sh
set -euo pipefail

REGION="${REGION:-us-east-1}"
TABLE="${TABLE:-ThermostatTelemetry}"
FUNCTION="${FUNCTION:-thermostat-hourly-analytics}"
ROLE="${ROLE:-thermostat-analytics-role}"
RULE="${RULE:-thermostat-hourly-analytics}"
HERE="$(cd "$(dirname "$0")" && pwd)"
ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"

fill() {  # substitute placeholders in a policy template
  sed -e "s/__REGION__/$REGION/g" -e "s/__ACCOUNT_ID__/$ACCOUNT_ID/g" \
      -e "s/__TABLE__/$TABLE/g" -e "s/__FUNCTION__/$FUNCTION/g" "$1"
}

echo "1/5 table + sparse category index"
aws dynamodb create-table --region "$REGION" --table-name "$TABLE" \
  --billing-mode PAY_PER_REQUEST \
  --attribute-definitions AttributeName=deviceId,AttributeType=S AttributeName=timestamp,AttributeType=S \
                          AttributeName=categorySlug,AttributeType=S AttributeName=created_at,AttributeType=S \
  --key-schema AttributeName=deviceId,KeyType=HASH AttributeName=timestamp,KeyType=RANGE \
  --global-secondary-indexes '[{"IndexName":"category-created-index","KeySchema":[{"AttributeName":"categorySlug","KeyType":"HASH"},{"AttributeName":"created_at","KeyType":"RANGE"}],"Projection":{"ProjectionType":"ALL"}}]' >/dev/null
aws dynamodb wait table-exists --region "$REGION" --table-name "$TABLE"

echo "2/5 least-privilege role"
aws iam create-role --role-name "$ROLE" --assume-role-policy-document "file://$HERE/trust_policy.json" >/dev/null
aws iam put-role-policy --role-name "$ROLE" --policy-name analytics-access \
  --policy-document "$(fill "$HERE/iam_policy.json")"
sleep 10   # IAM is eventually consistent

echo "3/5 package (jsonschema needs Linux wheels for the Lambda runtime)"
BUILD="$(mktemp -d)"
pip install --quiet --platform manylinux2014_x86_64 --only-binary=:all: \
    --python-version 3.12 --implementation cp --target "$BUILD" jsonschema
cp -r "$HERE/../telemetry" "$BUILD/telemetry"
(cd "$BUILD" && zip -qr "$HERE/lambda.zip" . -x '*/__pycache__/*')

echo "4/5 function"
aws lambda create-function --region "$REGION" --function-name "$FUNCTION" \
  --runtime python3.12 --handler telemetry.analytics.handler --timeout 60 --memory-size 256 \
  --role "arn:aws:iam::$ACCOUNT_ID:role/$ROLE" --zip-file "fileb://$HERE/lambda.zip" \
  --environment "Variables={TELEMETRY_TABLE=$TABLE}" >/dev/null

echo "5/5 hourly schedule (minute 5, so the previous hour is complete)"
aws events put-rule --region "$REGION" --name "$RULE" --schedule-expression 'cron(5 * * * ? *)' >/dev/null
aws lambda add-permission --region "$REGION" --function-name "$FUNCTION" --statement-id eventbridge \
  --action lambda:InvokeFunction --principal events.amazonaws.com \
  --source-arn "arn:aws:events:$REGION:$ACCOUNT_ID:rule/$RULE" >/dev/null
aws events put-targets --region "$REGION" --rule "$RULE" \
  --targets "Id=1,Arn=arn:aws:lambda:$REGION:$ACCOUNT_ID:function:$FUNCTION" >/dev/null

echo "Done. Verify: aws lambda invoke --function-name $FUNCTION --region $REGION out.json && cat out.json"
