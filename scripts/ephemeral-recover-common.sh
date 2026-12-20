#!/bin/bash
# Common helpers for ephemeral environment recovery workflows.
# Sourced by ephemeral-env.sh, recover-deploy.sh, and recover-destroy.sh.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
ENV_DIR="$ROOT_DIR/tofu/application/environments/ephemeral"
STATE_BUCKET="${STATE_BUCKET:-kernelworx-tofu-state-us-east-1-dev}"
STATE_REGION="${STATE_REGION:-us-east-1}"

log() {
  echo "$@" >&2
}

# Reject run-ids that are not plain [A-Za-z0-9._-] before they reach an S3
# state key or a -var value. This function is the single owner of the rule (the
# same rule scripts/generate_integration_env.py applies); the contract it
# enforces and the entry points that call it are documented in the
# "Run identifiers" section of docs/scripts/README.md.
validate_run_id() {
  local run_id="$1"
  if ! [[ "$run_id" =~ ^[A-Za-z0-9._-]+$ ]]; then
    log "❌ Invalid run-id: must match [A-Za-z0-9._-]+"
    return 1
  fi
  return 0
}

load_env() {
  if [ -f "$ROOT_DIR/.env" ]; then
    set -a
    # shellcheck source=/dev/null
    source "$ROOT_DIR/.env"
    set +a
  fi

  if [ -z "$TF_VAR_encryption_passphrase" ]; then
    log "❌ TF_VAR_encryption_passphrase not set"
    exit 1
  fi
}

init_backend() {
  local run_id="$1"
  local state_key="application/ephemeral/${run_id}/terraform.tfstate"

  # The Lambda layer data source needs a non-empty directory during init/plan.
  mkdir -p "$ROOT_DIR/.build/lambda-layer/python"
  echo "# placeholder" > "$ROOT_DIR/.build/lambda-layer/python/.placeholder"

  log "📦 Initializing OpenTofu backend..."
  cd "$ENV_DIR" || exit 1
  tofu init -input=false \
    -backend-config="key=$state_key" \
    -backend-config="bucket=$STATE_BUCKET" \
    -backend-config="region=$STATE_REGION"
}

import_resource() {
  local run_id="$1"
  local address="$2"
  local id="$3"
  if [ -z "$id" ] || [ "$id" = "None" ]; then
    log "   ⚠️  Skipping import of $address (no id found)"
    return 0
  fi
  log "   📥 Importing $address ($id)"
  if ! tofu import -input=false -var="environment=$run_id" "$address" "$id"; then
    log "   ⚠️  Import of $address ($id) failed; continuing."
  fi
  return 0
}

# Empty S3 buckets (including all versions and delete markers) before teardown/destroy
# so that `tofu destroy` or bucket deletion does not fail with BucketNotEmpty.
empty_ephemeral_s3_buckets() {
  local run_id="$1"
  local region="${AWS_REGION:-us-east-1}"
  local suffix="-ue1-${run_id}"

  log "🧹 Emptying S3 buckets for run: $run_id"
  for bucket_type in static exports; do
    local bucket_name="kernelworx-${bucket_type}${suffix}"
    if aws s3api head-bucket --bucket "$bucket_name" --region "$region" 2>/dev/null; then
      log "   Emptying bucket: $bucket_name"
      python3 - "$bucket_name" "$region" <<'PY' || true
import json
import subprocess
import sys

bucket = sys.argv[1]
region = sys.argv[2]

key_marker = None
version_id_marker = None

while True:
    cmd = ["aws", "s3api", "list-object-versions", "--bucket", bucket, "--region", region, "--output", "json"]
    if key_marker:
        cmd += ["--key-marker", key_marker]
    if version_id_marker:
        cmd += ["--version-id-marker", version_id_marker]

    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0 or not res.stdout:
        break
    try:
        data = json.loads(res.stdout)
    except Exception:
        break

    objects_to_delete = []
    for v in data.get("Versions", []):
        key = v.get("Key")
        vid = v.get("VersionId")
        if key:
            entry = {"Key": key}
            if vid and vid != "null":
                entry["VersionId"] = vid
            objects_to_delete.append(entry)
    for m in data.get("DeleteMarkers", []):
        key = m.get("Key")
        vid = m.get("VersionId")
        if key:
            entry = {"Key": key}
            if vid and vid != "null":
                entry["VersionId"] = vid
            objects_to_delete.append(entry)

    if objects_to_delete:
        for i in range(0, len(objects_to_delete), 1000):
            batch = objects_to_delete[i:i+1000]
            del_payload = json.dumps({"Objects": batch, "Quiet": True})
            subprocess.run(
                ["aws", "s3api", "delete-objects", "--bucket", bucket, "--delete", del_payload, "--region", region],
                capture_output=True, text=True, check=False
            )

    if not data.get("IsTruncated"):
        break

    key_marker = data.get("NextKeyMarker")
    version_id_marker = data.get("NextVersionIdMarker")
    if not key_marker:
        break

# Fallback cleanup for unversioned objects
subprocess.run(
    ["aws", "s3", "rm", f"s3://{bucket}", "--recursive", "--region", region],
    capture_output=True, text=True, check=False
)
PY
    fi
  done
}

