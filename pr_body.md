## What this solves

QA returned WORK-192 (SEND BACK, comment `01a2a953-5104-7130-9649-5e6c54b3f35d`) after PR #1238 was squash-merged to `dev` at `34440f965f81a1f9c88e32e89521ac6e59ad7ba0`: probes **P4, P6, P10–P12, P14–P17, P19** failed against the deployed Stage 9.1 lane infrastructure. The QA verdict requires these fixes in a **new PR targeting `dev`** (the merged commit must never be amended), so this branch is cut fresh from `origin/dev` and its diff is exactly the eight lane files.

## What was wrong (file:line evidence at merge `34440f96`)

1. **P10/P11 (9.1.4)** — `CrossLaneRequestGuard.check` matched pool emails case-sensitively against the raw payload (`tests/e2e/utils/show_sell_lane_scheduler.py`): uppercase `SS-LANE-02-ALEX@EXAMPLE.COM` and URL-encoded `ss-lane-02-alex%40example.com` bypassed the foreign-identity check (reproduced live in Chromium against `https://dev.kernelworx.app/`).
2. **P12 (9.1.4)** — `_EMBEDDED_LANE_TOKEN_PATTERN` matched `L\d{2,}` glued inside opaque base64url/JWT blobs: `Authorization: Bearer eyJ.foo_L02_bar.sig` raised a false `foreign lane token 'L02'`, which would break every authenticated Stage 9.3 run.
3. **P16 (9.1.1)** — `provision_lane_pool` validated credentials inside the creation loop: missing `L02/taylor` created 9 Cognito users (`L01/*` + `L02/{alex,casey,morgan,riley}`) before raising, leaving a partial pool.
4. **P4 (9.1.3)** — `belongs_to_data_id` (`tests/e2e/utils/show_sell_lane_ids.py`) excluded `[A-Za-z0-9-]` at the boundaries but not `_`: `other_<DATA_ID>` and `<DATA_ID>_copy` matched as belonging to the data id.
5. **P6** — `_attempt_key` (`tests/e2e/utils/show_sell_lane_leases.py`) joined raw `|`: `acquire("run|a","b","c")` and `acquire("run","a|b","c")` produced the same key and collided with `RetryCollisionError`.
6. **P14** — `scan_for_secrets` flagged only exact key names; `temporaryPassword`, `clientSecret`, `bearerToken`, `authorization`, `user_password` passed.
7. **P15** — `assert_no_global_admin` read only page 1 of `admin_list_groups_for_user`; `ADMIN` on page 2 (via `NextToken`) passed.
8. **P17** — `load_credentials_from_secrets_file` accepted whitespace-only passwords (`"   "`), unlike the env loader.
9. **P19** — the request guard was attached to both `BrowserContext` and `Page`, so every page request was checked twice live (`checked_requests: 50` for `unique_urls: 25`).

## What changed

- **Guard** (`show_sell_lane_scheduler.py`): emails are now matched case-insensitively against both the raw and `urllib.parse.unquote`d payload; the lane-token pattern excludes `_`/`.` glue so opaque JWT/base64url blobs are not lane references while genuine references (`lane=L02`, `/lanes/L02`, `X-Lane=L02`, `#L02`) still fire; the guard attaches at **context level only** (Playwright's context listener covers every request from every page in the context). The test fake now routes a page's `emit_request` to the owning context's listeners, mirroring Playwright, so the double-check is pinned at one check per request.
- **`belongs_to_data_id`**: `_` now glues like `-` on both boundaries — `other_<DATA_ID>` / `<DATA_ID>_copy` are `False`, `Denver-<DATA_ID>` stays `True`.
- **`_attempt_key`**: length-prefixed segments — injective for any IDs, so `|` inside an ID cannot shift a neighbour field and collide.
- **`provision_lane_pool`**: every required credential is validated before any Cognito call — a missing credential raises `LaneProvisioningError` with **0 users created**.
- **`scan_for_secrets`**: key names that embed a secret word (normalized `*_password` / `*_secret` / `*_token`) or are `authorization` are flagged, not just the five exact names.
- **`assert_no_global_admin`**: follows `NextToken` to the last page.
- **`load_credentials_from_secrets_file`**: whitespace-only passwords rejected (`invalid credential entry`).

## Verification

- 9 new pinning tests, one per failing probe (P10/P11 share one): `uv run pytest --no-cov tests/unit/test_show_sell_lane_*.py -q` → **58 passed** (49 at the QA-tested head + 9).
- **Red proof**: with the source fixes reverted, all 9 new tests fail; with the fixes restored, all pass. Existing 49 tests keep passing, including the quarantine, retry-collision, guard, and shared-page suites.
- `uv run ruff check src/ tests/ scripts/` and `ruff format --check` clean (379 files), `uv run mypy src/` clean (74 files), `xenon` clean on `src/` and `scripts/` (the WORK-753 gate), `5297 tests collected` with no import errors.
- QA's live Chromium reproduction (the three `L01` negative probes against `https://dev.kernelworx.app/`) is closed by the guard fixes: uppercase and `%40` emails now raise `foreign lane identity`, and the JWT header no longer raises.

## Risk

- The lane-token narrowing could in theory miss a lane reference glued with `_`/`.` (e.g. a bare `foo_L02_bar`); accepted trade-off — QA requires opaque auth tokens to be allowed, and genuine references are structured (`lane=`, path segments, quoted values), all of which still fire.
- `scan_for_secrets` is now stricter (suffix/embedded-word key names), never looser: a false positive fails the scan loudly instead of leaking silently.
- Test infrastructure only: no product code, schema, or deploy-affecting surface; `--ss-lanes` remains disabled by default.