"""Session-scoped Playwright storage-state caching for authenticated fixtures.

Re-running the full login flow (navigate, fill the form, answer the TOTP
challenge, wait for the redirect) before every test that uses an authenticated
role fixture costs more than the test itself. Instead, each role's browser
storage state — cookies plus localStorage/sessionStorage — is captured once
per pytest session and replayed into a fresh context, which restores the
session in a fraction of the time.

Self-healing
------------
A cached session can go stale mid-suite (token expiry, a password change, an
admin-side revocation). Every context handed out here first hard-loads a
protected route: the app's ``ProtectedRoute`` bounces unauthenticated visitors
from ``/scouts`` to ``/login``, so a bounce means the cached state is dead.
The stale context is then closed, the role re-logs-in through the same login
helper, and the fresh state is replayed into a second context — an expired
token costs one re-login, not a red test.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from playwright.sync_api import Browser, BrowserContext, Page, ViewportSize

from tests.e2e.pages.base_page import BasePage

#: A role login driver: receives a fresh page and completes a full sign-in
#: (form, optional MFA challenge, redirect wait) on it.
LoginFn = Callable[[Page], None]

#: The protected route every authenticated context probes before use. The app
#: bounces unauthenticated visitors away from it (``ProtectedRoute`` ->
#: ``/login``), which is what makes staleness detectable.
_PROBE_PATH: str = "/scouts"

#: Upper bound for the SPA's auth check to settle during the probe. The bounce
#: to ``/login`` fires as soon as ``fetchAuthSession`` resolves, well inside
#: this window; a valid session simply stays on the probe route for the whole
#: wait.
_SETTLE_TIMEOUT_MS: int = 10_000


class RoleAuthCache:
    """Per-role Playwright storage-state snapshots for one pytest session.

    Holds one ``storage_state`` dict per role (``owner``, ``contributor``,
    ``readonly``): captured on first use, replayed into every later context,
    and replaced wholesale when a stale session forces a re-login. In-memory
    only — the cache dies with the pytest session, so an interrupted run can
    never leave a snapshot behind for the next one.
    """

    def __init__(self) -> None:
        self._states: dict[str, dict[str, Any]] = {}

    def get(self, role: str) -> dict[str, Any] | None:
        """Return the cached storage state for *role*, or ``None`` if uncached."""
        return self._states.get(role)

    def put(self, role: str, state: dict[str, Any]) -> None:
        """Cache *state* for *role*, replacing any earlier snapshot."""
        self._states[role] = state


def capture_storage_state(browser: Browser, login_fn: LoginFn, base_url: str) -> dict[str, Any]:
    """Sign in once through *login_fn* and return the resulting storage state.

    Opens a throwaway context, runs the full login flow on it, and returns
    ``context.storage_state()`` before closing the context. Later contexts
    replay the dict to skip the login flow entirely.
    """
    context: BrowserContext = browser.new_context(ignore_https_errors=True)
    try:
        page: Page = context.new_page()
        login_fn(page)
        return context.storage_state()
    finally:
        context.close()


def _probe_session(page: Page, base_url: str) -> None:
    """Hard-load the probe route and wait for the SPA's auth check to settle.

    ``wait_for_loading`` blocks until the MUI spinners settle, which is the
    window in which ``ProtectedRoute`` resolves the session: a valid session
    keeps rendering the dashboard, an invalid one bounces to ``/login``.
    """
    page.goto(f"{base_url.rstrip('/')}{_PROBE_PATH}")
    BasePage(page).wait_for_loading(timeout=_SETTLE_TIMEOUT_MS)


def _is_login_redirect(page: Page) -> bool:
    """True when the probe navigation bounced the visitor to the login route."""
    return "/login" in page.url


def open_authenticated_context(
    browser: Browser,
    cache: RoleAuthCache,
    role: str,
    login_fn: LoginFn,
    base_url: str,
    viewport: ViewportSize | None = None,
) -> tuple[BrowserContext, Page]:
    """Open a browser context already authenticated as *role*.

    Replays the cached storage state for *role* — captured through *login_fn*
    on first use — into a fresh context, then probes a protected route to
    prove the session is still alive. A bounce to ``/login`` means the cached
    state went stale: the stale context is closed, the role re-logs-in, and
    the fresh state is replayed into a second context, so expired tokens
    self-heal instead of failing the test that used them.

    The caller owns the returned context and must close it when done.
    """
    context_kwargs: dict[str, Any] = {"ignore_https_errors": True}
    if viewport is not None:
        context_kwargs["viewport"] = viewport

    state = cache.get(role)
    if state is None:
        state = capture_storage_state(browser, login_fn, base_url)
        cache.put(role, state)

    context: BrowserContext = browser.new_context(storage_state=state, **context_kwargs)
    try:
        page: Page = context.new_page()
        _probe_session(page, base_url)
        if _is_login_redirect(page):
            # The cached session is stale: re-login and replay the fresh state.
            context.close()
            state = capture_storage_state(browser, login_fn, base_url)
            cache.put(role, state)
            context = browser.new_context(storage_state=state, **context_kwargs)
            page = context.new_page()
            _probe_session(page, base_url)
        return context, page
    except Exception:  # noqa: BLE001
        # Only close a context that is still open: the heal path closes the
        # stale one before re-capturing, and a login failure during re-capture
        # must not double-close it.
        if not context.is_closed():
            context.close()
        raise