# If the state object has been deleted (e.g. by a previous failed teardown run
# that removed state before destroy succeeded), restore the latest S3 version
# so the next `tofu` operation (import, plan/apply, or destroy) can run against
# the real resource state.
recover_state_if_missing() {
  local run_id="$1"
  local state_key="application/ephemeral/${run_id}/terraform.tfstate"
  local state_url="s3://${STATE_BUCKET}/${state_key}"

  log "📦 Checking state object: $state_url"
  if aws s3api head-object --bucket "$STATE_BUCKET" --key "$state_key" --region "$STATE_REGION" >/dev/null 2>&1; then
    log "   State object exists."
    return 0
  fi

  log "   State object is missing; searching S3 versions for recoverable state..."
  local latest_version
  latest_version=$(aws s3api list-object-versions \
    --bucket "$STATE_BUCKET" \
    --prefix "$state_key" \
    --region "$STATE_REGION" \
    --query "sort_by(Versions[?Key=='${state_key}'], &LastModified)[-1].VersionId" \
    --output text 2>/dev/null | head -n1)

  if [ -z "$latest_version" ] || [ "$latest_version" = "None" ]; then
    log "   ⚠️  No previous state version found; continuing with empty state."
    return 0
  fi

  log "   🔄 Restoring state from version $latest_version"
  aws s3api copy-object \
    --bucket "$STATE_BUCKET" \
    --key "$state_key" \
    --copy-source "${STATE_BUCKET}/${state_key}?versionId=${latest_version}" \
    --region "$STATE_REGION"
}

