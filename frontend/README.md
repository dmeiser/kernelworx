# KernelWorx Frontend

HTMX 2 + TypeScript Web Component islands for KernelWorx, bundled with Vite. Pages are
static HTML shells and HTMX fragments served by Python 3.14 Lambdas behind **Amazon
API Gateway REST v1** (`/api/ui/*`, `/api/v1/*`, `/api/public/*`), with Amazon Cognito
handling authentication via Amplify Auth (`aws-amplify/auth` only — no AppSync, no
React/Apollo/MUI). Styling uses the shared Semantic `--brand-*` design system in
`src/styles/kw-ui.css` with the Atkinson Hyperlegible and Bricolage Grotesque brand fonts.

## Prerequisites

- Node.js >= 24 (see `../.node-version` at the repo root; `engines` in `package.json`)
- Dependencies installed with `npm ci` from this directory:

```bash
cd frontend
npm ci
```

## How the app is organized

`src/` is laid out by role:

| Path | Contents |
| --- | --- |
| `src/islands/` | TypeScript custom elements (`<kw-auth-form>`, `<kw-report-viewer>`, `<kw-print-sheets>`, `<kw-ics-button>`, `<kw-sales-desk>`, media/admin islands). Each island aborts its requests and wipes sensitive state on disconnect and on the document `kw:auth-cleared` event. |
| `src/shell/` | HTMX bridge (`htmxBridge.ts`: request headers, bearer tokens, 401 token refresh, auth epoch, history/navigation helpers), client router, DOM builders, toast/callout helpers, and form interactions. |
| `src/lib/` | Framework-free helpers: Amplify/Cognito configuration (`amplify.ts`, `cognitoDomain.ts`), MFA/passkeys, redirect validation, URL safety, report builders and CSV/XLSX export, and RFC 5545 `.ics` generation. |
| `src/types/reports.ts` | Domain and view-model types for browser reporting datasets, integer-cent money (`*Cents`), and `ReportTableModel` tables. |
| `src/constants/` | Shared domain constants. |
| `src/styles/` | Semantic `kw-*` stylesheets. |

Authentication uses Amazon Cognito User Pools. Access to sensitive data is enforced by
API Gateway's `COGNITO_USER_POOLS` authorizer and per-resource authorization inside
each Lambda handler; the frontend never relies on hidden UI alone.

## Configuration

All configuration is `VITE_*` environment variables (Vite exposes only these to the
browser). See `.env.example` for local defaults:

| Variable | Purpose |
| --- | --- |
| `VITE_API_ENDPOINT` | REST API Gateway stage invoke URL (`tofu output api_url`, e.g. `https://<id>.execute-api.us-east-1.amazonaws.com/v1`). Used locally by Vite's `/api` dev/preview proxy (trailing `/api` is normalized away when the value is an `http(s)://` URL). Unset in deployed builds: the app calls same-origin `/api/*` through CloudFront. |
| `VITE_COGNITO_USER_POOL_ID` / `VITE_COGNITO_USER_POOL_CLIENT_ID` | Cognito user pool and `KernelWorx-Web` app client. Required. |
| `VITE_COGNITO_DOMAIN` | Cognito custom domain (e.g. `login.dev.kernelworx.app`). Set for local OAuth; unset in dev/prod builds where auth paths are same-origin. |
| `VITE_OAUTH_REDIRECT_SIGNIN` / `VITE_OAUTH_REDIRECT_SIGNOUT` | OAuth callback URLs (e.g. `http://localhost:5173/`). |

### Local development and the `/api` proxy

`vite dev` (port 5173, `strictPort`) and `vite preview` proxy `/api/*` to
`VITE_API_ENDPOINT` with `changeOrigin: true` so browser calls to same-origin
`/api/v1/...` and `/api/ui/...` reach API Gateway (or Floci/local REST endpoints)
without CORS friction. Set `VITE_API_ENDPOINT` in `.env` or `.env.local` to the
API Gateway stage invoke URL (`tofu output api_url`, e.g. `...amazonaws.com/v1`);
Vite appends `/api/v1/...` to that target.

With no certificates present Vite serves plain HTTP on all interfaces; for HTTPS
OAuth flows see `LOCAL_DEV.md` (`local.dev.appworx.app` hosts entry and `.cert/`).

## Building and deployment

```bash
npm run build     # tsc -b && vite build → dist/
npm run preview   # serve the production build locally (with /api proxy)
```

`deploy.sh` fetches stack outputs with OpenTofu/AWS CLI, writes a same-origin
`.env.production`, builds `dist/`, syncs non-asset files with `no-cache, no-store`
and `dist/assets/` with `public, max-age=31536000, immutable` (keeping prior hashed
chunks for in-flight sessions; it does not pass `--delete`), and creates a CloudFront
invalidation.

## Testing

Unit and island tests use Vitest + jsdom and live beside source modules as
`*.test.ts` plus shell tests under `tests/` (with a global `tests/setup.ts`):

```bash
npm test                    # node run-tests.js → vitest run (CI uses: npm run test -- --coverage)
npm run test:coverage       # with v8 coverage report
npm run test:watch          # watch mode
npm run test:ui             # Vitest UI
```

Always run Vitest from this directory (`cd frontend && npx vitest run ...`), not via
`npx --prefix frontend vitest`. Coverage thresholds are enforced in `vite.config.ts`
(lines 99 / functions 97 / branches 96 / statements 97) — do not lower them.

End-to-end smoke and visual tests live outside this directory (`../tests/e2e/`,
`../tests/live_api/`).

## Lint, typecheck, format, spellcheck

```bash
npm run lint              # ESLint (complexity <= 5, max-depth <= 3) + complexity-disable ratchet (baseline 0)
npm run typecheck         # tsc -b --noEmit && tsc -p tsconfig.test.json --noEmit
npx prettier --write src/islands/report-island.ts  # or format touched TS files
npm run spellcheck        # cspell against the root cspell.json
```

`scripts/check-complexity-disables.mjs` enforces zero `eslint-disable` directives for
`complexity` (baseline `0` in `scripts/complexity-disables.baseline`). Keep functions
at cyclomatic complexity <= 5 by extracting small helpers rather than disabling the
rule. TypeScript is split across `tsconfig.app.json`, `tsconfig.node.json`, and
`tsconfig.test.json`.
