"""Every Show & Sell event test id the page object names must exist in the shipped UI.

``tests/e2e/pages/show_sell_event_page.py`` drives the Stage 6 golden path through the event screens.
Its selectors are the only thing tying a 40-minute acceptance run to what the frontend actually renders,
so a rename in ``frontend/src`` has to fail here — cheaply, offline, on every push — rather than at step
seven of the journey with the run's rows already written to dev.

The rule is one-directional on purpose: an id the page object does not use may exist, and an id the page
object uses must.
"""

from __future__ import annotations

import pathlib
import re

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
PAGE_OBJECT = REPO_ROOT / "tests" / "e2e" / "pages" / "show_sell_event_page.py"
FRONTEND_SOURCES = [
    REPO_ROOT / "frontend" / "src" / "pages" / "ShowSellEventListPage.tsx",
    REPO_ROOT / "frontend" / "src" / "pages" / "ShowSellEventDetailPage.tsx",
    *sorted((REPO_ROOT / "frontend" / "src" / "components" / "showSell").glob("*.tsx")),
]

# ``get_by_test_id("literal")`` and ``get_by_test_id(f"prefix{...}")``.
_STATIC_CALL = re.compile(r'get_by_test_id\(\s*"([^"{}]+)"')
_TEMPLATE_CALL = re.compile(r'get_by_test_id\(\s*f"([^"{$]+)\{')
# ``locator("[data-testid^='prefix-']")`` — a dynamic family read as a group.
_PREFIX_SELECTOR = re.compile(r"\[data-testid\^='([^']+)'\]")


def _frontend_text() -> str:
    """The shipped Show & Sell event sources concatenated."""
    missing = [str(path) for path in FRONTEND_SOURCES if not path.is_file()]
    assert not missing, f"the event sources moved: {missing}"
    return "\n".join(path.read_text(encoding="utf-8") for path in FRONTEND_SOURCES)


def _page_object_text() -> str:
    return PAGE_OBJECT.read_text(encoding="utf-8")


def _static_ids() -> set[str]:
    return set(_STATIC_CALL.findall(_page_object_text()))


def _dynamic_prefixes() -> set[str]:
    prefixes = set(_TEMPLATE_CALL.findall(_page_object_text()))
    prefixes |= set(_PREFIX_SELECTOR.findall(_page_object_text()))
    return prefixes


def test_the_page_object_names_ids_at_all() -> None:
    """A page object that stopped selecting anything would pass every other check here."""
    assert len(_static_ids()) >= 20, "the event page object stopped naming test ids"
    assert len(_dynamic_prefixes()) >= 8, "the event page object stopped naming dynamic id families"


def test_every_static_id_is_rendered_by_the_shipped_ui() -> None:
    """Each literal test id appears as ``data-testid`` or an ``inputProps`` test id in ``frontend/src``."""
    sources = _frontend_text()
    unrendered = sorted(
        test_id
        for test_id in _static_ids()
        if f'data-testid="{test_id}"' not in sources and f"'data-testid': '{test_id}'" not in sources
    )
    assert not unrendered, f"the page object selects ids the UI does not render: {unrendered}"


def test_every_dynamic_family_is_rendered_by_the_shipped_ui() -> None:
    """Each ``prefix`` resolves inside a template test id in ``frontend/src``."""
    sources = _frontend_text()
    unrendered = sorted(prefix for prefix in _dynamic_prefixes() if prefix not in sources)
    assert not unrendered, f"the page object selects id families the UI does not render: {unrendered}"


def test_the_guard_reads_the_real_event_sources_and_not_a_fixture() -> None:
    """The check is only worth having if it reads the files the app builds from."""
    sources = _frontend_text()
    for marker in ('data-testid="finalize-event"', 'data-testid="reopen-request"'):
        assert marker in sources, f"the event sources no longer carry {marker}"