# Discover and import all known ephemeral resources for a run-id. Each import
# is allowed to fail so partial orphan sets are still handled.
import_ephemeral_resources() {
  local run_id="$1"
  local region="${AWS_REGION:-us-east-1}"
  local suffix="-ue1-${run_id}"

  log "🔄 Importing existing AWS resources for run: $run_id"

  # DynamoDB tables
  log "   Importing DynamoDB tables..."
  # Show & Sell wave 1 added units, unit-campaigns, inventory, order-fulfillments,
  # and show-and-sells; the coverage guard in
  # tests/unit/test_ephemeral_reliability.py fails if a table declared in the
  # dynamodb module is missing here.
  for table in accounts catalogs profiles campaigns orders shares invites shared-campaigns public-order-throttles units unit-campaigns inventory order-fulfillments show-and-sells; do
    table_name="kernelworx-${table}${suffix}"
    resource_name=$(echo "$table" | tr '-' '_')
    if aws dynamodb describe-table --table-name "$table_name" --region "$region" >/dev/null 2>&1; then
      import_resource "$run_id" "module.dynamodb.aws_dynamodb_table.${resource_name}" "$table_name"
    fi
  done

  # S3 buckets
  log "   Importing S3 buckets..."
  if aws s3api head-bucket --bucket "kernelworx-static${suffix}" --region "$region" 2>/dev/null; then
    import_resource "$run_id" "module.s3.aws_s3_bucket.static" "kernelworx-static${suffix}"
  fi
  if aws s3api head-bucket --bucket "kernelworx-exports${suffix}" --region "$region" 2>/dev/null; then
    import_resource "$run_id" "module.s3.aws_s3_bucket.exports" "kernelworx-exports${suffix}"
  fi

  # S3 bucket sub-resources (versioning, encryption, public access, lifecycle, CORS).
  log "   Importing S3 bucket sub-resources..."
  import_resource "$run_id" "module.s3.aws_s3_bucket_versioning.static" "kernelworx-static${suffix}"
  import_resource "$run_id" "module.s3.aws_s3_bucket_server_side_encryption_configuration.static" "kernelworx-static${suffix}"
  import_resource "$run_id" "module.s3.aws_s3_bucket_public_access_block.static" "kernelworx-static${suffix}"
  import_resource "$run_id" "module.s3.aws_s3_bucket_versioning.exports" "kernelworx-exports${suffix}"
  import_resource "$run_id" "module.s3.aws_s3_bucket_server_side_encryption_configuration.exports" "kernelworx-exports${suffix}"
  import_resource "$run_id" "module.s3.aws_s3_bucket_public_access_block.exports" "kernelworx-exports${suffix}"
  import_resource "$run_id" "module.s3.aws_s3_bucket_lifecycle_configuration.exports" "kernelworx-exports${suffix}"
  import_resource "$run_id" "module.s3.aws_s3_bucket_cors_configuration.exports" "kernelworx-exports${suffix}"
  # #525: deny-insecure-transport bucket policies (import id = bucket name).
  import_resource "$run_id" "module.s3.aws_s3_bucket_policy.exports" "kernelworx-exports${suffix}"
  import_resource "$run_id" "module.cloudfront.aws_s3_bucket_policy.static" "kernelworx-static${suffix}"

  # IAM roles
  log "   Importing IAM roles..."
  local lambda_post_auth_exec_role="kernelworx-lambda-post-auth-exec${suffix}"
  local lambda_admin_exec_role="kernelworx-lambda-admin-exec${suffix}"
  local lambda_campaign_exec_role="kernelworx-lambda-campaign-exec${suffix}"
  local lambda_profile_sharing_exec_role="kernelworx-lambda-profile-sharing-exec${suffix}"
  local lambda_payment_exec_role="kernelworx-lambda-payment-exec${suffix}"
  local lambda_account_reporting_exec_role="kernelworx-lambda-account-reporting-exec${suffix}"
  local lambda_public_orders_exec_role="kernelworx-lambda-public-orders-exec${suffix}"
  local lambda_unit_tenant_exec_role="kernelworx-lambda-unit-tenant-exec${suffix}"
  local lambda_unit_campaign_exec_role="kernelworx-lambda-unit-campaign-exec${suffix}"
  local lambda_inventory_exec_role="kernelworx-lambda-inventory-exec${suffix}"
  local lambda_show_and_sell_exec_role="kernelworx-lambda-show-and-sell-exec${suffix}"
  local lambda_participant_data_exec_role="kernelworx-lambda-participant-data-exec${suffix}"
  local appsync_role="kernelworx-appsync${suffix}"
  local cognito_sms_role="kernelworx${suffix}-UserPoolsmsRole"
  local appsync_logging_role="kernelworx-api${suffix}-logs"

  # #355 retired the monolithic shared execution role (kernelworx-lambda-exec-*);
  # it has no import here because it no longer exists in the configuration.
  import_resource "$run_id" "module.iam.aws_iam_role.lambda_post_auth_execution" "$lambda_post_auth_exec_role"
  import_resource "$run_id" "module.iam.aws_iam_role.lambda_admin_execution" "$lambda_admin_exec_role"
  import_resource "$run_id" "module.iam.aws_iam_role.lambda_campaign_execution" "$lambda_campaign_exec_role"
  import_resource "$run_id" "module.iam.aws_iam_role.lambda_profile_sharing_execution" "$lambda_profile_sharing_exec_role"
  import_resource "$run_id" "module.iam.aws_iam_role.lambda_payment_execution" "$lambda_payment_exec_role"
  import_resource "$run_id" "module.iam.aws_iam_role.lambda_account_reporting_execution" "$lambda_account_reporting_exec_role"
  import_resource "$run_id" "module.iam.aws_iam_role.lambda_public_orders_execution" "$lambda_public_orders_exec_role"
  import_resource "$run_id" "module.iam.aws_iam_role.lambda_unit_tenant_execution" "$lambda_unit_tenant_exec_role"
  import_resource "$run_id" "module.iam.aws_iam_role.lambda_unit_campaign_execution" "$lambda_unit_campaign_exec_role"
  import_resource "$run_id" "module.iam.aws_iam_role.lambda_inventory_execution" "$lambda_inventory_exec_role"
  import_resource "$run_id" "module.iam.aws_iam_role.lambda_show_and_sell_execution" "$lambda_show_and_sell_exec_role"
  import_resource "$run_id" "module.iam.aws_iam_role.lambda_participant_data_execution" "$lambda_participant_data_exec_role"
  import_resource "$run_id" "module.iam.aws_iam_role.appsync_service" "$appsync_role"
  import_resource "$run_id" "module.appsync.aws_iam_role.appsync_logging" "$appsync_logging_role"
  import_resource "$run_id" "module.iam.aws_iam_role.cognito_sms" "$cognito_sms_role"

  # IAM policy attachments and inline policies. These must be in state so that
  # `tofu destroy` can detach/delete them before removing the parent roles.
  log "   Importing IAM policies..."
  import_resource "$run_id" "module.iam.aws_iam_role_policy_attachment.lambda_post_auth_basic" "${lambda_post_auth_exec_role}/arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
  import_resource "$run_id" "module.iam.aws_iam_role_policy.lambda_post_auth_dynamodb" "${lambda_post_auth_exec_role}:dynamodb-access"

  import_resource "$run_id" "module.iam.aws_iam_role_policy_attachment.lambda_admin_basic" "${lambda_admin_exec_role}/arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
  import_resource "$run_id" "module.iam.aws_iam_role_policy.lambda_admin_dynamodb" "${lambda_admin_exec_role}:dynamodb-access"
  import_resource "$run_id" "module.iam.aws_iam_role_policy.lambda_admin_s3" "${lambda_admin_exec_role}:s3-access"
  import_resource "$run_id" "module.iam.aws_iam_role_policy.lambda_admin_cloudfront" "${lambda_admin_exec_role}:cloudfront-invalidation"

  import_resource "$run_id" "module.iam.aws_iam_role_policy_attachment.lambda_campaign_basic" "${lambda_campaign_exec_role}/arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
  import_resource "$run_id" "module.iam.aws_iam_role_policy.lambda_campaign_dynamodb" "${lambda_campaign_exec_role}:dynamodb-access"

  import_resource "$run_id" "module.iam.aws_iam_role_policy_attachment.lambda_profile_sharing_basic" "${lambda_profile_sharing_exec_role}/arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
  import_resource "$run_id" "module.iam.aws_iam_role_policy.lambda_profile_sharing_dynamodb" "${lambda_profile_sharing_exec_role}:dynamodb-access"
  import_resource "$run_id" "module.iam.aws_iam_role_policy.lambda_profile_sharing_s3" "${lambda_profile_sharing_exec_role}:s3-reports-cleanup"
  import_resource "$run_id" "module.iam.aws_iam_role_policy_attachment.lambda_payment_basic" "${lambda_payment_exec_role}/arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
  import_resource "$run_id" "module.iam.aws_iam_role_policy.lambda_payment_dynamodb" "${lambda_payment_exec_role}:dynamodb-access"
  import_resource "$run_id" "module.iam.aws_iam_role_policy.lambda_payment_s3" "${lambda_payment_exec_role}:s3-qr-codes"
  import_resource "$run_id" "module.iam.aws_iam_role_policy_attachment.lambda_account_reporting_basic" "${lambda_account_reporting_exec_role}/arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
  import_resource "$run_id" "module.iam.aws_iam_role_policy.lambda_account_reporting_dynamodb" "${lambda_account_reporting_exec_role}:dynamodb-access"
  import_resource "$run_id" "module.iam.aws_iam_role_policy.lambda_account_reporting_s3" "${lambda_account_reporting_exec_role}:s3-reports"
  import_resource "$run_id" "module.iam.aws_iam_role_policy_attachment.lambda_public_orders_basic" "${lambda_public_orders_exec_role}/arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
  import_resource "$run_id" "module.iam.aws_iam_role_policy.lambda_public_orders_dynamodb" "${lambda_public_orders_exec_role}:dynamodb-access"
  import_resource "$run_id" "module.iam.aws_iam_role_policy.lambda_public_orders_s3" "${lambda_public_orders_exec_role}:s3-qr-codes"
  # Wave 2 Unit tenant (§1.7 / SCOPE-1): the unit-operations Lambda's scoped role.
  import_resource "$run_id" "module.iam.aws_iam_role_policy_attachment.lambda_unit_tenant_basic" "${lambda_unit_tenant_exec_role}/arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
  import_resource "$run_id" "module.iam.aws_iam_role_policy.lambda_unit_tenant_dynamodb" "${lambda_unit_tenant_exec_role}:dynamodb-access"
  import_resource "$run_id" "module.iam.aws_iam_role_policy.lambda_unit_tenant_s3" "${lambda_unit_tenant_exec_role}:s3-qr-codes"
  import_resource "$run_id" "module.iam.aws_iam_role_policy_attachment.lambda_unit_campaign_basic" "${lambda_unit_campaign_exec_role}/arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
  import_resource "$run_id" "module.iam.aws_iam_role_policy.lambda_unit_campaign_dynamodb" "${lambda_unit_campaign_exec_role}:dynamodb-access"
  import_resource "$run_id" "module.iam.aws_iam_role_policy_attachment.lambda_inventory_basic" "${lambda_inventory_exec_role}/arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
  import_resource "$run_id" "module.iam.aws_iam_role_policy.lambda_inventory_dynamodb" "${lambda_inventory_exec_role}:dynamodb-access"
  import_resource "$run_id" "module.iam.aws_iam_role_policy_attachment.lambda_show_and_sell_basic" "${lambda_show_and_sell_exec_role}/arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
  import_resource "$run_id" "module.iam.aws_iam_role_policy.lambda_show_and_sell_dynamodb" "${lambda_show_and_sell_exec_role}:dynamodb-access"
  import_resource "$run_id" "module.iam.aws_iam_role_policy_attachment.lambda_participant_data_basic" "${lambda_participant_data_exec_role}/arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
  import_resource "$run_id" "module.iam.aws_iam_role_policy.lambda_participant_data_dynamodb" "${lambda_participant_data_exec_role}:dynamodb-access"
  # KW-PUBLIC-ORDERS-SES-1: exists only where the SES module is instantiated
  # (dev); count is zero on ephemeral, so this import is expected to fail there
  # and import_resource tolerates that.
  import_resource "$run_id" "module.iam.aws_iam_role_policy.lambda_public_orders_ses[0]" "${lambda_public_orders_exec_role}:ses-order-emails"

  import_resource "$run_id" "module.iam.aws_iam_role_policy.cognito_sms" "${cognito_sms_role}:sns-publish"
  import_resource "$run_id" "module.appsync.aws_iam_role_policy.appsync_logging" "${appsync_logging_role}:appsync-logging"
  import_resource "$run_id" "module.iam.aws_iam_role_policy.appsync_dynamodb" "${appsync_role}:dynamodb-access"
  import_resource "$run_id" "module.iam.aws_iam_role_policy.appsync_lambda[0]" "${appsync_role}:lambda-invoke"

  # Cognito user pool, client, and prefix domain
  log "   Importing Cognito resources..."
  local user_pool_id=""
  local cognito_next_token=""
  while true; do
    local cognito_args=()
    cognito_args+=(--region "$region" --output json)
    if [ -n "$cognito_next_token" ]; then
      cognito_args+=(--starting-token "$cognito_next_token")
    fi

    local cognito_page
    cognito_page=$(aws cognito-idp list-user-pools "${cognito_args[@]}" 2>/dev/null || true)
    if [ -z "$cognito_page" ]; then
      break
    fi

    user_pool_id=$(echo "$cognito_page" | python3 -c "import sys, json; d=json.load(sys.stdin); pools=[p for p in d.get('UserPools', []) if p.get('Name')=='kernelworx-users${suffix}']; print(pools[0]['Id'] if pools else '')" 2>/dev/null || true)
    if [ -n "$user_pool_id" ]; then
      break
    fi

    cognito_next_token=$(echo "$cognito_page" | python3 -c "import sys, json; d=json.load(sys.stdin); print(d.get('NextToken', ''))" 2>/dev/null || true)
    [ -z "$cognito_next_token" ] && break
  done
  if [ -n "$user_pool_id" ] && [ "$user_pool_id" != "None" ]; then
    import_resource "$run_id" "module.cognito.aws_cognito_user_pool.main" "$user_pool_id"

    local client_id
    client_id=$(aws cognito-idp list-user-pool-clients --user-pool-id "$user_pool_id" --region "$region" --query "UserPoolClients[?ClientName=='KernelWorx-Web'].ClientId | [0]" --output text 2>/dev/null | head -n1 || true)
    if [ -n "$client_id" ] && [ "$client_id" != "None" ]; then
      import_resource "$run_id" "module.cognito.aws_cognito_user_pool_client.web" "${user_pool_id}/${client_id}"
    fi

    import_resource "$run_id" "module.cognito.aws_cognito_user_pool_domain.prefix[0]" "kernelworx${suffix}"

    # Show & Sell preview gate group (WORK-78 wave 1). The group name is
    # constant across environments; the import id is <pool_id>/<group_name>.
    import_resource "$run_id" "module.cognito.aws_cognito_user_group.show_sell_preview" "${user_pool_id}/show-sell-preview"

    # Cognito Lambda trigger permissions. These are state-tracked and must be
    # imported so the following apply does not try to recreate them.
    local pre_signup_name="kernelworx-pre-signup${suffix}"
    local post_auth_name="kernelworx-post-auth${suffix}"
    local pre_token_generation_name="kernelworx-pre-token-generation${suffix}"
    if aws lambda get-function --function-name "$pre_signup_name" --region "$region" >/dev/null 2>&1; then
      import_resource "$run_id" "module.cognito.aws_lambda_permission.cognito_pre_signup[0]" "AllowCognitoInvokePreSignup/${pre_signup_name}"
    fi
    if aws lambda get-function --function-name "$post_auth_name" --region "$region" >/dev/null 2>&1; then
      import_resource "$run_id" "module.cognito.aws_lambda_permission.cognito_post_auth[0]" "AllowCognitoInvokePostAuth/${post_auth_name}"
      import_resource "$run_id" "module.cognito.aws_lambda_permission.cognito_post_confirmation[0]" "AllowCognitoInvokePostConfirmation/${post_auth_name}"
    fi
    if aws lambda get-function --function-name "$pre_token_generation_name" --region "$region" >/dev/null 2>&1; then
      import_resource "$run_id" "module.cognito.aws_lambda_permission.cognito_pre_token_generation[0]" "AllowCognitoInvokePreTokenGeneration/${pre_token_generation_name}"
    fi

    # Cognito inline policy attached to the Lambda admin execution role.
    import_resource "$run_id" "module.cognito.aws_iam_role_policy.lambda_cognito_admin" "${lambda_admin_exec_role}:cognito-admin"
  fi

  # AppSync API
  log "   Importing AppSync API..."
  local appsync_id=""
  local api_next_token=""
  while true; do
    local api_args=()
    api_args+=(--region "$region" --output json)
    if [ -n "$api_next_token" ]; then
      api_args+=(--starting-token "$api_next_token")
    fi

    local api_page
    api_page=$(aws appsync list-graphql-apis "${api_args[@]}" 2>/dev/null || true)
    if [ -z "$api_page" ]; then
      break
    fi

    appsync_id=$(echo "$api_page" | python3 -c "import sys, json; d=json.load(sys.stdin); apis=[a for a in d.get('graphqlApis', []) if a.get('name')=='kernelworx-api${suffix}']; print(apis[0]['apiId'] if apis else '')" 2>/dev/null || true)
    if [ -n "$appsync_id" ]; then
      break
    fi

    api_next_token=$(echo "$api_page" | python3 -c "import sys, json; d=json.load(sys.stdin); print(d.get('nextToken', ''))" 2>/dev/null || true)
    [ -z "$api_next_token" ] && break
  done
  if [ -n "$appsync_id" ] && [ "$appsync_id" != "None" ]; then
    import_resource "$run_id" "module.appsync.aws_appsync_graphql_api.main" "$appsync_id"
    import_resource "$run_id" "module.appsync.aws_cloudwatch_log_group.appsync" "/aws/appsync/apis/${appsync_id}"

    # The public-orders API keys (#679 rev 7, SEC-3 two-slot rotation model).
    # The dynamic AppSync importer below discovers datasources, functions and
    # resolvers only, so the keys need their own static import lines here
    # (guarded by tests/unit/test_ephemeral_reliability.py). Matched by the
    # "slot A"/"slot B" tags in the descriptions because AppSync has no name
    # for a key; the id is "<api_id>:<key_id>". Slot B only exists during a
    # rotation window (var.public_orders_key_slots = "ab" or "b").
    local api_key_ids
    api_key_ids=$(aws appsync list-api-keys --api-id "$appsync_id" --region "$region" --output json 2>/dev/null | python3 -c "
import sys, json
d = json.load(sys.stdin)
for k in d.get('apiKeys', []):
    desc = k.get('description', '')
    if 'Public orders slot A' in desc:
        print('A=' + k['id'])
    elif 'Public orders rotation slot B' in desc:
        print('B=' + k['id'])
" 2>/dev/null || true)
    local api_key_id_a="" api_key_id_b=""
    api_key_id_a=$(echo "$api_key_ids" | sed -n 's/^A=//p' | head -1)
    api_key_id_b=$(echo "$api_key_ids" | sed -n 's/^B=//p' | head -1)
    if [ -n "$api_key_id_a" ]; then
      import_resource "$run_id" "module.appsync.aws_appsync_api_key.public_orders[0]" "${appsync_id}:${api_key_id_a}"
    fi
    if [ -n "$api_key_id_b" ]; then
      import_resource "$run_id" "module.appsync.aws_appsync_api_key.public_orders_rotation[0]" "${appsync_id}:${api_key_id_b}"
    fi

    # AppSync data layer (datasources, functions, resolvers).
    import_ephemeral_appsync_resources "$run_id" "$appsync_id"
  fi

  # Lambda layer version
  log "   Importing Lambda layer version..."
  local layer_versions
  layer_versions=$(aws lambda list-layer-versions --layer-name "kernelworx-deps${suffix}" --region "$region" --query 'LayerVersions[].Version' --output text 2>/dev/null || true)
  for version in $layer_versions; do
    local layer_arn
    layer_arn=$(aws lambda get-layer-version --layer-name "kernelworx-deps${suffix}" --version-number "$version" --region "$region" --query 'LayerVersionArn' --output text 2>/dev/null || true)
    if [ -n "$layer_arn" ] && [ "$layer_arn" != "None" ]; then
      import_resource "$run_id" "module.lambda.aws_lambda_layer_version.shared" "$layer_arn"
      break
    fi
  done

  # Lambda functions
  log "   Importing Lambda functions..."
  local func_names=""
  local next_marker=""
  while true; do
    local args=()
    args+=(--region "$region" --output json)
    if [ -n "$next_marker" ]; then
      args+=(--starting-token "$next_marker")
    fi

    local page
    page=$(aws lambda list-functions "${args[@]}" 2>/dev/null || true)
    if [ -z "$page" ]; then
      break
    fi

    local names
    names=$(echo "$page" | python3 -c "import sys, json; d=json.load(sys.stdin); print('\n'.join(f['FunctionName'] for f in d.get('Functions', []) if f['FunctionName'].endswith('${suffix}')))" 2>/dev/null || true)
    if [ -n "$names" ]; then
      if [ -n "$func_names" ]; then
        func_names="$func_names
$names"
      else
        func_names="$names"
      fi
    fi

    next_marker=$(echo "$page" | python3 -c "import sys, json; d=json.load(sys.stdin); print(d.get('NextMarker', ''))" 2>/dev/null || true)
    [ -z "$next_marker" ] && break
  done
  for func_name in $func_names; do
    local base_name
    base_name=$(echo "$func_name" | sed "s/^kernelworx-//;s/${suffix}$//")
    case "$base_name" in
      post-auth|pre-signup|pre-token-generation)
        import_resource "$run_id" "module.lambda.aws_lambda_function.trigger_functions[\"${base_name}\"]" "$func_name"
        import_resource "$run_id" "module.lambda.aws_cloudwatch_log_group.trigger_functions[\"${base_name}\"]" "/aws/lambda/${func_name}"
        ;;
      *)
        import_resource "$run_id" "module.lambda.aws_lambda_function.functions[\"${base_name}\"]" "$func_name"
        import_resource "$run_id" "module.lambda.aws_cloudwatch_log_group.functions[\"${base_name}\"]" "/aws/lambda/${func_name}"
        ;;
    esac
  done
}

