#!/bin/bash

set -e
set -o pipefail

log() {
  echo "$@" >&2
}

usage() {
  log "Usage: $0 [-d <tofu-dir>] [-- <extra-tofu-args>...]"
  exit 1
}

TOFUDIR=""

while [ $# -gt 0 ]; do
  case "$1" in
    -d)
      if [ -z "${2:-}" ]; then
        usage
      fi
      TOFUDIR="$2"
      shift 2
      ;;
    -t)
      log "❌ -t is no longer supported: the guard derives its exclusions from the plan."
      usage
      ;;
    --)
      shift
      break
      ;;
    -*)
      usage
      ;;
    *)
      break
      ;;
  esac
done

EXTRA_TOFU_ARGS=("$@")

if [ -z "$TOFUDIR" ]; then
  TOFUDIR="$(pwd)"
fi

cd "$TOFUDIR"

PLAN_FILE="tfplan.appsync-order.tmp"

cleanup() {
  rm -f "$PLAN_FILE"
}
trap cleanup EXIT

log "📋 Checking AppSync function/datasource deletion ordering in plan..."
tofu plan -input=false -out="$PLAN_FILE" "${EXTRA_TOFU_ARGS[@]}"

plan_json=$(tofu show -json "$PLAN_FILE")

deletions=$(jq -r \
  '.resource_changes[]? | select((.type == "aws_appsync_function" or .type == "aws_appsync_datasource") and (.change.actions | index("delete"))) | .address' \
  <<<"$plan_json")

if [ -z "$deletions" ]; then
  log "   No AppSync function/datasource deletions planned; resolver ordering guard not needed."
  exit 0
fi

EXCLUDE_ARGS=()
log "   Planned AppSync function/datasource deletions detected; deferring to the main apply:"
while IFS= read -r addr; do
  log "     - $addr"
  EXCLUDE_ARGS+=("-exclude=$addr")
done <<<"$deletions"

applied=$(jq -r \
  '[.resource_changes[]? | select(.change.actions | index("delete") | not) | select(.change.actions != ["no-op"]) | .address] | length' \
  <<<"$plan_json")

log "🎯 Applying $applied planned change(s) with the deletions above excluded..."
if ! tofu apply -input=false -auto-approve "${EXCLUDE_ARGS[@]}" "${EXTRA_TOFU_ARGS[@]}"; then
  log "❌ Reference-releasing apply failed; aborting before the main apply touches anything."
  exit 1
fi

log "   Resolver ordering guard complete: reference-releasing updates applied, the deletions above remain for the main apply."
