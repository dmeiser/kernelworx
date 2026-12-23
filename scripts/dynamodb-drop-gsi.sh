#!/bin/bash

# Workaround for hashicorp/terraform-provider-aws#47490 (still open in aws provider 6.71.0):
# global_secondary_index is Optional+Computed, so omitting the LAST inline GSI block plans
# "No changes" and leaves the GSI live. Deleting the leftover GSI via DynamoDB before the
# saved plan lets OpenTofu refresh and persist the empty GSI set through the normal apply.

set -e
set -o pipefail

if [ $# -ne 2 ]; then
  echo "Usage: $0 <tofu-table-address> <gsi-name>" >&2
  exit 2
fi

TABLE_ADDR="$1"
INDEX_NAME="$2"
POLL_ATTEMPTS="${GSI_DROP_POLL_ATTEMPTS:-60}"
POLL_SECONDS="${GSI_DROP_POLL_SECONDS:-5}"

log() {
  echo "$@" >&2
}

ERR_FILE=$(mktemp)
trap 'rm -f "$ERR_FILE"' EXIT

state_list=$(tofu state list)
if ! grep -Fx "$TABLE_ADDR" <<<"$state_list" >/dev/null; then
  log "Table $TABLE_ADDR is not in OpenTofu state; nothing to drop for $INDEX_NAME."
  exit 0
fi

table_name=$(tofu state show -no-color "$TABLE_ADDR" | awk -F'"' '/^[ \t]*name[ \t]*=/ {print $2; exit}')
if [ -z "$table_name" ]; then
  log "ERROR: could not read table name from OpenTofu state for $TABLE_ADDR"
  exit 1
fi

if ! table_json=$(aws dynamodb describe-table --table-name "$table_name" --output json 2>"$ERR_FILE"); then
  if grep -q 'ResourceNotFoundException' "$ERR_FILE"; then
    log "Table $table_name not found in AWS; nothing to drop for $INDEX_NAME."
    exit 0
  fi
  cat "$ERR_FILE" >&2
  exit 1
fi

log "Current GSIs on $table_name: $(jq -r '[.Table.GlobalSecondaryIndexes[]?.IndexName] | if length == 0 then "<none>" else join(", ") end' <<<"$table_json")"

gsi_present=$(jq --arg idx "$INDEX_NAME" 'any(.Table.GlobalSecondaryIndexes[]?; .IndexName == $idx)' <<<"$table_json")
if [ "$gsi_present" != "true" ]; then
  log "GSI $INDEX_NAME is already absent on $table_name; skipping delete."
  exit 0
fi

update_spec=$(jq -cn --arg idx "$INDEX_NAME" '[{Delete: {IndexName: $idx}}]')
log "Deleting GSI $INDEX_NAME from $table_name via dynamodb update-table..."
aws dynamodb update-table --table-name "$table_name" --global-secondary-index-updates "$update_spec" --output json >/dev/null

for ((attempt = 1; attempt <= POLL_ATTEMPTS; attempt++)); do
  table_json=$(aws dynamodb describe-table --table-name "$table_name" --output json)
  gsi_present=$(jq --arg idx "$INDEX_NAME" 'any(.Table.GlobalSecondaryIndexes[]?; .IndexName == $idx)' <<<"$table_json")
  table_status=$(jq -r '.Table.TableStatus // "UNKNOWN"' <<<"$table_json")
  if [ "$gsi_present" != "true" ] && [ "$table_status" = "ACTIVE" ]; then
    log "GSI $INDEX_NAME confirmed absent on $table_name (TableStatus=$table_status)."
    log "Remaining GSIs on $table_name: $(jq -r '[.Table.GlobalSecondaryIndexes[]?.IndexName] | if length == 0 then "<none>" else join(", ") end' <<<"$table_json")"
    exit 0
  fi
  log "Waiting for GSI $INDEX_NAME deletion on $table_name (attempt $attempt/$POLL_ATTEMPTS: present=$gsi_present, TableStatus=$table_status)..."
  sleep "$POLL_SECONDS"
done

log "::error::Timed out after $POLL_ATTEMPTS checks waiting for GSI $INDEX_NAME deletion on $table_name"
exit 1
