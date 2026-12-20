# ADR-0001: Minimal, Why-Only Code Comments

- **Status**: Accepted
- **Date**: 2026-12-20

## Context

The repository accumulated ~62,500 lines of comments, Python docstrings, and JSDoc across code, IaC, scripts, and tests, alongside an 84 KB `AGENTS.md`. Most comments restated what the code already says, narrated platform rules, or duplicated design history. High comment volume obscures genuine sharp edges, drifts out of date, and adds review/context overhead for humans and agents.

## Decision

Comments — including inline comments, block comments, Python docstrings, and TS/JS JSDoc — **must never explain what the code does**. We can read the code.

A comment may exist **only** to record something genuinely complicated, surprising, or externally forced, kept to 1–2 concise lines:

- Ticket/policy exceptions: e.g., `# Implements the exception from WORK-12345`
- Library, runtime, or provider bug workarounds with a handle or link: e.g., `# Workaround for bug 1275 in oddlib (https://...)`
- Invisible ordering, concurrency, consistency, or safety invariants whose removal would make the next reader break behavior

Before adding a comment, check whether renaming or restructuring eliminates the need. Apply the deletion test: *delete the comment — would the next reader now do something wrong?* If no, delete it.

### Disallowed

- Restating what code does (`# increment counter`, function parameter/return narration, module overview essays)
- Change history (`# added in #123`, `# refactored in WORK-456`)
- Narrating current repo/pipeline state (`for now`, `not yet wired`)
- Factory/tracker vocabulary (lane names, agent names, status labels)
- Ownerless `TODO`/`FIXME`/`XXX`
- Commented-out code
- Section banners and decorative divider lines

### Allowed Mechanical Directives & Exclusions

Preserve machine-read directives and tool markers:

- Shebangs (`#!`) and file encoding headers
- Python: `pragma: no cover`, `pragma: no branch`, `noqa`, `type: ignore`, `fmt: off/on`, `ruff:`, `mypy:`, `pylint:`, `isort:`, `codeql[...]`
- JS/TS/JSX/TSX: `eslint-disable*`, `eslint-enable*`, `@ts-expect-error`, `@ts-ignore`, `@ts-nocheck`, `/// <reference`, `v8 ignore`, `c8 ignore`, `istanbul ignore`, `@vite-ignore`, `prettier-ignore`, `cspell:`
- OpenTofu/HCL: `kics-scan`, `tflint-ignore`
- Shell: `shellcheck`
- GraphQL SDL marker comments (`# participant-safe` in `tofu/application/schema/schema.graphql`)

Explicitly excluded from this rule:

- GraphQL SDL `"""..."""` descriptions in `tofu/application/schema/schema.graphql` (public API introspection documentation)
- Generated files (`frontend/src/types/graphql-generated.ts`, checked against schema via `npm run codegen` in CI)
- Test-pinned raw-source contract comments where a unit test explicitly asserts their presence (e.g., compact SK-layout comments in `tofu/application/modules/dynamodb/main.tf` and `PUBLIC_API_KEY_RUNBOOK` pointers in `alarms/main.tf` and `appsync/api.tf`)

## Consequences

- Architecture decisions, vendor quirks, and cross-cutting constraints live in `docs/adr/`, not in source comments or duplicated in `AGENTS.md`.
- Existing non-conforming comments and docstrings are removed across production code, IaC, scripts, and tests.
- Contributors keep code self-documenting through clear names and small functions.

## References

- `ruff` (`pyproject.toml`): `lint.extend-select = ["I", "ERA", "TD", "FIX"]` rejects commented-out code and `TODO`/`FIXME`/`XXX`.
- `.github/workflows/comment-only-diff.yml` and `scripts/check_comment_only_diff.py`: rejects PRs whose entire diff is comments, blank lines, and docs prose unless labeled `comment-only` with a `Claim:` line naming the wrong reader-facing claim.
- `tests/unit/test_comment_only_diff_check.py`
