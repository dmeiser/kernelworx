/* cspell:ignore appbar retarget */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as amplifyAuth from 'aws-amplify/auth';
import * as amplifyUtils from 'aws-amplify/utils';
import htmx from 'htmx.org';
import {
  authenticatedFetch,
  awaitPendingTargetRetry,
  buildErrorPrefix,
  bumpShellCacheVersion,
  clearAuthShellState,
  clearCachedToken,
  extractErrorMessage,
  GENERIC_ERROR_TOAST,
  getAuthEpoch,
  getShellCacheVersion,
  installAuthHubListener,
  installHtmxBridge,
  isAuthApiPath,
  isMfaRequiredResponse,
  isRetryRequest,
  isStaleAuthXhr,
  MAIN_CONTENT_ID,
  openMfaDialog,
  PUBLIC_BUSY_BODY,
  PUBLIC_BUSY_TITLE,
  PUBLIC_UNAVAILABLE_BODY,
  PUBLIC_UNAVAILABLE_TITLE,
  redirectToLogin,
  refreshIdToken,
  refreshShellFrame,
  renderInlineError,
  renderMfaRequiredState,
  resolveAuthApiUrl,
  resolveSelectorElement,
  scrollActiveTabIntoView,
  SHELL_FRAME_ID,
  wipeMfaDialogs,
} from './htmxBridge';
import * as router from './router';

vi.mock('aws-amplify/auth', () => ({
  fetchAuthSession: vi.fn(),
}));

vi.mock('aws-amplify/utils', () => ({
  Hub: { listen: vi.fn().mockReturnValue(() => {}) },
}));

vi.mock('./router', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./router')>();
  return {
    ...actual,
    navigate: vi.fn(),
    consumeTargetRenderSeq: vi.fn(),
    seedTargetRenderSeq: vi.fn(),
    getCurrentRenderSeq: vi.fn(() => 0),
  };
});

vi.mock('htmx.org', () => ({
  default: {
    ajax: vi.fn().mockResolvedValue(undefined),
    process: vi.fn(),
    config: {},
  },
}));

