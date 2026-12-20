# ADR-0002: AppSync Direct Resolvers and Resolver-Only Authorization

- **Status**: Accepted
- **Date**: 2026-12-20 (consolidates #71)

## Context

KernelWorx runs a serverless AWS backend (AppSync + DynamoDB + Lambda + Cognito) as a volunteer-run, cost-conscious project. GraphQL operations span authenticated owner/share/admin actions and unauthenticated public-order flows.

## Decision

### 1. Prefer direct AppSync resolvers over Lambda

Before adding a Lambda resolver, use the lightest resolver type that fits:

1. Single DynamoDB operation → VTL mapping template
2. ID generation or simple computation → `APPSYNC_JS` unit resolver
3. Lookup followed by mutation/write → `APPSYNC_JS` pipeline resolver
4. External services (S3, SES), multi-step transactions beyond resolver limits, or complex batch/admin flows → Lambda

### 2. Resolver-only authorization posture (#71)

- Primary auth mode is Amazon Cognito User Pools with `default_action = "ALLOW"`.
- Secondary auth mode is `API_KEY` for `@aws_api_key` public-order fields, reachable with the public API key alone and authorized by the per-campaign share token passed as a GraphQL argument (not by Cognito identity).
- `@aws_cognito_user_pools` only enforces that a caller is authenticated; it does **not** enforce owner, share, or admin authorization.
- All owner, share (`READ`/`WRITE`), and admin authorization is implemented directly in resolvers (`tofu/application/appsync/js-resolvers/`, `tofu/application/appsync/mapping-templates/`, `src/handlers/`).

## Consequences

- Every new query, mutation, or field that exposes sensitive data or mutates state must implement its own owner/share/admin check inside its resolver.
- There is no schema-level safety net; omitting a check exposes the field to all authenticated Cognito users.
- If schema-level owner authorization is ever introduced, update this ADR and the comment in `tofu/application/modules/appsync/api.tf`.

## References

- `tofu/application/modules/appsync/api.tf`
- `tofu/application/schema/schema.graphql`
- `docs/SCHEMA.md`
- Issues: #71, #679
