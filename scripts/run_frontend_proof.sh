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
#   * videos + traces      -> $OUT/test-results/  (retain-on-failure)
#   * named flow captures  -> $OUT/artifacts/     (tests/e2e/utils/proof_evidence.py,
#                             full-page shots keyed by flow id + evidence.jsonl manifest)
#   * full pytest log      -> $OUT/pytest.log
#
# Configuration (env):
#   E2E_PROOF_OUT         artifact root (default: test-results/proof)
#   FRONTEND_PROOF_SELECT pytest selection (default: "-m smoke"; e.g.
#                         "tests/e2e/test_proof_controls_actionable.py" or "-k proof")
#   Plus everything tests/e2e/conftest.py needs (.env: E2E_BASE_URL, TEST_*_EMAIL,
#   TEST_*_PASSWORD, TEST_USER_POOL_ID, ... — see tests/e2e/README.md).
#
# Exit status: pytest's own when pytest fails; otherwise the strict summary
# gate's (2 when any mapped flow is FAIL or NO-RUN, any testcase is Unmapped,
# or a NEVER_SKIP_FLOWS flow — currently FLOW-ADMIN-06 — is SKIP; hidden
# failures). The summary is always emitted (even on failure) so a red run
# still produces per-flow evidence.

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT" || exit 1

OUT="${E2E_PROOF_OUT:-test-results/proof}"
SELECT="${FRONTEND_PROOF_SELECT:--m smoke}"

mkdir -p "$OUT" "$OUT/artifacts"
export E2E_PROOF_ARTIFACTS="$OUT/artifacts"

echo "[frontend-proof] artifact root: $OUT"
echo "[frontend-proof] selection:    $SELECT"

# shellcheck disable=SC2086  # SELECT is deliberately word-split (selection expression)
uv run pytest tests/e2e/ $SELECT -v \
  --junitxml="$OUT/junit.xml" \
  --screenshot=on \
  --video=retain-on-failure \
  --tracing=retain-on-failure \
  --output="$OUT/test-results" \
  2>&1 | tee "$OUT/pytest.log"
status="${PIPESTATUS[0]}"

uv run python scripts/emit_frontend_proof_summary.py \
  --junit "$OUT/junit.xml" --out "$OUT" --strict
summary_status=$?

echo "[frontend-proof] summary: $OUT/summary.md"
echo "[frontend-proof] pytest exit status: $status"
if [ "$status" -ne 0 ]; then
  exit "$status"
fi
if [ "$summary_status" -ne 0 ]; then
  echo "[frontend-proof] STRICT summary gate failed (exit $summary_status):" \
    "hidden-failure violations (FAIL/NO-RUN flows, unmapped tests, or a skipped" \
    "NEVER_SKIP_FLOWS flow) — see $OUT/summary.md and the script's stderr above" >&2
  exit "$summary_status"
fi
exit 0