describe('shell/htmxBridge', () => {
  let disposeBridge: (() => void) | null = null;

  const mountBridge = () => {
    disposeBridge?.();
    disposeBridge = installHtmxBridge();
    return disposeBridge;
  };

  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    window.history.replaceState({}, '', '/home');
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue({
      tokens: { idToken: { toString: () => 'id-token-1' } },
    } as never);
  });

  afterEach(async () => {
    disposeBridge?.();
    disposeBridge = null;
    clearCachedToken();
    document.body.innerHTML = '';
    sessionStorage.clear();
    await Promise.resolve();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('tracks shell cache version increments', () => {
    const start = getShellCacheVersion();
    expect(bumpShellCacheVersion()).toBe(start + 1);
    expect(getShellCacheVersion()).toBe(start + 1);
  });

  it('identifies same-origin auth API paths and excludes public, non-API, and cross-origin paths', () => {
    expect(isAuthApiPath('/api/ui/account/home')).toBe(true);
    expect(isAuthApiPath('/api/v1/profiles')).toBe(true);
    expect(isAuthApiPath(`${window.location.origin}/api/v1/profiles`)).toBe(true);
    expect(isAuthApiPath('https://evil.example/api/ui/account/home')).toBe(false);
    expect(isAuthApiPath('/api/public/offers/c/t')).toBe(false);
    expect(isAuthApiPath('/home')).toBe(false);
    expect(isAuthApiPath('')).toBe(false);
    expect(isAuthApiPath('http://[invalid')).toBe(false);
    expect(isAuthApiPath(null)).toBe(false);
    expect(isAuthApiPath(123)).toBe(false);
    expect(isAuthApiPath('//evil.example/api/v1/profiles')).toBe(false);
    expect(isAuthApiPath('/api/v1/bad\\path')).toBe(false);
    expect(isAuthApiPath('api/v1/profiles')).toBe(false);
    expect(isAuthApiPath(`http://user:pass@${window.location.host}/api/v1/profiles`)).toBe(false);
    expect(isAuthApiPath('/api/ui/../../home')).toBe(false);
    expect(resolveAuthApiUrl('/api/v1/profiles')?.href).toBe(`${window.location.origin}/api/v1/profiles`);
    expect(resolveAuthApiUrl('/api/ui/../v1/profiles')?.href).toBe(`${window.location.origin}/api/v1/profiles`);
  });

  it('refreshes id token, ignores stale refreshes after clearCachedToken, and handles failures gracefully', async () => {
    expect(await refreshIdToken()).toBe('id-token-1');
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValueOnce({ tokens: {} } as never);
    expect(await refreshIdToken(true)).toBeNull();
    vi.mocked(amplifyAuth.fetchAuthSession).mockRejectedValueOnce(new Error('offline'));
    expect(await refreshIdToken(true)).toBeNull();

    let resolveLate!: (value: unknown) => void;
    vi.mocked(amplifyAuth.fetchAuthSession).mockReturnValueOnce(
      new Promise((resolve) => {
        resolveLate = resolve;
      }) as never,
    );
    const inFlight = refreshIdToken(true);
    clearCachedToken();
    resolveLate({ tokens: { idToken: { toString: () => 'stale-token' } } });
    expect(await inFlight).toBeNull();

    let rejectLate!: (err: Error) => void;
    vi.mocked(amplifyAuth.fetchAuthSession).mockReturnValueOnce(
      new Promise((_resolve, reject) => {
        rejectLate = reject;
      }) as never,
    );
    const lateErr = refreshIdToken(true);
    clearCachedToken();
    rejectLate(new Error('stale fail'));
    expect(await lateErr).toBeNull();

    mountBridge();
    const detail = { path: '/api/ui/account/home', headers: {} as Record<string, string> };
    document.body.dispatchEvent(new CustomEvent('htmx:configRequest', { detail }));
    expect(detail.headers.Authorization).toBeUndefined();
  });

  it('maps route paths to frozen baseline error prefixes', () => {
    expect(buildErrorPrefix('/scouts/p1/campaigns/c1/orders')).toBe('Failed to load orders');
    expect(buildErrorPrefix('/scouts/p1/campaigns/c1/summary')).toBe('Failed to load summary');
    expect(buildErrorPrefix('/scouts/p1/campaigns')).toBe('Failed to load campaigns');
    expect(buildErrorPrefix('/scouts')).toBe('Failed to load profiles');
    expect(buildErrorPrefix('/catalogs/cat-1/preview')).toBe('Error loading catalog');
    expect(buildErrorPrefix('/catalogs')).toBe('Failed to load catalogs');
    expect(buildErrorPrefix('/payment-methods')).toBe('Failed to load payment methods');
    expect(buildErrorPrefix('/account/settings')).toBe('Failed to load account information');
    expect(buildErrorPrefix('/admin/user-data/acc-1')).toBe('Error loading profiles');
    expect(buildErrorPrefix('/home')).toBe('Failed to load');
  });

  it('extracts JSON error messages with status fallback', () => {
    expect(extractErrorMessage(JSON.stringify({ message: 'Boom' }), 500)).toBe('Boom');
    expect(extractErrorMessage(JSON.stringify({ error: 'Down' }), 503)).toBe('Down');
    expect(extractErrorMessage('plain text', 502)).toBe('Request failed (502)');
  });

  it('detects MFA required responses via HX-Trigger or body', () => {
    const mkXhr = (status: number, body: string, trigger = '') => ({
      status,
      responseText: body,
      getResponseHeader: (name: string) => (name === 'HX-Trigger' ? trigger : null),
    });
    expect(isMfaRequiredResponse(mkXhr(400, 'MFA_REQUIRED'))).toBe(false);
    expect(isMfaRequiredResponse(mkXhr(403, '', 'kw:mfa-required'))).toBe(true);
    expect(isMfaRequiredResponse(mkXhr(403, '{"code":"MFA_REQUIRED"}'))).toBe(true);
    expect(isMfaRequiredResponse(mkXhr(403, 'forbidden'))).toBe(false);
  });

  it('renders MFA required state and opens dialog when button clicked', () => {
    const target = document.createElement('div');
    const dialog = document.createElement('kw-mfa-dialog') as HTMLElement & { open: () => void };
    dialog.open = vi.fn();
    document.body.append(target, dialog);

    renderMfaRequiredState(target);
    expect(target.querySelector('[data-testid="mfa-setup-required-state"]')).not.toBeNull();
    (target.querySelector('button') as HTMLButtonElement).click();
    expect(dialog.open).toHaveBeenCalledTimes(1);
  });

  it('creates kw-mfa-dialog if missing, skips reopen when open, and wipes dialogs', () => {
    openMfaDialog();
    const mfa = document.querySelector('kw-mfa-dialog') as HTMLElement & {
      open?: () => void;
      close?: () => void;
      wipeSensitiveContent?: () => void;
    };
    expect(mfa).not.toBeNull();
    const openSpy = vi.fn();
    mfa.open = openSpy;
    const inner = document.createElement('dialog');
    inner.setAttribute('open', '');
    mfa.appendChild(inner);
    openMfaDialog();
    expect(openSpy).not.toHaveBeenCalled();

    const wipeSpy = vi.fn();
    const closeSpy = vi.fn();
    mfa.wipeSensitiveContent = wipeSpy;
    mfa.close = closeSpy;
    wipeMfaDialogs();
    expect(wipeSpy).toHaveBeenCalledTimes(1);
    expect(closeSpy).toHaveBeenCalledTimes(1);
    expect(document.querySelector('kw-mfa-dialog')).toBeNull();
  });

  it('clears cached id token so configRequest omits Authorization', async () => {
    mountBridge();
    await refreshIdToken();
    clearCachedToken();
    const detail = { path: '/api/ui/account/home', headers: {} as Record<string, string> };
    document.body.dispatchEvent(new CustomEvent('htmx:configRequest', { detail }));
    expect(detail.headers.Authorization).toBeUndefined();
  });

  it('renders inline error callout and shows generic error toast', () => {
    const target = document.createElement('div');
    renderInlineError(target, 500, JSON.stringify({ message: 'DB down' }), '/scouts');
    expect(target.querySelector('.kw-container')).toBeNull();
    expect(target.querySelector('[role="alert"]')!.textContent).toBe('Failed to load profiles: DB down');
    expect(target.textContent).toContain('My Scouts');
    expect(target.textContent).toContain('No Scouts Yet');
    expect(document.body.textContent).toContain(GENERIC_ERROR_TOAST);

    const campaignsTarget = document.createElement('div');
    renderInlineError(campaignsTarget, 500, JSON.stringify({ message: 'Timeout' }), '/scouts/p-1/campaigns');
    expect(campaignsTarget.querySelector('.kw-container')).toBeNull();
    expect(campaignsTarget.querySelector('[role="alert"]')!.textContent).toBe('Failed to load campaigns: Timeout');
    expect(campaignsTarget.textContent).toContain('No Sales Campaigns Yet');
    expect(campaignsTarget.querySelector('nav.kw-breadcrumbs')).not.toBeNull();

    const campaignsPanel = document.createElement('div');
    campaignsPanel.id = 'kw-profile-campaigns-panel';
    renderInlineError(campaignsPanel, 500, JSON.stringify({ message: 'Timeout' }), '/scouts/p-1/campaigns');
    expect(campaignsPanel.querySelector('[role="alert"]')!.textContent).toBe('Failed to load campaigns: Timeout');
    expect(campaignsPanel.textContent).toContain('No Sales Campaigns Yet');
    expect(campaignsPanel.querySelector('nav.kw-breadcrumbs')).toBeNull();

    const adminPanel = document.createElement('div');
    adminPanel.id = 'kw-user-data-tab-panel';
    renderInlineError(adminPanel, 500, JSON.stringify({ message: 'Boom' }), '/admin/user-data/acc-1');
    expect(adminPanel.querySelector('h6')?.textContent).toBe('Seller Profiles');
    expect(adminPanel.querySelector('[role="alert"]')?.textContent).toBe('Error loading profiles: Boom');

    const manageTarget = document.createElement('div');
    renderInlineError(manageTarget, 500, JSON.stringify({ message: 'Boom' }), '/scouts/prof-1/manage');
    expect(manageTarget.querySelector('[role="alert"]')?.textContent).toBe('Profile not found');
  });

  it('renders access-denied alert for 403/404 on /scouts/{id}/campaigns and keeps fallback on 500', () => {
    for (const status of [403, 404]) {
      const deniedTarget = document.createElement('div');
      renderInlineError(
        deniedTarget,
        status,
        JSON.stringify({ message: 'Not found' }),
        '/scouts/PROFILE%231/campaigns',
      );
      expect(deniedTarget.querySelector('[role="alert"]')!.textContent).toBe(
        "Profile not found or you don't have access to this profile.",
      );
    }

    const campaignsErrTarget = document.createElement('div');
    renderInlineError(campaignsErrTarget, 500, JSON.stringify({ message: 'Boom' }), '/scouts/PROFILE%231/campaigns');
    expect(campaignsErrTarget.querySelector('[role="alert"]')!.textContent).toBe('Failed to load campaigns: Boom');
  });

  it('renders admin catalogs tab error inside panel without firing a toast', () => {
    const adminCatalogsPanel = document.createElement('div');
    adminCatalogsPanel.id = 'kw-admin-tab-panel';
    renderInlineError(adminCatalogsPanel, 500, JSON.stringify({ message: 'Catalog boom' }), '/admin');
    expect(adminCatalogsPanel.querySelector('section.kw-stack')).not.toBeNull();
    expect(adminCatalogsPanel.querySelector('h6')?.textContent).toBe('Shared Product Catalogs');
    expect(adminCatalogsPanel.textContent).toContain('Manage admin-created product catalogs shared with all users.');
    expect(adminCatalogsPanel.querySelector('[role="alert"]')?.textContent).toBe('Failed to load: Catalog boom');
    expect(document.body.textContent).not.toContain(GENERIC_ERROR_TOAST);
  });

  it('renders public buyer unavailable alert on /o/ and retryable receipt error on /r/ without toast', () => {
    const target = document.createElement('div');
    document.body.appendChild(target);
    renderInlineError(target, 404, 'Not Found', '/o/camp-1/tok-1');
    const alert = target.querySelector('[role="alert"]');
    expect(alert).not.toBeNull();
    expect(alert?.querySelector('h6')?.textContent).toBe(PUBLIC_UNAVAILABLE_TITLE);
    expect(alert?.textContent).toContain(PUBLIC_UNAVAILABLE_BODY);
    expect(document.body.textContent).not.toContain(GENERIC_ERROR_TOAST);

    const reloadSpy = vi.fn();
    vi.stubGlobal('location', { ...window.location, reload: reloadSpy });
    document.body.innerHTML = '';
    const receiptTarget = document.createElement('div');
    document.body.appendChild(receiptTarget);
    renderInlineError(receiptTarget, 500, 'Boom', '/r/camp-1/ord-1/rcpt-1');
    expect(receiptTarget.querySelector('[data-testid="receipt-load-error"]')).not.toBeNull();
    expect(receiptTarget.querySelector('h4')?.textContent).toBe('We could not load your receipt');
    (receiptTarget.querySelector('[data-testid="receipt-retry"]') as HTMLButtonElement).click();
    expect(reloadSpy).toHaveBeenCalledTimes(1);
    expect(document.body.textContent).not.toContain(GENERIC_ERROR_TOAST);
  });

  it('handles htmx configRequest, beforeSwap HTML statuses, responseError, and custom events', async () => {
    mountBridge();
    await refreshIdToken();

    const origBody = document.body;
    const htmlHeader = (name: string) => (name === 'Content-Type' ? 'text/html; charset=utf-8' : null);

    const authDetail = { path: '/api/ui/account/home', headers: {} as Record<string, string> };
    origBody.dispatchEvent(new CustomEvent('htmx:configRequest', { detail: authDetail }));
    expect(authDetail.headers.Authorization).toBe('Bearer id-token-1');
    expect(authDetail.headers['X-Requested-With']).toBe('fetch');

    const crossOriginDetail = {
      path: 'https://evil.example/api/ui/account/home',
      headers: {} as Record<string, string>,
    };
    origBody.dispatchEvent(new CustomEvent('htmx:configRequest', { detail: crossOriginDetail }));
    expect(crossOriginDetail.headers.Authorization).toBeUndefined();

    const pubDetail = { path: '/api/public/offers/c/t', headers: {} as Record<string, string> };
    origBody.dispatchEvent(new CustomEvent('htmx:configRequest', { detail: pubDetail }));
    expect(pubDetail.headers.Authorization).toBeUndefined();

    const swap422 = { xhr: { status: 422, getResponseHeader: htmlHeader }, shouldSwap: false, isError: true };
    origBody.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: swap422 }));
    expect(swap422.shouldSwap).toBe(true);
    expect(swap422.isError).toBe(false);

    const swap422Json = {
      xhr: { status: 422, getResponseHeader: () => 'application/json' },
      shouldSwap: false,
      isError: true,
    };
    origBody.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: swap422Json }));
    expect(swap422Json.shouldSwap).toBe(false);

    window.history.replaceState({}, '', '/o/camp-1/tok-1');
    const swapPublic404 = { xhr: { status: 404, getResponseHeader: htmlHeader }, shouldSwap: false, isError: true };
    origBody.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: swapPublic404 }));
    expect(swapPublic404.shouldSwap).toBe(true);
    expect(swapPublic404.isError).toBe(false);
    window.history.replaceState({}, '', '/home');

    const swapTarget = document.createElement('div');
    const swap500 = {
      xhr: { status: 500, responseText: JSON.stringify({ message: 'Server boom' }), getResponseHeader: htmlHeader },
      target: swapTarget,
      requestConfig: { verb: 'get' },
      shouldSwap: true,
      isError: true,
    };
    origBody.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: swap500 }));
    expect(swap500.shouldSwap).toBe(false);
    expect(swap500.isError).toBe(false);
    expect(swapTarget.textContent).toContain('Failed to load: Server boom');

    const postTarget = document.createElement('div');
    postTarget.textContent = 'Keep content';
    const swapPost500 = {
      xhr: { status: 500, responseText: 'boom', getResponseHeader: () => 'text/plain' },
      target: postTarget,
      requestConfig: { verb: 'post' },
      shouldSwap: true,
      isError: true,
    };
    origBody.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: swapPost500 }));
    expect(swapPost500.shouldSwap).toBe(false);
    expect(swapPost500.isError).toBe(true);
    expect(postTarget.textContent).toBe('Keep content');

    const target = document.createElement('div');
    target.id = MAIN_CONTENT_ID;
    origBody.appendChild(target);

    origBody.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: { status: 500, responseText: JSON.stringify({ message: 'Oops' }), getResponseHeader: () => '' },
          target,
          requestConfig: { verb: 'get', path: '/api/ui/account/home', headers: {} },
        },
      }),
    );
    expect(target.textContent).toContain('Failed to load: Oops');

    window.history.replaceState({}, '', '/admin');
    origBody.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: { status: 403, responseText: 'MFA_REQUIRED', getResponseHeader: () => 'kw:mfa-required' },
          target,
          requestConfig: { verb: 'get', path: '/api/ui/admin/shell', headers: {} },
        },
      }),
    );
    origBody.dispatchEvent(new CustomEvent('kw:mfa-required'));
    expect(target.querySelector('[data-testid="mfa-setup-required-state"]')).not.toBeNull();
    expect(document.querySelector('kw-mfa-dialog')).toBeNull();

    await Promise.resolve();
    window.history.replaceState({}, '', '/home');
    origBody.dispatchEvent(new CustomEvent('kw:mfa-required'));
    expect(document.querySelector('kw-mfa-dialog')).not.toBeNull();

    const frame = document.createElement('div');
    frame.id = SHELL_FRAME_ID;
    origBody.appendChild(frame);
    const fetchMock = vi
      .fn()
      .mockResolvedValue(
        new Response(`<header class="kw-appbar"></header><main id="${MAIN_CONTENT_ID}"></main>`, { status: 200 }),
      );
    vi.stubGlobal('fetch', fetchMock);
    origBody.dispatchEvent(new CustomEvent('kw:shell-refresh'));
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
  });

  it('retries 401 once via htmxBridge on auth paths only and ignores missing shell frame', async () => {
    mountBridge();
    const target = document.createElement('div');
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValueOnce({
      tokens: { idToken: { toString: () => 'fresh-token' } },
    } as never);
    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: { status: 401, responseText: '', getResponseHeader: () => '' },
          target,
          requestConfig: { verb: 'get', path: '/api/ui/profiles', headers: {} },
        },
      }),
    );
    await vi.waitFor(() => {
      expect(htmx.ajax).toHaveBeenCalledWith(
        'get',
        '/api/ui/profiles',
        expect.objectContaining({
          headers: expect.objectContaining({ Authorization: 'Bearer fresh-token', 'X-KW-Retry': '1' }),
        }),
      );
    });

    vi.mocked(htmx.ajax).mockClear();
    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: { status: 401, responseText: JSON.stringify({ message: 'No auth' }), getResponseHeader: () => '' },
          target,
          requestConfig: { verb: 'get', path: 'https://evil.example/api/ui/profiles', headers: {} },
        },
      }),
    );
    await Promise.resolve();
    expect(htmx.ajax).not.toHaveBeenCalled();
    expect(target.textContent).toContain('No auth');
    await refreshShellFrame();
  });

  it('authenticatedFetch refuses cross-origin/non-API URLs, attaches headers, and retries once on 401', async () => {
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue({
      tokens: { idToken: { toString: () => 'tok-2' } },
    } as never);
    await refreshIdToken(true);
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response(null, { status: 401 }))
      .mockResolvedValueOnce(new Response('ok', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);

    await expect(authenticatedFetch('https://evil.example/api/v1/profiles')).rejects.toThrow('disallowed URL');
    await expect(authenticatedFetch('/public/page')).rejects.toThrow('disallowed URL');
    expect(fetchMock).not.toHaveBeenCalled();

    const res = await authenticatedFetch('/api/v1/profiles');
    expect(res.status).toBe(200);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[0]?.[0]).toBe(`${window.location.origin}/api/v1/profiles`);
    expect(fetchMock.mock.calls[1]?.[0]).toBe(`${window.location.origin}/api/v1/profiles`);
    const firstHeaders = fetchMock.mock.calls[0]?.[1]?.headers as Headers;
    expect(firstHeaders.get('Authorization')).toBe('Bearer tok-2');
    expect(firstHeaders.get('X-Requested-With')).toBe('fetch');
  });

  it('authenticatedFetch returns non-401 immediately', async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(new Response('ok', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    const res = await authenticatedFetch('/api/v1/profiles');
    expect(res.status).toBe(200);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('navigates via SPA router on repeated 401 or failed token refresh and clears shell state', async () => {
    window.history.replaceState({}, '', '/scouts?tab=1');
    const frame = document.createElement('div');
    frame.id = SHELL_FRAME_ID;
    document.body.appendChild(frame);
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 401 }));
    vi.stubGlobal('fetch', fetchMock);
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValue({ tokens: {} } as never);

    await authenticatedFetch('/api/v1/profiles');
    expect(router.navigate).toHaveBeenCalledWith(`/login?redirect=${encodeURIComponent('/scouts?tab=1')}`, true);
    expect(document.getElementById(SHELL_FRAME_ID)).toBeNull();

    vi.mocked(router.navigate).mockClear();
    mountBridge();
    const target = document.createElement('div');
    document.body.appendChild(target);
    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: { status: 401, responseText: '', getResponseHeader: () => '' },
          target,
          requestConfig: { verb: 'get', path: '/api/ui/profiles', headers: { 'X-KW-Retry': '1' } },
        },
      }),
    );
    expect(router.navigate).toHaveBeenCalledWith(`/login?redirect=${encodeURIComponent('/scouts?tab=1')}`, true);

    vi.mocked(router.navigate).mockClear();
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValueOnce({ tokens: {} } as never);
    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: { status: 401, responseText: '', getResponseHeader: () => '' },
          target,
          requestConfig: { verb: 'get', path: '/api/ui/profiles', headers: {} },
        },
      }),
    );
    await vi.waitFor(() => expect(router.navigate).toHaveBeenCalled());

    vi.mocked(router.navigate).mockClear();
    redirectToLogin('/login?redirect=/home');
    expect(router.navigate).toHaveBeenCalledWith('/login?redirect=/home', true);

    vi.mocked(router.navigate).mockClear();
    window.history.replaceState({}, '', '/login?redirect=/scouts');
    redirectToLogin();
    expect(router.navigate).not.toHaveBeenCalled();
  });

  it('handles GET 404 inline error, missing main content, and redirectToLogin default', async () => {
    redirectToLogin('/catalogs');
    expect(router.navigate).toHaveBeenCalledWith(`/login?redirect=${encodeURIComponent('/catalogs')}`, true);

    mountBridge();
    document.body.innerHTML = '';
    const target = document.createElement('div');
    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: { status: 404, responseText: JSON.stringify({ message: 'not found' }), getResponseHeader: () => '' },
          target,
          requestConfig: { verb: 'get', path: '/api/ui/missing', headers: {} },
        },
      }),
    );
    expect(target.textContent).toContain('Failed to load: not found');
    document.body.dispatchEvent(new CustomEvent('kw:mfa-required'));
    expect(document.querySelector('kw-mfa-dialog')).not.toBeNull();

    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({}), { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValueOnce({
      tokens: { idToken: { toString: () => 'tok-ok' } },
    } as never);
    await refreshIdToken(true);
    const okRes = await authenticatedFetch('/api/v1/ok', { headers: { 'x-custom': '1' } });
    expect(okRes.status).toBe(200);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(extractErrorMessage('{}', 500)).toBe('Request failed (500)');

    expect(isMfaRequiredResponse({ status: 403, responseText: 'denied', getResponseHeader: () => null })).toBe(false);

    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValueOnce({ tokens: {} } as never);
    await refreshIdToken(true);
    const noTokDetail = { path: '/api/ui/account/home', headers: {} as Record<string, string> };
    document.body.dispatchEvent(new CustomEvent('htmx:configRequest', { detail: noTokDetail }));
    expect(noTokDetail.headers.Authorization).toBeUndefined();

    const swap200 = { xhr: { status: 200, getResponseHeader: () => 'text/html' }, shouldSwap: true, isError: false };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: swap200 }));
    expect(swap200.shouldSwap).toBe(true);

    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValueOnce({ tokens: {} } as never);
    await authenticatedFetch('/api/v1/no-token');
  });

  it('redirects 422/409/429/404 HTML responses, preserves 401 retry payload, handles mutating errors, preserves toasts, and handles Auth Hub events', async () => {
    mountBridge();
    document.body.innerHTML =
      '<div id="err-422"></div><div id="err-409"></div><div id="err-404"></div><form hx-target-422="#err-422" hx-target-409="#err-409" hx-target-404="#err-404" hx-swap="outerHTML"><button type="submit" id="sub-btn">Save</button></form>';
    const err422 = document.getElementById('err-422')!;
    const err409 = document.getElementById('err-409')!;
    const err404 = document.getElementById('err-404')!;
    const btn = document.getElementById('sub-btn')!;

    const htmlXhr = (status: number) => ({
      status,
      responseText: '<div role="alert">err</div>',
      getResponseHeader: (h: string) => (h === 'Content-Type' ? 'text/html; charset=utf-8' : null),
    });

    const d422: Record<string, unknown> = {
      xhr: htmlXhr(422),
      elt: btn,
      target: document.body,
      shouldSwap: false,
      isError: true,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: d422 }));
    expect(d422.target).toBe(err422);
    expect(d422.swapOverride).toBe('innerHTML');
    expect(d422.shouldSwap).toBe(true);

    const d409: Record<string, unknown> = {
      xhr: htmlXhr(409),
      elt: btn,
      target: document.body,
      shouldSwap: false,
      isError: true,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: d409 }));
    expect(d409.target).toBe(err409);
    expect(d409.swapOverride).toBe('innerHTML');

    const d404: Record<string, unknown> = {
      xhr: htmlXhr(404),
      elt: btn,
      target: document.body,
      shouldSwap: false,
      isError: true,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: d404 }));
    expect(d404.target).toBe(err404);
    expect(d404.swapOverride).toBe('innerHTML');
    expect(d404.shouldSwap).toBe(true);

    const d429: Record<string, unknown> = {
      xhr: htmlXhr(429),
      elt: btn,
      target: document.body,
      shouldSwap: false,
      isError: true,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: d429 }));
    expect(d429.target).toBe(err422);

    const json409: Record<string, unknown> = {
      xhr: { status: 409, responseText: '{}', getResponseHeader: () => 'application/json' },
      elt: btn,
      target: document.body,
      shouldSwap: false,
      isError: true,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: json409 }));
    expect(json409.shouldSwap).toBe(false);

    const noTarget422: Record<string, unknown> = {
      xhr: htmlXhr(422),
      elt: null,
      target: document.body,
      shouldSwap: false,
      isError: true,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: noTarget422 }));
    expect(noTarget422.target).toBe(document.body);

    const missingSelBtn = document.createElement('button');
    missingSelBtn.setAttribute('hx-target-422', '#does-not-exist');
    const missingSel422: Record<string, unknown> = {
      xhr: htmlXhr(422),
      elt: missingSelBtn,
      target: document.body,
      shouldSwap: false,
      isError: true,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: missingSel422 }));
    expect(missingSel422.target).toBe(document.body);

    const noHeader409: Record<string, unknown> = {
      xhr: { status: 409, responseText: '{}' },
      elt: btn,
      target: document.body,
      shouldSwap: false,
      isError: true,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: noHeader409 }));
    expect(noHeader409.shouldSwap).toBe(false);

    const plain404: Record<string, unknown> = {
      xhr: htmlXhr(404),
      elt: document.createElement('div'),
      target: document.body,
      shouldSwap: false,
      isError: true,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: plain404 }));
    expect(plain404.shouldSwap).toBe(false);

    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValueOnce({
      tokens: { idToken: { toString: () => 'fresh-2' } },
    } as never);
    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: { status: 401, responseText: '', getResponseHeader: () => '' },
          elt: btn,
          target: document.body,
          requestConfig: { verb: 'patch', path: '/api/ui/orders/1', headers: {}, parameters: { status: 'CONFIRMED' } },
        },
      }),
    );
    await vi.waitFor(() => {
      expect(htmx.ajax).toHaveBeenCalledWith('patch', '/api/ui/orders/1', {
        target: document.body,
        source: btn,
        swap: 'outerHTML',
        values: { status: 'CONFIRMED' },
        headers: { Authorization: 'Bearer fresh-2', 'X-Requested-With': 'fetch', 'X-KW-Retry': '1' },
      });
    });

    const mainTarget = document.createElement('div');
    mainTarget.id = MAIN_CONTENT_ID;
    document.body.appendChild(mainTarget);
    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: { status: 403, responseText: JSON.stringify({ message: 'Forbidden' }), getResponseHeader: () => '' },
          target: mainTarget,
          requestConfig: { verb: 'get', path: '/api/ui/admin/shell', headers: {} },
        },
      }),
    );
    expect(mainTarget.textContent).toContain('Forbidden');

    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: { status: 403, responseText: JSON.stringify({ message: 'Toast err' }), getResponseHeader: () => '' },
          elt: btn,
          target: btn,
          requestConfig: { verb: 'delete', path: '/api/v1/catalogs/1', headers: {} },
        },
      }),
    );
    expect(err422.textContent).toContain('Toast err');
    expect(document.body.textContent).toContain('Toast err');

    btn.textContent = 'Save';
    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: { status: 503, responseText: 'down', getResponseHeader: () => '' },
          elt: document.createElement('button'),
          target: btn,
          requestConfig: { verb: 'post', path: '/api/ui/orders', headers: {} },
        },
      }),
    );
    expect(btn.textContent).toBe('Save');
    expect(document.body.textContent).toContain(GENERIC_ERROR_TOAST);

    document.getElementById('kw-toast-region')?.remove();
    const frame = document.createElement('div');
    frame.id = SHELL_FRAME_ID;
    const region = document.createElement('div');
    region.id = 'kw-toast-region';
    const toast = document.createElement('div');
    toast.className = 'kw-toast';
    toast.textContent = 'Keep me';
    region.appendChild(toast);
    frame.appendChild(region);
    document.body.appendChild(frame);
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValueOnce(
          new Response(`<main id="${MAIN_CONTENT_ID}"></main><div id="kw-toast-region"></div>`, { status: 200 }),
        ),
    );
    await refreshShellFrame();
    expect(document.getElementById('kw-toast-region')?.textContent).toContain('Keep me');

    let hubCallback: ((data: { payload: { event: string } }) => void) | null = null;
    vi.mocked(amplifyUtils.Hub.listen).mockImplementationOnce((_ch, cb) => {
      hubCallback = cb as never;
      return () => {};
    });
    installAuthHubListener();
    sessionStorage.setItem('oauth_redirect', '/scouts');
    hubCallback!({ payload: { event: 'signInWithRedirect' } });
    await vi.waitFor(() => expect(router.navigate).toHaveBeenCalledWith('/scouts', true));
    expect(sessionStorage.getItem('oauth_redirect')).toBeNull();
    hubCallback!({ payload: { event: 'signedIn' } });
    hubCallback!({ payload: { event: 'tokenRefresh' } });
    hubCallback!({ payload: { event: 'signedOut' } });
    hubCallback!({ payload: { event: 'tokenRefresh_failure' } });
    hubCallback!({ payload: { event: 'ignoredEvent' } });
  });

  it('handles kw:navigate custom events, mobile active tab scrolling, and clearAuthShellState', async () => {
    mountBridge();
    const fetchMock = vi.fn().mockResolvedValue(new Response('', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    const frame = document.createElement('div');
    frame.id = SHELL_FRAME_ID;
    document.body.appendChild(frame);

    document.body.dispatchEvent(
      new CustomEvent('kw:navigate', {
        detail: { path: '/scouts', replace: true, toast: 'Saved!', severity: 'success', refreshShell: true },
      }),
    );
    expect(router.navigate).toHaveBeenCalledWith('/scouts', true);
    expect(document.body.textContent).toContain('Saved!');
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));

    vi.mocked(router.navigate).mockClear();
    document.body.dispatchEvent(
      new CustomEvent('kw:navigate', {
        detail: { path: 'https://evil.example', severity: 'bogus' },
      }),
    );
    expect(router.navigate).toHaveBeenCalledWith('/home', false);

    vi.stubGlobal(
      'matchMedia',
      vi.fn().mockImplementation((query: string) => ({
        matches: query === '(max-width: 599.95px)',
        media: query,
      })),
    );
    const tabs = document.createElement('div');
    tabs.className = 'kw-tabs';
    Object.defineProperty(tabs, 'scrollWidth', { value: 600, configurable: true });
    Object.defineProperty(tabs, 'clientWidth', { value: 300, configurable: true });
    const active = document.createElement('button');
    active.className = 'kw-tab kw-tab--active';
    tabs.getBoundingClientRect = () => ({ left: 10, right: 310 }) as DOMRect;
    tabs.appendChild(active);
    document.body.appendChild(tabs);
    active.getBoundingClientRect = () => ({ left: 360, right: 460 }) as DOMRect;
    scrollActiveTabIntoView(document);
    expect(tabs.scrollLeft).toBe(150);
    active.getBoundingClientRect = () => ({ left: -30, right: 70 }) as DOMRect;
    scrollActiveTabIntoView(document);
    expect(tabs.scrollLeft).toBe(110);
    active.getBoundingClientRect = () => ({ left: 20, right: 120 }) as DOMRect;
    scrollActiveTabIntoView(document);
    expect(tabs.scrollLeft).toBe(110);
    active.remove();
    scrollActiveTabIntoView(document);
    expect(tabs.scrollLeft).toBe(110);

    clearAuthShellState();
    expect(document.getElementById(SHELL_FRAME_ID)).toBeNull();
  });

  it('collapses orders summary below 900px and toggles on click', async () => {
    const { initOrdersSummaryToggle } = await import('./htmxBridge');
    const origMatchMedia = window.matchMedia;
    vi.stubGlobal(
      'matchMedia',
      vi.fn().mockImplementation((query: string) => ({
        matches: query === '(max-width: 899.95px)',
        media: query,
      })),
    );
    document.body.innerHTML =
      '<button type="button" aria-expanded="true" data-toggle-summary><svg class="kw-icon kw-icon--sm"></svg><span>Hide Summary</span></button><div id="kw-orders-summary-panel"></div>';
    const initialIcon = document.querySelector('svg');
    mountBridge();
    const btn = document.querySelector<HTMLButtonElement>('[data-toggle-summary]')!;
    const panel = document.querySelector<HTMLElement>('#kw-orders-summary-panel')!;
    expect(panel.hidden).toBe(true);
    expect(btn.getAttribute('aria-expanded')).toBe('false');
    expect(btn.querySelector('span')?.textContent).toBe('Show Summary');
    const collapsedIcon = btn.querySelector('svg');
    expect(collapsedIcon).not.toBeNull();
    expect(collapsedIcon).not.toBe(initialIcon);

    btn.click();
    expect(panel.hidden).toBe(false);
    expect(btn.getAttribute('aria-expanded')).toBe('true');
    expect(btn.querySelector('span')?.textContent).toBe('Hide Summary');
    const expandedIcon = btn.querySelector('svg');
    expect(expandedIcon).not.toBeNull();
    expect(expandedIcon).not.toBe(collapsedIcon);

    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap'));
    expect(panel.hidden).toBe(true);

    vi.stubGlobal('matchMedia', origMatchMedia);
    initOrdersSummaryToggle(document);
    expect(panel.hidden).toBe(false);
    expect(btn.querySelector('span')?.textContent).toBe('Hide Summary');
  });

  it('preserves existing main content across refreshShellFrame, skips non-OK, and emits kw:shell-refreshed', async () => {
    const frame = document.createElement('div');
    frame.id = SHELL_FRAME_ID;
    const oldMain = document.createElement('main');
    oldMain.id = MAIN_CONTENT_ID;
    const marker = document.createElement('p');
    marker.textContent = 'Account Information';
    oldMain.appendChild(marker);
    frame.appendChild(oldMain);
    document.body.appendChild(frame);

    const refreshedSpy = vi.fn();
    document.addEventListener('kw:shell-refreshed', refreshedSpy);

    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(new Response('error', { status: 500 })));
    await refreshShellFrame();
    expect(refreshedSpy).not.toHaveBeenCalled();
    expect(document.getElementById(MAIN_CONTENT_ID)).toBe(oldMain);

    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValueOnce(
          new Response(`<div class="kw-drawer"></div><main id="${MAIN_CONTENT_ID}"></main>`, { status: 200 }),
        ),
    );
    await refreshShellFrame();
    expect(document.getElementById(MAIN_CONTENT_ID)).toBe(oldMain);
    expect(document.body.textContent).toContain('Account Information');
    expect(htmx.process).toHaveBeenCalledWith(frame);
    expect(refreshedSpy).toHaveBeenCalledTimes(1);

    let resolveRes!: (r: Response) => void;
    vi.stubGlobal(
      'fetch',
      vi.fn().mockReturnValueOnce(
        new Promise<Response>((r) => {
          resolveRes = r;
        }),
      ),
    );
    const pending = refreshShellFrame();
    frame.remove();
    resolveRes(new Response('<div></div>', { status: 200 }));
    await pending;
    expect(refreshedSpy).toHaveBeenCalledTimes(1);
    document.removeEventListener('kw:shell-refreshed', refreshedSpy);
  });

  it('restores drawer aria-hidden after htmx:afterSwap when no dialog remains open', () => {
    const drawer = document.createElement('div');
    drawer.className = 'kw-drawer';
    drawer.setAttribute('aria-hidden', 'true');
    drawer.setAttribute('data-kw-modal-aria-hidden', 'false');
    document.body.appendChild(drawer);

    mountBridge();
    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap'));
    expect(drawer.getAttribute('aria-hidden')).toBe('false');
    expect(drawer.hasAttribute('data-kw-modal-aria-hidden')).toBe(false);

    drawer.setAttribute('aria-hidden', 'true');
    drawer.setAttribute('data-kw-modal-aria-hidden', '');
    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap'));
    expect(drawer.hasAttribute('aria-hidden')).toBe(false);

    const openDialog = document.createElement('dialog');
    openDialog.setAttribute('open', '');
    document.body.appendChild(openDialog);
    drawer.setAttribute('aria-hidden', 'true');
    drawer.setAttribute('data-kw-modal-aria-hidden', 'false');
    document.body.dispatchEvent(new CustomEvent('htmx:afterSwap'));
    expect(drawer.getAttribute('aria-hidden')).toBe('true');
  });

  it('handles missing main on refreshShellFrame, missing summary span/panel, and absent matchMedia', async () => {
    const frame = document.createElement('div');
    frame.id = SHELL_FRAME_ID;
    document.body.appendChild(frame);
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValueOnce(new Response(`<main id="${MAIN_CONTENT_ID}"></main>`, { status: 200 })),
    );
    await refreshShellFrame();
    expect(document.getElementById(MAIN_CONTENT_ID)).not.toBeNull();

    const { initOrdersSummaryToggle } = await import('./htmxBridge');
    const origMatchMedia = window.matchMedia;
    vi.stubGlobal('matchMedia', undefined);
    document.body.innerHTML = '<button type="button" data-toggle-summary>Toggle</button>';
    mountBridge();
    const btn = document.querySelector<HTMLButtonElement>('[data-toggle-summary]')!;
    btn.click();
    const panel = document.createElement('div');
    panel.id = 'kw-orders-summary-panel';
    document.body.appendChild(panel);
    initOrdersSummaryToggle(document);
    expect(panel.hidden).toBe(false);
    vi.stubGlobal('matchMedia', origMatchMedia);
  });

  it('handles FormData 401 retry with source, network failure toast, stale renderSeq swap cancel, and shell refresh failure', async () => {
    mountBridge();
    document.body.innerHTML =
      '<div id="err-fd"></div><form id="fd-form" hx-target-422="#err-fd"><button type="submit" id="fd-btn">Go</button></form>';
    const fdBtn = document.getElementById('fd-btn')!;

    const formData = new FormData();
    formData.append('name', 'Ada');
    formData.append('tag', 'a');
    formData.append('tag', 'b');
    formData.append('tag', 'c');

    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValueOnce({
      tokens: { idToken: { toString: () => 'fresh-fd' } },
    } as never);
    vi.mocked(htmx.ajax).mockResolvedValueOnce(undefined);
    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: { status: 401, responseText: '', getResponseHeader: () => '' },
          elt: fdBtn,
          target: document.body,
          requestConfig: { verb: 'post', path: '/api/ui/profiles', headers: {}, parameters: formData },
        },
      }),
    );
    await vi.waitFor(() => {
      expect(htmx.ajax).toHaveBeenCalledWith('post', '/api/ui/profiles', {
        target: document.body,
        source: fdBtn,
        values: { name: 'Ada', tag: ['a', 'b', 'c'] },
        headers: { Authorization: 'Bearer fresh-fd', 'X-Requested-With': 'fetch', 'X-KW-Retry': '1' },
      });
    });

    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValueOnce({
      tokens: { idToken: { toString: () => 'fresh-net' } },
    } as never);
    vi.mocked(htmx.ajax).mockRejectedValueOnce(new Error('offline'));
    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: { status: 401, responseText: '', getResponseHeader: () => '' },
          elt: null,
          target: document.body,
          requestConfig: { verb: 'post', path: '/api/ui/profiles', headers: {}, parameters: new FormData() },
        },
      }),
    );
    await vi.waitFor(() => expect(document.body.textContent).toContain('network error'));

    const staleXhr = { status: 200, responseText: '<p>old</p>' };
    vi.mocked(router.consumeTargetRenderSeq).mockReturnValueOnce(1);
    vi.mocked(router.getCurrentRenderSeq).mockReturnValueOnce(2);
    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', { detail: { target: document.body, xhr: staleXhr } }),
    );
    const staleSwap: Record<string, unknown> = {
      xhr: staleXhr,
      target: document.body,
      shouldSwap: true,
      isError: false,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: staleSwap }));
    expect(staleSwap.shouldSwap).toBe(false);

    document.getElementById('kw-toast-region')?.remove();
    const frame = document.createElement('div');
    frame.id = SHELL_FRAME_ID;
    const region = document.createElement('div');
    region.id = 'kw-toast-region';
    const toast = document.createElement('div');
    toast.className = 'kw-toast';
    toast.textContent = 'Survive error';
    region.appendChild(toast);
    frame.appendChild(region);
    document.body.appendChild(frame);
    vi.stubGlobal('fetch', vi.fn().mockRejectedValueOnce(new Error('shell fail')));
    document.body.dispatchEvent(new CustomEvent('kw:shell-refresh'));
    await vi.waitFor(() => expect(document.getElementById('kw-toast-region')?.parentElement).toBe(frame));
    expect(document.getElementById('kw-toast-region')?.textContent).toContain('Survive error');
  });

  it('ignores stale overlapping shell refreshes and redirects SELECT inline errors safely', async () => {
    document.body.innerHTML = `<div id="${SHELL_FRAME_ID}"><main id="kw-main-content"></main></div>`;
    let resolveFirst!: (res: Response) => void;
    let resolveSecond!: (res: Response) => void;
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockImplementationOnce(() => new Promise<Response>((r) => (resolveFirst = r)))
        .mockImplementationOnce(() => new Promise<Response>((r) => (resolveSecond = r))),
    );
    const first = refreshShellFrame();
    const second = refreshShellFrame();
    await vi.waitFor(() => expect(typeof resolveSecond).toBe('function'));
    resolveSecond(
      new Response('<header class="kw-appbar">New</header><main id="kw-main-content"></main>', { status: 200 }),
    );
    await second;
    resolveFirst(
      new Response('<header class="kw-appbar">Old</header><main id="kw-main-content"></main>', { status: 200 }),
    );
    await first;
    expect(document.querySelector('.kw-appbar')?.textContent).toBe('New');

    let resolveOlder!: (res: Response) => void;
    let resolveNewer!: (res: Response) => void;
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockImplementationOnce(() => new Promise<Response>((r) => (resolveOlder = r)))
        .mockImplementationOnce(() => new Promise<Response>((r) => (resolveNewer = r))),
    );
    const older = refreshShellFrame();
    const newer = refreshShellFrame();
    await vi.waitFor(() => expect(typeof resolveNewer).toBe('function'));
    resolveNewer(new Response('', { status: 500 }));
    await newer;
    resolveOlder(
      new Response('<header class="kw-appbar">Recovered</header><main id="kw-main-content"></main>', { status: 200 }),
    );
    await older;
    expect(document.querySelector('.kw-appbar')?.textContent).toBe('Recovered');

    document.body.innerHTML =
      '<div id="err-slot"></div><select id="cat" hx-target-error="#err-slot"><option value="c1" selected>Keep</option></select>';
    const sel = document.getElementById('cat') as HTMLSelectElement;
    renderInlineError(sel, 500, '{}', '/scouts/p1/campaigns/c1/settings');
    expect(sel.options).toHaveLength(1);
    expect(document.getElementById('err-slot')?.textContent).toContain('Failed to load');

    sel.removeAttribute('hx-target-error');
    renderInlineError(sel, 500, '{}', '/scouts/p1/campaigns/c1/settings');
    expect(sel.options).toHaveLength(1);
  });

  it('uses detail.requestConfig.elt for 422/404 retargeting, retry options, and mutation errors', async () => {
    mountBridge();
    document.body.innerHTML =
      '<div id="outer-page"><form id="sub-form" hx-target-422="#form-error" hx-target-404="#form-error" hx-swap="outerHTML"><div id="form-error"></div><button type="submit">Go</button></form></div>';
    const outerPage = document.getElementById('outer-page')!;
    const subForm = document.getElementById('sub-form')!;
    const formError = document.getElementById('form-error')!;
    const htmlXhr = (status: number) => ({
      status,
      responseText: '<p>Invalid</p>',
      getResponseHeader: (h: string) => (h === 'Content-Type' ? 'text/html' : null),
    });

    for (const status of [422, 404]) {
      const detail: Record<string, unknown> = {
        xhr: htmlXhr(status),
        elt: outerPage,
        target: outerPage,
        requestConfig: { verb: 'post', elt: subForm },
        shouldSwap: false,
        isError: true,
      };
      document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail }));
      expect(detail.target).toBe(formError);
      expect(detail.swapOverride).toBe('innerHTML');
      expect(detail.selectOverride).toBe('unset');
      expect(detail.shouldSwap).toBe(true);
      expect(detail.isError).toBe(false);
    }

    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValueOnce({
      tokens: { idToken: { toString: () => 'fresh-rc' } },
    } as never);
    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: { status: 401, responseText: '', getResponseHeader: () => '' },
          elt: outerPage,
          target: outerPage,
          requestConfig: { verb: 'post', path: '/api/ui/profiles', elt: subForm, headers: {} },
        },
      }),
    );
    await vi.waitFor(() => {
      expect(htmx.ajax).toHaveBeenCalledWith(
        'post',
        '/api/ui/profiles',
        expect.objectContaining({ source: subForm, swap: 'outerHTML' }),
      );
    });

    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: { status: 400, responseText: JSON.stringify({ message: 'Bad form' }), getResponseHeader: () => '' },
          elt: outerPage,
          target: outerPage,
          requestConfig: { verb: 'post', path: '/api/ui/profiles', elt: subForm, headers: {} },
        },
      }),
    );
    expect(formError.textContent).toContain('Bad form');
  });

  it('guards authEpoch races, account switches, OAuth failure, and hub sign-out teardown', async () => {
    vi.mocked(router.navigate).mockClear();
    let resolveFirstFetch!: (res: Response) => void;
    const fetchMock = vi.fn().mockImplementationOnce(
      () =>
        new Promise<Response>((resolve) => {
          resolveFirstFetch = resolve;
        }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const epochAfterFetch = authenticatedFetch('/api/v1/profiles');
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    clearCachedToken();
    resolveFirstFetch(new Response(null, { status: 401 }));
    expect((await epochAfterFetch).status).toBe(401);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(router.navigate).not.toHaveBeenCalled();

    await refreshIdToken(true);
    let resolveRefresh!: (val: unknown) => void;
    vi.mocked(amplifyAuth.fetchAuthSession).mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveRefresh = resolve;
        }) as never,
    );
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 401 }));
    const epochDuringRefresh = authenticatedFetch('/api/v1/profiles');
    await vi.waitFor(() => expect(typeof resolveRefresh).toBe('function'));
    clearCachedToken();
    resolveRefresh({ tokens: { idToken: { toString: () => 'stale-tok' } } });
    expect((await epochDuringRefresh).status).toBe(401);
    expect(router.navigate).not.toHaveBeenCalled();

    mountBridge();
    let resolveRetryRefresh!: (val: unknown) => void;
    vi.mocked(amplifyAuth.fetchAuthSession).mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveRetryRefresh = resolve;
        }) as never,
    );
    vi.mocked(htmx.ajax).mockClear();
    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: { status: 401, responseText: '', getResponseHeader: () => '' },
          target: document.body,
          requestConfig: { verb: 'get', path: '/api/ui/profiles', headers: {} },
        },
      }),
    );
    await vi.waitFor(() => expect(typeof resolveRetryRefresh).toBe('function'));
    clearCachedToken();
    resolveRetryRefresh({ tokens: { idToken: { toString: () => 'late-htmx-tok' } } });
    await awaitPendingTargetRetry(document.body);
    expect(htmx.ajax).not.toHaveBeenCalled();

    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValueOnce({
      tokens: { idToken: { toString: () => 'tok-a', payload: { sub: 'sub-a' } } },
    } as never);
    await refreshIdToken(true);
    const frame = document.createElement('div');
    frame.id = SHELL_FRAME_ID;
    const mfa = document.createElement('kw-mfa-dialog');
    const toastRegion = document.createElement('div');
    toastRegion.id = 'kw-toast-region';
    toastRegion.innerHTML = '<div class="kw-toast">Private</div>';
    document.body.append(frame, mfa, toastRegion);
    const clearedSpy = vi.fn();
    document.addEventListener('kw:auth-cleared', clearedSpy);
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValueOnce({
      tokens: { idToken: { toString: () => 'tok-b', payload: { sub: 'sub-b' } } },
    } as never);
    await refreshIdToken(true);
    expect(document.getElementById(SHELL_FRAME_ID)).toBeNull();
    expect(document.querySelector('kw-mfa-dialog')).toBeNull();
    expect(document.getElementById('kw-toast-region')?.children).toHaveLength(0);
    expect(clearedSpy).toHaveBeenCalledTimes(1);

    const frame2 = document.createElement('div');
    frame2.id = SHELL_FRAME_ID;
    document.body.appendChild(frame2);
    let resolveShell!: (res: Response) => void;
    vi.stubGlobal(
      'fetch',
      vi.fn().mockImplementationOnce(
        () =>
          new Promise<Response>((resolve) => {
            resolveShell = resolve;
          }),
      ),
    );
    const staleRefresh = refreshShellFrame();
    await vi.waitFor(() => expect(typeof resolveShell).toBe('function'));
    clearCachedToken();
    resolveShell(new Response('<header class="kw-appbar">Stale</header>', { status: 200 }));
    await staleRefresh;
    expect(document.querySelector('.kw-appbar')).toBeNull();

    let hubCallback: ((data: { payload: { event: string } }) => void) | null = null;
    vi.mocked(amplifyUtils.Hub.listen).mockImplementationOnce((_ch, cb) => {
      hubCallback = cb as never;
      return () => {};
    });
    installAuthHubListener();
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValueOnce({ tokens: {} } as never);
    sessionStorage.setItem('oauth_redirect', '/scouts');
    hubCallback!({ payload: { event: 'signInWithRedirect' } });
    await vi.waitFor(() => expect(router.navigate).toHaveBeenCalledWith('/login', true));
    expect(sessionStorage.getItem('oauth_redirect')).toBeNull();

    const frame3 = document.createElement('div');
    frame3.id = SHELL_FRAME_ID;
    document.body.appendChild(frame3);
    hubCallback!({ payload: { event: 'tokenRefresh_failure' } });
    expect(document.getElementById(SHELL_FRAME_ID)).toBeNull();
    document.removeEventListener('kw:auth-cleared', clearedSpy);
  });

  it('tracks pending 401 retries, re-seeds renderSeq, drops stale retries, deduplicates toast region, and handles transport errors', async () => {
    mountBridge();
    const target = document.createElement('div');
    document.body.appendChild(target);
    const xhr = { status: 401, responseText: '', getResponseHeader: () => '' };
    vi.mocked(router.consumeTargetRenderSeq).mockReturnValueOnce(7);
    vi.mocked(router.getCurrentRenderSeq).mockReturnValue(7);
    document.body.dispatchEvent(new CustomEvent('htmx:beforeRequest', { detail: { target, xhr } }));

    let resolveRetry!: () => void;
    vi.mocked(htmx.ajax).mockImplementationOnce(
      () =>
        new Promise<void>((resolve) => {
          resolveRetry = resolve;
        }),
    );
    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr,
          target,
          requestConfig: { verb: 'get', path: '/api/ui/profiles', headers: {} },
        },
      }),
    );
    let waitResolved = false;
    const waitPromise = awaitPendingTargetRetry(target).then(() => {
      waitResolved = true;
    });
    await vi.waitFor(() => expect(router.seedTargetRenderSeq).toHaveBeenCalledWith(target, 7));
    expect(waitResolved).toBe(false);
    resolveRetry();
    await waitPromise;
    expect(waitResolved).toBe(true);

    vi.mocked(htmx.ajax).mockClear();
    const staleXhr = { status: 401, responseText: '', getResponseHeader: () => '' };
    vi.mocked(router.consumeTargetRenderSeq).mockReturnValueOnce(3);
    vi.mocked(router.getCurrentRenderSeq).mockReturnValue(4);
    document.body.dispatchEvent(new CustomEvent('htmx:beforeRequest', { detail: { target, xhr: staleXhr } }));
    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: { xhr: staleXhr, target, requestConfig: { verb: 'get', path: '/api/ui/profiles', headers: {} } },
      }),
    );
    await awaitPendingTargetRetry(target);
    expect(htmx.ajax).not.toHaveBeenCalled();

    const advancingXhr = { status: 401, responseText: '', getResponseHeader: () => '' };
    vi.mocked(router.consumeTargetRenderSeq).mockReturnValueOnce(5);
    vi.mocked(router.getCurrentRenderSeq).mockReturnValue(5);
    document.body.dispatchEvent(new CustomEvent('htmx:beforeRequest', { detail: { target, xhr: advancingXhr } }));
    let resolveAdv!: (val: unknown) => void;
    vi.mocked(amplifyAuth.fetchAuthSession).mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveAdv = resolve;
        }) as never,
    );
    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: { xhr: advancingXhr, target, requestConfig: { verb: 'get', path: '/api/ui/profiles', headers: {} } },
      }),
    );
    await vi.waitFor(() => expect(typeof resolveAdv).toBe('function'));
    vi.mocked(router.getCurrentRenderSeq).mockReturnValue(6);
    resolveAdv({ tokens: { idToken: { toString: () => 'tok-adv' } } });
    await awaitPendingTargetRetry(target);
    expect(htmx.ajax).not.toHaveBeenCalled();

    const frame = document.createElement('div');
    frame.id = SHELL_FRAME_ID;
    const bodyRegion = document.createElement('div');
    bodyRegion.id = 'kw-toast-region';
    document.body.append(frame, bodyRegion);
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValueOnce(
          new Response(`<main id="${MAIN_CONTENT_ID}"></main><div id="kw-toast-region">Dup</div>`, { status: 200 }),
        ),
    );
    await refreshShellFrame();
    expect(document.querySelectorAll('#kw-toast-region')).toHaveLength(1);
    expect(document.getElementById('kw-toast-region')).toBe(bodyRegion);

    document.body.innerHTML =
      '<div id="net-err"></div><form id="net-form" hx-target-422="#net-err"><button type="submit">Go</button></form>';
    const netForm = document.getElementById('net-form')!;
    const netErr = document.getElementById('net-err')!;
    document.body.dispatchEvent(
      new CustomEvent('htmx:sendError', { detail: { elt: document.body, requestConfig: { elt: netForm } } }),
    );
    expect(netErr.textContent).toContain('Network error.');
    expect(document.body.textContent).toContain('Network error.');

    document.body.dispatchEvent(new CustomEvent('htmx:timeout', { detail: { requestConfig: { elt: netForm } } }));
    expect(netErr.textContent).toContain('Request timed out.');

    const beforeManaged = document.querySelectorAll('.kw-toast').length;
    document.body.dispatchEvent(
      new CustomEvent('htmx:sendError', { detail: { xhr, requestConfig: { elt: netForm } } }),
    );
    document.body.dispatchEvent(
      new CustomEvent('htmx:timeout', { detail: { requestConfig: { headers: { 'X-KW-Retry': '1' } } } }),
    );
    expect(document.querySelectorAll('.kw-toast')).toHaveLength(beforeManaged);
    document.body.dispatchEvent(new CustomEvent('htmx:sendError'));
    expect(document.querySelectorAll('.kw-toast')).toHaveLength(beforeManaged + 1);

    expect(isRetryRequest(undefined)).toBe(false);
    expect(isRetryRequest({ requestConfig: { headers: {} } })).toBe(false);
    expect(isRetryRequest({ requestConfig: { headers: { 'X-KW-Retry': '1' } } })).toBe(true);

    netErr.textContent = '';
    const staleTransportXhr = Object.assign(new EventTarget(), {
      abort: vi.fn(),
      status: 0,
      getResponseHeader: () => null,
    }) as unknown as XMLHttpRequest;
    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', {
        detail: { target: document.body, xhr: staleTransportXhr, requestConfig: { path: '/api/ui/units' } },
      }),
    );
    clearCachedToken();
    const beforeStale = document.querySelectorAll('#kw-toast-region .kw-toast').length;
    document.body.dispatchEvent(
      new CustomEvent('htmx:sendError', { detail: { xhr: staleTransportXhr, requestConfig: { elt: netForm } } }),
    );
    document.body.dispatchEvent(
      new CustomEvent('htmx:timeout', { detail: { xhr: staleTransportXhr, requestConfig: { elt: netForm } } }),
    );
    expect(document.querySelectorAll('#kw-toast-region .kw-toast')).toHaveLength(beforeStale);
    expect(netErr.textContent).toBe('');

    disposeBridge?.();
    disposeBridge = null;
    document.body.dispatchEvent(new CustomEvent('htmx:sendError'));
    expect(document.querySelectorAll('.kw-toast')).toHaveLength(beforeManaged + 1);
  });

  it('redirects protected routes to login without replaying on mid-refresh tokenRefresh_failure', async () => {
    mountBridge();
    let hubCallback: ((data: { payload: { event: string } }) => void) | null = null;
    vi.mocked(amplifyUtils.Hub.listen).mockImplementationOnce((_ch, cb) => {
      hubCallback = cb as never;
      return () => {};
    });
    installAuthHubListener();

    window.history.replaceState({}, '', '/home');
    const frame = document.createElement('div');
    frame.id = SHELL_FRAME_ID;
    document.body.appendChild(frame);
    vi.mocked(router.navigate).mockClear();
    vi.mocked(htmx.ajax).mockClear();

    let rejectRefresh!: (err: Error) => void;
    vi.mocked(amplifyAuth.fetchAuthSession).mockImplementationOnce(
      () => new Promise<never>((_resolve, reject) => (rejectRefresh = reject)),
    );
    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: { status: 401, responseText: '', getResponseHeader: () => '' },
          target: frame,
          requestConfig: { verb: 'get', path: '/api/ui/account/shell?_cv=0', headers: {} },
        },
      }),
    );
    await vi.waitFor(() => expect(typeof rejectRefresh).toBe('function'));
    hubCallback!({ payload: { event: 'tokenRefresh_failure' } });
    rejectRefresh(new Error('Refresh token revoked'));
    await awaitPendingTargetRetry(frame);

    expect(document.getElementById(SHELL_FRAME_ID)).toBeNull();
    expect(router.navigate).toHaveBeenCalledWith(`/login?redirect=${encodeURIComponent('/home')}`, true);
    expect(htmx.ajax).not.toHaveBeenCalled();

    for (const path of ['/login', '/o/c1/t1']) {
      window.history.replaceState({}, '', path);
      vi.mocked(router.navigate).mockClear();
      const nonAuthedFrame = document.createElement('div');
      nonAuthedFrame.id = SHELL_FRAME_ID;
      document.body.appendChild(nonAuthedFrame);
      hubCallback!({ payload: { event: 'tokenRefresh_failure' } });
      expect(document.getElementById(SHELL_FRAME_ID)).toBeNull();
      expect(router.navigate).not.toHaveBeenCalled();
    }
  });

  it('handles switch rerender/epoch, retry rejection propagation, and priming epoch', async () => {
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValueOnce({
      tokens: { idToken: { toString: () => 'tok-sw-a', payload: { sub: 'sub-sw-a' } } },
    } as never);
    await refreshIdToken(true);

    let resolveOldRefresh!: (v: unknown) => void;
    let resolveNewRefresh!: (v: unknown) => void;
    vi.mocked(amplifyAuth.fetchAuthSession)
      .mockImplementationOnce(() => new Promise((r) => (resolveOldRefresh = r)) as never)
      .mockImplementationOnce(() => new Promise((r) => (resolveNewRefresh = r)) as never);

    window.history.replaceState({}, '', '/home?tab=1');
    vi.mocked(router.navigate).mockClear();
    const oldRefresh = refreshIdToken(true);
    const newRefresh = refreshIdToken(true);
    await vi.waitFor(() => expect(typeof resolveNewRefresh).toBe('function'));
    resolveNewRefresh({ tokens: { idToken: { toString: () => 'tok-sw-b', payload: { sub: 'sub-sw-b' } } } });
    expect(await newRefresh).toBe('tok-sw-b');
    expect(router.navigate).toHaveBeenCalledWith('/home?tab=1', true);
    resolveOldRefresh({ tokens: { idToken: { toString: () => 'tok-sw-a', payload: { sub: 'sub-sw-a' } } } });
    expect(await oldRefresh).toBeNull();

    window.history.replaceState({}, '', '/login');
    vi.mocked(router.navigate).mockClear();
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValueOnce({
      tokens: { idToken: { toString: () => 'tok-sw-c', payload: { sub: 'sub-sw-c' } } },
    } as never);
    await refreshIdToken(true);
    expect(router.navigate).not.toHaveBeenCalled();

    clearCachedToken();
    let resolvePrime!: (v: unknown) => void;
    vi.mocked(amplifyAuth.fetchAuthSession).mockImplementationOnce(
      () => new Promise((r) => (resolvePrime = r)) as never,
    );
    const fetchSpy = vi.fn();
    vi.stubGlobal('fetch', fetchSpy);
    const primedFetch = authenticatedFetch('/api/v1/profiles');
    await vi.waitFor(() => expect(typeof resolvePrime).toBe('function'));
    clearCachedToken();
    resolvePrime({ tokens: { idToken: { toString: () => 'tok-late', payload: { sub: 'sub-late' } } } });
    expect((await primedFetch).status).toBe(401);
    expect(fetchSpy).not.toHaveBeenCalled();

    mountBridge();
    const managedTarget = document.createElement('div');
    document.body.appendChild(managedTarget);
    const managedXhr = { status: 401, responseText: '', getResponseHeader: () => '' };
    vi.mocked(router.consumeTargetRenderSeq).mockReturnValueOnce(9);
    vi.mocked(router.getCurrentRenderSeq).mockReturnValue(9);
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValueOnce({
      tokens: { idToken: { toString: () => 'tok-retry' } },
    } as never);
    vi.mocked(htmx.ajax).mockRejectedValueOnce(new Error('retry boom'));
    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', { detail: { target: managedTarget, xhr: managedXhr } }),
    );
    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: managedXhr,
          target: managedTarget,
          requestConfig: { verb: 'get', path: '/api/ui/profiles', headers: {} },
        },
      }),
    );
    await expect(awaitPendingTargetRetry(managedTarget)).rejects.toThrow('retry boom');

    const declTarget = document.createElement('div');
    document.body.appendChild(declTarget);
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValueOnce({
      tokens: { idToken: { toString: () => 'tok-decl' } },
    } as never);
    vi.mocked(htmx.ajax).mockRejectedValueOnce(new Error('decl boom'));
    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: { status: 401, responseText: '', getResponseHeader: () => '' },
          target: declTarget,
          requestConfig: { verb: 'get', path: '/api/ui/profiles', headers: {} },
        },
      }),
    );
    await awaitPendingTargetRetry(declTarget);
    expect(document.body.textContent).toContain('Request failed due to a network error. Please try again.');
  });

  it('tracks and aborts in-flight auth XHRs, clears token on signedIn, coalesces sub switches, and ignores stale retry waiters', async () => {
    mountBridge();
    const xhr1 = Object.assign(new EventTarget(), {
      abort: vi.fn(),
      status: 200,
      getResponseHeader: () => 'text/html',
    });
    const xhr2 = Object.assign(new EventTarget(), { abort: vi.fn(), status: 401, getResponseHeader: () => '' });
    const xhr3 = Object.assign(new EventTarget(), {
      abort: vi.fn(),
      status: 200,
      getResponseHeader: () => 'text/html',
    });
    const xhrNoAbort = { status: 200, getResponseHeader: () => 'text/html' };

    document.body.dispatchEvent(new CustomEvent('htmx:beforeRequest', { detail: { target: document.body } }));
    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', {
        detail: { target: document.body, xhr: xhr1, requestConfig: { path: '/api/ui/profiles' } },
      }),
    );
    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', {
        detail: { target: document.body, xhr: xhr2, pathInfo: { finalRequestPath: '/api/v1/orders' } },
      }),
    );
    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', {
        detail: { target: document.body, xhr: xhr3, pathInfo: { requestPath: '/api/ui/catalogs' } },
      }),
    );
    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', {
        detail: { target: document.body, xhr: xhrNoAbort, requestConfig: { path: '/api/ui/home' } },
      }),
    );
    const xhrPublic = Object.assign(new EventTarget(), {
      abort: vi.fn(),
      status: 200,
      getResponseHeader: () => 'text/html',
    });
    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', {
        detail: { target: document.body, xhr: xhrPublic, requestConfig: { path: '/public/page' } },
      }),
    );

    xhr3.dispatchEvent(new Event('loadend'));
    clearCachedToken();
    expect(xhr1.abort).toHaveBeenCalledTimes(1);
    expect(xhr2.abort).toHaveBeenCalledTimes(1);
    expect(xhr3.abort).not.toHaveBeenCalled();
    expect(xhrPublic.abort).not.toHaveBeenCalled();

    const staleSwap: Record<string, unknown> = { xhr: xhr1, target: document.body, shouldSwap: true, isError: true };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: staleSwap }));
    expect(staleSwap.shouldSwap).toBe(false);
    expect(staleSwap.isError).toBe(false);

    vi.mocked(htmx.ajax).mockClear();
    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: xhr2,
          target: document.body,
          requestConfig: { verb: 'get', path: '/api/ui/profiles', headers: {} },
        },
      }),
    );
    await Promise.resolve();
    expect(htmx.ajax).not.toHaveBeenCalled();

    let hubCallback: ((data: { payload: { event: string } }) => void) | null = null;
    vi.mocked(amplifyUtils.Hub.listen).mockImplementationOnce((_ch, cb) => {
      hubCallback = cb as never;
      return () => {};
    });
    installAuthHubListener();
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValueOnce({
      tokens: { idToken: { toString: () => 'tok-before-signin', payload: { sub: 'sub-same' } } },
    } as never);
    await refreshIdToken(true);

    let resolveSignedIn!: (v: unknown) => void;
    vi.mocked(amplifyAuth.fetchAuthSession).mockImplementationOnce(
      () => new Promise((resolve) => (resolveSignedIn = resolve)) as never,
    );
    hubCallback!({ payload: { event: 'signedIn' } });
    const cfgDetail = { path: '/api/ui/account/home', headers: {} as Record<string, string> };
    document.body.dispatchEvent(new CustomEvent('htmx:configRequest', { detail: cfgDetail }));
    expect(cfgDetail.headers.Authorization).toBeUndefined();
    resolveSignedIn({ tokens: { idToken: { toString: () => 'tok-after-signin', payload: { sub: 'sub-same' } } } });
    await vi.waitFor(() => {
      const nextCfg = { path: '/api/ui/account/home', headers: {} as Record<string, string> };
      document.body.dispatchEvent(new CustomEvent('htmx:configRequest', { detail: nextCfg }));
      expect(nextCfg.headers.Authorization).toBe('Bearer tok-after-signin');
    });

    let resolveFirstSwitch!: (v: unknown) => void;
    let resolveSecondSwitch!: (v: unknown) => void;
    vi.mocked(amplifyAuth.fetchAuthSession)
      .mockImplementationOnce(() => new Promise((resolve) => (resolveFirstSwitch = resolve)) as never)
      .mockImplementationOnce(() => new Promise((resolve) => (resolveSecondSwitch = resolve)) as never);
    const firstSwitch = refreshIdToken(true);
    const secondSwitch = refreshIdToken(true);
    await vi.waitFor(() => expect(typeof resolveSecondSwitch).toBe('function'));
    resolveFirstSwitch({ tokens: { idToken: { toString: () => 'tok-new-1', payload: { sub: 'sub-next' } } } });
    expect(await firstSwitch).toBe('tok-new-1');
    resolveSecondSwitch({ tokens: { idToken: { toString: () => 'tok-new-2', payload: { sub: 'sub-next' } } } });
    expect(await secondSwitch).toBe('tok-new-2');

    window.history.replaceState({}, '', '/home');
    vi.mocked(router.navigate).mockClear();
    hubCallback!({ payload: { event: 'signedOut' } });
    expect(router.navigate).toHaveBeenCalledWith(`/login?redirect=${encodeURIComponent('/home')}`, true);

    window.history.replaceState({}, '', '/login');
    vi.mocked(router.navigate).mockClear();
    hubCallback!({ payload: { event: 'signedOut' } });
    expect(router.navigate).not.toHaveBeenCalled();

    const retryTarget = document.createElement('div');
    document.body.appendChild(retryTarget);
    const retryXhr = { status: 401, responseText: '', getResponseHeader: () => '' };
    vi.mocked(router.consumeTargetRenderSeq).mockReturnValueOnce(10);
    vi.mocked(router.getCurrentRenderSeq).mockReturnValue(10);
    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', { detail: { target: retryTarget, xhr: retryXhr } }),
    );
    let resolvePendingRetry!: (v: unknown) => void;
    vi.mocked(amplifyAuth.fetchAuthSession).mockImplementationOnce(
      () => new Promise((resolve) => (resolvePendingRetry = resolve)) as never,
    );
    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: retryXhr,
          target: retryTarget,
          requestConfig: { verb: 'get', path: '/api/ui/profiles', headers: {} },
        },
      }),
    );
    vi.mocked(router.getCurrentRenderSeq).mockReturnValue(11);
    await awaitPendingTargetRetry(retryTarget);
    resolvePendingRetry({ tokens: { idToken: { toString: () => 'tok-old-seq' } } });
    await Promise.resolve();
  });

  it('canonicalizes auth URLs, rejects unsafe http URLs, swaps public 503 HTML, renders busy fallback, and preserves retry swapOverride/select', async () => {
    expect(isAuthApiPath(`${window.location.origin}/api/v1/bad\\path`)).toBe(false);
    expect(isAuthApiPath(`${window.location.origin}/api/v1/bad\x00path`)).toBe(false);
    expect(isAuthApiPath(`${window.location.origin}/api/v1/bad\npath`)).toBe(false);
    expect(isAuthApiPath(`${window.location.origin}/api/v1/bad\x7fpath`)).toBe(false);

    mountBridge();
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValueOnce({
      tokens: { idToken: { toString: () => 'tok-canon' } },
    } as never);
    await refreshIdToken(true);

    const relDetail = { path: '/api/ui/../v1/profiles?x=1', headers: {} as Record<string, string> };
    document.body.dispatchEvent(new CustomEvent('htmx:configRequest', { detail: relDetail }));
    expect(relDetail.path).toBe('/api/v1/profiles?x=1');
    expect(relDetail.headers.Authorization).toBe('Bearer tok-canon');

    const absDetail = {
      path: `${window.location.origin}/api/v1/profiles?y=2`,
      headers: {} as Record<string, string>,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:configRequest', { detail: absDetail }));
    expect(absDetail.path).toBe('/api/v1/profiles?y=2');

    const form = document.createElement('form');
    form.setAttribute('hx-swap', 'innerHTML');
    const errorSlot = document.createElement('div');
    errorSlot.id = 'kw-public-submit-error';
    form.setAttribute('hx-target-422', '#kw-public-submit-error');
    document.body.append(form, errorSlot);
    vi.mocked(htmx.ajax).mockClear();
    vi.mocked(amplifyAuth.fetchAuthSession).mockResolvedValueOnce({
      tokens: { idToken: { toString: () => 'tok-retry-opts' } },
    } as never);
    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: { status: 401, responseText: '', getResponseHeader: () => '' },
          elt: form,
          target: document.body,
          etc: { swapOverride: 'outerHTML' },
          select: '#fragment',
          requestConfig: { verb: 'post', path: '/api/ui/../v1/profiles?z=3', headers: {} },
        },
      }),
    );
    await vi.waitFor(() => {
      expect(htmx.ajax).toHaveBeenCalledWith('post', '/api/v1/profiles?z=3', {
        target: document.body,
        source: form,
        swap: 'outerHTML',
        select: '#fragment',
        headers: { Authorization: 'Bearer tok-retry-opts', 'X-Requested-With': 'fetch', 'X-KW-Retry': '1' },
      });
    });

    const htmlHeader = (h: string) => (h === 'Content-Type' ? 'text/html; charset=utf-8' : null);
    window.history.replaceState({}, '', '/o/camp-1/tok-1');
    const post503: Record<string, unknown> = {
      xhr: { status: 503, responseText: '<div>busy</div>', getResponseHeader: htmlHeader },
      elt: form,
      target: document.body,
      requestConfig: { verb: 'post', elt: form },
      shouldSwap: false,
      isError: true,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: post503 }));
    expect(post503.shouldSwap).toBe(true);
    expect(post503.isError).toBe(false);
    expect(post503.target).toBe(errorSlot);
    expect(post503.swapOverride).toBe('innerHTML');

    const getOffer503Target = document.createElement('div');
    const getOffer503: Record<string, unknown> = {
      xhr: { status: 503, responseText: '<div>busy</div>', getResponseHeader: htmlHeader },
      target: getOffer503Target,
      requestConfig: { verb: 'get' },
      shouldSwap: true,
      isError: true,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: getOffer503 }));
    expect(getOffer503.shouldSwap).toBe(false);
    expect(getOffer503.isError).toBe(false);
    expect(getOffer503Target.textContent).toContain(PUBLIC_BUSY_TITLE);
    expect(getOffer503Target.textContent).toContain(PUBLIC_BUSY_BODY);
    expect(getOffer503Target.textContent).not.toContain(PUBLIC_UNAVAILABLE_TITLE);

    const reloadSpy = vi.fn();
    vi.stubGlobal('location', { ...window.location, reload: reloadSpy });
    (getOffer503Target.querySelector('button') as HTMLButtonElement).click();
    expect(reloadSpy).toHaveBeenCalledTimes(1);
    vi.unstubAllGlobals();

    window.history.replaceState({}, '', '/r/camp-1/ord-1/rcpt-1');
    const receipt503: Record<string, unknown> = {
      xhr: { status: 503, responseText: '<div>retry receipt</div>', getResponseHeader: htmlHeader },
      target: document.body,
      requestConfig: { verb: 'get' },
      shouldSwap: false,
      isError: true,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: receipt503 }));
    expect(receipt503.shouldSwap).toBe(true);
    expect(receipt503.isError).toBe(false);
  });

  it('exports authEpoch helpers and stops propagation on stale beforeSwap events', () => {
    mountBridge();
    const initialEpoch = getAuthEpoch();
    const xhr = Object.assign(new EventTarget(), {
      abort: vi.fn(),
      status: 200,
      getResponseHeader: () => 'text/html',
    }) as unknown as XMLHttpRequest;
    expect(isStaleAuthXhr(undefined)).toBe(false);
    expect(isStaleAuthXhr(xhr)).toBe(false);

    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', {
        detail: { target: document.body, xhr, requestConfig: { path: '/api/ui/units' } },
      }),
    );
    expect(isStaleAuthXhr(xhr)).toBe(false);
    clearCachedToken();
    expect(getAuthEpoch()).toBe(initialEpoch + 1);
    expect(isStaleAuthXhr(xhr)).toBe(true);

    const trailingListener = vi.fn();
    document.body.addEventListener('htmx:beforeSwap', trailingListener);
    const staleAuthDetail: Record<string, unknown> = {
      xhr,
      target: document.body,
      shouldSwap: true,
      isError: true,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: staleAuthDetail }));
    expect(staleAuthDetail.shouldSwap).toBe(false);
    expect(staleAuthDetail.isError).toBe(false);
    expect(trailingListener).not.toHaveBeenCalled();

    const renderXhr = Object.assign(new EventTarget(), {
      status: 200,
      getResponseHeader: () => 'text/html',
    }) as unknown as XMLHttpRequest;
    vi.mocked(router.consumeTargetRenderSeq).mockReturnValueOnce(5);
    vi.mocked(router.getCurrentRenderSeq).mockReturnValue(6);
    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', {
        detail: { target: document.body, xhr: renderXhr, requestConfig: { path: '/public/page' } },
      }),
    );
    const staleRenderDetail: Record<string, unknown> = {
      xhr: renderXhr,
      target: document.body,
      shouldSwap: true,
      isError: true,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: staleRenderDetail }));
    expect(staleRenderDetail.shouldSwap).toBe(false);
    expect(staleRenderDetail.isError).toBe(false);
    expect(trailingListener).not.toHaveBeenCalled();
    document.body.removeEventListener('htmx:beforeSwap', trailingListener);
  });

  it('respects HX-Retarget on 409 HTML swaps, falls back JSON 404 mutations to hx-target-422, and restores drawer on inline/MFA errors', () => {
    mountBridge();
    document.body.innerHTML =
      '<div id="kw-main-content"></div><div id="tiny-err"></div><div id="form-err"></div><div id="err-404"></div>' +
      '<form id="retarget-form" hx-target-409="#tiny-err" hx-target-422="#form-err"><button type="submit" id="save-btn">Save</button></form>' +
      '<form id="explicit-404-form" hx-target-404="#err-404" hx-target-422="#form-err"><button type="submit" id="del-btn">Del</button></form>';
    const main = document.getElementById('kw-main-content')!;
    const tinyErr = document.getElementById('tiny-err')!;
    const formErr = document.getElementById('form-err')!;
    const err404 = document.getElementById('err-404')!;
    const saveBtn = document.getElementById('save-btn')!;
    const delBtn = document.getElementById('del-btn')!;

    const retargetDetail: Record<string, unknown> = {
      xhr: {
        status: 409,
        responseText: '<div>refreshed</div>',
        getResponseHeader: (h: string) => {
          if (h === 'Content-Type') return 'text/html; charset=utf-8';
          if (h === 'HX-Retarget') return '#kw-main-content';
          return null;
        },
      },
      elt: saveBtn,
      target: main,
      shouldSwap: false,
      isError: true,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: retargetDetail }));
    expect(retargetDetail.shouldSwap).toBe(true);
    expect(retargetDetail.isError).toBe(false);
    expect(retargetDetail.target).toBe(main);
    expect(retargetDetail.swapOverride).toBeUndefined();

    const html404NoOptIn: Record<string, unknown> = {
      xhr: {
        status: 404,
        responseText: '<div>missing</div>',
        getResponseHeader: (h: string) => (h === 'Content-Type' ? 'text/html; charset=utf-8' : null),
      },
      elt: saveBtn,
      target: main,
      shouldSwap: false,
      isError: true,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: html404NoOptIn }));
    expect(html404NoOptIn.shouldSwap).toBe(false);

    const html404OptInHeader: Record<string, unknown> = {
      xhr: {
        status: 404,
        responseText: '<div class="kw-unit-not-found">Unit Not Found</div>',
        getResponseHeader: (h: string) => {
          if (h === 'Content-Type') return 'text/html; charset=utf-8';
          if (h === 'X-KW-Swap-404') return '1';
          if (h === 'HX-Retarget') return '#kw-main-content';
          return null;
        },
      },
      elt: document.createElement('div'),
      target: main,
      shouldSwap: false,
      isError: true,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: html404OptInHeader }));
    expect(html404OptInHeader.shouldSwap).toBe(true);
    expect(html404OptInHeader.isError).toBe(false);
    expect(html404OptInHeader.target).toBe(main);

    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: {
            status: 404,
            responseText: JSON.stringify({ message: 'Unit not found' }),
            getResponseHeader: () => 'application/json',
          },
          elt: saveBtn,
          target: saveBtn,
          requestConfig: { verb: 'post', path: '/api/v1/units/u1', headers: {} },
        },
      }),
    );
    expect(formErr.textContent).toContain('Unit not found');
    expect(tinyErr.textContent).toBe('');
    expect(document.getElementById('kw-toast-region')?.textContent).toContain('Unit not found');

    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: {
            status: 404,
            responseText: JSON.stringify({ message: 'Explicit slot' }),
            getResponseHeader: () => 'application/json',
          },
          elt: delBtn,
          target: delBtn,
          requestConfig: { verb: 'delete', path: '/api/v1/units/u1', headers: {} },
        },
      }),
    );
    expect(err404.textContent).toContain('Explicit slot');

    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: {
            status: 404,
            responseText: JSON.stringify({ message: 'No source element' }),
            getResponseHeader: () => 'application/json',
          },
          target: main,
          requestConfig: { verb: 'post', path: '/api/v1/units/u1', headers: {} },
        },
      }),
    );
    expect(document.getElementById('kw-toast-region')?.textContent).toContain('No source element');
    expect(tinyErr.textContent).toBe('');

    const drawer = document.createElement('aside');
    drawer.className = 'kw-drawer';
    drawer.setAttribute('aria-hidden', 'true');
    drawer.setAttribute('data-kw-modal-aria-hidden', '');
    document.body.appendChild(drawer);
    main.innerHTML = '<dialog open></dialog>';
    renderInlineError(main, 500, JSON.stringify({ message: 'Boom' }), '/units');
    expect(drawer.hasAttribute('aria-hidden')).toBe(false);

    drawer.setAttribute('aria-hidden', 'true');
    drawer.setAttribute('data-kw-modal-aria-hidden', '');
    main.innerHTML = '<dialog open></dialog>';
    renderMfaRequiredState(main);
    expect(drawer.hasAttribute('aria-hidden')).toBe(false);
  });

  it('clears HTMX history sessionStorage keys on clearAuthShellState and tolerates restricted storage', () => {
    sessionStorage.setItem('htmx-history-cache', 'cached-dom');
    sessionStorage.setItem('htmx-current-path-for-history', '/units/UNIT%231');
    clearAuthShellState();
    expect(sessionStorage.getItem('htmx-history-cache')).toBeNull();
    expect(sessionStorage.getItem('htmx-current-path-for-history')).toBeNull();

    vi.spyOn(Storage.prototype, 'removeItem').mockImplementationOnce(() => {
      throw new Error('storage restricted');
    });
    expect(() => clearAuthShellState()).not.toThrow();
  });

  it('dispatches kw:auth-cleared before removing the shell frame so nested islands can wipe state', () => {
    const frame = document.createElement('div');
    frame.id = SHELL_FRAME_ID;
    const child = document.createElement('div');
    frame.appendChild(child);
    document.body.appendChild(frame);

    const events: string[] = [];
    const onCleared = () => {
      events.push(document.getElementById(SHELL_FRAME_ID) ? 'cleared-before-remove' : 'cleared-after-remove');
    };
    document.addEventListener('kw:auth-cleared', onCleared);
    clearAuthShellState();
    document.removeEventListener('kw:auth-cleared', onCleared);

    expect(events).toEqual(['cleared-before-remove']);
    expect(document.getElementById(SHELL_FRAME_ID)).toBeNull();
  });

  it('routes failed Load More requests to hx-target-error without wiping list containers', () => {
    mountBridge();
    document.body.innerHTML =
      '<div id="kw-inventory-error"></div>' +
      '<table><tbody id="kw-movements-tbody"><tr id="existing-row"><td>Existing</td></tr></tbody></table>' +
      '<button id="load-more-mov" hx-target="#kw-movements-tbody" hx-target-error="#kw-inventory-error">Load More</button>' +
      '<div id="kw-fulfillment-error"></div>' +
      '<div id="kw-orders-list"><article id="existing-order">Order 1</article></div>' +
      '<button id="load-more-ord" hx-target="#kw-orders-list" hx-target-error="#kw-fulfillment-error">Load More Orders</button>';

    const tbody = document.getElementById('kw-movements-tbody')!;
    const movBtn = document.getElementById('load-more-mov')!;
    const movErr = document.getElementById('kw-inventory-error')!;
    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeSwap', {
        detail: {
          xhr: {
            status: 500,
            responseText: JSON.stringify({ message: 'Movements down' }),
            getResponseHeader: () => '',
          },
          elt: movBtn,
          target: tbody,
          requestConfig: { verb: 'get', elt: movBtn },
          shouldSwap: true,
          isError: true,
        },
      }),
    );
    expect(document.getElementById('existing-row')).not.toBeNull();
    expect(movErr.querySelector('[role="alert"]')?.textContent).toContain('Movements down');

    // Retrying Load More clears the prior hx-target-error alert before the request starts.
    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', {
        detail: {
          xhr: new XMLHttpRequest(),
          elt: movBtn,
          target: tbody,
          requestConfig: { path: '/api/ui/inventory/unit-campaigns/uc1/movements?append=1', elt: movBtn },
        },
      }),
    );
    expect(movErr.textContent).toBe('');

    const ordersList = document.getElementById('kw-orders-list')!;
    const ordBtn = document.getElementById('load-more-ord')!;
    const ordErr = document.getElementById('kw-fulfillment-error')!;
    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: {
            status: 404,
            responseText: JSON.stringify({ message: 'Orders missing' }),
            getResponseHeader: () => '',
          },
          elt: ordBtn,
          target: ordersList,
          requestConfig: {
            verb: 'get',
            path: '/api/ui/inventory/unit-campaigns/uc1/fulfillment',
            headers: {},
            elt: ordBtn,
          },
        },
      }),
    );
    expect(document.getElementById('existing-order')).not.toBeNull();
    expect(ordErr.querySelector('[role="alert"]')?.textContent).toContain('Orders missing');

    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', {
        detail: {
          xhr: new XMLHttpRequest(),
          elt: ordBtn,
          target: ordersList,
          requestConfig: { path: '/api/ui/inventory/unit-campaigns/uc1/fulfillment?append=1', elt: ordBtn },
        },
      }),
    );
    expect(ordErr.textContent).toBe('');

    const missingBtn = document.createElement('button');
    missingBtn.setAttribute('hx-target-error', '#does-not-exist');
    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', {
        detail: {
          xhr: new XMLHttpRequest(),
          elt: missingBtn,
          target: tbody,
          requestConfig: { path: '/api/ui/inventory/unit-campaigns/uc1/movements?append=1', elt: missingBtn },
        },
      }),
    );
    const fallbackTarget = document.createElement('div');
    fallbackTarget.textContent = 'Keep existing content';
    renderInlineError(fallbackTarget, 500, JSON.stringify({ message: 'Fallback' }), '/units', missingBtn);
    expect(fallbackTarget.textContent).toBe('Keep existing content');
    expect(document.getElementById('kw-toast-region')?.textContent).toContain(GENERIC_ERROR_TOAST);
  });

  it('resolves hash IDs safely via getElementById and catches invalid CSS selectors', () => {
    document.body.innerHTML =
      '<div id="valid-id"></div><div id="UNIT#1"></div><div id="123"></div><div class="slot" data-k="1"></div>';

    expect(resolveSelectorElement(null)).toBeNull();
    expect(resolveSelectorElement('')).toBeNull();
    expect(resolveSelectorElement('#valid-id')).toBe(document.getElementById('valid-id'));
    expect(resolveSelectorElement('#UNIT#1')).toBe(document.getElementById('UNIT#1'));
    expect(resolveSelectorElement('#123')).toBe(document.getElementById('123'));
    expect(resolveSelectorElement('#does-not-exist')).toBeNull();
    expect(resolveSelectorElement('#UNIT#missing')).toBeNull();
    expect(resolveSelectorElement('.slot[data-k="1"]')).toBe(document.querySelector('.slot'));
    expect(resolveSelectorElement('[invalid')).toBeNull();
  });

  it('consolidates error slot fallback and records render/auth state before clearing error slot', () => {
    mountBridge();
    document.body.innerHTML =
      '<div id="err-fallback"></div>' +
      '<form id="err-form" hx-target-error="#err-fallback"><button id="err-btn" type="submit">Go</button></form>';
    const errFallback = document.getElementById('err-fallback')!;
    const errBtn = document.getElementById('err-btn')!;

    const swapDetail: Record<string, unknown> = {
      xhr: {
        status: 422,
        responseText: '<p>bad</p>',
        getResponseHeader: (h: string) => (h === 'Content-Type' ? 'text/html' : null),
      },
      elt: errBtn,
      target: document.body,
      shouldSwap: false,
      isError: true,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: swapDetail }));
    expect(swapDetail.target).toBe(errFallback);
    expect(swapDetail.shouldSwap).toBe(true);

    document.body.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: {
          xhr: {
            status: 422,
            responseText: JSON.stringify({ message: 'Fallback mutation error' }),
            getResponseHeader: () => 'application/json',
          },
          elt: errBtn,
          target: errBtn,
          requestConfig: { verb: 'post', path: '/api/v1/units/u1', headers: {} },
        },
      }),
    );
    expect(errFallback.textContent).toContain('Fallback mutation error');

    const callOrder: string[] = [];
    const spyBtn = document.createElement('button');
    spyBtn.closest = () => {
      callOrder.push('clearSourceErrorSlot');
      return null;
    };
    const xhr = Object.assign(new EventTarget(), { abort: vi.fn(), status: 200 }) as unknown as XMLHttpRequest;
    vi.mocked(router.consumeTargetRenderSeq).mockImplementationOnce(() => {
      callOrder.push('recordRequestRenderSeq');
      return 7;
    });
    document.body.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', {
        detail: { target: document.body, xhr, elt: spyBtn, requestConfig: { path: '/api/ui/units' } },
      }),
    );
    expect(callOrder).toEqual(['recordRequestRenderSeq', 'clearSourceErrorSlot']);
    clearCachedToken();
    expect(isStaleAuthXhr(xhr)).toBe(true);
  });

  it('prefers hx-target-error over hx-target-422 for network and non-422 errors while keeping hx-target-422 for 422', () => {
    mountBridge();
    document.body.innerHTML =
      '<div id="slot-error"></div>' +
      '<div id="slot-422"></div>' +
      '<form hx-target-error="#slot-error" hx-target-422="#slot-422">' +
      '<button id="dual-btn" type="submit">Submit</button>' +
      '</form>';
    const slotError = document.getElementById('slot-error')!;
    const slot422 = document.getElementById('slot-422')!;
    const dualBtn = document.getElementById('dual-btn')!;

    document.body.dispatchEvent(
      new CustomEvent('htmx:sendError', {
        detail: { elt: dualBtn, requestConfig: { elt: dualBtn } },
      }),
    );
    expect(slotError.textContent).toContain('Network error');
    expect(slot422.textContent).toBe('');

    slotError.innerHTML = '';
    const swap429: Record<string, unknown> = {
      xhr: {
        status: 429,
        responseText: '<p>rate limited</p>',
        getResponseHeader: (h: string) => (h === 'Content-Type' ? 'text/html' : null),
      },
      elt: dualBtn,
      target: document.body,
      shouldSwap: false,
      isError: true,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: swap429 }));
    expect(swap429.target).toBe(slotError);

    const swap422: Record<string, unknown> = {
      xhr: {
        status: 422,
        responseText: '<p>invalid</p>',
        getResponseHeader: (h: string) => (h === 'Content-Type' ? 'text/html' : null),
      },
      elt: dualBtn,
      target: document.body,
      shouldSwap: false,
      isError: true,
    };
    document.body.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: swap422 }));
    expect(swap422.target).toBe(slot422);
  });
});
