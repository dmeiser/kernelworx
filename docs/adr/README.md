# Architecture Decision Records

This directory holds KernelWorx's durable architecture decisions, runtime/vendor constraints, and repository-wide conventions. `AGENTS.md` links here instead of duplicating ADR content.

## Index

| ADR | Title | Status | Summary |
|---|---|---|---|
| [0001](0001-minimal-comments-why-only.md) | Minimal, Why-Only Code Comments | Accepted | Comments, docstrings, and JSDoc never explain what code does; only non-obvious constraints, bug workarounds, and ticket exceptions |
| [0002](0002-appsync-direct-resolvers-and-resolver-only-authz.md) | AppSync Direct Resolvers and Resolver-Only Authorization | Accepted | Prefer direct DynamoDB/JS/Pipeline resolvers; `default_action = "ALLOW"`, so every resolver enforces its own authz |
| [0003](0003-per-domain-lambda-iam-roles-and-table-env-closure.md) | Per-Domain Lambda IAM Roles and Table Env Closure | Accepted | Monolithic role retired; scoped domain roles + admin role for Cognito mutations; transitive table env-var gate |
| [0004](0004-edge-security-cloudfront-free-tier-and-waf.md) | Single CloudFront Distribution, Single WAF, OAC-Only, and Free Tier | Accepted | Single distribution/WAF, OAC-only, `/l*` Cognito routing, and decided CloudFront Free plan trade-offs |
| [0005](0005-cognito-auth-mfa-passkeys-and-listusers-filtering.md) | Cognito Auth Flows, Two-Path MFA/Passkeys, and ListUsers Filtering | Accepted | Explicit `KernelWorx-Web` targeting, WebAuthn workaround, V2_0 `mfa` claim trigger, raw `GetUser`, `cognito_user_filter()` |
| [0006](0006-appsync-pipeline-constraints-and-two-phase-authz.md) | AppSync Pipeline Ordering, Unique IDs, Two-Phase Authz, and Locking | Accepted | Plan-derived `-exclude` deletion ordering, unique pipeline function IDs, consistent base-table ownership checks, payment optimistic locks |
| [0007](0007-appsync-js-resolver-bundling-runtime-and-testing.md) | AppSync JS Bundling, Runtime Limits, `templatefile()`, and VTL Testing | Accepted | Pinned esbuild bundling, 32,768-byte limit, APPSYNC_JS 1.0.0 subset, `$${...}` escaping, VTL harness |
| [0008](0008-denormalized-read-projections-and-batch-resolution.md) | Denormalized Read Projections and Batch Field Resolution | Accepted | `latestCampaignId`, `totalOrders`/`totalRevenue` counters, and batch `catalog` attachment contracts |
| [0009](0009-lambda-error-contract-and-transient-failure-classification.md) | Lambda Structured Error Contract and Failure Classification | Accepted | `__isError` payload contract, canonical `ErrorCode`, structured logging, unified transient/permanent error classification |
| [0010](0010-client-driven-user-deletion-and-catalog-preservation.md) | Client-Driven Admin User Deletion and Catalog Preservation | Accepted | Client orchestrates per-entity deletes before `adminPurgeUserAccount`; catalogs are never deleted |
| [0011](0011-ephemeral-environments-and-iac-recovery.md) | Ephemeral PR Stacks, Env Generation, and IaC Recovery | Accepted | Ephemeral stack lifecycle, S3 lock/state recovery, tofu-driven `.env` generation, static log-group `for_each` keys |
| [0012](0012-show-and-sell-catalog-boundary-and-qa-harness.md) | Show & Sell Catalog Boundary, QA Fixture, and Acceptance Harness | Accepted | Scout vs Unit Campaign catalog boundary, `scripts/qa_fixture.py` ownership, and non-CI Playwright harness posture |
| [0013](0013-python-toolchain-complexity-and-dependency-constraints.md) | Python 3.14 Floor, Dependency Constraints, and Complexity Gates | Accepted | Python 3.14 floor, `ruff <0.16` cap, `boto3`/`aiobotocore` coupling, xenon and ESLint complexity gates |

## Format

New ADRs use the next four-digit number (`NNNN-short-kebab-title.md`) with these sections:

- **Status**: Proposed | Accepted | Superseded by ADR-NNNN
- **Date**: YYYY-MM-DD
- **Context**: Problem, constraints, and forces
- **Decision**: What we decided and why
- **Consequences**: Trade-offs, invariants, and gotchas
- **References**: Authoritative files, tests, issues, PRs, or runbooks

Add one row to the index table above and one row to the ADR index in `AGENTS.md`. Never duplicate ADR prose in `AGENTS.md`.
