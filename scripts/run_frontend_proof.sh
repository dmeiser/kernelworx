#!/usr/bin/env bash
#
# run_frontend_proof.sh — repeatable per-flow frontend proof evidence run.
# cspell:ignore junitxml
#
# Runs the E2E suite (smoke-marked by default) with evidence collection on:
#
#   * JUnit XML            -> $OUT/junit.xml   (machine-readable per-test result)
#   * per-flow summary     -> $OUT/summary.md / summary.json
#                             (mapped through tests/e2e/proof_registry.py)
#   * screenshots          -> $OUT/test-results/  (pytest-playwright, EVERY test:
#                             --screenshot=on, so passing flows leave visual proof)
#   * traces               -> $OUT/test-results/  (retain-on-failure)
#   * videos               -> OFF by default (VP8 encoding on every passing test
#                             costs minutes per run); opt in with E2E_PROOF_VIDEO=1
#                             -> retain-on-failure (failure diagnostics only)
#   * named flow captures  -> $OUT/artifacts/     (tests/e2e/utils/proof_evidence.py,
#                             screenshots keyed by flow id + evidence.jsonl manifest;
#                             URLs in the manifest are secret-redacted)
#   * full pytest log      -> $OUT/pytest.log
#
# Every run starts from a CLEAN artifact root: stale junit.xml/summary/log and
# the previous run's artifacts/ + test-results/ are removed first, so evidence
# from an earlier run can never be mistaken for this run's.
#
# Configuration (env):
#   E2E_PROOF_OUT         artifact root (default: test-results/proof)
#   E2E_PROOF_VIDEO       set to 1/on/true/yes to keep failure videos (default: off)
#   FRONTEND_PROOF_SELECT pytest selection (default: "-m smoke"; e.g.
#                         "tests/e2e/test_proof_controls_actionable.py" or "-k proof")
#   Plus everything tests/e2e/conftest.py needs (.env: E2E_BASE_URL, TEST_*_EMAIL,
#   TEST_*_PASSWORD, TEST_USER_POOL_ID, ... — see tests/e2e/README.md).
#
# Strictness:
#   A FULL run (no FRONTEND_PROOF_SELECT) enforces the strict summary gate
#   (--strict): exit 2 on any FAIL/NO-RUN flow, any Unmapped testcase, or any
#   skipped testcase in a NEVER_SKIP_FLOWS flow (the defect-proof,
#   reachability, AUTH-05/06, and account-deletion flows — a partial skip on
#   those hides an unproven slice).  A NARROWED run (FRONTEND_PROOF_SELECT
#   set) passes --no-strict instead: flows outside the selection are NO-RUN by
#   construction, and the global gate would drown real signal — the summary is
#   still emitted for reference, and pytest's own exit status still applies.
#
# Exit status: pytest's own when pytest fails; otherwise the summary gate's
# (2 on a strict violation). The summary is always emitted (even on failure)
# so a red run still produces per-flow evidence.

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT" || exit 1

OUT="${E2E_PROOF_OUT:-test-results/proof}"
SELECT="${FRONTEND_PROOF_SELECT:--m smoke}"

# A narrowed selection => skip the global strict gate (see header).
NARROWED=0
if [ -n "${FRONTEND_PROOF_SELECT:-}" ]; then
  NARROWED=1
fi

# Videos off by default: VP8 encoding runs on every test even with
# retain-on-failure, which adds minutes to a green pass. Opt in when you need
# failure video diagnostics.
VIDEO_MODE="off"
case "$(printf '%s' "${E2E_PROOF_VIDEO:-}" | tr '[:upper:]' '[:lower:]')" in
  1 | on | true | yes) VIDEO_MODE="retain-on-failure" ;;
esac

# Clean evidence root: a stale junit/summary/log or a previous run's captures
# must never be mistaken for this run's evidence.
rm -f "$OUT/junit.xml" "$OUT/summary.md" "$OUT/summary.json" "$OUT/pytest.log"
rm -rf "$OUT/artifacts" "$OUT/test-results"
mkdir -p "$OUT" "$OUT/artifacts"
export E2E_PROOF_ARTIFACTS="$OUT/artifacts"

echo "[frontend-proof] artifact root: $OUT"
echo "[frontend-proof] selection:    $SELECT"
echo "[frontend-proof] videos:       $VIDEO_MODE (E2E_PROOF_VIDEO to change)"
if [ "$NARROWED" -eq 1 ]; then
  echo "[frontend-proof] narrowed selection: strict summary gate SKIPPED (--no-strict)"
fi

# shellcheck disable=SC2086  # SELECT is deliberately word-split (selection expression)
uv run pytest tests/e2e/ $SELECT -v \
  --junitxml="$OUT/junit.xml" \
  --screenshot=on \
  --video="$VIDEO_MODE" \
  --tracing=retain-on-failure \
  --output="$OUT/test-results" \
  2>&1 | tee "$OUT/pytest.log"
status="${PIPESTATUS[0]}"

SUMMARY_ARGS=(--junit "$OUT/junit.xml" --out "$OUT")
if [ "$NARROWED" -eq 1 ]; then
  SUMMARY_ARGS+=(--no-strict)
else
  SUMMARY_ARGS+=(--strict)
fi

uv run python scripts/emit_frontend_proof_summary.py "${SUMMARY_ARGS[@]}"
summary_status=$?

echo "[frontend-proof] summary: $OUT/summary.md"
echo "[frontend-proof] pytest exit status: $status"
if [ "$status" -ne 0 ]; then
  exit "$status"
fi
if [ "$summary_status" -ne 0 ]; then
  echo "[frontend-proof] STRICT summary gate failed (exit $summary_status):" \
    "hidden-failure violations (FAIL/NO-RUN flows, unmapped tests, or a skipped" \
    "testcase in a NEVER_SKIP_FLOWS flow) — see $OUT/summary.md and the script's" \
    "stderr above" >&2
  exit "$summary_status"
fi
exit 0
