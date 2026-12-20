#!/bin/bash

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

log() {
  echo "$@" >&2
}

if [ $# -lt 3 ]; then
  log "Usage: $0 <run-id> <user-pool-id> <client-id>"
  exit 1
fi

RUN_ID="$1"
USER_POOL_ID="$2"
CLIENT_ID="$3"

# shellcheck source=/dev/null
source "$(cd "$(dirname "$0")" && pwd)/ephemeral-recover-common.sh"

validate_run_id "$RUN_ID" || exit 1

REGION="${AWS_REGION:-us-east-1}"
TEST_DOMAIN="${EPHEMERAL_TEST_DOMAIN:-kernelworx.test}"

OWNER_EMAIL="${RUN_ID}-owner@${TEST_DOMAIN}"
CONTRIBUTOR_EMAIL="${RUN_ID}-contributor@${TEST_DOMAIN}"
READONLY_EMAIL="${RUN_ID}-readonly@${TEST_DOMAIN}"
SMOKE_EMAIL="${RUN_ID}-smoke@${TEST_DOMAIN}"

generate_password() {
  local prefix
  prefix=$(openssl rand -hex 9)
  echo "${prefix}Aa1!"
}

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

USERNAME_EXISTS_EXCEPTION="UsernameExistsException"
USER_NOT_FOUND_EXCEPTION="UserNotFoundException"

PASSWORD_SET_ATTEMPTS=5
PASSWORD_SET_BACKOFF_SECONDS=2

set_user_password() {
  local email=$1
  local password=$2
  local attempt=1
  local error=""
  while [ "$attempt" -le "$PASSWORD_SET_ATTEMPTS" ]; do
    write_password_params Password "$password"
    error=$(aws cognito-idp admin-set-user-password \
      --user-pool-id "$USER_POOL_ID" \
      --username "$email" \
      --permanent \
      --cli-input-json "file://$CRED_PARAMS_FILE" \
      --region "$REGION" 2>&1) && return 0
    case "$error" in
      *"An error occurred ($USER_NOT_FOUND_EXCEPTION) when calling the "*)
        log "ERROR: Cognito has no user $email ($USER_NOT_FOUND_EXCEPTION), so its password cannot be set."
        log "  The user creation above did not take effect; this is not a retryable failure."
        return 1
        ;;
    esac
    log "  (Attempt $attempt/$PASSWORD_SET_ATTEMPTS could not set the password for $email: $error)"
    attempt=$((attempt + 1))
    sleep "$PASSWORD_SET_BACKOFF_SECONDS"
  done
  log "Refusing to export test credentials: the password for $email was never set."
  if [ -n "$error" ]; then
    log "  Last Cognito error: $error"
  fi
  return 1
}

OWNER_PASSWORD=$(generate_password)
CONTRIBUTOR_PASSWORD=$(generate_password)
READONLY_PASSWORD=$(generate_password)
SMOKE_PASSWORD=$(generate_password)

log "Creating ephemeral test users in pool: $USER_POOL_ID"
log "  Region: $REGION"
log ""

create_or_update_user() {
  local user_type=$1
  local email=$2
  local password=$3

  log "Setting up $user_type user: $email"

  local create_error=""
  write_password_params TemporaryPassword "$password"
  if ! create_error=$(aws cognito-idp admin-create-user \
    --user-pool-id "$USER_POOL_ID" \
    --username "$email" \
    --message-action SUPPRESS \
    --cli-input-json "file://$CRED_PARAMS_FILE" \
    --region "$REGION" 2>&1); then
    case "$create_error" in
      *"An error occurred ($USERNAME_EXISTS_EXCEPTION) when calling the "*)
        log "  (User already exists; continuing with the existing account)"
        ;;
      *)
        log "ERROR: could not create the $user_type user $email. Cognito said:"
        log "  $create_error"
        log "  This is not an 'already exists' condition, so the run cannot continue."
        exit 1
        ;;
    esac
  fi

  set_user_password "$email" "$password"

  aws cognito-idp admin-update-user-attributes \
    --user-pool-id "$USER_POOL_ID" \
    --username "$email" \
    --user-attributes Name=email_verified,Value=true \
    --region "$REGION" \
    >/dev/null 2>&1 || true

  log "  ✓ $user_type user ready"
}

create_or_update_user "Owner" "$OWNER_EMAIL" "$OWNER_PASSWORD"
create_or_update_user "Contributor" "$CONTRIBUTOR_EMAIL" "$CONTRIBUTOR_PASSWORD"
create_or_update_user "Read-only" "$READONLY_EMAIL" "$READONLY_PASSWORD"
create_or_update_user "Smoke" "$SMOKE_EMAIL" "$SMOKE_PASSWORD"

log ""
log "Ensuring ADMIN group exists..."
aws cognito-idp create-group \
  --user-pool-id "$USER_POOL_ID" \
  --group-name ADMIN \
  --region "$REGION" \
  >/dev/null 2>&1 || log "  (ADMIN group may already exist)"

log "Adding owner to ADMIN group..."
aws cognito-idp admin-add-user-to-group \
  --user-pool-id "$USER_POOL_ID" \
  --username "$OWNER_EMAIL" \
  --group-name ADMIN \
  --region "$REGION" \
  >/dev/null 2>&1 || log "  (Group membership may already exist)"

log ""
log "🔐 Provisioning TOTP MFA for the owner admin user (#336)..."
OWNER_TOTP_SECRET=$(PROVISION_USER_TOTP_PASSWORD="$OWNER_PASSWORD" \
  "$SCRIPT_DIR/provision-user-totp.sh" \
  "$USER_POOL_ID" "$CLIENT_ID" "$OWNER_EMAIL")

log ""
echo "export TEST_OWNER_EMAIL=$OWNER_EMAIL"
echo "export TEST_OWNER_PASSWORD=$OWNER_PASSWORD"
echo "export TEST_OWNER_TOTP_SECRET=$OWNER_TOTP_SECRET"
echo "export TEST_CONTRIBUTOR_EMAIL=$CONTRIBUTOR_EMAIL"
echo "export TEST_CONTRIBUTOR_PASSWORD=$CONTRIBUTOR_PASSWORD"
echo "export TEST_READONLY_EMAIL=$READONLY_EMAIL"
echo "export TEST_READONLY_PASSWORD=$READONLY_PASSWORD"
echo "export TEST_SMOKE_EMAIL=$SMOKE_EMAIL"
echo "export TEST_SMOKE_PASSWORD=$SMOKE_PASSWORD"
