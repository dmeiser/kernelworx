import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import htmx from 'htmx.org';
import * as bridge from './htmxBridge';
import { installRouterListeners, navigate, renderCurrentRoute, resolveRoute } from './router';

vi.mock('htmx.org', () => ({
  default: {
    ajax: vi.fn().mockResolvedValue(undefined),
    config: {},
  },
}));

describe('shell/router', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '<div id="app"></div>';
    document.head.querySelector('meta[name="robots"]')?.remove();
    window.history.replaceState({}, '', '/');
    vi.spyOn(bridge, 'refreshIdToken').mockResolvedValue('token-abc');
    vi.spyOn(bridge, 'redirectToLogin').mockImplementation(() => {});
  });

  afterEach(() => {
    vi.restoreAllMocks();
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
      apiPath: '/api/ui/campaigns/by-profile/PROFILE%23abc',
    });
    expect(resolveRoute('/scouts/PROFILE#raw/manage')).toEqual({
      kind: 'authed',
      apiPath: '/api/ui/profiles/PROFILE%23raw/manage',
    });
    expect(resolveRoute('/scouts/p1/campaigns/c1/orders')).toEqual({
      kind: 'authed',
      shellPath: '/api/ui/campaigns/c1/shell',
      apiPath: '/api/ui/campaigns/c1/orders',
    });
    expect(resolveRoute('/scouts/p1/campaigns/c1/orders/new')).toEqual({
      kind: 'authed',
      shellPath: '/api/ui/campaigns/c1/shell',
      apiPath: '/api/ui/campaigns/c1/orders/new',
    });
    expect(resolveRoute('/scouts/p1/campaigns/c1/orders/o1/edit')).toEqual({
      kind: 'authed',
      shellPath: '/api/ui/campaigns/c1/shell',
      apiPath: '/api/ui/campaigns/orders/o1/edit',
    });
    expect(resolveRoute('/catalogs/CATALOG%231/preview')).toEqual({
      kind: 'authed',
      apiPath: '/api/ui/catalogs/CATALOG%231/preview',
    });
    expect(resolveRoute('/units/u-1/reports')).toEqual({
      kind: 'authed',
      apiPath: '/api/ui/account/units-placeholder',
    });
    expect(resolveRoute('/admin/user-data/ACCOUNT%239')).toEqual({
      kind: 'authed',
      apiPath: '/api/ui/admin/users/ACCOUNT%239/shell',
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

  it('injects noindex and HX-Request header for public buyer routes', async () => {
    await renderCurrentRoute('/o/camp-1/tok-1');
    expect(document.head.querySelector('meta[name="robots"]')?.getAttribute('content')).toBe('noindex, nofollow');
    expect(document.querySelector('[role="progressbar"]')).not.toBeNull();
    expect(htmx.ajax).toHaveBeenCalledWith(
      'get',
      '/api/public/offers/camp-1/tok-1',
      expect.objectContaining({ headers: { 'HX-Request': 'true' } }),
    );

    await renderCurrentRoute('/story');
    expect(document.head.querySelector('meta[name="robots"]')).toBeNull();
  });

  it('redirects unauthenticated users to login for protected routes', async () => {
    vi.spyOn(bridge, 'refreshIdToken').mockResolvedValueOnce(null);
    await renderCurrentRoute('/scouts');
    expect(bridge.redirectToLogin).toHaveBeenCalledTimes(1);
    expect(htmx.ajax).not.toHaveBeenCalled();
  });

  it('loads shell frame once, reuses it, and supports campaign shell + panel routes', async () => {
    await renderCurrentRoute('/home');
    expect(htmx.ajax).toHaveBeenCalledTimes(2);
    expect(document.getElementById(bridge.SHELL_FRAME_ID)).not.toBeNull();

    vi.mocked(htmx.ajax).mockClear();
    await renderCurrentRoute('/scouts/p1/campaigns/c1/orders');
    expect(htmx.ajax).toHaveBeenCalledWith('get', '/api/ui/campaigns/c1/shell', expect.anything());
    expect(htmx.ajax).toHaveBeenCalledWith('get', '/api/ui/campaigns/c1/orders', expect.anything());
  });

  it('handles navigate, popstate, and intercepted internal anchor clicks', async () => {
    const cleanup = installRouterListeners();
    navigate('/story');
    expect(window.location.pathname).toBe('/story');
    await vi.waitFor(() => {
      expect(document.body.textContent).toContain('The Story of KernelWorx');
    });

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

    cleanup();
  });

  it('creates app root if missing, falls back on malformed encoding, and reuses loaded shell main', async () => {
    document.body.innerHTML = '';
    await renderCurrentRoute('/scouts/%E0%A4%A/manage');
    expect(document.getElementById('app')).not.toBeNull();

    const frame = document.getElementById(bridge.SHELL_FRAME_ID)!;
    const realMain = document.createElement('main');
    realMain.id = bridge.MAIN_CONTENT_ID;
    frame.innerHTML = '';
    frame.appendChild(realMain);
    await renderCurrentRoute('/scouts/p1/campaigns/c1/orders');
    expect(document.getElementById(bridge.MAIN_CONTENT_ID)).toBe(realMain);

    navigate('/privacy', true);
    expect(window.location.pathname).toBe('/privacy');
    await vi.waitFor(() => expect(document.body.textContent).toContain('Privacy Policy'));

    expect(resolveRoute('/scouts/p1/campaigns/c1/unknown')).toEqual({ kind: 'unknown' });
    expect(resolveRoute('/units')).toEqual({ kind: 'authed', apiPath: '/api/ui/account/units-placeholder' });
    expect(resolveRoute('/catalogs/c1/orders')).toEqual({ kind: 'unknown' });
  });
});
