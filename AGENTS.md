# AGENTS.md

Repository rules, canonical commands, and ADR index for KernelWorx (volunteer-run Scouting America popcorn sales app: React/TypeScript/Vite/MUI/Apollo frontend, AppSync + Python 3.14 Lambda + DynamoDB + Cognito + S3 backend, OpenTofu IaC). `CLAUDE.md` imports this file; edit `AGENTS.md`, not `CLAUDE.md`.

## Critical Git & Safety Rules

- **Never push directly to `main`** — work on feature branches and open pull requests.
- **Never approve or merge PRs** — human review and merge only.
- **Never commit secrets** (API keys, credentials, `.env` values) or delete user data without explicit confirmation.
- **Never modify AWS resources outside OpenTofu** without explicit user permission (only `./tofu/application/scripts/deploy.sh dev apply` is permitted for dev). Never modify `.env` files without explicit permission.

## Canonical Commands

```bash
# Backend (Python 3.14 via uv)
uv run ruff check --select I --fix src/ tests/ scripts/
uv run ruff format src/ tests/ scripts/
uv run ruff check src/ tests/ scripts/
uv run mypy src/
uv run xenon --max-average A --max-absolute B --exclude '*logging.py' src/
uv run xenon --max-average A --max-absolute B --exclude '*generate_integration_env.py,*dev_deploy_gate.py,*delete-test-catalogs.py' scripts/
uv run pytest tests/unit --cov=src --cov-fail-under=100

# Frontend (React / TypeScript)
npm --prefix frontend run lint
npm --prefix frontend run format
npm --prefix frontend run typecheck
npm --prefix frontend run test -- --coverage

# Guards, AppSync JS resolvers, and spell check
npm run build:resolvers
npm run test:guards
npm run test:js-resolvers
npm run spellcheck
```

## Quality Standards

- **100% unit test coverage** on both Python (`src/`) and frontend (`frontend/src/`). All tests must pass and clean up created resources (use `moto` for AWS mocks).
- **Zero errors** from `ruff`, `mypy` (strict), `xenon`, ESLint (complexity ratchet), `tsc`, and `cspell`.
- Keep changes minimal and self-contained. Use environment variables for config; treat customer/user data as sensitive PII.

## Code Comments (Mandatory — [ADR-0001](docs/adr/0001-minimal-comments-why-only.md))

Comments, Python docstrings, and TS/JS JSDoc **must never explain what code does**. Keep a comment only to explain something genuinely weird, externally forced, or non-obvious (e.g., `"Implements the exception from WORK-12345"` or `"Workaround for bug 1275 in oddlib (<link>)"`), plus required mechanical directives (`pragma:`, `noqa`, `type: ignore`, `eslint-disable*`, `v8 ignore`, `kics-scan`, `shellcheck`, `# participant-safe`). See [ADR-0001](docs/adr/0001-minimal-comments-why-only.md) for the full rule, exclusions (`schema.graphql`, generated files), and CI gates.

## Architecture Decision Records (`docs/adr/`)

Do not duplicate ADR details here. Read the relevant ADR before changing its area:

| ADR | Topic |
|---|---|
| [0001](docs/adr/0001-minimal-comments-why-only.md) | Minimal, why-only code comments and mechanical enforcement |
| [0002](docs/adr/0002-appsync-direct-resolvers-and-resolver-only-authz.md) | Prefer direct AppSync resolvers over Lambda; resolver-only authz posture (#71) |
| [0003](docs/adr/0003-per-domain-lambda-iam-roles-and-table-env-closure.md) | Per-domain Lambda IAM roles, Cognito admin role isolation, table env closure |
| [0004](docs/adr/0004-edge-security-cloudfront-free-tier-and-waf.md) | Single CloudFront/WAF, `/l*` Cognito routing, OAC-only, Free plan trade-offs (#665) |
| [0005](docs/adr/0005-cognito-auth-mfa-passkeys-and-listusers-filtering.md) | `KernelWorx-Web` targeting, WebAuthn workaround, `mfa` claim trigger, `cognito_user_filter()` |
| [0006](docs/adr/0006-appsync-pipeline-constraints-and-two-phase-authz.md) | Pipeline deletion ordering, unique function IDs, two-phase ownership authz, payment locks |
| [0007](docs/adr/0007-appsync-js-resolver-bundling-runtime-and-testing.md) | esbuild bundling, 32,768-byte limit, APPSYNC_JS 1.0.0 subset, `$${...}` escaping, VTL harness |
| [0008](docs/adr/0008-denormalized-read-projections-and-batch-resolution.md) | `latestCampaignId`, `totalOrders`/`totalRevenue`, batch `catalog` resolution |
| [0009](docs/adr/0009-lambda-error-contract-and-transient-failure-classification.md) | `__isError` decorator contract, `ErrorCode`, structured logging, transient error classification |
| [0010](docs/adr/0010-client-driven-user-deletion-and-catalog-preservation.md) | Client-driven admin user deletion and permanent catalog preservation (#521) |
| [0011](docs/adr/0011-ephemeral-environments-and-iac-recovery.md) | Ephemeral PR stacks, S3 recovery, tofu-generated `.env`, static log-group `for_each` keys |
| [0012](docs/adr/0012-show-and-sell-catalog-boundary-and-qa-harness.md) | Show & Sell catalog boundary, `scripts/qa_fixture.py` ownership, non-CI acceptance harness |
| [0013](docs/adr/0013-python-toolchain-complexity-and-dependency-constraints.md) | Python 3.14 floor, `ruff <0.16`, `boto3`/`aiobotocore` coupling, complexity gates |

## Key Docs & Runbooks

- [docs/adr/README.md](docs/adr/README.md) — ADR index and format
- [docs/DEVELOPER_GUIDE.md](docs/DEVELOPER_GUIDE.md) / [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md) / [docs/SCHEMA.md](docs/SCHEMA.md)
- [docs/scripts/README.md](docs/scripts/README.md) — Scripts & run-id contract
- [docs/QA_FIXTURE_RUNBOOK.md](docs/QA_FIXTURE_RUNBOOK.md) / [tests/e2e/README.md](tests/e2e/README.md) — QA fixture & Show & Sell harness

## Maintaining This File

Put new architectural decisions, runtime quirks, and repository-wide conventions in a new `docs/adr/NNNN-*.md` file and add a single row to the table above. Keep `AGENTS.md` concise.
