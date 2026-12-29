"""Static guard: Playwright's ``expect(...)`` never wraps a bool-returning helper.

``playwright.sync_api.expect()`` dispatches on Page / Locator / APIResponse and
raises ``ValueError: Unsupported type: <class 'bool'>`` for anything else.
Ephemeral proof run 52427338150 hit exactly this (FLOW-SS-11):
``test_active_event_slot_management`` wrapped the bool-returning
``has_slots_empty()`` in ``expect(...)``, and the line had been unreachable in
local runs — the old dev backend refused the test's first write, so the test
never reached the assertion. The ephemeral stack (backend deployed from the
branch) ran the whole ACTIVE lifecycle and failed there instead.

The guard scans every module under ``tests/e2e/``: the top-level argument of
every ``expect(...)`` call must not be a call to a method annotated as
returning ``bool`` (the annotation is authoritative — the page objects carry
them) nor a bool literal. Locator/Page/APIResponse-returning helpers and
legitimate keyword bools (``exact=True`` inside a locator chain) are
unaffected.
"""

from __future__ import annotations

import ast
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_E2E_ROOT = _REPO_ROOT / "tests" / "e2e"


def _collect_bool_method_names(root: Path) -> set[str]:
    """Collect method names annotated as returning ``bool`` anywhere under *root*.

    Covers every class at every nesting level (page objects carry small helper
    classes whose methods return bool just the same). ``ast.unparse`` keeps
    the annotation check tolerant of ``bool | None`` spellings.

    Args:
        root: The ``tests/e2e`` tree to scan.

    Returns:
        The set of method names whose return annotation mentions ``bool``.
    """
    names: set[str] = set()
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            if node.returns is not None and "bool" in ast.unparse(node.returns):
                names.add(node.name)
    return names


def _expect_violations(root: Path, bool_names: set[str]) -> list[str]:
    """Return one message per ``expect(...)`` call that cannot work at runtime.

    Args:
        root: The ``tests/e2e`` tree to scan.
        bool_names: Method names whose return annotation mentions ``bool``.

    Returns:
        ``"<relative path>:<line>: <reason>"`` for every violation, or an
        empty list when every ``expect`` argument is a Page/Locator/APIResponse
        shape.
    """
    violations: list[str] = []
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "expect"):
                continue
            for arg in node.args:
                # Only the TOP-LEVEL argument shape matters: a nested bool
                # literal (``exact=True`` inside a locator chain) is a
                # legitimate keyword, and a bool-returning call buried in a
                # chain would fail at runtime long before expect() saw it.
                relative = path.relative_to(_REPO_ROOT)
                if isinstance(arg, ast.Constant) and isinstance(arg.value, bool):
                    violations.append(
                        f"{relative}:{arg.lineno}: expect() wraps a bool literal — "
                        "it accepts only Page/Locator/APIResponse"
                    )
                elif isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute) and arg.func.attr in bool_names:
                    violations.append(
                        f"{relative}:{arg.lineno}: expect() wraps bool-returning helper "
                        f"'{arg.func.attr}()' — assert on a Locator instead "
                        "(ValueError: Unsupported type at runtime)"
                    )
    return violations


def test_e2e_expect_never_wraps_a_bool() -> None:
    """No ``expect(...)`` under ``tests/e2e`` may receive a bool (static scan)."""
    bool_names = _collect_bool_method_names(_E2E_ROOT)
    # Sanity: the scan must see the annotated helpers it guards against —
    # an empty set would mean the page-object annotations drifted away and
    # the guard would pass vacuously.
    assert "has_slots_empty" in bool_names, (
        "has_slots_empty() lost its '-> bool' annotation — the guard would "
        "pass vacuously; keep the annotation or update the guard"
    )
    violations = _expect_violations(_E2E_ROOT, bool_names)
    assert violations == [], "expect() calls that raise ValueError at runtime:\n" + "\n".join(violations)
