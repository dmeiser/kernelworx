# ADR-0011: Ephemeral PR Stacks, Env Generation, and IaC Recovery

- **Status**: Accepted
- **Date**: 2026-12-20 (consolidates #342, `f5b4e0e`)

## Context

When enabled, ephemeral PR stacks (`pr-<n>`)—or manual runs of `scripts/ephemeral-env.sh`—can leave stale Terraform locks, missing state objects, non-empty S3 buckets, or drifted integration-test `.env` files if CI runners cancel or crash mid-run.

## Decision

### 1. Ephemeral stack lifecycle and recovery

- Stacks live in `tofu/application/environments/ephemeral`, managed by `scripts/ephemeral-env.sh up|down <run-id>` with state at `s3://kernelworx-tofu-state-us-east-1-dev/application/ephemeral/<run-id>/terraform.tfstate`.
- `.github/workflows/ephemeral-test.yml` has per-PR ephemeral provisioning disabled per WORK-76: the `pull_request` block is commented out, so the `ephemeral-test` job does not deploy PRs. The nightly `sweep` job remains active on `schedule` to clean leaked `pr-*` stacks. Re-enable per-PR deployments by restoring the `pull_request` block.
- **Stale `.tflock` removal**: removed only when older than `EPHEMERAL_LOCK_STALE_SECONDS` (default 600). Hostname is diagnostic only (never a deletion signal).
- **Missing state restore**: `ephemeral-env.sh down`, `recover-deploy.sh`, and `recover-destroy.sh` restore the latest S3 state version when the current object is missing.
- **Bucket emptying**: `ephemeral-env.sh down` and `recover-destroy.sh` purge all object versions and delete markers before `tofu destroy` to avoid `BucketNotEmpty`.
- **Run-id contract**: owned by `docs/scripts/README.md` ("Run identifiers") and enforced solely by `validate_run_id` in `scripts/ephemeral-recover-common.sh` before any AWS call.
- **Password generation**: `generate_password()` in `scripts/create-ephemeral-test-users.sh` builds each password once before the retry loop; generators must guarantee every character class unconditionally (fixed `Aa1!` suffix) instead of relying on retries.
- **Manual recovery workflows**: `.github/workflows/manual-teardown.yml` (`ephemeral-env.sh down pr-<n>`) and `.github/workflows/recover-environment.yml` (`recover-deploy.sh` / `recover-destroy.sh`, sharing `scripts/ephemeral-recover-common.sh`, where imports continue on error).

### 2. Recovery import coverage for Cognito triggers and IAM

- `scripts/ephemeral-recover-common.sh` hardcodes trigger keys. Adding a `trigger_functions["<key>"]` entry in the Lambda module requires adding it to `case "$base_name" in ...` and adding a per-trigger `aws_lambda_permission` import line.
- Adding an IAM resource requires a matching `import_resource` line there as well.

### 3. Tofu-generated integration test `.env` config (#342)

- `scripts/generate_integration_env.py` reads `tofu output -json` (or `--outputs-json`) and writes managed keys (`TEST_APPSYNC_ENDPOINT`, `TEST_USER_POOL_ID`, `TEST_USER_POOL_CLIENT_ID`, `TEST_REGION`, optional `TEST_APPSYNC_API_KEY` / `E2E_BASE_URL`, plus `VITE_*` via `--frontend-out`) while preserving unmanaged lines.
- Missing targets are initialized from `.env.example` / `frontend/.env.example`, so templates must keep placeholders for every managed key. `--check` never writes or touches AWS. Supersedes deleted `scripts/update-integration-env.sh`.

### 4. Static `for_each` keys for Lambda log groups (`f5b4e0e`)

- `aws_cloudwatch_log_group` resources for Lambda functions must use static `for_each` keys (e.g., `local.functions`), never computed attributes like `aws_lambda_function.*.function_name` (which become unknown at plan time and break import-based recovery and fresh applies).

## References

- `scripts/ephemeral-env.sh`, `scripts/ephemeral-recover-common.sh`, `scripts/generate_integration_env.py`
- `tofu/application/modules/lambda/main.tf`
- `tests/unit/test_ephemeral_reliability.py::test_dynamic_resource_import_coverage`
- `tests/unit/test_generate_integration_env.py`
- `docs/scripts/README.md`