# Import AppSync datasources, functions, and resolvers for an already-discovered API.
# The Terraform resource names are parsed from the appsync module so imports stay in
# sync with configuration changes without maintaining a hand-written lookup table.
import_ephemeral_appsync_resources() {
  local run_id="$1"
  local appsync_id="$2"
  local region="${AWS_REGION:-us-east-1}"
  local env_suffix="_${run_id//-/_}"
  local module_dir="$ROOT_DIR/tofu/application/modules/appsync"

  if [ -z "$appsync_id" ] || [ "$appsync_id" = "None" ]; then
    return 0
  fi

  log "   Importing AppSync datasources, functions, and resolvers..."

  python3 - "$module_dir" "$appsync_id" "$env_suffix" "$region" "$run_id" <<'PY'
import json
import re
import subprocess
import sys
from pathlib import Path

module_dir = Path(sys.argv[1])
appsync_id = sys.argv[2]
env_suffix = sys.argv[3]
region = sys.argv[4]
run_id = sys.argv[5]


def _run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


def _list_items(cmd, list_key):
    """Yield every item across all pages of an AWS CLI AppSync list-* call.

    AppSync caps the service maxResults (CLI --page-size) at 25 for both
    list-functions and list-resolvers. The AWS CLI retrieves all pages by
    default; when its output is bounded (e.g. --max-items), it emits NextToken
    and resumes with --starting-token. Never pass the service nextToken to
    --next-token (not a valid CLI flag). A failed later page stops pagination
    while keeping the items already retrieved.
    """
    next_token = None
    while True:
        page_cmd = list(cmd)
        if next_token:
            page_cmd += ["--starting-token", next_token]
        result = _run(page_cmd)
        if result.returncode != 0 or not result.stdout:
            break
        data = json.loads(result.stdout)
        yield from data.get(list_key, [])
        next_token = data.get("NextToken")
        if not next_token or next_token == "None":
            break


def _import(address, resource_id):
    print(f"   📥 Importing {address} ({resource_id})", file=sys.stderr)
    subprocess.run(
        ["tofu", "import", "-input=false", f"-var=environment={run_id}", address, resource_id],
        check=False,
    )


def _parse_blocks(content, resource_type):
    pattern = re.compile(r'resource\s+"' + resource_type + r'"\s+"([^"]+)"\s*\{', re.DOTALL)
    blocks = {}
    for match in pattern.finditer(content):
        name = match.group(1)
        start = match.end() - 1
        depth = 0
        i = start
        while i < len(content):
            if content[i] == "{":
                depth += 1
            elif content[i] == "}":
                depth -= 1
                if depth == 0:
                    blocks[name] = content[start : i + 1]
                    break
            i += 1
    return blocks


def _attr(block, key):
    match = re.search(r"\b" + key + r'\s*=\s*"([^"]+)"', block)
    return match.group(1) if match else None


content = "".join(f.read_text() + "\n" for f in sorted(module_dir.glob("*.tf")))

# Datasources: AWS name -> Terraform resource name.
ds_blocks = _parse_blocks(content, "aws_appsync_datasource")
ds_map = {name: _attr(block, "name") for name, block in ds_blocks.items()}
result = _run(
    ["aws", "appsync", "list-data-sources", "--api-id", appsync_id, "--region", region, "--output", "json"]
)
if result.returncode == 0 and result.stdout:
    for ds in json.loads(result.stdout).get("dataSources", []):
        aws_name = ds.get("name")
        for rname, cfg_name in ds_map.items():
            if cfg_name == aws_name:
                _import(f"module.appsync.aws_appsync_datasource.{rname}", f"{appsync_id}-{aws_name}")
                break

# Functions: AWS function name includes the environment suffix.
fn_blocks = _parse_blocks(content, "aws_appsync_function")
fn_map = {}
for name, block in fn_blocks.items():
    raw = _attr(block, "name")
    if raw:
        fn_map[name] = raw.replace("${local.env_suffix}", env_suffix)
for fn in _list_items(
    ["aws", "appsync", "list-functions", "--api-id", appsync_id, "--region", region, "--output", "json"],
    "functions",
):
    aws_name = fn.get("name")
    fn_id = fn.get("functionId")
    for rname, cfg_name in fn_map.items():
        if cfg_name == aws_name:
            _import(f"module.appsync.aws_appsync_function.{rname}", f"{appsync_id}-{fn_id}")
            break

# Resolvers: keyed by type + field.
res_blocks = _parse_blocks(content, "aws_appsync_resolver")
res_map = {}
for name, block in res_blocks.items():
    rtype = _attr(block, "type")
    field = _attr(block, "field")
    if rtype and field:
        res_map[name] = (rtype, field)
for rtype in {t for t, _ in res_map.values()}:
    for r in _list_items(
        ["aws", "appsync", "list-resolvers", "--api-id", appsync_id, "--type-name", rtype,
         "--region", region, "--output", "json"],
        "resolvers",
    ):
        rt = r.get("typeName")
        field = r.get("fieldName")
        for rname, (ctype, cfield) in res_map.items():
            if ctype == rt and cfield == field:
                _import(f"module.appsync.aws_appsync_resolver.{rname}", f"{appsync_id}-{rt}-{field}")
                break
PY
}

