# ADR-0006: AppSync Pipeline Ordering, Unique IDs, Two-Phase Authz, and Optimistic Locking

- **Status**: Accepted
- **Date**: 2026-12-20 (consolidates #198, #298–#301, #433, #438, #508, #545, #563, #750)

## Context

AppSync enforces structural constraints that OpenTofu does not validate at plan time: referencing resolvers block function/datasource deletion, duplicate function IDs in a pipeline fail at apply time, and eventually consistent GSI reads can stale ownership checks after a profile transfer or concurrent payment-method edits.

## Decision

### 1. Deletion ordering (#198, #298–#301, #750)

- Removing an `aws_appsync_function` or `aws_appsync_datasource` drops the dependency edge that would order its destroy after updating referencing resolvers, causing AWS to reject the destroy (prod froze for 13 deploys in #750).
- Deploy paths run `scripts/appsync-ensure-resolver-order.sh`, which plans, derives every planned `aws_appsync_function` / `aws_appsync_datasource` deletion address from plan JSON, and applies everything else via `tofu apply -exclude=<addr>` before the caller's normal apply executes deletes. Do not reintroduce hardcoded `-t` target lists.
- Do not add `lifecycle { replace_triggered_by = ... }` tainting to shared pipeline functions without verifying plan ordering (currently only `createOrder` resolver itself is tainted via `resolver_code_hashes.tf`).

### 2. Unique function IDs per pipeline & two-phase ownership authz (#438, #508, #545)

- An `aws_appsync_function` ID may appear at most once in a resolver's `pipeline_config.functions` list. To run the same logic twice, declare a second `aws_appsync_function` resource pointing at the same JS file and branch on `ctx.stash`:
  - `verify_profile_write_access` + `verify_profile_write_access_step2` (`functions_sharing.tf`, `verify_profile_write_access_fn.js`, #438)
  - `verify_profile_read_access` + `verify_profile_read_access_step2` (`functions_sharing.tf`, `verify_profile_read_access_fn.js`, #508)
  - `fetch_profile` + `fetch_profile_step2` (`functions_profiles.tf`, `fetch_profile_fn.js`, #545)
- Ownership is decided **only** by a strongly consistent base-table `GetItem` keyed `{ownerAccountId: <caller>, profileId}`. Never authorize from the eventually consistent `profileId-index` GSI (used only in Step 2 to locate the profile for share checks).
- Step 1 sets `ctx.stash.isOwner`; downstream auth checks (`check_profile_read_auth_fn.js`, `check_payment_methods_access_fn.js`) branch on `ctx.stash.isOwner === true` (falling back to the attribute only when `undefined`, so omitting Step 1 reintroduces #545 cross-account QR disclosure).
- Python mirrors this rule: `generate_qr_code_presigned_url.py` (`_caller_can_access_qr`) re-derives access via `check_profile_access(caller_id, profile_id, "WRITE")`, ignoring caller-supplied `owner_account_id` when `profile_id` is set; `transfer_profile_ownership.py` (`_confirm_ownership_strongly_consistently`) checks base table first.

### 3. Optimistic locking on payment-method preferences (#433, #563)

- Pipeline write functions (`create_payment_method_fn.js`, `update_payment_method_fn.js`, `delete_payment_method_from_prefs_fn.js`) condition writes on the `preferences` snapshot stashed by their preceding read step (`readPreferences` + `readPreferencesExisted`), plus `attribute_exists(accountId)`. Condition failures map to retryable `ConflictException`.
- In `deletePaymentMethod`, `delete_payment_method_qr_code_fn.js` runs **before** `delete_payment_method_from_prefs` and invokes `delete-qr-code` with `purgeS3Only: true` so it does not stale the snapshot. It swallows errors (best-effort). The standalone `deletePaymentMethodQRCode` mutation keeps the DynamoDB clear.
- Python writes go solely through `_mutate_payment_methods(account_id, fn)` in `src/utils/payment_methods.py`, which performs `get_item`, `deepcopy`, and conditional `_save_preferences`. Without `deepcopy`, in-place callbacks stale their own condition and trigger spurious `ConflictException`.

## References

- `scripts/appsync-ensure-resolver-order.sh`
- `tofu/application/modules/appsync/functions_sharing.tf`, `functions_profiles.tf`, `resolver_code_hashes.tf`
- `src/utils/payment_methods.py`, `src/handlers/generate_qr_code_presigned_url.py`, `src/handlers/transfer_profile_ownership.py`
- `tests/unit/test_ephemeral_deploy_resolver_parity.py`
- `tests/unit/test_appsync_pipeline_functions.py`
- Issues: #198, #298–#301, #433, #438, #508, #545, #563, #750
