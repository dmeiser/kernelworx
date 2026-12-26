# ADR-0005: Cognito Auth Flows, Two-Path MFA/Passkeys, and ListUsers Filtering

- **Status**: Accepted
- **Date**: 2026-12-20 (consolidates #124, #336, #405, #406, #426, #441, #560, #567, #569, #597, #709)

## Context

Cognito has multiple sharp edges in its API, Terraform provider, and Amplify SDK around app-client resolution, auth-flow naming, WebAuthn MFA, custom claims, and `ListUsers` filter interpolation.

## Decision

### 1. App-client targeting and auth-flow naming (#336, #567, #709)

- Deploy smoke TOTP provisioning (`.github/workflows/deploy-shared.yml`) and `frontend/deploy.sh` must target the web client `KernelWorx-Web` (`module.cognito.client_id` / `aws_cognito_user_pool_client.web.id`).
- Resolve `CLIENT_ID` from `needs.deploy.outputs.client_id` first, then by name `KernelWorx-Web`; fail loudly with `::error::` if neither resolves (#567).
- Never use `list-user-pool-clients --max-results 1`: it returns a non-tofu-managed client lacking `ALLOW_USER_PASSWORD_AUTH` (deploy run `34775015216`).
- `scripts/provision-user-totp.sh` tries `USER_PASSWORD_AUTH` then falls back to `ADMIN_NO_SRP_AUTH`; both stay in `explicit_auth_flows`.
- Never mix bare legacy flow names (`USER_PASSWORD_AUTH`) with `ALLOW_*` names in one `explicit_auth_flows` list (`UpdateUserPoolClient` rejects with `Auth flow name with prefix ALLOW cannot be used with legacy auth flow names`, deploy run `34776778257`). `ALLOW_USER_PASSWORD_AUTH` enables client-side `USER_PASSWORD_AUTH`.
- `provision-user-totp.sh` accepts passwords exclusively via `PROVISION_USER_TOTP_PASSWORD` env var (no positional arg, #569) and passes every credential — including Cognito access tokens for `associate-software-token` / `verify-software-token` (#597) — via `chmod 600` `mktemp` `--cli-input-json file://...` deleted in an `EXIT` trap, never via argv.

### 2. `USER_AUTH` first-factor menu (#336)

There is **no** app-client-level `AllowedFirstAuthFactors` in the Cognito API (verified against AWS CLI 2.36.49, botocore 1.40.61, AWS API Reference, and live dev pool). The menu depends solely on:
1. Pool `Policies.SignInPolicy.AllowedFirstAuthFactors` (`sign_in_policy` on `aws_cognito_user_pool.main`; dev = `["WEB_AUTHN", "PASSWORD"]`)
2. Client `ALLOW_USER_AUTH` in `explicit_auth_flows`
3. Per-user registered factor availability (`GetUserAuthFactors`)

### 3. WebAuthn `FactorConfiguration` workaround (#336)

AWS Terraform provider `~> 6.56` omits `factor_configuration` from `aws_cognito_user_pool.web_authn_configuration` (upstream issue `hashicorp/terraform-provider-aws#47598`). We apply `FactorConfiguration=MULTI_FACTOR_WITH_USER_VERIFICATION` out-of-band via `terraform_data.webauthn_factor_configuration` running `aws cognito-idp set-user-pool-mfa-config` so passkey sign-in works with TOTP enrolled and passkey-with-UV satisfies MFA. Device remembering stays disabled so password sign-ins do not suppress TOTP.

### 4. `pre-token-generation` custom `mfa` claim (#336, #405, #406)

- `src/handlers/pre_token_generation.py` injects a boolean `mfa` claim into both ID and access tokens (`true` if `PreferredMfaSetting` is `SOFTWARE_TOKEN_MFA`, `SMS_MFA`, or `WEB_AUTHN_MFA`, or `UserMFASettingList` is non-empty).
- `amr` is owned by Cognito and cannot be injected.
- Provider 6.56 requires the nested block `pre_token_generation_config { lambda_arn, lambda_version }` (not plain `pre_token_generation`).
- `lambda_version = "V2_0"` is required for non-string claims and access-token claim injection (supported on Essentials+).
- Fail-closed by construction: always sets `mfa` explicitly, never raises (would break all sign-ins), and returns `mfa: false` on lookup failure.
- Copy `request.groupConfiguration` → `response.groupOverrideDetails` only when present (emitting empty/null suppresses `cognito:groups`).
- Runs on `lambda_admin_execution` (`admin_trigger_keys`) because it calls `AdminGetUser`.

### 5. Frontend MFA-enabled gate (#336)

`frontend/src/lib/mfaStatus.ts` (`getMfaEnabledFromCognito`) calls Cognito `GetUser` directly and checks raw `UserMFASettingList` / `PreferredMfaSetting`. Do **not** gate on `aws-amplify` `fetchMFAPreference().preferred`: the pinned 6.x release drops `WEB_AUTHN_MFA`, falsely showing forced TOTP setup. `fetchMFAPreference` is fallback-only.

`frontend/src/lib/passkeyMfa.ts` (`enablePasskeyMfa`) calls Cognito `SetUserMFAPreference` via raw `fetch` with the signed-in user's access token because pinned `aws-amplify` 6.x `updateMFAPreference` omits `WebAuthnMfaSettings`. It must read `fetchMFAPreference()` and re-send currently enabled methods (`Enabled: true`) alongside `WebAuthnMfaSettings`, because Cognito rejects WebAuthn-only calls with `"WebAuthn MFA requires enabling an additional MFA setting."`.

### 6. `ListUsers` filter formatting (#560)

Every Cognito `ListUsers` `Filter` expression must come from `cognito_user_filter(field, value, *, email_shape=...)` in `src/utils/cognito_filters.py` (`field` in `sub` | `email` | `email_prefix`; `email_shape="loose"` for admin input, `"strict"` for provider-asserted `pre_signup` input, #426). Never hand-write `Filter=f'sub = "{value}"'`. `sub` intentionally skips shape validation so unknown users yield `NOT_FOUND` rather than `INVALID_INPUT`.

## Consequences

- Adding a Cognito `ListUsers` call site requires adding a row to the table in `tests/unit/test_cognito_filter_call_sites.py`.
- Adding a Cognito trigger requires adding it to `scripts/ephemeral-recover-common.sh` (see ADR-0011).

## References

- `tofu/application/modules/cognito/main.tf`
- `scripts/provision-user-totp.sh`, `frontend/deploy.sh`, `.github/workflows/deploy-shared.yml`
- `src/handlers/pre_token_generation.py`, `src/utils/cognito_filters.py`, `frontend/src/lib/mfaStatus.ts`
- `tests/unit/test_provision_user_totp_credential_exposure.py`
- `tests/unit/test_cognito_filter_call_sites.py`
- `tests/unit/test_frontend_deploy_script.py`
- `tests/unit/test_deploy_workflow_app_client_resolution.py`
