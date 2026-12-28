"""Per-flow evidence capture for the frontend proof suite.
# cspell:ignore timespec

``scripts/run_frontend_proof.sh`` runs pytest with ``--screenshot=on``,
``--video=retain-on-failure`` and ``--tracing=retain-on-failure`` plus a JUnit
XML report, so every test contributes report-level evidence.  This module adds
the flow-level layer the proof matrix cites:

* named full-page screenshots written under ``E2E_PROOF_ARTIFACTS``
  (default ``test-results/proof``) — captured on PASS too, so a green flow
  still leaves a visual artifact behind;
* an append-only ``evidence.jsonl`` manifest recording ``{flow, label, path,
  captured_at, url}`` for every screenshot, which is what makes the evidence
  auditable after the fact instead of "trust the green bar".

The helpers are deliberately side-effect-light: a capture failure (e.g. a
detached page during teardown) is logged and skipped, never turned into a test
failure — evidence capture must not mask the assertion it documents.
"""

from __future__ import annotations

import datetime
import json
import os
from pathlib import Path

from playwright.sync_api import Page

#: Environment variable overriding the artifact root (set by the runner script).
ARTIFACTS_ENV_VAR: str = "E2E_PROOF_ARTIFACTS"

#: Default artifact root, relative to the repository root (pytest's cwd).
DEFAULT_ARTIFACTS_DIR: str = "test-results/proof"

#: Manifest filename inside the artifact root.
MANIFEST_NAME: str = "evidence.jsonl"


def artifacts_dir() -> Path:
    """Return the artifact root, creating it on first use."""
    root = Path(os.environ.get(ARTIFACTS_ENV_VAR, DEFAULT_ARTIFACTS_DIR))
    root.mkdir(parents=True, exist_ok=True)
    return root


def _manifest_line(flow_id: str, label: str, path: Path, url: str) -> str:
    entry = {
        "flow": flow_id,
        "label": label,
        "path": str(path),
        "url": url,
        "captured_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
    }
    return json.dumps(entry, sort_keys=True)


def capture_evidence(page: Page, flow_id: str, label: str, *, full_page: bool = True) -> Path | None:
    """Screenshot *page* and record it in the evidence manifest.

    Args:
        page: The page to capture.
        flow_id: Stable flow identifier from :mod:`tests.e2e.proof_registry`
            (e.g. ``FLOW-UNITS-01``); appears in the manifest and filename.
        label: Short human-readable label for this capture point.
        full_page: When True (default) capture the full scrollable page.

    Returns:
        The written screenshot path, or ``None`` when the capture failed (the
        failure is printed for the pytest log but never raised).
    """
    root = artifacts_dir()
    safe_label = "".join(char if char.isalnum() or char in "-_" else "-" for char in label).strip("-")
    path = root / f"{flow_id}__{safe_label}.png"
    try:
        page.screenshot(path=str(path), full_page=full_page)
    except Exception as exc:  # noqa: BLE001 — evidence capture must never fail a test
        print(f"[proof-evidence] capture failed for {flow_id}/{label}: {exc}")
        return None
    try:
        url = page.url
    except Exception:  # noqa: BLE001 — a closed page still gets its file recorded
        url = "<unavailable>"
    with (root / MANIFEST_NAME).open("a", encoding="utf-8") as handle:
        handle.write(_manifest_line(flow_id, label, path, url) + "\n")
    return path
