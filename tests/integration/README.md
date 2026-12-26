# Integration Test Harness and Cleanup

## Overview

The Vitest resolver integration suites that used to live under
`tests/integration/resolvers/` were retired in favor of the live HTTPS
security matrix in `tests/live_api/` (Python + pytest). The live suite
targets the same deployed stacks (dev/prod or an ephemeral PR environment),
and every test carries a stable `@security_contract` id from
`tests/unit/security_fidelity_manifest.py`, so CI gates on the security
surface — authorization boundaries, revocation immediacy, API-key
exclusivity — instead of resolver happy paths.

What remains in this directory is the canonical **cleanup harness**:

- `globalTeardown.ts` deletes every resource the test users created (orders,
  invites, shares, campaigns, catalogs, shared campaigns, seller profiles)
  while preserving Account records and Cognito users, so test accounts are
  reusable across runs.
- The E2E suite reuses it as the single source of truth for cleanup:
  `tests/e2e/conftest.py` shells out to `npm run cleanup` in this directory.
- The live suite mirrors the same reverse-order deletion vocabulary with
  `ResourceTracker` (`tests/live_api/conftest.py`).

## Setup

### Prerequisites

1. **Deploy to dev environment:**
   ```bash
   ./tofu/application/scripts/deploy.sh dev apply
   ```

2. **Install dependencies** (in this directory):
   ```bash
   npm ci
   ```

3. **Create test Cognito users:**
   ```bash
   # Owner account
   aws cognito-idp admin-create-user \
     --user-pool-id <USER_POOL_ID> \
     --username integration-test-owner@example.com \
     --temporary-password 'TempPass123!Secure' \
     --message-action SUPPRESS

   # Contributor account
   aws cognito-idp admin-create-user \
     --user-pool-id <USER_POOL_ID> \
     --username integration-test-contributor@example.com \
     --temporary-password 'TempPass123!Secure' \
     --message-action SUPPRESS
   ```

