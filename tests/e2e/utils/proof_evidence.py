"""Per-flow evidence capture for the frontend proof suite.
# cspell:ignore timespec

``scripts/run_frontend_proof.sh`` runs pytest with ``--screenshot=on``,
``--tracing=retain-on-failure`` and (opt-in, ``E2E_PROOF_VIDEO=1``) videos,
plus a JUnit XML report, so every test contributes report-level evidence.
This module adds the flow-level layer the proof matrix cites:

* named screenshots written under ``E2E_PROOF_ARTIFACTS`` (default
  ``test-results/proof``) — captured on PASS too, so a green flow still leaves
  a visual artifact behind;
* an append-only ``evidence.jsonl`` manifest recording ``{flow, label, path,
  url, captured_at}`` (plus ``url_redacted`` when the URL was sanitized) for
  every screenshot, which is what makes the evidence auditable after the fact
  instead of "trust the green bar".

Capture quality rules (the evidence must show what a USER would see, not a
transient frame):

* **settle before capture** — every capture waits (best-effort, capped) until
  no MUI ``CircularProgress`` spinner is visible, any open dialog's whole
  ancestor chain is fully opaque (MUI ``Fade`` mid-transition captures used
  to ship translucent half-faded dialogs), and two animation frames have
  painted;
* **modal captures use the viewport** — a full-page screenshot of a modal
  overlay stitches the fixed-position backdrop/paper artifacts; when a
  ``role="dialog"`` is open the capture switches to the viewport;
* **fixed footers never stitch** — the dev-only ``DevFooter`` is
  ``position: fixed`` on desktop widths, and Chromium's full-page capture
  stitches it across the content; for full-page captures every fixed
  ``<footer>`` is hidden for the duration of the screenshot and restored
  after (viewport captures keep it: there it is the real user view);
* **URLs are secret-redacted** — invite/join codes, reset tokens, and
  receipt/offer tokens ride in query parameters (``?code=…``), in the
  public-order path positions (``/o/<id>/<token>``, ``/r/<id>/<suffix>/<token>``),
  and in the clean slash-based join positions (``/join/<code>``,
  ``/accept-invite/<mode>/<code>``); the manifest never records them.
  ``Authorization``/``Bearer`` headers never
  appear in a URL, so the query/fragment/path rules below cover every secret
  class that can ride in one.  A high-entropy backstop (any 16+ alphanumeric
  path segment carrying both letters and digits) redacts secret-shaped
  segments of unknown shape too — over-redacting an identifier in the manifest
  is an accepted cost; under-redacting a token is not.

The helpers are deliberately side-effect-light: a capture failure (e.g. a
detached page during teardown) is logged and skipped, never turned into a
test failure — evidence capture must not mask the assertion it documents.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import urllib.parse
from pathlib import Path

from playwright.sync_api import Page

#: Environment variable overriding the artifact root (set by the runner script).
ARTIFACTS_ENV_VAR: str = "E2E_PROOF_ARTIFACTS"

#: Default artifact root, relative to the repository root (pytest's cwd).
DEFAULT_ARTIFACTS_DIR: str = "test-results/proof"

#: Manifest filename inside the artifact root.
MANIFEST_NAME: str = "evidence.jsonl"

#: Placeholder recorded for a redacted secret.
_REDACTED: str = "[redacted]"

#: The manifest's url value for a page whose URL could not be read.
_URL_UNAVAILABLE: str = "<unavailable>"

#: Query/fragment parameter keys whose VALUES are secrets (invite/join codes,
#: reset tokens, API tokens).  Matched case-insensitively, as substrings of
#: the key.  The capture group keeps the key (and the ``=``) so only the
#: value is replaced, leaving every non-sensitive parameter byte-identical.
_SENSITIVE_PARAM_VALUE = re.compile(
    r"([?&#][^=&#]*(?:token|code|key|secret|sig|signature|password|otp|credential|invite)[^=&#]*=)[^&#]*",
    re.IGNORECASE,
)

#: A secret-shaped path segment: 16+ alphanumeric characters (invite codes
#: are 16 characters; tokens are longer).  Must also carry both a letter and
#: a digit, so pure-hex UUID fragments and purely alphabetic slugs survive.
_HIGH_ENTROPY_SEGMENT = re.compile(r"[A-Za-z0-9]{16,}")

#: Poll interval / grace / cap for the best-effort capture settle.
_SETTLE_POLL_S: float = 0.1
_SETTLE_GRACE_S: float = 0.3
_SETTLE_CAP_S: float = 3.0

#: JS: true when no visible dialog has an opacity < 1 anywhere in its
#: ancestor chain (MUI's Fade animates a wrapper, so walking up from the
#: role="dialog" element catches every mid-transition frame).
_DIALOGS_SETTLED_JS: str = """() => {
    const dialogs = document.querySelectorAll('[role="dialog"]');
    for (const dialog of dialogs) {
        const style = window.getComputedStyle(dialog);
        if (style.display === 'none' || style.visibility === 'hidden') continue;
        let node = dialog;
        while (node && node !== document.body) {
            const opacity = window.getComputedStyle(node).opacity;
            if (opacity !== '1' && opacity !== '') return false;
            node = node.parentElement;
        }
    }
    return true;
}"""

#: JS: any visible MUI CircularProgress spinner still on screen?
_SPINNER_VISIBLE_JS: str = """() => {
    const spinners = document.querySelectorAll("[role='progressbar']");
    for (const spinner of spinners) {
        if (spinner.getClientRects().length > 0) return true;
    }
    return false;
}"""

#: JS: hide every position:fixed <footer> for the duration of a full-page
#: capture (the DevFooter stitch artifact); tagged so restore finds exactly
#: the elements this call hid.
_HIDE_FIXED_FOOTERS_JS: str = """() => {
    document.querySelectorAll('footer').forEach((el) => {
        if (window.getComputedStyle(el).position === 'fixed') {
            el.setAttribute('data-proof-evidence-hidden', '1');
            el.style.visibility = 'hidden';
        }
    });
}"""

#: JS: undo :data:`_HIDE_FIXED_FOOTERS_JS`.
_RESTORE_FIXED_FOOTERS_JS: str = """() => {
    document.querySelectorAll('footer[data-proof-evidence-hidden]').forEach((el) => {
        el.style.visibility = '';
        el.removeAttribute('data-proof-evidence-hidden');
    });
}"""


def artifacts_dir() -> Path:
    """Return the artifact root, creating it on first use."""
    root = Path(os.environ.get(ARTIFACTS_ENV_VAR, DEFAULT_ARTIFACTS_DIR))
    root.mkdir(parents=True, exist_ok=True)
    return root


def _looks_like_secret_segment(segment: str) -> bool:
    """True when *segment* is secret-shaped (long, alphanumeric, mixed classes)."""
    if not _HIGH_ENTROPY_SEGMENT.fullmatch(segment):
        return False
    return any(char.isalpha() for char in segment) and any(char.isdigit() for char in segment)


def _redact_path_secrets(path: str) -> tuple[str, bool]:
    """Redact token-bearing path segments; returns ``(path, changed)``.

    The public-order routes carry their access secrets positionally —
    ``/o/:campaignId/:token`` (the offer token) and
    ``/r/:campaignId/:orderSuffix/:receiptToken`` (the receipt token) — and the
    clean-URL join routes carry their code positionally too
    (``/join/:code``, ``/accept-invite/:mode/:code``), so those positions are
    redacted by shape.  A high-entropy backstop covers secret-shaped segments
    of any other route (invite codes, unknown tokens).
    """
    segments = path.split("/")
    changed = False
    if len(segments) >= 4 and segments[1] == "o" and segments[3]:
        segments[3] = _REDACTED
        changed = True
    if len(segments) >= 5 and segments[1] == "r" and segments[4]:
        segments[4] = _REDACTED
        changed = True
    # The canonical join invite rides the path, not a query string:
    # /join/<code> and /accept-invite/<mode>/<code>.  Redact by position so a
    # short or letter-only code (which the high-entropy backstop would miss —
    # it demands both a letter and a digit) is still captured.
    if len(segments) >= 3 and segments[1] == "join" and segments[2]:
        segments[2] = _REDACTED
        changed = True
    if len(segments) >= 4 and segments[1] == "accept-invite" and segments[3]:
        segments[3] = _REDACTED
        changed = True
    for index, segment in enumerate(segments):
        if _looks_like_secret_segment(segment):
            segments[index] = _REDACTED
            changed = True
    return "/".join(segments), changed


def _redact_url(url: str) -> tuple[str, bool]:
    """Redact every secret class that can ride in a URL; returns ``(url, changed)``.

    Covers sensitive query/fragment parameter values (``?code=…``,
    ``#access_token=…``), the positional tokens of the public-order routes,
    the positional join codes (``/join/<code>``, ``/accept-invite/<mode>/<code>``),
    and high-entropy path segments.  Non-sensitive content is preserved
    byte-identically.
    """
    if not url or url == _URL_UNAVAILABLE:
        return url, False
    changed = False
    cleaned, substitutions = _SENSITIVE_PARAM_VALUE.subn(r"\1" + _REDACTED, url)
    changed = substitutions > 0
    try:
        split = urllib.parse.urlsplit(cleaned)
    except ValueError:  # not a parseable URL — the parameter pass already ran
        return cleaned, changed
    new_path, path_changed = _redact_path_secrets(split.path)
    if path_changed:
        cleaned = urllib.parse.urlunsplit(split._replace(path=new_path))
        changed = True
    return cleaned, changed


def _modal_open(page: Page) -> bool:
    """True when a ``role="dialog"`` is currently visible (modal capture rules)."""
    try:
        return page.locator("[role='dialog']").first.is_visible()
    except Exception:  # noqa: BLE001 — best-effort; a detached page captures as non-modal
        return False


def _wait_for_capture_settle(page: Page) -> None:
    """Best-effort: let spinners finish, dialogs finish fading, and paint settle.

    Never raises and never blocks longer than :data:`_SETTLE_CAP_S`: evidence
    capture must not fail or stall the test it documents.  Page-specific
    readiness (a seeded world rendered, a profile card present) stays the
    caller's job — the tests assert content before they capture.
    """
    try:
        deadline = datetime.datetime.now(datetime.timezone.utc).timestamp() + _SETTLE_CAP_S
        quiet_since: float | None = None
        while datetime.datetime.now(datetime.timezone.utc).timestamp() < deadline:
            busy = bool(page.evaluate(_SPINNER_VISIBLE_JS)) or not bool(page.evaluate(_DIALOGS_SETTLED_JS))
            now = datetime.datetime.now(datetime.timezone.utc).timestamp()
            if busy:
                quiet_since = None
            elif quiet_since is None:
                quiet_since = now
            elif now - quiet_since >= _SETTLE_GRACE_S:
                break
            page.wait_for_timeout(_SETTLE_POLL_S * 1000)
        # Two animation frames: the last opacity transition has painted.
        page.evaluate("() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
    except Exception:  # noqa: BLE001 — a detached/busy page captures as-is; settle is best-effort
        pass


def _run_best_effort_js(page: Page, script: str, what: str) -> None:
    """Run *script*, logging (never raising) a failure — hide/restore is cosmetic."""
    try:
        page.evaluate(script)
    except Exception as exc:  # noqa: BLE001 — evidence capture must never fail a test
        print(f"[proof-evidence] {what} failed: {exc}")


def _manifest_line(flow_id: str, label: str, path: Path, url: str, url_redacted: bool) -> str:
    entry = {
        "flow": flow_id,
        "label": label,
        "path": str(path),
        "url": url,
        "captured_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
    }
    if url_redacted:
        entry["url_redacted"] = True
    return json.dumps(entry, sort_keys=True)


def capture_evidence(page: Page, flow_id: str, label: str, *, full_page: bool = True) -> Path | None:
    """Screenshot *page* and record it in the evidence manifest.

    The capture settles first (spinners gone, dialogs fully opaque, paint
    landed), switches to the viewport when a modal dialog is open, and hides
    fixed ``<footer>`` elements for full-page shots so the dev footer cannot
    stitch across the content.  The recorded URL is secret-redacted (see the
    module docstring).

    Args:
        page: The page to capture.
        flow_id: Stable flow identifier from :mod:`tests.e2e.proof_registry`
            (e.g. ``FLOW-UNITS-01``); appears in the manifest and filename.
        label: Short human-readable label for this capture point.
        full_page: When True (default) capture the full scrollable page —
            unless a modal dialog is open, which always captures the viewport.

    Returns:
        The written screenshot path, or ``None`` when the capture failed (the
        failure is printed for the pytest log but never raised).
    """
    root = artifacts_dir()
    _wait_for_capture_settle(page)
    modal = _modal_open(page)
    capture_full_page = full_page and not modal

    safe_label = "".join(char if char.isalnum() or char in "-_" else "-" for char in label).strip("-")
    path = root / f"{flow_id}__{safe_label}.png"
    try:
        if capture_full_page:
            _run_best_effort_js(page, _HIDE_FIXED_FOOTERS_JS, "hide fixed footers")
        try:
            page.screenshot(path=str(path), full_page=capture_full_page)
        finally:
            if capture_full_page:
                _run_best_effort_js(page, _RESTORE_FIXED_FOOTERS_JS, "restore footers")
    except Exception as exc:  # noqa: BLE001 — evidence capture must never fail a test
        print(f"[proof-evidence] capture failed for {flow_id}/{label}: {exc}")
        return None
    try:
        url = page.url
    except Exception:  # noqa: BLE001 — a closed page still gets its file recorded
        url = _URL_UNAVAILABLE
    redacted_url, url_redacted = _redact_url(url)
    with (root / MANIFEST_NAME).open("a", encoding="utf-8") as handle:
        handle.write(_manifest_line(flow_id, label, path, redacted_url, url_redacted) + "\n")
    return path
