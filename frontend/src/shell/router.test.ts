/* cspell:ignore appbar tablist tabpanel */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import htmx from 'htmx.org';
import * as authUtils from '../lib/authUtils';
import * as devFooter from './devFooter';
import * as bridge from './htmxBridge';
import {
  closeModalDialog,
  consumeTargetRenderSeq,
  getCurrentRenderSeq,
  installRouterListeners,
  navigate,
  normalizeCanonicalUrl,
  openModalDialog,
  renderCurrentRoute,
  resolveRoute,
  restoreModalDrawerIfNoOpenDialog,
  rotateFormIdempotencyKey,
  seedTargetRenderSeq,
  setModalDrawerHidden,
  stripIdPrefix,
  syncActiveNav,
} from './router';

vi.mock('aws-amplify/auth', () => ({
  signOut: vi.fn().mockResolvedValue(undefined),
  fetchAuthSession: vi.fn().mockResolvedValue({}),
}));

vi.mock('htmx.org', () => ({
  default: {
    ajax: vi.fn().mockResolvedValue(undefined),
    trigger: vi.fn(),
    process: vi.fn(),
    config: {},
  },
}));

function installMockShellFrame(mainTarget?: HTMLElement): HTMLElement {
  const frame = document.createElement('div');
  frame.id = bridge.SHELL_FRAME_ID;
  const header = document.createElement('header');
  header.className = 'kw-appbar';
  const main = mainTarget ?? document.createElement('main');
  main.id = bridge.MAIN_CONTENT_ID;
  frame.append(header, main);
  return frame;
}

