"""Backend test files are named after domain contracts, never delivery stages.

The 2026-12-22 Show & Sell review (MAINT-13) found backend unit and E2E files
named after internal delivery stages (``test_stage2_*``, ``show_sell_stage6_*``).
Delivery-stage names leak the project's internal build order into the tree and
make the suite hard to navigate by domain. This guard keeps the naming clean: a
delivery-stage token in any backend test filename fails, so the convention
cannot regress.

It fails on a tree that still carries stage-named test files and passes once
every one is renamed to its domain contract.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TESTS_DIR = REPO_ROOT / "tests"
SCOPED_DIRS = ("unit", "e2e", "integration")

# A delivery-stage token: "stage" followed by a digit, bounded by a separator or
# the end of the name. ``test_stage2_authorization_matrix.py`` and
# ``show_sell_stage6_security.py`` match; domain names such as
# ``test_inventory_authorization_matrix.py`` or ``show_sell_security.py`` do not.
DELIVERY_STAGE_NAME_RE = re.compile(r"(?:^|_)stage\d+(?:_|\.|$)")


def _backend_test_files() -> list[Path]:
    """Every backend test module under tests/, excluding caches."""
    files: list[Path] = []
    for scoped in SCOPED_DIRS:
        base = TESTS_DIR / scoped
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            files.append(path)
    return files


def test_backend_test_files_carry_no_delivery_stage_names() -> None:
    offenders = sorted(
        str(path.relative_to(REPO_ROOT)) for path in _backend_test_files() if DELIVERY_STAGE_NAME_RE.search(path.name)
    )
    assert offenders == [], (
        f"Backend test files must be named after domain contracts, not delivery stages. Rename these: {offenders}"
    )
