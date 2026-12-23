# ADR-0007: AppSync JS Bundling, Runtime Limits, `templatefile()` Escaping, and VTL Testing

- **Status**: Accepted
- **Date**: 2026-12-20 (consolidates #277, #281, #282, #288, #332, #434, #956, #958–#959)

## Context

AppSync JS resolver sources use local `lib/` imports, run on AWS's restricted `APPSYNC_JS 1.0.0` runtime (not Node), face a 32,768 UTF-8 byte code limit, and sometimes pass through OpenTofu `templatefile()`. Node unit tests and `tofu plan` do not catch runtime rejections or byte-limit overruns; only deploys fail.

## Decision

### 1. esbuild bundling prerequisite (#277, #281, #282, #288)

- `tofu/application/modules/appsync` loads code from gitignored `tofu/application/appsync/dist/`, built by `npm run build:resolvers` (`scripts/build-resolvers.mjs` bundles `js-resolvers/*.js`, inlining `lib/`, keeping `@aws-appsync/utils` external).
- Root `package.json` pins `esbuild` to an exact version (#282) so byte output never drifts across environments and triggers spurious `resolver_code_hashes.tf` taints.
- Run `npm run build:resolvers` before local `tofu` commands and after editing resolver sources (`deploy.sh`, `ephemeral-env.sh`, and recovery scripts do this automatically).

### 2. 32,768-byte UTF-8 code limit (#956)

- AppSync enforces `1 <= len(utf8_bytes) <= 32768` at `CreateFunction`/`UpdateFunction`/`CreateResolver` (dev deploy `44236797227` failed when `create_order_fn` reached 33,061 bytes).
- `scripts/build-resolvers.mjs` applies `minifyWhitespace` only when a bundle exceeds `CODE_MINIFY_TRIGGER` (75% of 32,768), and escalates to `minifyIdentifiers` (keeping `minifySyntax` off so esbuild does not rewrite statements into unvalidated sequence expressions or `!0`/`!1` forms) only when the whitespace-stripped bundle exceeds `CODE_IDENTIFIER_MINIFY_TRIGGER` (85% of 32,768), keeping smaller bundles readable and avoiding global hash churn.
- `tests/unit/check_appsync_code_size.test.ts` measures every `code =` attribute via `Buffer.byteLength` (Go `len(string)`, not UTF-16 `String.length`, since `/*!` legal comments preserve multi-byte chars) and substitutes `templatefile()` placeholders with `MAX_TABLE_NAME_BYTES` (255).

### 3. `APPSYNC_JS 1.0.0` runtime compatibility

Rejected constructs (refused with `BadRequestException: The code contains one or more errors.`):

- Statements: `try`, `catch`, `finally`, `throw`, `continue`, `while`, `do-while`, labeled statements, classic `for (init; cond; after)` (`for-of` / `for-in` allowed)
- Operators: `++`, `--`, `~`, `in` (use `Object.hasOwn`)
- Functions/regex/async: `Function.prototype.call`/`apply`/`bind`, function constructors, `Array.prototype.sort` with comparator, any regex (`RegExp`, `.match`, `.search`, literals), promises/`async`
- Globals: `Date`, `Number.isInteger`, `String(...)`, `Boolean(...)`, `Number(...)`, `Symbol(...)`, `BigInt(...)` — convert with `value + ''` and gate booleans with `=== true`.

Deploy runs `44250080549` (PR #958) and `44263282600` (PR #959) hit an unproven `delete_order` refusal where the only fleet-unique tokens were the word `continue` inside a `RESOURCE_BUSY` string and an inline array/concat `transactItems` payload; treat unmatched tokens as signals until `appsync:EvaluateCode` can confirm. (The QA IAM user lacks `appsync:EvaluateCode`.)

`tests/unit/check_appsync_js_compatibility.test.ts` derives entry files from module `.tf` calls, follows local imports, strips comments/strings (leaving a space separator so minified string concatenation cannot fuse into `++`), checks the count matches declared call sites (closing the gap from deploy run `43759285075`), scans every rendered and `templatefile`-expanded bundle against the full banned-construct ruleset, and runs `create_order_fn.test.js` against the bundled, identifier-minified `create_order_fn.js` artifact.

### 4. `templatefile()` interpolation escaping (#332)

- Functions loaded via `templatefile()` (`batch_get_catalogs_fn.js`, `batch_get_shared_campaign_catalogs_fn.js`, `batch_latest_campaigns_fn.js`, `batch_get_shared_profiles_fn.js`, `create_order_fn.js`, `create_public_order_fn.js`, etc.) interpolate every `${...}` in the bundled output. Escape literal sequences as `$${...}`.
- Prefer `file()` unless a DynamoDB table name must be injected.
- `tests/unit/check_templatefile_escaping.test.ts` parses every `templatefile()` site and its local imports and rejects unescaped `${...}` (even inside comments, as defense-in-depth).

### 5. Unit-testing VTL mapping templates (#434)

- Test AppSync VTL templates by executing them through `renderVtlTemplate` in `tests/unit/appsync_vtl_harness.ts` (AppSync extends standard Velocity). Never assert via regex/grep over template text.

## References

- `scripts/build-resolvers.mjs`
- `tests/unit/check_esbuild_pinning.test.ts`
- `tests/unit/check_appsync_code_size.test.ts`
- `tests/unit/check_appsync_js_compatibility.test.ts`
- `tests/unit/check_templatefile_escaping.test.ts`
- `tests/unit/appsync_vtl_harness.ts`, `tests/unit/catalog_request_vtl.test.ts`
- AWS docs: https://docs.aws.amazon.com/appsync/latest/devguide/supported-features.html
