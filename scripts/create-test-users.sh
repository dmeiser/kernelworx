#!/bin/bash

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ -f .env ]; then
  set -a
  # shellcheck source=/dev/null
  source "./.env"
  set +a
else
  echo "Error: .env file not found"
  exit 1
fi

if [ -z "$TEST_USER_POOL_ID" ] || [ -z "$TEST_USER_POOL_CLIENT_ID" ] || [ -z "$TEST_OWNER_EMAIL" ] || [ -z "$TEST_OWNER_PASSWORD" ]; then
  echo "Error: Required environment variables not set in .env"
  echo "Required: TEST_USER_POOL_ID, TEST_USER_POOL_CLIENT_ID, TEST_OWNER_EMAIL, TEST_OWNER_PASSWORD, etc."
  exit 1
fi

CRED_PARAMS_FILE=$(mktemp)
chmod 600 "$CRED_PARAMS_FILE"
trap 'rm -f "$CRED_PARAMS_FILE"' EXIT

write_password_params() {
  local key=$1
  local password=$2
  KW_PARAM_KEY="$key" KW_PARAM_PASSWORD="$password" python3 - "$CRED_PARAMS_FILE" <<'PY'
import json, os, sys

with open(sys.argv[1], "w") as handle:
    json.dump({os.environ["KW_PARAM_KEY"]: os.environ["KW_PARAM_PASSWORD"]}, handle)
PY
}

echo "Creating test users in Cognito User Pool: $TEST_USER_POOL_ID"
echo "Region: $TEST_REGION"
echo ""

create_or_update_user() {
  local user_type=$1
  local email=$2
  local password=$3
  
  echo "Setting up $user_type user: $email"
  
  write_password_params TemporaryPassword "$password"
  aws cognito-idp admin-create-user \
    --user-pool-id "$TEST_USER_POOL_ID" \
    --username "$email" \
    --message-action SUPPRESS \
    --cli-input-json "file://$CRED_PARAMS_FILE" \
    --region "$TEST_REGION" \
    2>/dev/null || echo "  (User may already exist)"
  
  write_password_params Password "$password"
  aws cognito-idp admin-set-user-password \
    --user-pool-id "$TEST_USER_POOL_ID" \
    --username "$email" \
    --permanent \
    --cli-input-json "file://$CRED_PARAMS_FILE" \
    --region "$TEST_REGION" \
    2>/dev/null || echo "  (Could not set password, user may have issues)"
  
  aws cognito-idp admin-update-user-attributes \
    --user-pool-id "$TEST_USER_POOL_ID" \
    --username "$email" \
    --user-attributes Name=email_verified,Value=true \
    --region "$TEST_REGION" \
    2>/dev/null || true
  
  echo "  ✓ $user_type user created/updated"
}

create_or_update_user "Owner" "$TEST_OWNER_EMAIL" "$TEST_OWNER_PASSWORD"
create_or_update_user "Contributor" "$TEST_CONTRIBUTOR_EMAIL" "$TEST_CONTRIBUTOR_PASSWORD"
create_or_update_user "Read-only" "$TEST_READONLY_EMAIL" "$TEST_READONLY_PASSWORD"
if [ -n "$TEST_SMOKE_EMAIL" ] && [ -n "$TEST_SMOKE_PASSWORD" ]; then
  create_or_update_user "Smoke" "$TEST_SMOKE_EMAIL" "$TEST_SMOKE_PASSWORD"
fi

echo ""
echo "🔐 Provisioning TOTP MFA for the owner admin user (#336)..."
OWNER_TOTP_SECRET=$(PROVISION_USER_TOTP_PASSWORD="$TEST_OWNER_PASSWORD" \
  "$SCRIPT_DIR/provision-user-totp.sh" \
  "$TEST_USER_POOL_ID" "$TEST_USER_POOL_CLIENT_ID" "$TEST_OWNER_EMAIL")

if grep -q '^TEST_OWNER_TOTP_SECRET=' .env; then
  sed -i.bak "s|^TEST_OWNER_TOTP_SECRET=.*|TEST_OWNER_TOTP_SECRET=$OWNER_TOTP_SECRET|" .env
  rm -f .env.bak
else
  printf '\n# TOTP secret for the owner admin test user (provisioned by this script, #336)\nTEST_OWNER_TOTP_SECRET=%s\n' "$OWNER_TOTP_SECRET" >> .env
fi

echo ""
echo "✅ Test users created successfully!"
echo ""
echo "Test users (passwords are in .env and are not printed):"
echo "  Owner:       $TEST_OWNER_EMAIL"
echo "  Contributor: $TEST_CONTRIBUTOR_EMAIL"
echo "  Read-only:   $TEST_READONLY_EMAIL"
if [ -n "$TEST_SMOKE_EMAIL" ]; then
  echo "  Smoke:       $TEST_SMOKE_EMAIL"
fi
echo ""
echo "Integration tests can now be run with: npm run test"
