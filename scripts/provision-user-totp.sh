#!/bin/bash

set -e

log() {
  echo "$@" >&2
}

if [ $# -lt 3 ]; then
  log "Usage: PROVISION_USER_TOTP_PASSWORD=<password> $0 <user-pool-id> <client-id> <username>"
  exit 1
fi

USER_POOL_ID="$1"
CLIENT_ID="$2"
USERNAME="$3"
REGION="${AWS_REGION:-us-east-1}"

PASSWORD="${PROVISION_USER_TOTP_PASSWORD:-}"
if [ -z "$PASSWORD" ]; then
  log "PROVISION_USER_TOTP_PASSWORD is not set; refusing to pass the password on the command line"
  exit 1
fi
unset PROVISION_USER_TOTP_PASSWORD

log "Provisioning TOTP device for: $USERNAME"

if aws cognito-idp admin-get-user \
  --user-pool-id "$USER_POOL_ID" \
  --username "$USERNAME" \
  --region "$REGION" \
  --query 'UserMFASettingList' --output text 2>/dev/null | grep -q "SOFTWARE_TOKEN_MFA"; then
  log "  (Replacing existing TOTP device)"
  aws cognito-idp admin-set-user-mfa-preference \
    --user-pool-id "$USER_POOL_ID" \
    --username "$USERNAME" \
    --software-token-mfa-settings Enabled=false \
    --region "$REGION" >/dev/null
fi

AUTH_PARAMS_FILE=$(mktemp)
chmod 600 "$AUTH_PARAMS_FILE"
ACCESS_TOKEN_PARAMS_FILE=$(mktemp)
chmod 600 "$ACCESS_TOKEN_PARAMS_FILE"
trap 'rm -f "$AUTH_PARAMS_FILE" "$ACCESS_TOKEN_PARAMS_FILE"' EXIT

TOTP_AUTH_USERNAME="$USERNAME" TOTP_AUTH_PASSWORD="$PASSWORD" python3 - "$AUTH_PARAMS_FILE" <<'PY'
import json, os, sys

with open(sys.argv[1], "w") as handle:
    json.dump(
        {
            "AuthParameters": {
                "USERNAME": os.environ["TOTP_AUTH_USERNAME"],
                "PASSWORD": os.environ["TOTP_AUTH_PASSWORD"],
            }
        },
        handle,
    )
PY

ACCESS_TOKEN=$(aws cognito-idp initiate-auth \
  --client-id "$CLIENT_ID" \
  --auth-flow USER_PASSWORD_AUTH \
  --cli-input-json "file://$AUTH_PARAMS_FILE" \
  --region "$REGION" \
  --query 'AuthenticationResult.AccessToken' --output text 2>/dev/null) || \
ACCESS_TOKEN=$(aws cognito-idp admin-initiate-auth \
  --user-pool-id "$USER_POOL_ID" \
  --client-id "$CLIENT_ID" \
  --auth-flow ADMIN_NO_SRP_AUTH \
  --cli-input-json "file://$AUTH_PARAMS_FILE" \
  --region "$REGION" \
  --query 'AuthenticationResult.AccessToken' --output text)

write_access_token_params() {
  TOTP_ACCESS_TOKEN="$ACCESS_TOKEN" TOTP_USER_CODE="${1:-}" \
    python3 - "$ACCESS_TOKEN_PARAMS_FILE" <<'PY'
import json, os, sys

payload = {"AccessToken": os.environ["TOTP_ACCESS_TOKEN"]}
user_code = os.environ["TOTP_USER_CODE"]
if user_code:
    payload["UserCode"] = user_code
with open(sys.argv[1], "w") as handle:
    json.dump(payload, handle)
PY
}

write_access_token_params
TOTP_SECRET=$(aws cognito-idp associate-software-token \
  --cli-input-json "file://$ACCESS_TOKEN_PARAMS_FILE" \
  --region "$REGION" \
  --query 'SecretCode' --output text)

TOTP_CODE=$(TOTP_SECRET="$TOTP_SECRET" python3 - <<'PY'
import base64, hashlib, hmac, os, struct, time
secret = os.environ["TOTP_SECRET"].upper()
secret += "=" * (-len(secret) % 8)
key = base64.b32decode(secret)
counter = int(time.time() // 30)
digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
offset = digest[-1] & 0x0F
print(f"{(struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}")
PY
)

write_access_token_params "$TOTP_CODE"
aws cognito-idp verify-software-token \
  --cli-input-json "file://$ACCESS_TOKEN_PARAMS_FILE" \
  --region "$REGION" >/dev/null

NOW=$(date +%s)
WAIT=$((30 - NOW % 30))
log "  (waiting ${WAIT}s for the next TOTP window)"
sleep "$WAIT"

aws cognito-idp admin-set-user-mfa-preference \
  --user-pool-id "$USER_POOL_ID" \
  --username "$USERNAME" \
  --software-token-mfa-settings Enabled=true,PreferredMfa=true \
  --region "$REGION" >/dev/null

log "  ✓ TOTP device provisioned"
echo "$TOTP_SECRET"
