# ADR-0009: Lambda Structured Error Contract and Failure Classification

- **Status**: Accepted
- **Date**: 2026-12-20 (consolidates #291, #294, #329, #337, #439, #456, #556, #565, #571)

## Context

Re-raising exceptions from Python Lambda handlers causes AWS Lambda to serialize only `errorType`/`errorMessage`, dropping typed error codes. Separately, DynamoDB and Cognito failure classification was duplicated across handlers, and `return_exceptions=True` gathers risked returning silent partial lists (making in-use catalogs appear deletable).

## Decision

### 1. Structured `__isError` decorator contract (#294, #329, #337)

- `src/utils/handlers.py` (`lambda_handler`, imported as `with_error_handling`, must stay at 100% coverage) does **not** re-raise: both `AppError` and unexpected exceptions return `{"__isError": True, "errorCode": ..., "message": ...}`.
- `lambda_passthrough_resolver.js` (admin-operations UNIT resolvers) and `lambda_unit_resolver.js` (direct Lambda UNIT resolvers, including API-key `publicGetOrderOffer`/`publicGetOrderReceipt` where `identity` is null) detect `ctx.result.__isError` and call `util.error(message, errorCode, null, { errorCode })`.
- Pipeline callers detect `__isError` as well: `delete_campaign_orders_lambda_fn.js`, `delete_profile_cascade_fn.js`, `confirm_qr_upload_fn.js`, and `batch_qr_urls_fn.js` call `util.error`; best-effort `delete_payment_method_qr_code_fn.js` and `send_public_order_emails_fn.js` swallow it (the mailer reports `confirmationEmailSent: false`).
- Unexpected exceptions return `INTERNAL_ERROR` (customizable via `@lambda_handler(error_message="...")`). Handler-specific typed errors (e.g., retryable `RESOURCE_BUSY`) remain explicit `raise AppError` calls.
- Cognito triggers are deliberately undecorated: `pre_signup.py` propagates `FederatedIdentityLinkedException` / messages to Cognito; `post_authentication.py` swallows exceptions so sign-in never fails on DynamoDB issues.

### 2. Canonical error codes and structured logging

- Single vocabulary: `ErrorCode` in `src/utils/errors.py` (JS/VTL resolvers emit these exact strings; legacy types `ConflictException`, `CatalogInUse`, `RateLimitExceeded`, `ALREADY_SHARED` remain in specific share/invite/usage resolvers).
- `UNAUTHORIZED` means invalid/missing session (triggers sign-in prompt); use `FORBIDDEN` for failed ownership/permission checks on an authenticated caller (#439, #571).
- Always log via `get_logger(__name__)` from `src/utils/logging.py` with structured keyword fields — never `logging.getLogger()` at module scope (#565).

### 3. Unified transient/permanent failure classification (#291, #456)

- **DynamoDB**: canonical error-code sets (`TRANSIENT_ERROR_CODES` including `RequestLimitExceeded`, `TOP_LEVEL_TX_CONTENTION_CODES`, per-item cancellation codes) and `CancellationReasons` helpers live in the leaf module `src/utils/dynamodb_errors.py` (no `dynamodb` or `pagination` imports, so `pagination` imports `is_transient_client_error` from it without a cycle); `src/utils/dynamodb.py` re-exports `TRANSIENT_ERROR_CODES` and `is_transient_client_error` for existing callers. Handlers route through `_raise_batch_lookup_error` and `_raise_gather_failures` in `src/handlers/admin_operations.py` (throttling → `RESOURCE_BUSY`, everything else → `INTERNAL_ERROR`, always `raise ... from <failure>` + structured log). `campaign_operations` imports lazily inside `_raise_delete_error` to avoid circular imports (`admin_operations` → `deletion_cascade` → `campaign_operations`). `RequestLimitExceeded` stays in `TRANSIENT_ERROR_CODES` so `BatchGetItem`, pagination retries, invite-counter writes, and order-delete transactions classify it as `RESOURCE_BUSY` rather than `INTERNAL_ERROR`.
- **Cognito**: `is_transient_cognito_error` (`COGNITO_TRANSIENT_ERROR_CODES`) in `src/utils/cognito.py` accepts `BaseException` and treats bare `BotoCoreError` as retryable. Exception: post-sweep Cognito delete in `deletion_cascade.py` narrows to `ClientError`, because once sent a transport fault leaves state unknown and must not promise a retry.

### 4. Never return silent partial gather results (#556)

- A `return_exceptions=True` gather must raise on failure rather than returning survivors as an authoritative list.
- Known UI gap (do not revert to partial results or change without maintainer decision): `useCatalogsInUse` on the Catalogs page does not read `error`, so a failed query renders as an empty in-use set.

## References

- `src/utils/handlers.py`, `src/utils/errors.py`, `src/utils/logging.py`
- `src/utils/dynamodb.py`, `src/utils/cognito.py`
- `src/handlers/admin_operations.py`, `src/handlers/deletion_cascade.py`
- `tofu/application/appsync/js-resolvers/lambda_passthrough_resolver.js`, `lambda_unit_resolver.js`
- `docs/DEVELOPER_GUIDE.md`