describe('shell/router', () => {
  const origScrollTo = Object.getOwnPropertyDescriptor(window, 'scrollTo');
  let disposeRouter: (() => void) | null = null;

  const mountRouter = () => {
    disposeRouter?.();
    disposeRouter = installRouterListeners();
    return disposeRouter;
  };

  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '<div id="app"></div>';
    document.head.querySelector('meta[name="robots"]')?.remove();
    window.history.replaceState({}, '', '/');
    window.scrollTo = vi.fn();
    vi.spyOn(bridge, 'refreshIdToken').mockResolvedValue('token-abc');
    vi.spyOn(bridge, 'redirectToLogin').mockImplementation(() => {});
    vi.spyOn(authUtils, 'handleSignOutAndRedirect').mockResolvedValue(undefined);
  });

  afterEach(() => {
    disposeRouter?.();
    disposeRouter = null;
    if (origScrollTo) {
      Object.defineProperty(window, 'scrollTo', origScrollTo);
    } else {
      delete (window as unknown as Record<string, unknown>).scrollTo;
    }
    document.body.innerHTML = '';
    document.head.querySelector('meta[name="robots"]')?.remove();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('resolves static, public, authenticated, and unknown routes', () => {
    expect(resolveRoute('/')).toEqual({ kind: 'static', page: 'landing' });
    expect(resolveRoute('/privacy/')).toEqual({ kind: 'static', page: 'privacy' });
    expect(resolveRoute('/story')).toEqual({ kind: 'static', page: 'story' });
    expect(resolveRoute('/login')).toEqual({ kind: 'static', page: 'login' });
    expect(resolveRoute('/signup')).toEqual({ kind: 'static', page: 'signup' });
    expect(resolveRoute('/forgot-password')).toEqual({ kind: 'static', page: 'forgot-password' });

    expect(resolveRoute('/o/camp-1/tok-1')).toEqual({
      kind: 'public-api',
      apiPath: '/api/public/offers/camp-1/tok-1',
    });
    expect(resolveRoute('/r/camp-1/123/rcpt')).toEqual({
      kind: 'public-api',
      apiPath: '/api/public/receipts/camp-1/123/rcpt',
    });

    expect(resolveRoute('/home')).toEqual({ kind: 'authed', apiPath: '/api/ui/account/home' });
    expect(resolveRoute('/scouts/PROFILE%23abc/campaigns')).toEqual({
      kind: 'authed',
      shellPath: '/api/ui/profiles/abc/campaigns-shell',
      apiPath: '/api/ui/campaigns/by-profile/abc',
      panelId: 'kw-profile-campaigns-panel',
    });
    expect(resolveRoute('/scouts/PROFILE#raw/manage')).toEqual({
      kind: 'authed',
      apiPath: '/api/ui/profiles/raw/manage',
    });
    expect(resolveRoute('/scouts/p1/campaigns/c1')).toEqual({
      kind: 'authed',
      shellPath: '/api/ui/campaigns/c1/shell?tab=orders',
      apiPath: '/api/ui/campaigns/c1/orders',
    });
    expect(resolveRoute('/scouts/p1/campaigns/c1/orders')).toEqual({
      kind: 'authed',
      shellPath: '/api/ui/campaigns/c1/shell?tab=orders',
      apiPath: '/api/ui/campaigns/c1/orders',
    });
    expect(resolveRoute('/scouts/p1/campaigns/c1/reports')).toEqual({
      kind: 'authed',
      shellPath: '/api/ui/campaigns/c1/shell?tab=reports',
      apiPath: '/api/ui/campaigns/c1/reports',
      panelBootstrap: true,
    });
    expect(resolveRoute('/scouts/p1/campaigns/c1/settings')).toEqual({
      kind: 'authed',
      shellPath: '/api/ui/campaigns/c1/shell?tab=settings',
      apiPath: '/api/ui/campaigns/c1/settings',
      panelBootstrap: true,
    });
    expect(resolveRoute('/scouts/p1/campaigns/c1/orders/new')).toEqual({
      kind: 'authed',
      shellPath: '/api/ui/campaigns/c1/shell?tab=orders',
      apiPath: '/api/ui/campaigns/c1/orders/new',
    });
    expect(resolveRoute('/scouts/p1/campaigns/c1/orders/o1/edit')).toEqual({
      kind: 'authed',
      shellPath: '/api/ui/campaigns/c1/shell?tab=orders',
      apiPath: '/api/ui/campaigns/orders/o1/edit?campaignId=c1',
    });
    expect(resolveRoute('/catalogs/CATALOG%231/preview')).toEqual({
      kind: 'authed',
      apiPath: '/api/ui/catalogs/1/preview',
    });
    expect(resolveRoute('/units')).toEqual({ kind: 'authed', apiPath: '/api/ui/units' });
    expect(resolveRoute('/join')).toEqual({ kind: 'authed', apiPath: '/api/ui/units/join' });
    expect(resolveRoute('/join/ABCD1234')).toEqual({
      kind: 'authed',
      apiPath: '/api/ui/units/join?code=ABCD1234',
    });
    for (const tab of ['settings', 'access', 'payments', 'campaigns']) {
      const expected = {
        kind: 'authed',
        shellPath: `/api/ui/units/u1/shell?tab=${tab}`,
        apiPath: `/api/ui/units/u1/tab/${tab}`,
        panelId: 'kw-unit-tab-panel',
        shellKey: 'unit|UNIT#u1',
        activeTab: tab,
      };
      expect(resolveRoute(`/units/u1/${tab}`)).toEqual(expected);
      expect(resolveRoute(`/units/UNIT%23u1/${tab}`)).toEqual(expected);
    }
    expect(resolveRoute('/units/u1')).toEqual({
      kind: 'authed',
      shellPath: '/api/ui/units/u1/shell?tab=settings',
      apiPath: '/api/ui/units/u1/tab/settings',
      panelId: 'kw-unit-tab-panel',
      shellKey: 'unit|UNIT#u1',
      activeTab: 'settings',
    });
    expect(resolveRoute('/units/UNIT%231')).toEqual({
      kind: 'authed',
      shellPath: '/api/ui/units/1/shell?tab=settings',
      apiPath: '/api/ui/units/1/tab/settings',
      panelId: 'kw-unit-tab-panel',
      shellKey: 'unit|UNIT#1',
      activeTab: 'settings',
    });
    expect(resolveRoute('/accept-invite')).toEqual({
      kind: 'authed',
      apiPath: '/api/ui/account/accept-invite?mode=profile',
    });
    for (const mode of ['profile', 'unit', 'unit-campaign']) {
      expect(resolveRoute(`/accept-invite/${mode}`)).toEqual({
        kind: 'authed',
        apiPath: `/api/ui/account/accept-invite?mode=${mode}`,
      });
      expect(resolveRoute(`/accept-invite/${mode}/CODE-1`)).toEqual({
        kind: 'authed',
        apiPath: `/api/ui/account/accept-invite?mode=${mode}&code=CODE-1`,
      });
    }
    expect(resolveRoute('/accept-invite/bogus')).toEqual({ kind: 'unknown' });
    expect(resolveRoute('/show-sells')).toEqual({
      kind: 'authed',
      apiPath: '/api/ui/show-and-sells/hub',
    });
    expect(resolveRoute('/show-sells/past')).toEqual({
      kind: 'authed',
      apiPath: '/api/ui/show-and-sells/hub?past=1',
    });
    expect(resolveRoute('/campaign-reports')).toEqual({
      kind: 'authed',
      apiPath: '/api/ui/datasets/campaign-reports',
    });
    expect(resolveRoute('/campaign-reports/scout')).toEqual({
      kind: 'authed',
      apiPath: '/api/ui/datasets/campaign-reports?mode=scout',
    });
    expect(resolveRoute('/campaign-reports/unit')).toEqual({
      kind: 'authed',
      apiPath: '/api/ui/datasets/campaign-reports?mode=unit',
    });
    expect(resolveRoute('/campaign-reports/unit/UNIT%23u1')).toEqual({
      kind: 'authed',
      apiPath: '/api/ui/datasets/campaign-reports?mode=unit&unitId=u1',
    });
    expect(resolveRoute('/campaign-reports/unit/u1/uc1')).toEqual({
      kind: 'authed',
      apiPath: '/api/ui/datasets/campaign-reports?mode=unit&unitId=u1&unitCampaignId=uc1',
    });
    expect(resolveRoute('/campaign-reports/scout/PROFILE%23p1')).toEqual({
      kind: 'authed',
      apiPath: '/api/ui/datasets/campaign-reports?mode=scout&profileId=p1',
    });
    expect(resolveRoute('/campaign-reports/scout/PROFILE%23p1/CAMPAIGN%23c1/')).toEqual({
      kind: 'authed',
      apiPath: '/api/ui/datasets/campaign-reports?mode=scout&profileId=p1&campaignId=c1',
    });
    expect(resolveRoute('/campaign-reports/other/path')).toEqual({
      kind: 'authed',
      apiPath: '/api/ui/datasets/campaign-reports',
    });
    expect(resolveRoute('/show-sells/EVENT%23ev9')).toEqual({
      kind: 'authed',
      apiPath: '/api/ui/show-and-sells/hub/ev9',
    });
    expect(resolveRoute('/show-sells/ev-raw/')).toEqual({
      kind: 'authed',
      apiPath: '/api/ui/show-and-sells/hub/ev-raw',
    });
    expect(resolveRoute('/units/UNIT%231/campaigns/UC%232')).toEqual({
      kind: 'authed',
      shellPath: '/api/ui/units/1/campaigns/2/shell?tab=stock',
      apiPath: '/api/ui/inventory/unit-campaigns/2/stock',
      panelId: 'kw-uc-tab-panel',
      shellKey: 'UNIT#1|UC#2',
      activeTab: 'stock',
    });
    expect(resolveRoute('/campaigns/CAMPAIGN%231/opportunities/')).toEqual({ kind: 'unknown' });
    expect(resolveRoute('/units/u1/campaigns/uc1/unknown')).toEqual({ kind: 'unknown' });
    expect(resolveRoute('/units/u1/campaigns/uc1/toString')).toEqual({ kind: 'unknown' });
    expect(resolveRoute('/units/u-1/reports')).toEqual({ kind: 'unknown' });
    expect(resolveRoute('/admin/user-data/ACCOUNT%239')).toEqual({
      kind: 'authed',
      shellPath: '/api/ui/admin/users/9/shell?defer=1',
      apiPath: '/api/ui/admin/users/9/tab/profiles?counts=1',
      panelId: 'kw-user-data-tab-panel',
    });
    expect(resolveRoute('/does-not-exist')).toEqual({ kind: 'unknown' });
  });

  it('renders static pages and falls back unknown paths to landing', async () => {
    await renderCurrentRoute('/privacy');
    expect(document.body.textContent).toContain('Privacy Policy');

    await renderCurrentRoute('/story');
    expect(document.body.textContent).toContain('The Story of KernelWorx');

    await renderCurrentRoute('/login');
    expect(document.querySelector('kw-auth-form')?.getAttribute('data-mode')).toBe('login');

    await renderCurrentRoute('/missing');
    expect(window.location.pathname).toBe('/');
    expect(document.body.textContent).toContain('Use it on your own.');
  });

  it('injects noindex, unmounts dev footer for public routes, and restores on other routes', async () => {
    const unmountSpy = vi.spyOn(devFooter, 'unmountDevFooter').mockImplementation(() => {});
    const mountSpy = vi.spyOn(devFooter, 'mountDevFooter').mockImplementation(() => null);
    await renderCurrentRoute('/o/camp-1/tok-1');
    expect(document.head.querySelector('meta[name="robots"]')?.getAttribute('content')).toBe('noindex, nofollow');
    expect(unmountSpy).toHaveBeenCalledTimes(1);
    expect(document.querySelector('[role="progressbar"]')).not.toBeNull();
    expect(htmx.ajax).toHaveBeenCalledWith(
      'get',
      '/api/public/offers/camp-1/tok-1',
      expect.objectContaining({ headers: { 'HX-Request': 'true' } }),
    );

    await renderCurrentRoute('/story');
    expect(document.head.querySelector('meta[name="robots"]')).toBeNull();
    expect(mountSpy).toHaveBeenCalledTimes(1);
  });

  it('redirects unauthenticated users to login for protected routes', async () => {
    vi.spyOn(bridge, 'refreshIdToken').mockResolvedValueOnce(null);
    await renderCurrentRoute('/scouts');
    expect(bridge.redirectToLogin).toHaveBeenCalledTimes(1);
    expect(htmx.ajax).not.toHaveBeenCalled();
  });

  it('loads shell frame once with appbar verification, reuses it, and verifies mounted panels before apiPath', async () => {
    vi.mocked(htmx.ajax).mockImplementationOnce(async (_verb, _url, opts) => {
      const target = (opts as { target: HTMLElement }).target;
      target.innerHTML = `<header class="kw-appbar"></header><main id="${bridge.MAIN_CONTENT_ID}"></main>`;
    });
    await renderCurrentRoute('/home');
    expect(htmx.ajax).toHaveBeenCalledTimes(2);
    expect(document.getElementById(bridge.SHELL_FRAME_ID)).not.toBeNull();
    expect(htmx.ajax).toHaveBeenLastCalledWith(
      'get',
      '/api/ui/account/home',
      expect.objectContaining({ source: document.getElementById(bridge.MAIN_CONTENT_ID) }),
    );

    // Failed shellPath must NOT fall back to calling apiPath on mainEl.
    vi.mocked(htmx.ajax).mockClear();
    await renderCurrentRoute('/scouts/p1/campaigns/c1/orders');
    expect(htmx.ajax).toHaveBeenCalledTimes(1);
    expect(htmx.ajax).toHaveBeenCalledWith('get', '/api/ui/campaigns/c1/shell?tab=orders', expect.anything());

    vi.mocked(htmx.ajax).mockClear();
    vi.mocked(htmx.ajax).mockImplementationOnce(async (_verb, _url, opts) => {
      const target = (opts as { target: HTMLElement }).target;
      expect(target.getAttribute('hx-indicator')).toBe('head');
      target.innerHTML = '<div data-kw-profile-campaigns-panel></div>';
    });
    await renderCurrentRoute('/scouts/p1/campaigns');
    expect(htmx.ajax).toHaveBeenCalledWith('get', '/api/ui/profiles/p1/campaigns-shell', expect.anything());
    expect(htmx.ajax).toHaveBeenCalledWith('get', '/api/ui/campaigns/by-profile/p1', expect.anything());
    expect(document.getElementById(bridge.MAIN_CONTENT_ID)?.hasAttribute('hx-indicator')).toBe(false);

    vi.mocked(htmx.ajax).mockClear();
    vi.mocked(htmx.ajax).mockImplementationOnce(async (_verb, _url, opts) => {
      const target = (opts as { target: HTMLElement }).target;
      target.innerHTML = '<div data-kw-unit-campaign-panel></div>';
    });
    await renderCurrentRoute('/units/u1/campaigns/uc1/stock');
    expect(htmx.ajax).toHaveBeenCalledWith(
      'get',
      '/api/ui/units/u1/campaigns/uc1/shell?tab=stock',
      expect.anything(),
    );
    expect(htmx.ajax).toHaveBeenCalledWith('get', '/api/ui/inventory/unit-campaigns/uc1/stock', expect.anything());

    vi.mocked(htmx.ajax).mockClear();
    vi.mocked(htmx.ajax).mockImplementationOnce(async (_verb, _url, opts) => {
      const target = (opts as { target: HTMLElement }).target;
      target.innerHTML =
        '<div id="kw-user-data-tab-panel"><h6>Seller Profiles</h6><span role="progressbar"></span></div>';
    });
    await renderCurrentRoute('/admin/user-data/acc-1');
    const panel = document.getElementById('kw-user-data-tab-panel');
    expect(panel?.querySelector('h6')?.textContent).toBe('Seller Profiles');
    expect(panel?.querySelector('[role="progressbar"]')).not.toBeNull();
    expect(htmx.ajax).toHaveBeenCalledWith('get', '/api/ui/admin/users/acc-1/shell?defer=1', expect.anything());
    expect(htmx.ajax).toHaveBeenCalledWith('get', '/api/ui/admin/users/acc-1/tab/profiles?counts=1', expect.anything());
  });

  it('suppresses abort rejections, renders non-stale network errors, and uses silent bootstrap indicators', async () => {
    const app = document.getElementById('app')!;
    app.appendChild(installMockShellFrame());
    const main = document.getElementById(bridge.MAIN_CONTENT_ID)!;

    const abortErr = Object.assign(new Error('Request aborted'), { name: 'AbortError' });
    vi.mocked(htmx.ajax).mockRejectedValueOnce(abortErr);
    await renderCurrentRoute('/home');
    expect(main.querySelector('[role="alert"]')).toBeNull();

    vi.mocked(htmx.ajax).mockRejectedValueOnce(new Error('offline boom'));
    await renderCurrentRoute('/home');
    expect(main.textContent).toContain('offline boom');

    vi.mocked(htmx.ajax).mockRejectedValueOnce('plain failure');
    await renderCurrentRoute('/home');
    expect(main.textContent).toContain('Network error');

    vi.mocked(htmx.ajax).mockClear();
    vi.mocked(htmx.ajax).mockImplementationOnce(async (_verb, _url, opts) => {
      const target = (opts as { target: HTMLElement }).target;
      target.innerHTML = '<div id="kw-campaign-tab-panel"></div>';
    });
    vi.mocked(htmx.ajax).mockImplementationOnce(async (_verb, _url, opts) => {
      const target = (opts as { target: HTMLElement }).target;
      expect(target.getAttribute('hx-indicator')).toBe('head');
    });
    await renderCurrentRoute('/scouts/p1/campaigns/c1/reports');
    expect(document.getElementById('kw-campaign-tab-panel')?.querySelector('[role="progressbar"]')).toBeNull();
    expect(document.getElementById('kw-campaign-tab-panel')?.hasAttribute('hx-indicator')).toBe(false);
  });

  it('handles navigate, popstate, and intercepted internal anchor clicks', async () => {
    mountRouter();
    navigate('/story');
    expect(window.location.pathname).toBe('/story');
    expect(window.scrollTo).toHaveBeenCalledWith(0, 0);
    await vi.waitFor(() => {
      expect(document.body.textContent).toContain('The Story of KernelWorx');
    });

    vi.mocked(window.scrollTo).mockClear();
    navigate('/story#faq');
    expect(window.scrollTo).not.toHaveBeenCalled();

    const link = document.createElement('a');
    link.href = '/privacy';
    link.textContent = 'Privacy';
    document.body.appendChild(link);
    link.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    expect(window.location.pathname).toBe('/privacy');

    const apiLink = document.createElement('a');
    apiLink.href = '/api/v1/export';
    document.body.appendChild(apiLink);
    const apiClick = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 });
    apiLink.dispatchEvent(apiClick);
    expect(apiClick.defaultPrevented).toBe(false);

    window.history.replaceState({}, '', '/login');
    window.dispatchEvent(new PopStateEvent('popstate'));
    await vi.waitFor(() => {
      expect(document.querySelector('kw-auth-form')).not.toBeNull();
    });

    const hashLink = document.createElement('a');
    hashLink.setAttribute('href', '#section');
    document.body.appendChild(hashLink);
    const hashClick = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 });
    hashLink.dispatchEvent(hashClick);
    expect(hashClick.defaultPrevented).toBe(false);

    const extLink = document.createElement('a');
    extLink.href = 'https://example.com/page';
    extLink.target = '_blank';
    document.body.appendChild(extLink);
    const extClick = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 });
    extLink.dispatchEvent(extClick);
    expect(extClick.defaultPrevented).toBe(false);

    const modLink = document.createElement('a');
    modLink.href = '/home';
    document.body.appendChild(modLink);
    const modClick = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0, ctrlKey: true });
    modLink.dispatchEvent(modClick);
    expect(modClick.defaultPrevented).toBe(false);

    const dataNavLink = document.createElement('a');
    dataNavLink.setAttribute('href', '/story');
    dataNavLink.setAttribute('data-nav', '');
    document.body.appendChild(dataNavLink);
    dataNavLink.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    expect(window.location.pathname).toBe('/story');

    const divEl = document.createElement('div');
    document.body.appendChild(divEl);
    divEl.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));

    const noHrefAnchor = document.createElement('a');
    document.body.appendChild(noHrefAnchor);
    const noHrefClick = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 });
    noHrefAnchor.dispatchEvent(noHrefClick);
    expect(noHrefClick.defaultPrevented).toBe(false);

    document.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
  });

  it('creates app root if missing, falls back on malformed encoding, and reuses loaded shell main', async () => {
    document.body.innerHTML = '';
    vi.mocked(htmx.ajax).mockImplementationOnce(async (_verb, _url, opts) => {
      const target = (opts as { target: HTMLElement }).target;
      target.innerHTML = `<header class="kw-appbar"></header><main id="${bridge.MAIN_CONTENT_ID}"></main>`;
    });
    await renderCurrentRoute('/scouts/%E0%A4%A/manage');
    expect(document.getElementById('app')).not.toBeNull();

    const realMain = document.getElementById(bridge.MAIN_CONTENT_ID)!;
    await renderCurrentRoute('/scouts/p1/campaigns/c1/orders');
    expect(document.getElementById(bridge.MAIN_CONTENT_ID)).toBe(realMain);

    navigate('/privacy', true);
    expect(window.location.pathname).toBe('/privacy');
    await vi.waitFor(() => expect(document.body.textContent).toContain('Privacy Policy'));

    expect(resolveRoute('/scouts/p1/campaigns/c1/unknown')).toEqual({ kind: 'unknown' });
    expect(resolveRoute('/units')).toEqual({ kind: 'authed', apiPath: '/api/ui/units' });
    expect(resolveRoute('/catalogs/c1/orders')).toEqual({ kind: 'unknown' });
  });

  it('intercepts [data-nav] button clicks and preserves hx-get buttons while syncing active nav', () => {
    mountRouter();

    const homeNav = document.createElement('button');
    homeNav.className = 'kw-nav-item';
    homeNav.setAttribute('data-nav', '/home');
    const scoutsNav = document.createElement('button');
    scoutsNav.className = 'kw-nav-item';
    scoutsNav.setAttribute('data-nav', '/scouts');
    scoutsNav.setAttribute('hx-get', '/api/ui/profiles');
    const child = document.createElement('span');
    child.textContent = 'My Scouts';
    scoutsNav.appendChild(child);
    document.body.append(homeNav, scoutsNav);

    syncActiveNav('/scouts/p1/campaigns');
    expect(scoutsNav.classList.contains('kw-nav-item--active')).toBe(true);
    expect(homeNav.classList.contains('kw-nav-item--active')).toBe(false);

    syncActiveNav('/campaigns/CAMP%231/opportunities');
    expect(scoutsNav.classList.contains('kw-nav-item--active')).toBe(false);
    expect(homeNav.classList.contains('kw-nav-item--active')).toBe(false);

    const loginBtn = document.createElement('button');
    loginBtn.type = 'button';
    loginBtn.setAttribute('data-nav', '/login');
    document.body.appendChild(loginBtn);
    const loginClick = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 });
    loginBtn.dispatchEvent(loginClick);
    expect(loginClick.defaultPrevented).toBe(true);
    expect(window.location.pathname).toBe('/login');

    const hxClick = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 });
    child.dispatchEvent(hxClick);
    expect(hxClick.defaultPrevented).toBe(false);
    expect(scoutsNav.classList.contains('kw-nav-item--active')).toBe(true);

    const emptyNavBtn = document.createElement('button');
    emptyNavBtn.setAttribute('data-nav', '');
    document.body.appendChild(emptyNavBtn);
    const emptyClick = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 });
    emptyNavBtn.dispatchEvent(emptyClick);
    expect(emptyClick.defaultPrevented).toBe(false);

    const unsafeNavBtn = document.createElement('button');
    unsafeNavBtn.setAttribute('data-nav', 'https://evil.example/steal');
    document.body.appendChild(unsafeNavBtn);
    const unsafeClick = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 });
    unsafeNavBtn.dispatchEvent(unsafeClick);
    expect(unsafeClick.defaultPrevented).toBe(false);
  });

  it('handles [data-action="signout"] via shared handleSignOutAndRedirect helper', async () => {
    const frame = document.createElement('div');
    frame.id = bridge.SHELL_FRAME_ID;
    const signOutBtn = document.createElement('button');
    signOutBtn.setAttribute('data-action', 'signout');
    frame.appendChild(signOutBtn);
    document.getElementById('app')?.appendChild(frame);

    mountRouter();
    signOutBtn.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));

    await vi.waitFor(() => {
      expect(authUtils.handleSignOutAndRedirect).toHaveBeenCalledTimes(1);
    });
  });

  it('toggles dialogs via [data-dialog-open] and [data-dialog-close] with and without native modal methods', () => {
    mountRouter();
    const dialog = document.createElement('dialog');
    dialog.id = 'test-dialog';
    const openBtn = document.createElement('button');
    openBtn.setAttribute('data-dialog-open', 'test-dialog');
    const closeBtn = document.createElement('button');
    closeBtn.setAttribute('data-dialog-close', 'test-dialog');
    const missingOpen = document.createElement('button');
    missingOpen.setAttribute('data-dialog-open', 'no-such-dialog');
    document.body.append(dialog, openBtn, closeBtn, missingOpen);

    openBtn.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    expect(dialog.hasAttribute('open')).toBe(true);
    closeBtn.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    expect(dialog.hasAttribute('open')).toBe(false);
    missingOpen.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));

    const showModal = vi.fn(() => dialog.setAttribute('open', ''));
    const close = vi.fn(() => dialog.removeAttribute('open'));
    dialog.showModal = showModal;
    dialog.close = close;
    openBtn.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    openBtn.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    expect(showModal).toHaveBeenCalledTimes(1);
    closeBtn.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    expect(close).toHaveBeenCalledTimes(1);
  });

  it('syncs floating label filled state and data-enable-submit-min on document input events', () => {
    mountRouter();
    const form = document.createElement('form');
    const field = document.createElement('div');
    field.className = 'kw-field kw-field--floating';
    const input = document.createElement('input');
    input.setAttribute('data-enable-submit-min', '3');
    const submit = document.createElement('button');
    submit.type = 'submit';
    submit.disabled = true;
    field.appendChild(input);
    form.append(field, submit);
    document.body.appendChild(form);

    input.value = 'ab';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    expect(field.classList.contains('kw-field--filled')).toBe(true);
    expect(submit.disabled).toBe(true);

    input.value = 'abc';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    expect(submit.disabled).toBe(false);

    input.value = '';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    expect(field.classList.contains('kw-field--filled')).toBe(false);
    expect(submit.disabled).toBe(true);

    const plain = document.createElement('input');
    document.body.appendChild(plain);
    plain.dispatchEvent(new Event('input', { bubbles: true }));
    document.body.dispatchEvent(new Event('input', { bubbles: true }));

    const areaWrap = document.createElement('div');
    areaWrap.className = 'kw-field kw-field--floating';
    const area = document.createElement('textarea');
    areaWrap.appendChild(area);
    document.body.appendChild(areaWrap);
    area.value = 'Note';
    area.dispatchEvent(new Event('input', { bubbles: true }));
    expect(areaWrap.classList.contains('kw-field--filled')).toBe(true);
    area.value = '';
    area.dispatchEvent(new Event('input', { bubbles: true }));
    expect(areaWrap.classList.contains('kw-field--filled')).toBe(false);

    const selectWrap = document.createElement('div');
    selectWrap.className = 'kw-field kw-field--floating';
    const select = document.createElement('select');
    select.innerHTML = '<option value="">None</option><option value="TX">TX</option>';
    selectWrap.appendChild(select);
    document.body.appendChild(selectWrap);
    select.value = 'TX';
    select.dispatchEvent(new Event('change', { bubbles: true }));
    expect(selectWrap.classList.contains('kw-field--filled')).toBe(true);
    select.value = '';
    select.dispatchEvent(new Event('change', { bubbles: true }));
    expect(selectWrap.classList.contains('kw-field--filled')).toBe(true);
    select.innerHTML = '<option value=""></option><option value="TX">TX</option>';
    select.value = '';
    select.dispatchEvent(new Event('change', { bubbles: true }));
    expect(selectWrap.classList.contains('kw-field--filled')).toBe(false);
    input.dispatchEvent(new Event('change', { bubbles: true }));
  });

  it('syncs aria-selected and kw-tab--active when clicking [role="tab"] inside a tablist', () => {
    mountRouter();
    const tablist = document.createElement('div');
    tablist.setAttribute('role', 'tablist');
    const tabA = document.createElement('button');
    tabA.setAttribute('role', 'tab');
    tabA.setAttribute('aria-selected', 'true');
    tabA.className = 'kw-tab kw-tab--active';
    const tabB = document.createElement('button');
    tabB.setAttribute('role', 'tab');
    tabB.setAttribute('aria-selected', 'false');
    tabB.className = 'kw-tab';
    const orphanTab = document.createElement('button');
    orphanTab.setAttribute('role', 'tab');
    tablist.append(tabA, tabB);
    document.body.append(tablist, orphanTab);

    tabB.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    expect(tabB.getAttribute('aria-selected')).toBe('true');
    expect(tabB.classList.contains('kw-tab--active')).toBe(true);
    expect(tabA.getAttribute('aria-selected')).toBe('false');
    expect(tabA.classList.contains('kw-tab--active')).toBe(false);

    orphanTab.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    expect(tabB.getAttribute('aria-selected')).toBe('true');
  });

  it('hides .kw-drawer for open modal dialogs and restores aria-hidden on close', () => {
    mountRouter();
    const drawer = document.createElement('div');
    drawer.className = 'kw-drawer';
    const dialog = document.createElement('dialog');
    dialog.id = 'modal-drawer-test';
    const openBtn = document.createElement('button');
    openBtn.setAttribute('data-dialog-open', 'modal-drawer-test');
    const closeBtn = document.createElement('button');
    closeBtn.setAttribute('data-dialog-close', 'modal-drawer-test');
    document.body.append(drawer, dialog, openBtn, closeBtn);

    openBtn.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    expect(drawer.getAttribute('aria-hidden')).toBe('true');

    dialog.removeAttribute('open');
    dialog.dispatchEvent(new Event('close'));
    expect(drawer.hasAttribute('aria-hidden')).toBe(false);

    drawer.setAttribute('aria-hidden', 'false');
    openBtn.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    expect(drawer.getAttribute('aria-hidden')).toBe('true');

    closeBtn.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    expect(drawer.getAttribute('aria-hidden')).toBe('false');

    const dynamicDialog = document.createElement('dialog');
    document.body.appendChild(dynamicDialog);
    openModalDialog(dynamicDialog, true);
    dynamicDialog.dispatchEvent(new Event('cancel'));
    expect(dynamicDialog.isConnected).toBe(false);
  });

  it('shows Shared Product Catalogs loading state when clicking admin catalogs tab', () => {
    mountRouter();
    const tablist = document.createElement('div');
    tablist.setAttribute('role', 'tablist');
    const tab = document.createElement('button');
    tab.setAttribute('role', 'tab');
    tab.setAttribute('hx-get', '/api/ui/admin/catalogs');
    tab.setAttribute('hx-target', '#kw-admin-tab-panel');
    const panel = document.createElement('div');
    panel.id = 'kw-admin-tab-panel';
    tablist.appendChild(tab);
    document.body.append(tablist, panel);

    tab.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    expect(panel.querySelector('section.kw-stack')).not.toBeNull();
    expect(panel.querySelector('h6')?.textContent).toBe('Shared Product Catalogs');
    expect(panel.textContent).toContain('Manage admin-created product catalogs shared with all users.');
    expect(panel.querySelector('[role="progressbar"]')).not.toBeNull();
  });

  it('uses compact loading spinner for /catalogs and campaign panel routes', async () => {
    document.body.appendChild(installMockShellFrame());
    const main = document.getElementById(bridge.MAIN_CONTENT_ID)!;
    vi.spyOn(bridge, 'refreshIdToken').mockResolvedValue('tok');
    const ajaxSpy = vi.spyOn(htmx, 'ajax').mockImplementation(async (_verb, url, opts) => {
      if (url === '/api/ui/campaigns/c-1/shell?tab=orders') {
        const panel = document.createElement('div');
        panel.id = 'kw-campaign-tab-panel';
        (opts as { target: Element }).target.appendChild(panel);
      }
    });

    await renderCurrentRoute('/catalogs');
    expect(ajaxSpy).toHaveBeenCalledWith('get', '/api/ui/catalogs', expect.anything());
    expect(main.querySelector('.kw-loading-center--sm')).not.toBeNull();

    await renderCurrentRoute('/scouts/p-1/campaigns/c-1/orders');
    expect(ajaxSpy).toHaveBeenCalledWith('get', '/api/ui/campaigns/c-1/orders', expect.anything());
    expect(document.getElementById('kw-campaign-tab-panel')!.querySelector('.kw-loading-center--sm')).not.toBeNull();
  });

  it('forwards query strings on authed routes without shellPath and resyncs active nav on kw:shell-refreshed', async () => {
    const frame = installMockShellFrame();
    const main = frame.querySelector('main')!;
    const navBtn = document.createElement('button');
    navBtn.className = 'kw-nav-item';
    navBtn.setAttribute('data-nav', '/home');
    frame.append(navBtn);
    document.body.appendChild(frame);
    const ajaxSpy = vi.spyOn(htmx, 'ajax').mockResolvedValue(undefined);
    mountRouter();

    window.history.replaceState({}, '', '/create-campaign?catalogId=CATALOG%231');
    await renderCurrentRoute('/create-campaign');
    expect(window.location.pathname + window.location.search).toBe('/create-campaign?catalogId=1');
    expect(ajaxSpy).toHaveBeenCalledWith(
      'get',
      '/api/ui/campaigns/create?catalogId=1',
      expect.objectContaining({ target: main, swap: 'innerHTML' }),
    );

    window.history.replaceState({}, '', '/home');
    navBtn.classList.remove('kw-nav-item--active');
    document.dispatchEvent(new CustomEvent('kw:shell-refreshed'));
    expect(navBtn.classList.contains('kw-nav-item--active')).toBe(true);

    const faq = document.createElement('section');
    faq.id = 'faq';
    faq.scrollIntoView = vi.fn();
    document.body.appendChild(faq);
    window.history.replaceState({}, '', '/#faq');
    await renderCurrentRoute('/');
    expect(faq.scrollIntoView).toHaveBeenCalledTimes(1);

    let resolveFirst!: (val: string | null) => void;
    vi.spyOn(bridge, 'refreshIdToken').mockReturnValueOnce(
      new Promise<string | null>((r) => {
        resolveFirst = r;
      }),
    );
    const staleNav = renderCurrentRoute('/scouts');
    await renderCurrentRoute('/story');
    resolveFirst('late-token');
    await staleNav;
    expect(document.body.textContent).toContain('The Story of KernelWorx');

    let resolveShell!: () => void;
    vi.spyOn(htmx, 'ajax').mockImplementationOnce(
      () =>
        new Promise<void>((r) => {
          resolveShell = r;
        }),
    );
    const staleShell = renderCurrentRoute('/scouts/p1/campaigns/c1/orders');
    await vi.waitFor(() => expect(typeof resolveShell).toBe('function'));
    await renderCurrentRoute('/story');
    resolveShell();
    await staleShell;
    expect(document.body.textContent).toContain('The Story of KernelWorx');

    let resolvePub!: () => void;
    vi.spyOn(htmx, 'ajax').mockImplementationOnce(
      () =>
        new Promise<void>((r) => {
          resolvePub = r;
        }),
    );
    const stalePub = renderCurrentRoute('/o/c1/t1');
    await vi.waitFor(() => expect(typeof resolvePub).toBe('function'));
    await renderCurrentRoute('/story');
    resolvePub();
    await stalePub;
    expect(document.body.textContent).toContain('The Story of KernelWorx');
  });

  it('handles missing appbar after shell fetch, modal drawer aria-hidden restore, query append, and nav interception guards', async () => {
    vi.spyOn(bridge, 'refreshIdToken').mockResolvedValue('tok');
    vi.spyOn(htmx, 'ajax').mockResolvedValueOnce(undefined);
    window.history.replaceState({}, '', '/create-campaign?');
    await renderCurrentRoute('/create-campaign');
    expect(document.getElementById('kw-main-content')).toBeNull();

    const drawer = document.createElement('aside');
    drawer.className = 'kw-drawer';
    drawer.setAttribute('aria-hidden', 'false');
    const dialog = document.createElement('dialog');
    dialog.showModal = vi.fn();
    dialog.close = vi.fn();
    document.body.append(drawer, dialog);

    setModalDrawerHidden(dialog, true);
    expect(drawer.getAttribute('aria-hidden')).toBe('true');
    setModalDrawerHidden(dialog, false);
    expect(drawer.getAttribute('aria-hidden')).toBe('false');
    setModalDrawerHidden(dialog, false);

    drawer.removeAttribute('aria-hidden');
    setModalDrawerHidden(dialog, true);
    expect(drawer.getAttribute('aria-hidden')).toBe('true');
    setModalDrawerHidden(dialog, false);
    expect(drawer.hasAttribute('aria-hidden')).toBe(false);

    const navAnchor = document.createElement('a');
    navAnchor.href = '/home';
    navAnchor.setAttribute('data-nav', '/home');
    navAnchor.setAttribute('hx-get', '/api/ui/account/home');
    document.body.appendChild(navAnchor);
    const otherModal = document.createElement('dialog');
    otherModal.setAttribute('open', '');
    document.body.appendChild(otherModal);
    setModalDrawerHidden(dialog, true);
    setModalDrawerHidden(dialog, false);
    expect(drawer.getAttribute('aria-hidden')).toBe('true');
    otherModal.remove();
    setModalDrawerHidden(dialog, false);
    expect(drawer.hasAttribute('aria-hidden')).toBe(false);

    vi.spyOn(htmx, 'ajax').mockImplementationOnce(async (_verb, _url, opts) => {
      const target = (opts as { target: Element }).target;
      target.innerHTML = '<header class="kw-appbar"></header><main id="kw-main-content"></main>';
    });
    document.getElementById('kw-shell-frame')!.remove();
    await renderCurrentRoute('/home');
    expect(document.getElementById('kw-main-content')).not.toBeNull();

    mountRouter();
    navAnchor.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 1 }));
    navAnchor.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    expect(navAnchor.classList.contains('kw-nav-item--active')).toBe(false);

    const tablist = document.createElement('div');
    tablist.setAttribute('role', 'tablist');
    const bareTab = document.createElement('button');
    bareTab.setAttribute('role', 'tab');
    bareTab.setAttribute('hx-get', '/api/ui/admin/catalogs');
    tablist.appendChild(bareTab);
    document.body.appendChild(tablist);
    bareTab.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    expect(bareTab.getAttribute('aria-selected')).toBe('true');

    vi.mocked(htmx.ajax).mockClear();
    await renderCurrentRoute('/catalogs');
    const firstSeq = consumeTargetRenderSeq(document.getElementById('kw-main-content'));
    expect(firstSeq).toBe(getCurrentRenderSeq());
    expect(consumeTargetRenderSeq(null)).toBeUndefined();
    expect(consumeTargetRenderSeq(document.body)).toBeUndefined();
  });

  it('ignores clicks on nested interactive controls inside a [data-nav] container', () => {
    mountRouter();
    window.history.replaceState({}, '', '/admin');
    const row = document.createElement('div');
    row.setAttribute('data-nav', '/admin/user-data/acc-1');
    const nestedBtn = document.createElement('button');
    nestedBtn.type = 'button';
    nestedBtn.textContent = 'Reset Password';
    row.appendChild(nestedBtn);
    document.body.appendChild(row);

    nestedBtn.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    expect(window.location.pathname).toBe('/admin');
  });

  it('clears removeOnClose on reuse, ignores close while open, resets dialog snapshot, and scrolls tabs', () => {
    mountRouter();
    const dlg = document.createElement('dialog');
    dlg.setAttribute('data-reset-on-close', 'true');
    dlg.innerHTML = '<form><div id="err"></div><input name="name" value="Initial"></form>';
    document.body.appendChild(dlg);

    openModalDialog(dlg, true);
    expect(dlg.dataset.kwRemoveOnClose).toBe('1');
    dlg.setAttribute('open', '');
    dlg.dispatchEvent(new Event('close'));
    expect(document.body.contains(dlg)).toBe(true);

    openModalDialog(dlg, false);
    expect(dlg.dataset.kwRemoveOnClose).toBeUndefined();
    const input = dlg.querySelector<HTMLInputElement>('input[name="name"]')!;
    input.value = 'Dirty';
    dlg.querySelector('#err')!.textContent = 'Validation error';
    closeModalDialog(dlg);
    expect(document.body.contains(dlg)).toBe(true);
    expect(dlg.querySelector<HTMLInputElement>('input[name="name"]')?.value).toBe('Initial');
    expect(dlg.querySelector('#err')?.textContent).toBe('');

    const wrap = document.createElement('div');
    wrap.className = 'kw-tabs-scrollable';
    const tabs = document.createElement('div');
    tabs.className = 'kw-tabs';
    Object.defineProperty(tabs, 'clientWidth', { value: 200, configurable: true });
    const nextBtn = document.createElement('span');
    nextBtn.className = 'kw-tabs-scroll-next';
    wrap.append(tabs, nextBtn);
    document.body.appendChild(wrap);
    nextBtn.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    expect(tabs.scrollLeft).toBe(120);

    const noFormDlg = document.createElement('dialog');
    noFormDlg.setAttribute('data-reset-on-close', 'true');
    document.body.appendChild(noFormDlg);
    openModalDialog(noFormDlg);
    noFormDlg.close = vi.fn();
    closeModalDialog(noFormDlg);
    expect(noFormDlg.close).toHaveBeenCalled();

    const orphanBtn = document.createElement('span');
    orphanBtn.className = 'kw-tabs-scroll-next';
    document.body.appendChild(orphanBtn);
    orphanBtn.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
  });

  it('re-processes resettable dialog forms, restores drawer on route render, and awaits pending target retries', async () => {
    const dlg = document.createElement('dialog');
    dlg.setAttribute('data-reset-on-close', 'true');
    dlg.innerHTML = '<form hx-post="/api/ui/test"><input name="x" value="orig"></form>';
    document.body.appendChild(dlg);
    openModalDialog(dlg);
    dlg.querySelector<HTMLInputElement>('input[name="x"]')!.value = 'changed';
    vi.mocked(htmx.process!).mockClear();
    closeModalDialog(dlg);
    expect(htmx.process).toHaveBeenCalledWith(dlg.querySelector('form'));

    const drawer = document.createElement('div');
    drawer.className = 'kw-drawer';
    drawer.setAttribute('aria-hidden', 'true');
    drawer.setAttribute('data-kw-modal-aria-hidden', 'false');
    document.body.appendChild(drawer);
    await renderCurrentRoute('/privacy');
    expect(drawer.getAttribute('aria-hidden')).toBe('false');
    expect(drawer.hasAttribute('data-kw-modal-aria-hidden')).toBe(false);

    drawer.setAttribute('aria-hidden', 'true');
    drawer.setAttribute('data-kw-modal-aria-hidden', '');
    restoreModalDrawerIfNoOpenDialog();
    expect(drawer.hasAttribute('aria-hidden')).toBe(false);

    seedTargetRenderSeq(drawer, 42);
    expect(consumeTargetRenderSeq(drawer)).toBe(42);

    vi.spyOn(bridge, 'awaitPendingTargetRetry').mockImplementation(async (target) => {
      await Promise.resolve();
      if (target.id === bridge.SHELL_FRAME_ID) {
        target.innerHTML = `<header class="kw-appbar"></header><main id="${bridge.MAIN_CONTENT_ID}"></main>`;
      } else if (target.id === bridge.MAIN_CONTENT_ID) {
        target.innerHTML = '<div data-kw-campaign-panel></div>';
      }
    });
    vi.mocked(htmx.ajax).mockResolvedValue(undefined);
    await renderCurrentRoute('/scouts/p1/campaigns/c1/orders');
    expect(htmx.ajax).toHaveBeenCalledWith('get', '/api/ui/campaigns/c1/orders', expect.anything());
  });

  it('preserves validated join codes, ignores sendAbort rejections, and restores drawer after clearing main', async () => {
    const frame = installMockShellFrame();
    const drawer = document.createElement('aside');
    drawer.className = 'kw-drawer';
    frame.prepend(drawer);
    document.getElementById('app')!.appendChild(frame);
    const main = frame.querySelector('main')!;
    const ajaxSpy = vi.spyOn(htmx, 'ajax').mockResolvedValue(undefined);

    window.history.replaceState({}, '', '/join?code=ABCD1234&extra=1');
    await renderCurrentRoute('/join');
    expect(ajaxSpy).toHaveBeenLastCalledWith(
      'get',
      '/api/ui/units/join?code=ABCD1234',
      expect.objectContaining({ target: main, swap: 'innerHTML' }),
    );

    window.history.replaceState({}, '', '/join?code=../bad');
    await renderCurrentRoute('/join');
    expect(ajaxSpy).toHaveBeenLastCalledWith(
      'get',
      '/api/ui/units/join',
      expect.objectContaining({ target: main, swap: 'innerHTML' }),
    );

    window.history.replaceState({}, '', '/join?other=1');
    await renderCurrentRoute('/join');
    expect(ajaxSpy).toHaveBeenLastCalledWith(
      'get',
      '/api/ui/units/join',
      expect.objectContaining({ target: main, swap: 'innerHTML' }),
    );

    window.history.replaceState({}, '', '/join?code=%20ABCD1234%20&extra=1');
    await renderCurrentRoute('/join');
    expect(ajaxSpy).toHaveBeenLastCalledWith(
      'get',
      '/api/ui/units/join?code=ABCD1234',
      expect.objectContaining({ target: main, swap: 'innerHTML' }),
    );

    ajaxSpy.mockRejectedValueOnce(undefined);
    await renderCurrentRoute('/units');
    expect(main.querySelector('[role="alert"]')).not.toBeNull();

    ajaxSpy.mockImplementationOnce(async () => {
      const child = document.createElement('div');
      main.appendChild(child);
      child.dispatchEvent(new CustomEvent('htmx:sendAbort', { bubbles: true }));
      throw undefined;
    });
    await renderCurrentRoute('/units');
    expect(main.querySelector('[role="alert"]')).not.toBeNull();

    ajaxSpy.mockImplementationOnce(async () => {
      main.dispatchEvent(new CustomEvent('htmx:sendAbort'));
      throw undefined;
    });
    await renderCurrentRoute('/units');
    expect(main.querySelector('[role="alert"]')).toBeNull();

    const triggerSpy = vi.mocked(htmx.trigger!).mockImplementationOnce((target, evtName) => {
      if (evtName === 'htmx:abort' && target instanceof EventTarget) {
        target.dispatchEvent(new CustomEvent('htmx:sendAbort'));
      }
      return true;
    });
    ajaxSpy.mockRejectedValueOnce(undefined);
    await renderCurrentRoute('/units');
    expect(triggerSpy).toHaveBeenCalledWith(main, 'htmx:abort');
    expect(main.querySelector('[role="alert"]')).not.toBeNull();

    mountRouter();
    const lockedForm = document.createElement('form');
    lockedForm.dataset.submitLocked = '1';
    lockedForm.innerHTML = '<input data-enable-submit-min="1" value="ABC"><button type="submit" disabled>Go</button>';
    document.body.appendChild(lockedForm);
    const lockedInput = lockedForm.querySelector<HTMLInputElement>('input')!;
    const lockedSubmit = lockedForm.querySelector<HTMLButtonElement>('button')!;
    lockedInput.dispatchEvent(new Event('input', { bubbles: true }));
    expect(lockedSubmit.disabled).toBe(true);
    delete lockedForm.dataset.submitLocked;
    lockedInput.dispatchEvent(new Event('input', { bubbles: true }));
    expect(lockedSubmit.disabled).toBe(false);

    const simpleDialog = document.createElement('dialog');
    simpleDialog.setAttribute('open', '');
    main.appendChild(simpleDialog);
    setModalDrawerHidden(simpleDialog, true);
    expect(drawer.getAttribute('aria-hidden')).toBe('true');
    await renderCurrentRoute('/units');
    expect(drawer.hasAttribute('aria-hidden')).toBe(false);

    const shellDialog = document.createElement('dialog');
    shellDialog.setAttribute('open', '');
    main.appendChild(shellDialog);
    setModalDrawerHidden(shellDialog, true);
    expect(drawer.getAttribute('aria-hidden')).toBe('true');
    await renderCurrentRoute('/scouts/p1/campaigns/c1/orders');
    expect(drawer.hasAttribute('aria-hidden')).toBe(false);

    const resetDialog = document.createElement('dialog');
    resetDialog.dataset.resetOnClose = 'true';
    resetDialog.innerHTML =
      '<div class="kw-error-slot"><p>Stale error</p></div>' +
      '<form><input name="idempotencyKey" value="old-key"><input value="x"></form>';
    document.body.appendChild(resetDialog);
    openModalDialog(resetDialog);
    closeModalDialog(resetDialog);
    expect(resetDialog.querySelector('.kw-error-slot')?.textContent).toBe('');
    const rotatedKey = resetDialog.querySelector<HTMLInputElement>('input[name="idempotencyKey"]')?.value;
    expect(rotatedKey).toBeTruthy();
    expect(rotatedKey).not.toBe('old-key');

    const directForm = document.createElement('form');
    directForm.innerHTML = '<input name="idempotencyKey" value="seed-key">';
    rotateFormIdempotencyKey(directForm);
    const directKey = directForm.querySelector<HTMLInputElement>('input[name="idempotencyKey"]')?.value;
    expect(directKey).toBeTruthy();
    expect(directKey).not.toBe('seed-key');

    const noKeyForm = document.createElement('form');
    expect(() => rotateFormIdempotencyKey(noKeyForm)).not.toThrow();
  });

  it('reuses mounted Unit Campaign shell across tab switches and popstate', async () => {
    mountRouter();
    const frame = installMockShellFrame();
    const main = frame.querySelector('main')!;
    main.innerHTML =
      '<div data-kw-shell-key="UNIT#1|UC#2">' +
      '<div role="tablist">' +
      '<button type="button" role="tab" data-kw-tab="custody" aria-selected="true" class="kw-tab kw-tab--active"></button>' +
      '<button type="button" role="tab" data-kw-tab="stock" aria-selected="false" class="kw-tab"></button>' +
      '<button type="button" role="tab" data-kw-tab="orders" aria-selected="false" class="kw-tab"></button>' +
      '</div>' +
      '<div id="kw-uc-tab-panel" data-kw-unit-campaign-panel></div>' +
      '</div>';
    document.getElementById('app')!.appendChild(frame);
    const shellRoot = main.querySelector('[data-kw-shell-key]')!;
    const panel = document.getElementById('kw-uc-tab-panel')!;
    const ajaxSpy = vi.spyOn(htmx, 'ajax').mockResolvedValue(undefined);

    await renderCurrentRoute('/units/UNIT%231/campaigns/UC%232/stock');
    expect(ajaxSpy).toHaveBeenCalledTimes(1);
    expect(ajaxSpy).toHaveBeenCalledWith(
      'get',
      '/api/ui/inventory/unit-campaigns/2/stock',
      expect.objectContaining({ target: panel, swap: 'innerHTML' }),
    );
    const stockTab = shellRoot.querySelector('[data-kw-tab="stock"]')!;
    const custodyTab = shellRoot.querySelector('[data-kw-tab="custody"]')!;
    const ordersTab = shellRoot.querySelector('[data-kw-tab="orders"]')!;
    expect(main.querySelector('[data-kw-shell-key]')).toBe(shellRoot);
    expect(stockTab.getAttribute('aria-selected')).toBe('true');
    expect(stockTab.classList.contains('kw-tab--active')).toBe(true);
    expect(custodyTab.getAttribute('aria-selected')).toBe('false');
    expect(custodyTab.classList.contains('kw-tab--active')).toBe(false);

    ajaxSpy.mockClear();
    window.history.replaceState({}, '', '/units/UNIT%231/campaigns/UC%232/orders');
    window.dispatchEvent(new PopStateEvent('popstate'));
    await vi.waitFor(() => {
      expect(ajaxSpy).toHaveBeenCalledWith(
        'get',
        '/api/ui/inventory/unit-campaigns/2/fulfillment',
        expect.objectContaining({ target: panel, swap: 'innerHTML' }),
      );
    });
    expect(ajaxSpy).toHaveBeenCalledTimes(1);
    expect(main.querySelector('[data-kw-shell-key]')).toBe(shellRoot);
    expect(ordersTab.getAttribute('aria-selected')).toBe('true');
    expect(stockTab.getAttribute('aria-selected')).toBe('false');
  });

  it('aborts stale Unit Campaign tab request and refetches shell on key mismatch or missing panel', async () => {
    const frame = installMockShellFrame();
    const main = frame.querySelector('main')!;
    main.innerHTML =
      '<div data-kw-shell-key="UNIT#1|UC#2">' +
      '<button type="button" role="tab" data-kw-tab="stock"></button>' +
      '<button type="button" role="tab" data-kw-tab="orders"></button>' +
      '<div id="kw-uc-tab-panel" data-kw-unit-campaign-panel></div>' +
      '</div>';
    document.getElementById('app')!.appendChild(frame);
    const panel = document.getElementById('kw-uc-tab-panel')!;
    const triggerSpy = vi.mocked(htmx.trigger!);
    let resolveSlow!: () => void;
    const ajaxSpy = vi.spyOn(htmx, 'ajax').mockImplementationOnce(
      () =>
        new Promise<void>((resolve) => {
          resolveSlow = resolve;
        }),
    );

    const firstTab = renderCurrentRoute('/units/UNIT%231/campaigns/UC%232/stock');
    await vi.waitFor(() => expect(typeof resolveSlow).toBe('function'));
    const firstSeq = getCurrentRenderSeq();
    ajaxSpy.mockResolvedValueOnce(undefined);
    await renderCurrentRoute('/units/UNIT%231/campaigns/UC%232/orders');
    expect(getCurrentRenderSeq()).toBeGreaterThan(firstSeq);
    expect(triggerSpy).toHaveBeenCalledWith(panel, 'htmx:abort');
    resolveSlow();
    await firstTab;

    ajaxSpy.mockClear();
    await renderCurrentRoute('/units/UNIT%231/campaigns/UC%2399/credits');
    expect(ajaxSpy).toHaveBeenCalledWith(
      'get',
      '/api/ui/units/1/campaigns/99/shell?tab=credits',
      expect.objectContaining({ target: main }),
    );

    // Retired data-uc-shell-key attribute is ignored and triggers shell refetch.
    main.innerHTML =
      '<div data-uc-shell-key="UNIT#1|UC#2"><div id="kw-uc-tab-panel" data-kw-unit-campaign-panel></div></div>';
    ajaxSpy.mockClear();
    await renderCurrentRoute('/units/UNIT%231/campaigns/UC%232/stock');
    expect(ajaxSpy).toHaveBeenCalledWith(
      'get',
      '/api/ui/units/1/campaigns/2/shell?tab=stock',
      expect.objectContaining({ target: main }),
    );

    // Retired data-uc-tab attribute is ignored when syncing mounted tabs.
    main.innerHTML =
      '<div data-kw-shell-key="UNIT#1|UC#2">' +
      '<button type="button" role="tab" data-uc-tab="stock" aria-selected="false"></button>' +
      '<div id="kw-uc-tab-panel" data-kw-unit-campaign-panel></div>' +
      '</div>';
    ajaxSpy.mockClear();
    await renderCurrentRoute('/units/UNIT%231/campaigns/UC%232/stock');
    expect(main.querySelector('[data-uc-tab="stock"]')!.getAttribute('aria-selected')).toBe('false');

    main.innerHTML = '<div data-kw-shell-key="UNIT#1|UC#2"></div>';
    ajaxSpy.mockClear();
    await renderCurrentRoute('/units/UNIT%231/campaigns/UC%232/stock');
    expect(ajaxSpy).toHaveBeenCalledWith(
      'get',
      '/api/ui/units/1/campaigns/2/shell?tab=stock',
      expect.objectContaining({ target: main }),
    );
  });

  it('aborts in-flight descendants inside panel slot even when progressbar spinner is already present', async () => {
    const frame = installMockShellFrame();
    const main = frame.querySelector('main')!;
    main.innerHTML =
      '<div data-kw-shell-key="UNIT#1|UC#2">' +
      '<div id="kw-uc-tab-panel" data-kw-unit-campaign-panel>' +
      '<div role="progressbar"></div>' +
      '<div class="htmx-request" id="inflight-child"></div>' +
      '</div></div>';
    document.getElementById('app')!.appendChild(frame);
    const inflight = document.getElementById('inflight-child')!;
    const triggerSpy = vi.mocked(htmx.trigger!);
    triggerSpy.mockClear();
    vi.spyOn(htmx, 'ajax').mockResolvedValueOnce(undefined);

    await renderCurrentRoute('/units/UNIT%231/campaigns/UC%232/inventory');
    expect(triggerSpy).toHaveBeenCalledWith(inflight, 'htmx:abort');
  });

  it('clears dataset.idemRotated in rotateFormIdempotencyKey and on resettable dialog close', () => {
    const directForm = document.createElement('form');
    directForm.dataset.idemRotated = '1';
    directForm.innerHTML = '<input name="idempotencyKey" value="seed-key">';
    rotateFormIdempotencyKey(directForm);
    expect(directForm.dataset.idemRotated).toBeUndefined();
    expect(directForm.querySelector<HTMLInputElement>('input[name="idempotencyKey"]')?.value).not.toBe('seed-key');

    const dlg = document.createElement('dialog');
    dlg.dataset.resetOnClose = 'true';
    dlg.innerHTML = '<form><input name="idempotencyKey" value="old-key"></form>';
    document.body.appendChild(dlg);
    openModalDialog(dlg);
    dlg.querySelector('form')!.dataset.idemRotated = '1';
    closeModalDialog(dlg);
    expect(dlg.querySelector('form')?.dataset.idemRotated).toBeUndefined();
  });

  it('resolves Show & Sell 6 clean tabs, allocations default, versioned report, and unknown paths', () => {
    const ssTenancy = 'unitId=u1&unitCampaignId=uc2';
    for (const defaultUrl of [
      '/units/u1/campaigns/uc2/show-sells/ev3',
      '/units/u1/campaigns/uc2/show-sells/ev3/',
    ]) {
      expect(resolveRoute(defaultUrl)).toEqual({
        kind: 'authed',
        shellPath: `/api/ui/show-and-sells/ev3/shell?tab=allocations&${ssTenancy}`,
        apiPath: `/api/ui/show-and-sells/ev3/allocations?${ssTenancy}`,
        panelId: 'kw-ss-tab-panel',
        shellKey: 'ss|UNIT#u1|UC#uc2|EVENT#ev3',
        activeTab: 'allocations',
      });
    }
    for (const tab of ['allocations', 'slots', 'work', 'sales', 'finalization', 'report']) {
      const loopTenancy = 'unitId=1&unitCampaignId=2';
      const apiPath =
        tab === 'report'
          ? `/api/ui/datasets/show-and-sells/3/report?${loopTenancy}`
          : `/api/ui/show-and-sells/3/${tab}?${loopTenancy}`;
      expect(resolveRoute(`/units/UNIT%231/campaigns/UC%232/show-sells/EVENT%233/${tab}`)).toEqual({
        kind: 'authed',
        shellPath: `/api/ui/show-and-sells/3/shell?tab=${tab}&${loopTenancy}`,
        apiPath,
        panelId: 'kw-ss-tab-panel',
        shellKey: 'ss|UNIT#1|UC#2|EVENT#3',
        activeTab: tab,
      });
    }
    expect(resolveRoute('/units/UNIT%23u1/campaigns/UC%23uc2/show-sells/EVENT%23ev3/report/v/4')).toEqual({
      kind: 'authed',
      shellPath: `/api/ui/show-and-sells/ev3/shell?tab=report&${ssTenancy}`,
      apiPath: `/api/ui/datasets/show-and-sells/ev3/report?version=4&${ssTenancy}`,
      panelId: 'kw-ss-tab-panel',
      shellKey: 'ss|UNIT#u1|UC#uc2|EVENT#ev3',
      activeTab: 'report',
    });
    for (const badSsPath of [
      '/units/u1/campaigns/uc2/show-sells/ev3/unknown',
      '/units/u1/campaigns/uc2/show-sells/ev3/print',
      '/units/u1/campaigns/uc2/show-sells/ev3/report/v',
      '/units/u1/campaigns/uc2/show-sells/ev3/report/v/2/extra',
    ]) {
      expect(resolveRoute(badSsPath)).toEqual({ kind: 'unknown' });
    }
  });

  it('reuses generic data-kw-shell-key Show & Sell shells, normalizes unprefixed keys, and syncs aria-labelledby', async () => {
    const frame = installMockShellFrame();
    const main = frame.querySelector('main')!;
    main.innerHTML =
      '<div data-kw-shell-key="ss|u1|uc2|ev3">' +
      '<div role="tablist">' +
      '<button id="tab-slots" type="button" role="tab" data-kw-tab="slots" aria-controls="kw-ss-tab-panel" aria-selected="true" class="kw-tab kw-tab--active"></button>' +
      '<button id="tab-sales" type="button" role="tab" data-kw-tab="sales" aria-controls="kw-ss-tab-panel" aria-selected="false" class="kw-tab"></button>' +
      '</div>' +
      '<div id="kw-ss-tab-panel" data-kw-show-sell-panel></div>' +
      '</div>';
    document.getElementById('app')!.appendChild(frame);
    const shellRoot = main.querySelector('[data-kw-shell-key]')!;
    const panel = document.getElementById('kw-ss-tab-panel')!;
    const ajaxSpy = vi.spyOn(htmx, 'ajax').mockResolvedValue(undefined);

    await renderCurrentRoute('/units/UNIT%23u1/campaigns/UC%23uc2/show-sells/EVENT%23ev3/sales');
    expect(ajaxSpy).toHaveBeenCalledTimes(1);
    expect(ajaxSpy).toHaveBeenCalledWith(
      'get',
      '/api/ui/show-and-sells/ev3/sales?unitId=u1&unitCampaignId=uc2',
      expect.objectContaining({ target: panel }),
    );
    expect(main.querySelector('[data-kw-shell-key]')).toBe(shellRoot);
    expect(panel.getAttribute('aria-labelledby')).toBe('tab-sales');
    expect(shellRoot.querySelector('#tab-sales')?.getAttribute('aria-selected')).toBe('true');

    // Also resolves the panel slot by [data-kw-show-sell-panel] when the id attribute is absent.
    panel.removeAttribute('id');
    ajaxSpy.mockClear();
    await renderCurrentRoute('/units/UNIT%23u1/campaigns/UC%23uc2/show-sells/EVENT%23ev3/sales');
    expect(ajaxSpy).toHaveBeenCalledTimes(1);
    expect(ajaxSpy).toHaveBeenCalledWith(
      'get',
      '/api/ui/show-and-sells/ev3/sales?unitId=u1&unitCampaignId=uc2',
      expect.objectContaining({ target: panel }),
    );

    // Non-standard key format falls through cleanly to shell refetch.
    main.innerHTML = '<div data-kw-shell-key="custom"></div><div id="kw-ss-tab-panel"></div>';
    ajaxSpy.mockClear();
    await renderCurrentRoute('/units/u1/campaigns/uc2/show-sells/ev3/slots');
    expect(ajaxSpy).toHaveBeenCalledWith(
      'get',
      '/api/ui/show-and-sells/ev3/shell?tab=slots&unitId=u1&unitCampaignId=uc2',
      expect.objectContaining({ target: main }),
    );
  });

  it('aborts connected .htmx-request descendants before clearing DOM, ignores modified tab clicks, and replaces same-path navigate', async () => {
    mountRouter();
    const frame = installMockShellFrame();
    const main = frame.querySelector('main')!;
    const reqNode = document.createElement('div');
    reqNode.className = 'htmx-request';
    const nestedPanel = document.createElement('div');
    nestedPanel.id = 'kw-ss-tab-panel';
    main.append(reqNode, nestedPanel);
    document.getElementById('app')!.appendChild(frame);
    const triggerSpy = vi.mocked(htmx.trigger!);
    triggerSpy.mockClear();
    vi.spyOn(htmx, 'ajax').mockResolvedValue(undefined);

    await renderCurrentRoute('/units');
    expect(triggerSpy).toHaveBeenCalledWith(reqNode, 'htmx:abort');
    expect(triggerSpy).toHaveBeenCalledWith(nestedPanel, 'htmx:abort');

    const tablist = document.createElement('div');
    tablist.setAttribute('role', 'tablist');
    const tabA = document.createElement('button');
    tabA.id = 'kw-click-tab-a';
    tabA.setAttribute('role', 'tab');
    tabA.setAttribute('aria-selected', 'true');
    tabA.setAttribute('aria-controls', 'kw-click-panel');
    tabA.className = 'kw-tab kw-tab--active';
    const tabB = document.createElement('button');
    tabB.id = 'kw-click-tab-b';
    tabB.setAttribute('role', 'tab');
    tabB.setAttribute('aria-selected', 'false');
    tabB.setAttribute('aria-controls', 'kw-click-panel');
    tabB.className = 'kw-tab';
    const panel = document.createElement('div');
    panel.id = 'kw-click-panel';
    tablist.append(tabA, tabB);
    document.body.append(tablist, panel);

    tabB.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0, ctrlKey: true }));
    expect(tabA.getAttribute('aria-selected')).toBe('true');
    expect(tabB.getAttribute('aria-selected')).toBe('false');

    tabB.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    expect(tabB.getAttribute('aria-selected')).toBe('true');
    expect(panel.getAttribute('aria-labelledby')).toBe('kw-click-tab-b');

    const pushSpy = vi.spyOn(window.history, 'pushState');
    const replaceSpy = vi.spyOn(window.history, 'replaceState');
    window.history.replaceState({}, '', '/privacy');
    replaceSpy.mockClear();
    navigate('/privacy');
    expect(replaceSpy).toHaveBeenCalledWith({}, '', '/privacy');
    expect(pushSpy).not.toHaveBeenCalled();
  });

  it('stripIdPrefix strips entity prefixes once and returns suffix of compound order IDs', () => {
    for (const prefix of [
      'UNIT#',
      'UC#',
      'EVENT#',
      'CAMPAIGN#',
      'PROFILE#',
      'CATALOG#',
      'ACCOUNT#',
      'ORDER#',
      'WE_OWE#',
      'PM#',
    ]) {
      expect(stripIdPrefix(`${prefix}abc-123`)).toBe('abc-123');
      expect(stripIdPrefix(`${encodeURIComponent(prefix)}abc-123`)).toBe('abc-123');
    }
    expect(stripIdPrefix('ORDER%23camp1%23ord9')).toBe('ord9');
    expect(stripIdPrefix('u1')).toBe('u1');
    expect(stripIdPrefix('%E0%A4%A')).toBe('%E0%A4%A');
    expect(stripIdPrefix('CAMP%232')).toBe('2');
  });

  it('resolves the 7 canonical Unit Campaign tabs and rejects retired tab routes', () => {
    const ucTabs: Array<[string, string]> = [
      ['stock', '/api/ui/inventory/unit-campaigns/2/stock'],
      ['show-sells', '/api/ui/show-and-sells/unit-campaigns/2'],
      ['custody', '/api/ui/inventory/unit-campaigns/2/custody'],
      ['orders', '/api/ui/inventory/unit-campaigns/2/fulfillment'],
      ['credits', '/api/ui/units/1/campaigns/2/credits'],
      ['movements', '/api/ui/inventory/unit-campaigns/2/movements'],
      ['we-owe', '/api/ui/show-and-sells/unit-campaigns/2/we-owe'],
    ];
    for (const [tab, apiPath] of ucTabs) {
      expect(resolveRoute(`/units/UNIT%231/campaigns/UC%232/${tab}`)).toEqual({
        kind: 'authed',
        shellPath: `/api/ui/units/1/campaigns/2/shell?tab=${tab}`,
        apiPath,
        panelId: 'kw-uc-tab-panel',
        shellKey: 'UNIT#1|UC#2',
        activeTab: tab,
      });
    }
    for (const legacy of ['overview', 'inventory', 'fulfillment', 'reports']) {
      expect(resolveRoute(`/units/UNIT%231/campaigns/UC%232/${legacy}`)).toEqual({ kind: 'unknown' });
    }
  });

  it('normalizeCanonicalUrl rewrites legacy query routes and strips dynamic ID prefixes', () => {
    for (const tab of ['settings', 'access', 'payments', 'campaigns']) {
      expect(normalizeCanonicalUrl('/units/UNIT%23u1', `?tab=${tab}`, '')).toBe(`/units/u1/${tab}`);
    }
    expect(normalizeCanonicalUrl('/units/UNIT%23u1', '?tab=unknown', '')).toBe('/units/u1?tab=unknown');
    expect(normalizeCanonicalUrl('/units/UNIT%23u1', '', '')).toBe('/units/u1');
    expect(normalizeCanonicalUrl('/units/UNIT%23u1/access/', '', '')).toBe('/units/u1/access');
    expect(normalizeCanonicalUrl('/', '', '')).toBe('/');

    const ucBase = '/units/UNIT%23u1/campaigns/UC%23uc1';
    expect(normalizeCanonicalUrl(ucBase, '', '')).toBe('/units/u1/campaigns/uc1');
    for (const [rawTab, mapped] of [
      ['stock', 'stock'],
      ['inventory', 'stock'],
      ['show-sells', 'show-sells'],
      ['showSells', 'show-sells'],
      ['custody', 'custody'],
      ['orders', 'orders'],
      ['fulfillment', 'orders'],
      ['credits', 'credits'],
      ['movements', 'movements'],
      ['we-owe', 'we-owe'],
      ['weOwe', 'we-owe'],
    ]) {
      expect(normalizeCanonicalUrl(ucBase, `?tab=${rawTab}`, '')).toBe(
        `/units/u1/campaigns/uc1/${mapped}`,
      );
    }
    expect(normalizeCanonicalUrl(ucBase, '?tab=overview', '')).toBe('/units/u1/campaigns');
    expect(normalizeCanonicalUrl(ucBase, '?tab=reports', '')).toBe('/campaign-reports/unit/u1/uc1');
    expect(normalizeCanonicalUrl(`${ucBase}/inventory`, '', '')).toBe('/units/u1/campaigns/uc1/stock');
    expect(normalizeCanonicalUrl(`${ucBase}/inventory`, '?foo=bar', '')).toBe('/units/u1/campaigns/uc1/stock');
    expect(normalizeCanonicalUrl(`${ucBase}/fulfillment`, '', '')).toBe('/units/u1/campaigns/uc1/orders');
    expect(normalizeCanonicalUrl(`${ucBase}/overview`, '?x=1', '')).toBe('/units/u1/campaigns');
    expect(normalizeCanonicalUrl(`${ucBase}/reports`, '', '')).toBe('/campaign-reports/unit/u1/uc1');
    expect(normalizeCanonicalUrl(`${ucBase}/stock`, '', '')).toBe('/units/u1/campaigns/uc1/stock');
    expect(normalizeCanonicalUrl(ucBase, '?tab=nope', '')).toBe('/units/u1/campaigns/uc1?tab=nope');
    expect(normalizeCanonicalUrl('/units/u1/foo/uc1', '?tab=inventory', '')).toBe('/units/u1/foo/uc1?tab=inventory');
    expect(normalizeCanonicalUrl(`${ucBase}/show-sells/EVENT%23e1`, '?tab=sales', '#panel')).toBe(
      '/units/u1/campaigns/uc1/show-sells/e1/sales#panel',
    );
    expect(normalizeCanonicalUrl(`${ucBase}/show-sells/EVENT%23e1`, '?tab=bogus', '')).toBe(
      '/units/u1/campaigns/uc1/show-sells/e1?tab=bogus',
    );
    for (const [rawTab, mapped] of [
      ['allocations', 'allocations'],
      ['slots', 'slots'],
      ['work', 'work'],
      ['sales', 'sales'],
      ['finalization', 'finalization'],
      ['report', 'report'],
      ['print', 'sales'],
    ]) {
      expect(normalizeCanonicalUrl(`${ucBase}/show-sells/EVENT%23e1`, `?tab=${rawTab}`, '')).toBe(
        `/units/u1/campaigns/uc1/show-sells/e1/${mapped}`,
      );
    }
    expect(normalizeCanonicalUrl(`${ucBase}/show-sells/EVENT%23e1/print`, '', '')).toBe(
      '/units/u1/campaigns/uc1/show-sells/e1/sales',
    );
    expect(normalizeCanonicalUrl(`${ucBase}/show-sells/EVENT%23e1/print/`, '?tab=slots', '')).toBe(
      '/units/u1/campaigns/uc1/show-sells/e1/sales',
    );
    expect(normalizeCanonicalUrl(`${ucBase}/foo/e1`, '?tab=sales', '')).toBe(
      '/units/u1/campaigns/uc1/foo/e1?tab=sales',
    );
    expect(normalizeCanonicalUrl(`${ucBase}/show-sells`, '?tab=sales', '')).toBe(
      '/units/u1/campaigns/uc1/show-sells?tab=sales',
    );
    expect(normalizeCanonicalUrl(`${ucBase}/show-sells/e1/slots`, '?tab=sales', '')).toBe(
      '/units/u1/campaigns/uc1/show-sells/e1/slots?tab=sales',
    );
    expect(normalizeCanonicalUrl('/home', '?tab=orders', '')).toBe('/home?tab=orders');
    expect(normalizeCanonicalUrl('/units/u1', '?foo=1', '')).toBe('/units/u1?foo=1');
    expect(normalizeCanonicalUrl('/home', '?foo=1', '')).toBe('/home?foo=1');

    expect(normalizeCanonicalUrl('/join', '?code=ABCD1234', '')).toBe('/join/ABCD1234');
    expect(normalizeCanonicalUrl('/join', '?code=%20ABCD1234%20', '')).toBe('/join/ABCD1234');
    expect(normalizeCanonicalUrl('/join', '?code=../bad', '')).toBe('/join?code=../bad');

    expect(normalizeCanonicalUrl('/accept-invite', '?mode=unit&code=U123', '')).toBe('/accept-invite/unit/U123');
    expect(normalizeCanonicalUrl('/accept-invite', '?mode=unit-campaign', '')).toBe('/accept-invite/unit-campaign');
    expect(normalizeCanonicalUrl('/accept-invite', '?code=P123', '')).toBe('/accept-invite/profile/P123');
    expect(normalizeCanonicalUrl('/accept-invite', '?mode=bogus&code=C%20D', '')).toBe(
      '/accept-invite/profile/C%20D',
    );
    expect(normalizeCanonicalUrl('/accept-invite', '?mode=bogus', '')).toBe('/accept-invite/profile');
    expect(normalizeCanonicalUrl('/accept-invite', '?mode=unit&code=', '')).toBe('/accept-invite/unit');
    expect(normalizeCanonicalUrl('/accept-invite', '', '')).toBe('/accept-invite');

    expect(normalizeCanonicalUrl('/campaign-reports', '?mode=scout', '')).toBe('/campaign-reports/scout');
    expect(
      normalizeCanonicalUrl('/campaign-reports', '?unitId=UNIT%23u1&unitCampaignId=UC%23uc1', ''),
    ).toBe('/campaign-reports/unit/u1/uc1');
    expect(normalizeCanonicalUrl('/campaign-reports', '?unitId=UNIT%23u1', '')).toBe('/campaign-reports/unit/u1');
    expect(normalizeCanonicalUrl('/campaign-reports', '?mode=other', '')).toBe('/campaign-reports?mode=other');

    expect(
      normalizeCanonicalUrl(
        '/create-campaign',
        '?profileId=PROFILE%23p1&catalogId=CATALOG%23c1&unitId=keep-me',
        '',
      ),
    ).toBe('/create-campaign?profileId=p1&catalogId=c1&unitId=keep-me');
    expect(normalizeCanonicalUrl('/create-campaign', '?foo=bar', '')).toBe('/create-campaign?foo=bar');
    expect(normalizeCanonicalUrl('/create-campaign', '?', '')).toBe('/create-campaign');
    expect(normalizeCanonicalUrl('/create-campaign', '', '')).toBe('/create-campaign');

    const loginSearch = '?redirect=' + encodeURIComponent('/units?tab=access');
    expect(normalizeCanonicalUrl('/login', loginSearch, '')).toBe('/login' + loginSearch);
    expect(normalizeCanonicalUrl('/signup', '?email=a%40b.co', '')).toBe('/signup?email=a%40b.co');
    expect(normalizeCanonicalUrl('/forgot-password', '?x=1', '')).toBe('/forgot-password?x=1');
    expect(normalizeCanonicalUrl('/o/ORDER%231/tok', '', '')).toBe('/o/ORDER%231/tok');
    expect(normalizeCanonicalUrl('/r/ORDER%231/rcv/tok', '', '')).toBe('/r/ORDER%231/rcv/tok');

    expect(
      normalizeCanonicalUrl(
        '/scouts/PROFILE%23p1/campaigns/CAMPAIGN%23c1/orders/ORDER%23c1%23o1/edit',
        '',
        '',
      ),
    ).toBe('/scouts/p1/campaigns/c1/orders/o1/edit');
    expect(normalizeCanonicalUrl('/scouts/PROFILE%23p1/campaigns/CAMPAIGN%23c1/orders/new', '', '')).toBe(
      '/scouts/p1/campaigns/c1/orders/new',
    );
    expect(normalizeCanonicalUrl('/scouts/PROFILE%23p1/campaigns/CAMPAIGN%23c1/reports', '', '')).toBe(
      '/scouts/p1/campaigns/c1/reports',
    );
    expect(normalizeCanonicalUrl('/scouts/PROFILE%23p1/campaigns', '', '')).toBe('/scouts/p1/campaigns');
    expect(normalizeCanonicalUrl('/scouts/PROFILE%23p1/manage', '', '')).toBe('/scouts/p1/manage');
    expect(normalizeCanonicalUrl('/catalogs/CATALOG%23cat1/preview', '', '')).toBe('/catalogs/cat1/preview');
    expect(normalizeCanonicalUrl('/admin/user-data/ACCOUNT%23a1', '', '')).toBe('/admin/user-data/a1');
    expect(normalizeCanonicalUrl('/campaigns/CAMPAIGN%23c1/opportunities', '', '')).toBe('/show-sells');
    expect(normalizeCanonicalUrl('/campaigns/CAMP%23c2/opportunities/', '?from=x', '#frag')).toBe('/show-sells');
    expect(normalizeCanonicalUrl('/campaigns/c3/opportunities', '?foo=bar', '')).toBe('/show-sells');
    expect(normalizeCanonicalUrl('/campaign-reports/unit/UNIT%23u1', '', '')).toBe('/campaign-reports/unit/u1');
    expect(normalizeCanonicalUrl('/campaign-reports/scout/PROFILE%23p1/CAMPAIGN%23c9', '', '')).toBe(
      '/campaign-reports/scout/p1/c9',
    );
    expect(normalizeCanonicalUrl('/show-sells/EVENT%23e55/', '', '')).toBe('/show-sells/e55');
    expect(normalizeCanonicalUrl('/show-sells/past', '', '')).toBe('/show-sells/past');
    expect(normalizeCanonicalUrl('/campaigns//opportunities', '', '')).toBe('/campaigns//opportunities');
  });

  it('silently normalizes legacy browser URLs on render, popstate, and navigate without clobbering explicit args', async () => {
    mountRouter();
    const frame = installMockShellFrame();
    document.getElementById('app')!.appendChild(frame);
    const main = document.getElementById(bridge.MAIN_CONTENT_ID)!;
    const ajaxSpy = vi.spyOn(htmx, 'ajax').mockImplementation(async (_verb, url, opts) => {
      const target = (opts as { target: HTMLElement }).target;
      if (typeof url === 'string' && url.includes('/shell')) {
        target.innerHTML = '<div id="kw-unit-tab-panel" data-kw-unit-panel></div>';
      }
    });

    window.history.replaceState({}, '', '/units/UNIT%23u1?tab=payments');
    await renderCurrentRoute(window.location.pathname);
    expect(window.location.pathname + window.location.search).toBe('/units/u1/payments');
    expect(ajaxSpy).toHaveBeenCalledWith(
      'get',
      '/api/ui/units/u1/tab/payments',
      expect.objectContaining({ target: expect.any(HTMLElement) }),
    );

    window.history.replaceState({}, '', '/join?code=ABCD1234');
    window.dispatchEvent(new PopStateEvent('popstate'));
    await vi.waitFor(() => {
      expect(window.location.pathname).toBe('/join/ABCD1234');
      expect(ajaxSpy).toHaveBeenCalledWith(
        'get',
        '/api/ui/units/join?code=ABCD1234',
        expect.objectContaining({ target: main }),
      );
    });

    window.history.replaceState({}, '', '/home');
    await renderCurrentRoute('/units/UNIT%23abc/campaigns/UC%23def?tab=showSells');
    expect(window.location.pathname).toBe('/home');

    await renderCurrentRoute('/accept-invite?mode=unit&code=INV9#frag');
    await renderCurrentRoute('/accept-invite?mode=profile');
    await renderCurrentRoute('/accept-invite?code=');

    navigate('/units/UNIT%23u9?tab=access');
    expect(window.location.pathname + window.location.search).toBe('/units/u9/access');
    navigate('/accept-invite?mode=unit-campaign&code=JC1');
    expect(window.location.pathname).toBe('/accept-invite/unit-campaign/JC1');
    navigate('https://evil.example/phish');
    expect(window.location.pathname).toBe('/home');
  });

  it('silently redirects legacy Unit Campaign paths and tab queries via replaceState with zero query strings', async () => {
    mountRouter();
    document.getElementById('app')?.appendChild(installMockShellFrame());
    const replaceSpy = vi.spyOn(window.history, 'replaceState');
    const cases: Array<[string, string, string]> = [
      ['/units/u1/campaigns/uc1/inventory', '', '/units/u1/campaigns/uc1/stock'],
      ['/units/UNIT%23u1/campaigns/UC%23uc1/fulfillment', '?keep=1', '/units/u1/campaigns/uc1/orders'],
      ['/units/u1/campaigns/uc1/overview', '', '/units/u1/campaigns'],
      ['/units/u1/campaigns/uc1/reports', '', '/campaign-reports/unit/u1/uc1'],
      ['/units/u1/campaigns/uc1', '?tab=overview', '/units/u1/campaigns'],
      ['/units/u1/campaigns/uc1', '?tab=reports', '/campaign-reports/unit/u1/uc1'],
      ['/units/u1/campaigns/uc1', '?tab=inventory', '/units/u1/campaigns/uc1/stock'],
      ['/units/u1/campaigns/uc1', '?tab=showSells', '/units/u1/campaigns/uc1/show-sells'],
      ['/units/u1/campaigns/uc1', '?tab=custody', '/units/u1/campaigns/uc1/custody'],
      ['/units/u1/campaigns/uc1', '?tab=fulfillment', '/units/u1/campaigns/uc1/orders'],
      ['/units/u1/campaigns/uc1', '?tab=credits', '/units/u1/campaigns/uc1/credits'],
      ['/units/u1/campaigns/uc1', '?tab=movements', '/units/u1/campaigns/uc1/movements'],
      ['/units/u1/campaigns/uc1', '?tab=weOwe', '/units/u1/campaigns/uc1/we-owe'],
    ];
    for (const [path, search, expected] of cases) {
      window.history.replaceState({}, '', `${path}${search}`);
      replaceSpy.mockClear();
      await renderCurrentRoute();
      expect(window.location.pathname).toBe(expected);
      expect(window.location.search).toBe('');
      expect(replaceSpy).toHaveBeenCalledWith({}, '', expected);
    }
    replaceSpy.mockRestore();
  });

  it('reuses 4-tab unit detail shells, distinguishes unit keys from UC keys, and supports panel selectors', async () => {
    const frame = installMockShellFrame();
    const main = frame.querySelector('main')!;
    main.innerHTML =
      '<div data-kw-shell-key="unit|u1">' +
      '<div role="tablist">' +
      '<button id="ut-settings" type="button" role="tab" data-kw-tab="settings" aria-selected="true"></button>' +
      '<button id="ut-access" type="button" role="tab" data-kw-tab="access" aria-selected="false"></button>' +
      '</div>' +
      '<div data-kw-unit-panel></div>' +
      '</div>';
    document.getElementById('app')!.appendChild(frame);
    const shellRoot = main.querySelector('[data-kw-shell-key]')!;
    const panel = main.querySelector('[data-kw-unit-panel]')!;
    const ajaxSpy = vi.spyOn(htmx, 'ajax').mockResolvedValue(undefined);

    await renderCurrentRoute('/units/u1/access');
    expect(ajaxSpy).toHaveBeenCalledTimes(1);
    expect(ajaxSpy).toHaveBeenCalledWith('get', '/api/ui/units/u1/tab/access', expect.objectContaining({ target: panel }));
    expect(shellRoot.querySelector('#ut-access')?.getAttribute('aria-selected')).toBe('true');
    expect(shellRoot.querySelector('#ut-settings')?.getAttribute('aria-selected')).toBe('false');

    // A UNIT#|UC# 2-part shell key must NOT be mistaken for a unit|<id> shell.
    shellRoot.setAttribute('data-kw-shell-key', 'UNIT#u1|UC#uc2');
    ajaxSpy.mockClear();
    await renderCurrentRoute('/units/u1/settings');
    expect(ajaxSpy).toHaveBeenCalledWith(
      'get',
      '/api/ui/units/u1/shell?tab=settings',
      expect.objectContaining({ target: main }),
    );
  });

  it('re-fetches shell when target tab is absent from the mounted tablist', async () => {
    const frame = installMockShellFrame();
    const main = frame.querySelector('main')!;
    main.innerHTML =
      '<div data-kw-shell-key="UNIT#u1|UC#uc1">' +
      '<div role="tablist">' +
      '<button id="kw-uc-tab-stock" type="button" role="tab" data-kw-tab="stock" aria-selected="true"></button>' +
      '</div>' +
      '<div id="kw-uc-tab-panel" data-kw-unit-campaign-panel></div>' +
      '</div>';
    document.getElementById('app')!.appendChild(frame);
    const ajaxSpy = vi.spyOn(htmx, 'ajax').mockResolvedValue(undefined);

    await renderCurrentRoute('/units/u1/campaigns/uc1/we-owe');
    expect(ajaxSpy).toHaveBeenCalledWith(
      'get',
      expect.stringContaining('/shell?tab=we-owe'),
      expect.objectContaining({ target: main }),
    );
  });

  it('applies data-kw-replace-url after simple authed render with safe canonical replaceState only', async () => {
    mountRouter();
    const frame = installMockShellFrame();
    document.getElementById('app')!.appendChild(frame);
    const main = document.getElementById(bridge.MAIN_CONTENT_ID)!;
    const navBtn = document.createElement('button');
    navBtn.className = 'kw-nav-item';
    navBtn.setAttribute('data-nav', '/campaign-reports');
    document.body.appendChild(navBtn);

    vi.spyOn(htmx, 'ajax').mockImplementation(async (_verb, url, opts) => {
      const target = (opts as { target: HTMLElement }).target;
      if (String(url).startsWith('/api/ui/datasets/campaign-reports')) {
        target.innerHTML = '<div data-kw-replace-url="/campaign-reports/unit/UNIT%23u1/UC%23uc1"></div>';
      }
    });

    window.history.replaceState({}, '', '/campaign-reports');
    await renderCurrentRoute('/campaign-reports');
    expect(window.location.pathname).toBe('/campaign-reports/unit/u1/uc1');
    expect(navBtn.classList.contains('kw-nav-item--active')).toBe(true);
    expect(main.querySelector('[data-kw-replace-url]')).not.toBeNull();

    // Unsafe external redirect is ignored.
    window.history.replaceState({}, '', '/campaign-reports');
    vi.spyOn(htmx, 'ajax').mockImplementation(async (_verb, _url, opts) => {
      const target = (opts as { target: HTMLElement }).target;
      target.innerHTML = '<div data-kw-replace-url="https://evil.example/phish"></div>';
    });
    await renderCurrentRoute('/campaign-reports');
    expect(window.location.pathname).toBe('/campaign-reports');

    // Whitespace-only and missing directive leave URL untouched.
    vi.spyOn(htmx, 'ajax').mockImplementation(async (_verb, _url, opts) => {
      const target = (opts as { target: HTMLElement }).target;
      target.innerHTML = '<div data-kw-replace-url="   "></div>';
    });
    await renderCurrentRoute('/campaign-reports');
    expect(window.location.pathname).toBe('/campaign-reports');

    vi.spyOn(htmx, 'ajax').mockImplementation(async (_verb, _url, opts) => {
      const target = (opts as { target: HTMLElement }).target;
      target.innerHTML = '<div>no directive</div>';
    });
    await renderCurrentRoute('/campaign-reports');
    expect(window.location.pathname).toBe('/campaign-reports');

    // Failed ajax does not apply directive and does not throw.
    vi.spyOn(htmx, 'ajax').mockRejectedValueOnce(new Error('network down'));
    await renderCurrentRoute('/campaign-reports');
    expect(window.location.pathname).toBe('/campaign-reports');

    // Direct navigation from legacy opportunities URL lands on /show-sells.
    vi.spyOn(htmx, 'ajax').mockResolvedValueOnce(undefined as never);
    window.history.replaceState({}, '', '/campaigns/CAMP%23c77/opportunities?foo=1');
    await renderCurrentRoute('/campaigns/CAMP%23c77/opportunities');
    expect(window.location.pathname).toBe('/show-sells');
  });

  it('marks settings and new sidebar links active on exact and slash sub-paths only', () => {
    const navPaths = ['/settings', '/units', '/show-sells', '/campaign-reports', '/accept-invite'];
    for (const nav of navPaths) {
      const btn = document.createElement('button');
      btn.className = 'kw-nav-item';
      btn.setAttribute('data-nav', nav);
      btn.setAttribute('data-test-nav', nav);
      document.body.appendChild(btn);
    }
    const activeFor = (path: string): string[] => {
      syncActiveNav(path);
      return Array.from(document.querySelectorAll('.kw-nav-item--active')).map(
        (el) => el.getAttribute('data-test-nav') ?? '',
      );
    };
    expect(activeFor('/settings')).toEqual(['/settings']);
    expect(activeFor('/account/settings')).toEqual(['/settings']);
    expect(activeFor('/account/settings/passkeys')).toEqual(['/settings']);
    expect(activeFor('/units/u1/settings')).toEqual(['/units']);
    expect(activeFor('/show-sells/past')).toEqual(['/show-sells']);
    expect(activeFor('/campaign-reports/scout/p1')).toEqual(['/campaign-reports']);
    expect(activeFor('/accept-invite/unit')).toEqual(['/accept-invite']);
    expect(activeFor('/units-extra')).toEqual([]);
  });

  it('redirects legacy Show & Sell /print to /sales via replaceState and opens print sheets after panel settles', async () => {
    mountRouter();
    document.getElementById('app')!.appendChild(installMockShellFrame());
    const order: string[] = [];
    const replaceSpy = vi.spyOn(window.history, 'replaceState');
    vi.spyOn(htmx, 'ajax').mockImplementation(async (_verb, url) => {
      order.push(`start:${String(url)}`);
      if (typeof url === 'string' && url.includes('/shell')) {
        const panelTarget = document.getElementById(bridge.MAIN_CONTENT_ID)!;
        panelTarget.innerHTML = '<div id="kw-ss-tab-panel" data-kw-show-sell-panel></div>';
      }
      if (typeof url === 'string' && url.includes('/sales?')) {
        await new Promise((resolve) => setTimeout(resolve, 10));
        order.push('sales-settled');
      }
      return undefined;
    });
    const onPrint = vi.fn(() => order.push('print-event'));
    window.addEventListener('kw:open-print-sheets', onPrint);
    try {
      window.history.replaceState({}, '', '/units/UNIT%23u1/campaigns/UC%23uc2/show-sells/EVENT%23e1/print?tab=print');
      await renderCurrentRoute();
      expect(window.location.pathname).toBe('/units/u1/campaigns/uc2/show-sells/e1/sales');
      expect(window.location.search).toBe('');
      expect(replaceSpy).toHaveBeenCalledWith({}, '', '/units/u1/campaigns/uc2/show-sells/e1/sales');
      expect(onPrint).toHaveBeenCalledTimes(1);
      expect(htmx.ajax).toHaveBeenCalledWith(
        'get',
        '/api/ui/show-and-sells/e1/sales?unitId=u1&unitCampaignId=uc2',
        expect.objectContaining({ target: expect.any(HTMLElement) }),
      );
      expect(order.indexOf('print-event')).toBeGreaterThan(order.indexOf('sales-settled'));

      onPrint.mockClear();
      order.length = 0;
      navigate('/units/u1/campaigns/uc2/show-sells/e1/print');
      expect(window.location.pathname).toBe('/units/u1/campaigns/uc2/show-sells/e1/sales');
      await vi.waitFor(() => expect(onPrint).toHaveBeenCalledTimes(1));
      expect(order.indexOf('print-event')).toBeGreaterThan(order.indexOf('sales-settled'));

      onPrint.mockClear();
      await renderCurrentRoute('/units/u1/campaigns/uc2/show-sells/e1/sales');
      expect(onPrint).not.toHaveBeenCalled();
    } finally {
      window.removeEventListener('kw:open-print-sheets', onPrint);
    }
  });

  it('keeps browser URL clean on versioned report slash routes while passing version to API', async () => {
    mountRouter();
    document.getElementById('app')!.appendChild(installMockShellFrame());
    vi.spyOn(htmx, 'ajax').mockImplementation(async (_verb, url) => {
      if (typeof url === 'string' && url.includes('/shell')) {
        document.getElementById(bridge.MAIN_CONTENT_ID)!.innerHTML =
          '<div id="kw-ss-tab-panel" data-kw-show-sell-panel></div>';
      }
      return undefined;
    });

    navigate('/units/u1/campaigns/uc2/show-sells/ev3/report/v/7');
    await vi.waitFor(() => {
      expect(htmx.ajax).toHaveBeenCalledWith(
        'get',
        '/api/ui/datasets/show-and-sells/ev3/report?version=7&unitId=u1&unitCampaignId=uc2',
        expect.objectContaining({ target: expect.any(HTMLElement) }),
      );
    });
    expect(window.location.pathname).toBe('/units/u1/campaigns/uc2/show-sells/ev3/report/v/7');
    expect(window.location.search).toBe('');
  });
});