cleanup_cloudwatch_log_groups_for_run() {
  local run_id="$1"
  local region="${2:-${AWS_REGION:-us-east-1}}"
  log "🧹 Cleaning up CloudWatch log groups for run: $run_id"
  local suffix="-${run_id}"
  local log_groups=""
  local log_next_token=""

  while true; do
    local log_args=()
    log_args+=(--log-group-name-prefix "/aws/lambda/kernelworx-" --region "$region" --output json)
    if [ -n "$log_next_token" ]; then
      log_args+=(--starting-token "$log_next_token")
    fi

    local log_page
    log_page=$(aws logs describe-log-groups "${log_args[@]}" 2>/dev/null || true)
    if [ -z "$log_page" ] || [ "$log_page" = "None" ]; then
      break
    fi

    local names
    names=$(echo "$log_page" | python3 -c "import sys, json; d=json.load(sys.stdin); print('\n'.join(lg.get('logGroupName', '') for lg in d.get('logGroups', [])))")
    if [ -n "$names" ]; then
      if [ -n "$log_groups" ]; then
        log_groups="$log_groups
$names"
      else
        log_groups="$names"
      fi
    fi

    log_next_token=$(echo "$log_page" | python3 -c "import sys, json; d=json.load(sys.stdin); print(d.get('nextToken', ''))")
    [ -z "$log_next_token" ] && break
  done

  if [ -z "$log_groups" ] || [ "$log_groups" = "None" ]; then
    log "   No existing log groups found."
    return 0
  fi

  local found=0
  for name in $log_groups; do
    case "$name" in
      *"$suffix")
        log "   Deleting log group: $name"
        aws logs delete-log-group --log-group-name "$name" --region "$region" || true
        found=1
        ;;
    esac
  done

  if [ "$found" -eq 0 ]; then
    log "   No existing log groups found for this run."
  fi
}

