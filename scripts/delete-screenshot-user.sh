#!/bin/bash

set -e

if [ -f .env ]; then
  set -a
  # shellcheck source=/dev/null
  source "./.env"
  set +a
else
  echo "Error: .env file not found"
  exit 1
fi

if [ -z "$TEST_USER_POOL_ID" ] || [ -z "$TEST_REGION" ] || [ -z "$TEST_ALEX_EMAIL" ]; then
  echo "Error: Required environment variables not set in .env"
  echo "Required: TEST_USER_POOL_ID, TEST_REGION, TEST_ALEX_EMAIL"
  exit 1
fi

echo "Deleting Cognito user: $TEST_ALEX_EMAIL"
aws cognito-idp admin-delete-user \
  --user-pool-id "$TEST_USER_POOL_ID" \
  --username "$TEST_ALEX_EMAIL" \
  --region "$TEST_REGION"

echo "✅ Cognito user deleted."
echo ""
echo "To delete the associated DynamoDB data, sign in as Alex Kernel and use"
echo "Account Settings -> Delete Account, or ask an admin to delete the account"
echo "from the admin console."