4. **Set environment variables** in the root `.env` (loaded by both the
   cleanup harness and `tests/live_api/conftest.py`). The infrastructure
   values come from OpenTofu outputs:
   ```bash
   python3 scripts/generate_integration_env.py   # dev stack -> ./.env
   ```
   Then fill in the test user credentials (created in step 3):
   ```bash
   export TEST_APPSYNC_ENDPOINT="https://your-api-id.appsync-api.us-east-1.amazonaws.com/graphql"
   export TEST_USER_POOL_ID="us-east-1_xxxxxxxxx"
   export TEST_USER_POOL_CLIENT_ID="xxxxxxxxxxxxxxxxxxxxxxxxxx"
   export TEST_OWNER_EMAIL="integration-test-owner@example.com"
   export TEST_OWNER_PASSWORD="PermPass123!Secure"
   export TEST_CONTRIBUTOR_EMAIL="integration-test-contributor@example.com"
   export TEST_CONTRIBUTOR_PASSWORD="PermPass123!Secure"
   export TEST_READONLY_EMAIL="integration-test-readonly@example.com"
   export TEST_READONLY_PASSWORD="PermPass123!Secure"
   ```

   **Admin setup:** the owner test user must be a member of the Cognito `ADMIN`
   group — the resolvers derive `isAdmin` from that group membership (see
   `src/handlers/admin_operations.py`), and the live suite's admin contracts
   rely on the owner being an admin while contributor/readonly are not:

   ```bash
   aws cognito-idp admin-add-user-to-group \
     --user-pool-id <USER_POOL_ID> \
     --username integration-test-owner@example.com \
     --group-name ADMIN
   ```

   CI does this automatically (deploy-shared.yml "Ensure owner test user is in
   ADMIN group"; ephemeral stacks via `scripts/create-ephemeral-test-users.sh`).

   **MFA setup:** admin-gated operations require the owner to authenticate with
   MFA (#336): the API denies admin calls whose JWT `amr` claim lacks `mfa`.
   Run `scripts/create-test-users.sh` to provision (or re-provision) a TOTP
   device for the owner; it writes the fresh `TEST_OWNER_TOTP_SECRET` into
   `.env`. Ephemeral CI exports the same variable automatically.

## Running Tests

The live security matrix (pytest, from the repository root):

```bash
# Runs against the deployed stack configured in .env
uv run pytest tests/live_api/ -v

# Fail instead of skip when the deployed-stack configuration is missing
LIVE_API_REQUIRED=1 uv run pytest tests/live_api/ -v
```

The canonical TypeScript cleanup (also invoked by the E2E suite):

```bash
# from tests/integration
npm run cleanup
```

**Note**: Environment variables are loaded from `.env` in the project root.
`scripts/generate_integration_env.py` refreshes the infrastructure values
from `tofu output`; `tests/live_api/conftest.py` loads the same file.

## Test Structure

```
tests/integration/
├── README.md                        # This file
├── setup.ts                         # Vitest setup: loads .env, validates required config
├── setup/
│   ├── apolloClient.ts              # Apollo Client factory (Cognito + API-key modes, retry link)
│   ├── awsConfig.ts                 # Runtime AWS region/endpoint configuration lookup
│   ├── cognitoAuth.ts               # Cognito password sign-in + TOTP challenge response
│   ├── lookupInfrastructure.ts      # Runtime lookup of AppSync/Cognito infrastructure outputs
│   ├── resourceTracker.ts           # Reverse-order deletion vocabulary for tracked resources
│   ├── testData.ts                  # Test data cleanup utilities (GraphQL + DynamoDB)
│   └── totp.ts                      # RFC 6238 TOTP generation for SOFTWARE_TOKEN_MFA challenges
├── globalTeardown.ts                # Canonical cleanup of orphaned test data
├── cleanup.trigger.cleanup.test.ts  # `npm run cleanup` entry point (invokes globalTeardown)
├── vitest.config.ts                 # Integration-suite config (retired suites; file kept intact)
├── vitest.cleanup.config.ts         # Cleanup-trigger config
└── refactor-cleanup.sh              # Cleanup refactor guard (CI runs shellcheck over it)
```

## Writing Tests

New security contracts live in `tests/live_api/` (Python), not here: see
`tests/live_api/client.py` for the `@security_contract` decorator and the
shared GraphQL client, `tests/live_api/conftest.py` for the `live_clients`
and `resource_tracker` fixtures, and
`tests/unit/security_fidelity_manifest.py` for the contract vocabulary and
the legacy-suite provenance map.

## CI/CD Integration

- **Ephemeral PR CI** (`.github/workflows/ephemeral-test.yml`): after
  `scripts/ephemeral-env.sh up` exports the stack configuration and the
  generated test-user credentials, the "Run integration tests" step runs
  `uv run pytest tests/live_api/ -v --no-cov` with `LIVE_API_REQUIRED=1`
  and `LIVE_API_FAIL_ON_CLEANUP_ERROR=1`.
- **Deploy smoke** (`.github/workflows/deploy-shared.yml`): the E2E suite's
  session cleanup invokes `npm run cleanup` in this directory (a preceding
  step installs this directory's node_modules).

## Troubleshooting

### Authentication Errors
- Verify user pool credentials are correct
- Check if test users need password reset
- Ensure client ID has proper auth flows enabled

### GraphQL Errors
- Check AppSync logs in CloudWatch
- Verify resolver configurations in OpenTofu
- Test query manually in AppSync console

### Data Cleanup Issues
- Run the cleanup manually: `npm run cleanup` (from `tests/integration`)
- Check DynamoDB for orphaned test data
- Verify live-suite resources are registered with the `resource_tracker`
  fixture so cleanup covers them

## Coverage Goals

The security surface is gated by contract completeness, not resolver
coverage percentages: `tests/unit/test_security_fidelity_proof.py` fails
when any schema operation lacks a contract mapping or any live test
references an id the manifest does not define.
