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
  openModalDialog,
  renderCurrentRoute,
  resolveRoute,
  restoreModalDrawerIfNoOpenDialog,
  rotateFormIdempotencyKey,
  seedTargetRenderSeq,
  setModalDrawerHidden,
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
      shellPath: '/api/ui/profiles/PROFILE%23abc/campaigns-shell',
      apiPath: '/api/ui/campaigns/by-profile/PROFILE%23abc',
      panelId: 'kw-profile-campaigns-panel',
    });
    expect(resolveRoute('/scouts/PROFILE#raw/manage')).toEqual({
      kind: 'authed',
      apiPath: '/api/ui/profiles/PROFILE%23raw/manage',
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
      apiPath: '/api/ui/catalogs/CATALOG%231/preview',
    });
    expect(resolveRoute('/units')).toEqual({ kind: 'authed', apiPath: '/api/ui/units' });
    expect(resolveRoute('/join')).toEqual({ kind: 'authed', apiPath: '/api/ui/units/join' });
    expect(resolveRoute('/units/UNIT%231')).toEqual({ kind: 'authed', apiPath: '/api/ui/units/UNIT%231' });
    expect(resolveRoute('/units/UNIT%231/campaigns/CAMP%232')).toEqual({
      kind: 'authed',
      shellPath: '/api/ui/units/UNIT%231/campaigns/CAMP%232/shell?tab=overview',
      apiPath: '/api/ui/units/UNIT%231/campaigns/CAMP%232',
      panelId: 'kw-uc-tab-panel',
      shellKey: 'UNIT#1|CAMP#2',
      activeTab: 'overview',
    });
    expect(resolveRoute('/units/UNIT%231/campaigns/CAMP%232/overview')).toEqual({
      kind: 'authed',
      shellPath: '/api/ui/units/UNIT%231/campaigns/CAMP%232/shell?tab=overview',
      apiPath: '/api/ui/units/UNIT%231/campaigns/CAMP%232',
      panelId: 'kw-uc-tab-panel',
      shellKey: 'UNIT#1|CAMP#2',
      activeTab: 'overview',
    });
    expect(resolveRoute('/units/UNIT%231/campaigns/CAMP%232/inventory')).toEqual({
      kind: 'authed',
      shellPath: '/api/ui/units/UNIT%231/campaigns/CAMP%232/shell?tab=inventory',
      apiPath: '/api/ui/inventory/unit-campaigns/CAMP%232/panel',
      panelId: 'kw-uc-tab-panel',
      shellKey: 'UNIT#1|CAMP#2',
      activeTab: 'inventory',
    });
    expect(resolveRoute('/units/UNIT%231/campaigns/CAMP%232/fulfillment')).toEqual({
      kind: 'authed',
      shellPath: '/api/ui/units/UNIT%231/campaigns/CAMP%232/shell?tab=fulfillment',
      apiPath: '/api/ui/inventory/unit-campaigns/CAMP%232/fulfillment',
      panelId: 'kw-uc-tab-panel',
      shellKey: 'UNIT#1|CAMP#2',
      activeTab: 'fulfillment',
    });
    expect(resolveRoute('/units/UNIT#1/campaigns/UC#2/inventory')).toEqual({
      kind: 'authed',
      shellPath: '/api/ui/units/UNIT%231/campaigns/UC%232/shell?tab=inventory',
      apiPath: '/api/ui/inventory/unit-campaigns/UC%232/panel',
      panelId: 'kw-uc-tab-panel',
      shellKey: 'UNIT#1|UC#2',
      activeTab: 'inventory',
    });
    expect(resolveRoute('/units/1/campaigns/2/show-sells')).toEqual({
      kind: 'authed',
      shellPath: '/api/ui/units/1/campaigns/2/shell?tab=show-sells',
      apiPath: '/api/ui/show-and-sells/unit-campaigns/2',
      panelId: 'kw-uc-tab-panel',
      shellKey: 'UNIT#1|UC#2',
      activeTab: 'show-sells',
    });
    expect(resolveRoute('/units/UNIT%231/campaigns/UC%232/we-owe')).toEqual({
      kind: 'authed',
      shellPath: '/api/ui/units/UNIT%231/campaigns/UC%232/shell?tab=we-owe',
      apiPath: '/api/ui/show-and-sells/unit-campaigns/UC%232/we-owe',
      panelId: 'kw-uc-tab-panel',
      shellKey: 'UNIT#1|UC#2',
      activeTab: 'we-owe',
    });
    expect(resolveRoute('/units/u1/campaigns/uc2/show-sells/ev3')).toEqual({
      kind: 'authed',
      shellPath: '/api/ui/show-and-sells/ev3/shell?tab=slots',
      apiPath: '/api/ui/show-and-sells/ev3/slots',
      panelId: 'kw-ss-tab-panel',
      shellKey: 'ss|UNIT#u1|UC#uc2|EVENT#ev3',
      activeTab: 'slots',
    });
    expect(resolveRoute('/units/UNIT%231/campaigns/UC%232/reports')).toEqual({
      kind: 'authed',
      shellPath: '/api/ui/units/UNIT%231/campaigns/UC%232/shell?tab=reports',
      apiPath: '/api/ui/datasets/unit-campaigns/UC%232/reports',
      panelId: 'kw-uc-tab-panel',
      shellKey: 'UNIT#1|UC#2',
      activeTab: 'reports',
    });
    for (const tab of ['slots', 'allocations', 'sales', 'print', 'finalization', 'report']) {
      const apiPath =
        tab === 'report'
          ? '/api/ui/datasets/show-and-sells/EVENT%233/report'
          : `/api/ui/show-and-sells/EVENT%233/${tab}`;
      expect(resolveRoute(`/units/UNIT%231/campaigns/UC%232/show-sells/EVENT%233/${tab}`)).toEqual({
        kind: 'authed',
        shellPath: `/api/ui/show-and-sells/EVENT%233/shell?tab=${tab}`,
        apiPath,
        panelId: 'kw-ss-tab-panel',
        shellKey: 'ss|UNIT#1|UC#2|EVENT#3',
        activeTab: tab,
      });
    }
    expect(resolveRoute('/units/u1/campaigns/uc2/show-sells/ev3/unknown')).toEqual({ kind: 'unknown' });
    expect(resolveRoute('/campaigns/CAMP%231/opportunities/')).toEqual({
      kind: 'authed',
      apiPath: '/api/ui/show-and-sells/campaigns/CAMP%231/opportunities',
    });
    expect(resolveRoute('/units/u1/campaigns/uc1/unknown')).toEqual({ kind: 'unknown' });
    expect(resolveRoute('/units/u1/campaigns/uc1/toString')).toEqual({ kind: 'unknown' });
    expect(resolveRoute('/units/u-1/reports')).toEqual({ kind: 'unknown' });
    expect(resolveRoute('/admin/user-data/ACCOUNT%239')).toEqual({
      kind: 'authed',
      shellPath: '/api/ui/admin/users/ACCOUNT%239/shell?defer=1',
      apiPath: '/api/ui/admin/users/ACCOUNT%239/tab/profiles?counts=1',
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
    await renderCurrentRoute('/units/u1/campaigns/uc1/inventory');
    expect(htmx.ajax).toHaveBeenCalledWith(
      'get',
      '/api/ui/units/u1/campaigns/uc1/shell?tab=inventory',
      expect.anything(),
    );
    expect(htmx.ajax).toHaveBeenCalledWith('get', '/api/ui/inventory/unit-campaigns/uc1/panel', expect.anything());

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
    expect(scoutsNav.classList.contains('kw-nav-item--active')).toBe(true);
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
    expect(ajaxSpy).toHaveBeenCalledWith(
      'get',
      '/api/ui/campaigns/create?catalogId=CATALOG%231',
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
      '<button type="button" role="tab" data-kw-tab="overview" aria-selected="true" class="kw-tab kw-tab--active"></button>' +
      '<button type="button" role="tab" data-kw-tab="inventory" aria-selected="false" class="kw-tab"></button>' +
      '<button type="button" role="tab" data-kw-tab="fulfillment" aria-selected="false" class="kw-tab"></button>' +
      '</div>' +
      '<div id="kw-uc-tab-panel" data-kw-unit-campaign-panel></div>' +
      '</div>';
    document.getElementById('app')!.appendChild(frame);
    const shellRoot = main.querySelector('[data-kw-shell-key]')!;
    const panel = document.getElementById('kw-uc-tab-panel')!;
    const ajaxSpy = vi.spyOn(htmx, 'ajax').mockResolvedValue(undefined);

    await renderCurrentRoute('/units/UNIT%231/campaigns/UC%232/inventory');
    expect(ajaxSpy).toHaveBeenCalledTimes(1);
    expect(ajaxSpy).toHaveBeenCalledWith(
      'get',
      '/api/ui/inventory/unit-campaigns/UC%232/panel',
      expect.objectContaining({ target: panel, swap: 'innerHTML' }),
    );
    const invTab = shellRoot.querySelector('[data-kw-tab="inventory"]')!;
    const overviewTab = shellRoot.querySelector('[data-kw-tab="overview"]')!;
    const fulfillTab = shellRoot.querySelector('[data-kw-tab="fulfillment"]')!;
    expect(main.querySelector('[data-kw-shell-key]')).toBe(shellRoot);
    expect(invTab.getAttribute('aria-selected')).toBe('true');
    expect(invTab.classList.contains('kw-tab--active')).toBe(true);
    expect(overviewTab.getAttribute('aria-selected')).toBe('false');
    expect(overviewTab.classList.contains('kw-tab--active')).toBe(false);

    ajaxSpy.mockClear();
    window.history.replaceState({}, '', '/units/UNIT%231/campaigns/UC%232/fulfillment');
    window.dispatchEvent(new PopStateEvent('popstate'));
    await vi.waitFor(() => {
      expect(ajaxSpy).toHaveBeenCalledWith(
        'get',
        '/api/ui/inventory/unit-campaigns/UC%232/fulfillment',
        expect.objectContaining({ target: panel, swap: 'innerHTML' }),
      );
    });
    expect(ajaxSpy).toHaveBeenCalledTimes(1);
    expect(main.querySelector('[data-kw-shell-key]')).toBe(shellRoot);
    expect(fulfillTab.getAttribute('aria-selected')).toBe('true');
    expect(invTab.getAttribute('aria-selected')).toBe('false');
  });

  it('aborts stale Unit Campaign tab request and refetches shell on key mismatch or missing panel', async () => {
    const frame = installMockShellFrame();
    const main = frame.querySelector('main')!;
    main.innerHTML =
      '<div data-kw-shell-key="UNIT#1|UC#2">' +
      '<button type="button" role="tab" data-kw-tab="inventory"></button>' +
      '<button type="button" role="tab" data-kw-tab="fulfillment"></button>' +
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

    const firstTab = renderCurrentRoute('/units/UNIT%231/campaigns/UC%232/inventory');
    await vi.waitFor(() => expect(typeof resolveSlow).toBe('function'));
    const firstSeq = getCurrentRenderSeq();
    ajaxSpy.mockResolvedValueOnce(undefined);
    await renderCurrentRoute('/units/UNIT%231/campaigns/UC%232/fulfillment');
    expect(getCurrentRenderSeq()).toBeGreaterThan(firstSeq);
    expect(triggerSpy).toHaveBeenCalledWith(panel, 'htmx:abort');
    resolveSlow();
    await firstTab;

    ajaxSpy.mockClear();
    await renderCurrentRoute('/units/UNIT%231/campaigns/UC%2399/overview');
    expect(ajaxSpy).toHaveBeenCalledWith(
      'get',
      '/api/ui/units/UNIT%231/campaigns/UC%2399/shell?tab=overview',
      expect.objectContaining({ target: main }),
    );

    // Retired data-uc-shell-key attribute is ignored and triggers shell refetch.
    main.innerHTML =
      '<div data-uc-shell-key="UNIT#1|UC#2"><div id="kw-uc-tab-panel" data-kw-unit-campaign-panel></div></div>';
    ajaxSpy.mockClear();
    await renderCurrentRoute('/units/UNIT%231/campaigns/UC%232/inventory');
    expect(ajaxSpy).toHaveBeenCalledWith(
      'get',
      '/api/ui/units/UNIT%231/campaigns/UC%232/shell?tab=inventory',
      expect.objectContaining({ target: main }),
    );

    // Retired data-uc-tab attribute is ignored when syncing mounted tabs.
    main.innerHTML =
      '<div data-kw-shell-key="UNIT#1|UC#2">' +
      '<button type="button" role="tab" data-uc-tab="inventory" aria-selected="false"></button>' +
      '<div id="kw-uc-tab-panel" data-kw-unit-campaign-panel></div>' +
      '</div>';
    ajaxSpy.mockClear();
    await renderCurrentRoute('/units/UNIT%231/campaigns/UC%232/inventory');
    expect(main.querySelector('[data-uc-tab="inventory"]')!.getAttribute('aria-selected')).toBe('false');

    main.innerHTML = '<div data-kw-shell-key="UNIT#1|UC#2"></div>';
    ajaxSpy.mockClear();
    await renderCurrentRoute('/units/UNIT%231/campaigns/UC%232/inventory');
    expect(ajaxSpy).toHaveBeenCalledWith(
      'get',
      '/api/ui/units/UNIT%231/campaigns/UC%232/shell?tab=inventory',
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
      '/api/ui/show-and-sells/EVENT%23ev3/sales',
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
      '/api/ui/show-and-sells/EVENT%23ev3/sales',
      expect.objectContaining({ target: panel }),
    );

    // Non-standard key format falls through cleanly to shell refetch.
    main.innerHTML = '<div data-kw-shell-key="custom"></div><div id="kw-ss-tab-panel"></div>';
    ajaxSpy.mockClear();
    await renderCurrentRoute('/units/u1/campaigns/uc2/show-sells/ev3/slots');
    expect(ajaxSpy).toHaveBeenCalledWith(
      'get',
      '/api/ui/show-and-sells/ev3/shell?tab=slots',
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
});
