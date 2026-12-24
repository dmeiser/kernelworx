# ADR-0004: Single CloudFront Distribution, Single WAF, OAC-Only, and Free Pricing Plan

- **Status**: Accepted
- **Date**: 2026-12-20 (consolidates #165, #166, #269, #335, #359, #377, #429, #440, #550, #665)

## Context

KernelWorx runs on minimal monthly budgets. Security controls at the CDN/edge layer must protect both the SPA and AppSync/Cognito origins while staying compatible with the CloudFront **Free** flat-rate pricing plan ($0/mo).

## Decision

### 1. One distribution, one CLOUDFRONT-scope WAF (#165, #166)

- One CloudFront distribution (`tofu/application/modules/cloudfront/`) serves every path for `dev`/`prod`.
- Exactly one `CLOUDFRONT`-scope WAF web ACL (`tofu/application/modules/waf/`) is attached via `web_acl_id`. No regional WAFs and no `aws_wafv2_web_acl_association` resources.
- Ephemeral stacks instantiate the WAF module with `create = false` (zero resources, zero cost).
- `AWSManagedRulesCommonRuleSet` action (#429): `"Block"` in `prod` (403 at the edge), `"Count"` in `dev` (module default).
- Per-IP rate rule (2000 req/300s, #269) excludes a GitHub Actions IP set built at deploy time from `api.github.com/meta` (`actions` key, IPv4-only, fails loudly if missing or >10,000 entries). CI ranges bypass only the rate rule, never managed rules, and there is no terminal allow rule. Drifted ranges between deploys can cause intermittent CI smoke 403s until redeploy.

### 2. Origin routing and same-origin frontend

- `/graphql` → AppSync **default endpoint hostname** (`<api-id>.appsync-api.us-east-1.amazonaws.com`), because the TLS cert matches only that hostname (`api.<env>.kernelworx.app` was removed). Forwards `Authorization`, `Content-Type`, `Accept`; caching disabled.
- `/l*`, `/oauth2/*`, `/.well-known/*` (#665 collapsed `/login` + `/logout` into `/l*`; `/favicon.ico` served by default S3 behavior) → Cognito custom domain `login.<env>.kernelworx.app`.
  - The `login.<env>` Route53 record is load-bearing origin plumbing (SNI/Host for Cognito's distribution); never remove it.
  - `aws_cloudfront_function.auth_location_rewrite` rewrites absolute `Location: https://login.<env>.../...` redirects to the site origin.
  - **Gotcha**: Because `/l*` is a wildcard, never introduce an SPA route starting with `/l` (e.g., `/leaderboard`).
- Frontend stays same-origin: Apollo defaults to `/graphql` when `VITE_APPSYNC_ENDPOINT` is unset; Amplify `oauth.domain` defaults to `login.<site-host>` when `VITE_COGNITO_DOMAIN` is unset so OAuth CSRF cookies match across IdP callbacks (honoring `VITE_COGNITO_DOMAIN` for ephemeral and local dev).

### 3. CloudFront Free pricing plan trade-offs (#665) — do not re-open

Dev/prod distributions use the CloudFront **Free** pricing plan ($0/mo). This is an accepted, maintainer-decided cost-vs-risk trade-off. Do not add compensating controls or re-open findings for these items while on Free:

- Managed cache/origin-request policies only (`Managed-CachingDisabled` + `Managed-AllViewerExceptHostHeader` on `/graphql` and auth paths; `Managed-CachingOptimized` on default S3 behavior, 86400s TTL without `Cache-Control`, deploy invalidations refresh `index.html`). No legacy `forwarded_values` or behavior-level TTLs.
- Managed `SecurityHeadersPolicy` (`67f725c-6f97-4210-82d7-5512b31e9d03`, `Override origin? = No`) on all behaviors (#550/#665). No `aws_cloudfront_response_headers_policy` (custom policies require Business).
  - This managed policy sets `Referrer-Policy: strict-origin-when-cross-origin`, which still sends the page origin on cross-origin requests. Payment QR `<img>` elements in `frontend/src/components/public/PaymentMethodChoice.tsx` therefore set `referrerPolicy="no-referrer"` and decoded payment links set `rel="noopener noreferrer"`, suppressing `Referer` unconditionally as defense-in-depth so neither the origin nor capability-bearing `/o/<campaignId>/<token>` URLs leak to S3 access logs or external payment sites, even where the CloudFront header is absent or changed. The `<img>` also sets `crossOrigin="anonymous"` so `getImageData` in `frontend/src/lib/qrDecode.ts` does not fail on a tainted canvas.
- CSP is **meta-only** in `frontend/index.html` (no header CSP). Invariants (#440): `img-src` enumerates `'self' data: blob:` plus exact `kernelworx-exports-ue1-{dev,prod}` virtual-hosted origins in both regional and legacy global styles (boto3 generates legacy global us-east-1 presigned URLs); no `ws:`/`wss:` in `connect-src`; `blob:` required for QR preview `URL.createObjectURL`. Never reintroduce `img-src ... https:`. Ephemeral QR rendering is an accepted test-only gap.
- Framing protection is XFO `SAMEORIGIN` (no `DENY`, no `frame-ancestors`).
- HSTS is fixed at `max-age=31536000` on every environment (raise-only; `preload` deliberately unset; #430 ramp variables removed).
- WAF access logging (`aws-waf-logs-*`) is deleted; investigate prod 403s via CloudWatch WAF visibility-config metrics.
- Cache behaviors are capped at 5 (not increasable on Free).
- `price_class` must stay **unset** on `aws_cloudfront_distribution.site`; Free plans reject even `PriceClass_100` (`InvalidArgument: Distributions with the Free pricing plan can't have the following features: Price class`, deploy run `36811076298`, job `110339824734`).

The upgrade path back to full controls (custom headers policy, header CSP, `frame-ancestors 'none'`, XFO `DENY`, per-env HSTS, WAF logs, up to 10 behaviors) is Pro/Business when traffic requires it.

### 4. Legacy OAI migration complete (#335/#359/#377)

S3 static access uses Origin Access Control (OAC) only. `aws_cloudfront_origin_access_identity` and its cleanup scaffold (`KW-OAI-SCAFFOLD-CLEANUP-1`) are permanently gone. Do not reintroduce OAI or a `count = 0` + `depends_on` ordering stub (`depends_on` inside `count = 0` creates no graph node).

## Consequences

- The external GitHub deploy role (`arn:aws:iam::750620721302:role/GitHubActionsKernelworxDev`) requires `wafv2:*` and CloudFront function permissions.

## References

- `tofu/application/modules/cloudfront/main.tf`, `tofu/application/modules/waf/`
- `frontend/index.html`
- `tests/unit/test_edge_security.py`
- `tests/unit/test_waf_managed_rule_action_rollout.py`
- `tests/unit/test_cloudfront_oac.py`
- Issues: #165, #166, #269, #335, #359, #377, #429, #430, #440, #550, #665
