# ADR-0003: Per-Domain Lambda IAM Roles and Table Env Closure

- **Status**: Accepted
- **Date**: 2026-12-20 (consolidates #121, #326, #351–#355)

## Context

A single monolithic `aws_iam_role.lambda_execution` previously granted every Lambda broad DynamoDB, S3, and Cognito admin permissions. Separately, `TableAccessor._get_table` (`src/utils/dynamodb.py`) resolves `<TABLE>_TABLE_NAME` via `get_required_env`, so a missing env var passes unit tests (where `tests/unit/conftest.py` injects every table name) and moto (which does not enforce IAM) yet fails in deployed requests with `INTERNAL_ERROR`. On `dev` at `2f457c5e`, omitting `PUBLIC_ORDER_THROTTLES_TABLE_NAME` silently broke `redeemUnitInvite`'s `NOT_FOUND` response and §6.6 redemption counter despite IAM already being granted.

## Decision

### 1. Per-domain execution roles (#326, complete as of #355)

- The monolithic `aws_iam_role.lambda_execution` role is retired. Every Lambda runs under either a scoped domain role or the dedicated admin role, with no fallback.
- Roles live in `tofu/application/modules/iam/main.tf`, named `${var.name_prefix}-lambda-<domain>-exec${local.role_suffix}`, each with a scoped inline DynamoDB policy verified against handler source **including shared helpers** (`src/utils/auth.py` touches profiles/shares on access checks; `utils.dynamodb.tables` helpers may add tables).
- Wiring uses `lambda_domain_role_arns` (function key → role ARN) consumed by `local.app_role_arn` and `local.trigger_role_arn` in `tofu/application/modules/lambda/main.tf`. Precedence: admin role > domain role; missing entries fail `tofu plan` loudly.
- Current domain mappings (kebab-case keys do not always match Python module names):
  - **Campaign**: `delete-campaign-orders`, `unit-reporting`
  - **Profile-sharing (#352)**: `transfer-ownership`, `delete-profile-cascade` (`list-my-shares` removed in #371)
  - **Account-reporting (#354)**: `request-report`, `list-catalogs-in-use`, `list-unit-catalogs`, `list-unit-campaign-catalogs` (read-only DynamoDB + `s3:PutObject`/`s3:GetObject` on `reports/*`; `delete-account` stays on admin role)
  - **Payment (#353)**: four QR/payment keys, S3 scoped to `payment-qr-codes/*` (`s3:PutObject` for browser pre-signed POST, `s3:GetObject` for `HeadObject`, `s3:DeleteObject`), carrying `kics-scan` suppressions because KICS flags any scoped `s3:GetObject` as data exfiltration (CI fails on medium+)
  - **Post-auth (#355)**: `post-auth` (`handlers/post_authentication.py`) — `GetItem`/`PutItem`/`UpdateItem` on `accounts` only
- `boto3` resource-style `batch_writer` issues `BatchWriteItem`, which IAM cannot restrict to delete-only; scope it to the target table.

### 2. Cognito admin action isolation (#121)

- Destructive Cognito actions (`AdminDeleteUser`, `AdminResetUserPassword`, `AdminLinkProviderForUser`, `ListUsers`) live exclusively on `aws_iam_role.lambda_admin_execution`.
- Assigned only to `admin-operations`, `delete-account`, `pre-signup`, and `pre-token-generation` (`local.admin_function_keys` / `local.admin_trigger_keys` in `tofu/application/modules/lambda/main.tf`).

### 3. Table env-var closure

- Every table a handler transitively reads via `tables.<key>` (including flat `utils.x`, relative `..utils.x`, and `import_from_utils`) must be declared in `local.common_env` in `tofu/application/modules/lambda/main.tf` and present in `table_names` across all three environments (`dev`, `prod`, `ephemeral`).
- Env visibility is not authorization; the scoped domain role enforces access.

## Consequences

- Adding a new IAM resource requires a matching import line in `scripts/ephemeral-recover-common.sh`.
- Adding a new handler that needs Cognito admin APIs requires adding its key to `local.admin_function_keys` or `local.admin_trigger_keys`.
- Adding a table read to a handler requires updating `local.common_env` and all three environments' `table_names` in the same PR.

## References

- `tofu/application/modules/iam/main.tf`
- `tofu/application/modules/lambda/main.tf`
- `tests/unit/test_monolithic_role_retirement.py`
- `tests/unit/test_post_auth_role_scope.py` (and sibling domain scope tests)
- `tests/unit/test_lambda_table_env_closure.py`
- `tests/unit/test_ephemeral_reliability.py::test_dynamic_resource_import_coverage`
- Issues: #121, #326, #351, #352, #353, #354, #355, #371
