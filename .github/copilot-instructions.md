# KernelWorx - GitHub Copilot Instructions

Essential safety rules for GitHub Copilot. For quality standards, commands, code comment policy, and architecture decisions, read [AGENTS.md](../AGENTS.md) and [docs/adr/](../docs/adr/README.md).

## Critical Git and Deployment Rules

- **Never push directly to `main`** — use feature branches and pull requests.
- **Never approve or merge PRs** — human review and merge only.
- **Never modify AWS resources outside OpenTofu** without explicit user permission (only `./tofu/application/scripts/deploy.sh dev apply` is permitted for dev). Run `tofu plan` before deploying and use read-only AWS CLI commands for verification.
- **Never modify `.env` files** or commit secrets without explicit permission.

## Repository Rules

- Follow [AGENTS.md](../AGENTS.md) for canonical build, lint, typecheck, complexity, and 100% unit-test coverage gates.
- Follow [ADR-0001](../docs/adr/0001-minimal-comments-why-only.md) for code comments: never explain what code does; only explain genuinely weird constraints, bug workarounds, or ticket exceptions.
- Read the relevant ADR in [docs/adr/](../docs/adr/README.md) before changing AppSync, Cognito, IAM, CloudFront/WAF, Lambda error handling, user deletion, ephemeral environments, Show & Sell, or Python dependencies.
