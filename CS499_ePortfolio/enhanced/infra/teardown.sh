#!/usr/bin/env bash
# Remove everything deploy.sh created. Deletes the table and ALL its data.
set -uo pipefail
REGION="${REGION:-us-east-1}"; TABLE="${TABLE:-ThermostatTelemetry}"
FUNCTION="${FUNCTION:-thermostat-hourly-analytics}"; ROLE="${ROLE:-thermostat-analytics-role}"
RULE="${RULE:-thermostat-hourly-analytics}"
aws events remove-targets --region "$REGION" --rule "$RULE" --ids 1
aws events delete-rule --region "$REGION" --name "$RULE"
aws lambda delete-function --region "$REGION" --function-name "$FUNCTION"
aws iam delete-role-policy --role-name "$ROLE" --policy-name analytics-access
aws iam delete-role --role-name "$ROLE"
aws dynamodb delete-table --region "$REGION" --table-name "$TABLE" >/dev/null
echo "Torn down."