delete_state_objects() {
  local run_id="$1"
  local state_key="application/ephemeral/${run_id}/terraform.tfstate"
  log "🧹 Deleting S3 state objects..."
  aws s3 rm "s3://${STATE_BUCKET}/${state_key}" --region "$STATE_REGION" || true
  aws s3 rm "s3://${STATE_BUCKET}/${state_key}.tflock" --region "$STATE_REGION" || true
}

# Remove a stale S3 lockfile left behind by a crashed or cancelled run.
# OpenTofu's S3 backend uses a .tflock object when use_lockfile=true.
# A lock is considered stale only when it is older than
# EPHEMERAL_LOCK_STALE_SECONDS (default 10 minutes). Hostname is logged for
# diagnostics but is NOT used as a deletion signal: a different hostname may
# still belong to an active CI runner holding a fresh lock, so we avoid
# deleting locks held by currently running jobs.
cleanup_stale_lock() {
  local run_id="$1"
  local state_key="application/ephemeral/${run_id}/terraform.tfstate"
  local lock_key="${state_key}.tflock"
  local lock_url="s3://${STATE_BUCKET}/${lock_key}"
  local stale_threshold_seconds="${EPHEMERAL_LOCK_STALE_SECONDS:-600}"

  log "🔒 Checking for stale state lock: $lock_url"

  if ! aws s3api head-object --bucket "$STATE_BUCKET" --key "$lock_key" --region "$STATE_REGION" >/dev/null 2>&1; then
    log "   No lock object found."
    return 0
  fi

  local lock_info
  lock_info=$(aws s3 cp "$lock_url" - --region "$STATE_REGION" 2>/dev/null || true)
  if [ -z "$lock_info" ]; then
    log "   ⚠️  Lock object exists but content could not be read; leaving it in place."
    return 0
  fi

  log "   Lock info: $lock_info"

  local lock_created lock_who lock_host
  lock_created=$(echo "$lock_info" | python3 -c 'import sys, json; print(json.load(sys.stdin).get("Created", ""))' 2>/dev/null || true)
  lock_who=$(echo "$lock_info" | python3 -c 'import sys, json; print(json.load(sys.stdin).get("Who", ""))' 2>/dev/null || true)
  lock_host="${lock_who#*@}"
  local this_host
  this_host=$(hostname)

  if [ -n "$lock_host" ]; then
    log "   Lock host: $lock_host (this host: $this_host)."
  fi

  if [ -n "$lock_created" ]; then
    local lock_age_seconds
    lock_age_seconds=$(python3 - "$lock_created" <<'PY'
from datetime import datetime, timezone
import sys
try:
    last = datetime.fromisoformat(sys.argv[1].replace('Z', '+00:00'))
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    print(int((datetime.now(timezone.utc) - last).total_seconds()))
except Exception:
    print(-1)
PY
    )

    if [ "$lock_age_seconds" -ge 0 ]; then
      log "   Lock age: ${lock_age_seconds}s (threshold: ${stale_threshold_seconds}s)."
      if [ "$lock_age_seconds" -gt "$stale_threshold_seconds" ]; then
        log "   🗑️  Lock is older than threshold; removing as stale."
        aws s3 rm "$lock_url" --region "$STATE_REGION" || true
        return 0
      fi
    fi
  fi

  log "   ⚠️  Lock appears fresh; leaving in place."
}
