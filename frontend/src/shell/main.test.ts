import { describe, expect, it, vi } from 'vitest';

const startSpy = vi.fn();
const dataSpy = vi.fn();
const registerAuth = vi.fn();
const registerMedia = vi.fn();
const registerPos = vi.fn();
const registerReport = vi.fn();
const installBridge = vi.fn();
const installHub = vi.fn();
const installToasts = vi.fn();
const installForms = vi.fn();
const mountFooter = vi.fn();
const installRouter = vi.fn();
const renderRoute = vi.fn().mockResolvedValue(undefined);
const htmxConfig: Record<string, unknown> = {};

vi.mock('@alpinejs/csp', () => ({
  default: { start: startSpy, data: dataSpy },
}));
vi.mock('htmx.org', () => ({
  default: { config: htmxConfig, ajax: vi.fn() },
}));
vi.mock('../lib/amplify', () => ({}));
vi.mock('../islands/auth-island', () => ({ registerAuthIslands: registerAuth }));
vi.mock('../islands/media-admin-island', () => ({ registerMediaAdminIslands: registerMedia }));
vi.mock('../islands/pos-island', () => ({ registerPosIslands: registerPos }));
vi.mock('../islands/report-island', () => ({ registerReportIslands: registerReport }));
vi.mock('./htmxBridge', () => ({ installAuthHubListener: installHub, installHtmxBridge: installBridge }));
vi.mock('./toast', () => ({ installToastListeners: installToasts }));
vi.mock('./formInteractions', () => ({ installFormInteractions: installForms }));
vi.mock('./devFooter', () => ({ mountDevFooter: mountFooter }));
vi.mock('./router', () => ({ installRouterListeners: installRouter, renderCurrentRoute: renderRoute }));

describe('shell/main', () => {
  it('bootstraps islands, htmx config, alpine, footer, and router', async () => {
    await import('./main');
    expect(registerAuth).toHaveBeenCalledTimes(1);
    expect(registerMedia).toHaveBeenCalledTimes(1);
    expect(registerPos).toHaveBeenCalledTimes(1);
    expect(registerReport).toHaveBeenCalledTimes(1);
    expect(htmxConfig.includeIndicatorStyles).toBe(false);
    expect(htmxConfig.selfRequestsOnly).toBe(true);
    expect(htmxConfig.historyEnabled).toBe(false);
    expect(htmxConfig.historyCacheSize).toBe(0);
    expect(htmxConfig.allowScriptTags).toBe(false);
    expect(htmxConfig.allowEval).toBe(false);
    expect(installHub).toHaveBeenCalledTimes(1);
    expect(installToasts).toHaveBeenCalledTimes(1);
    expect(installBridge).toHaveBeenCalledTimes(1);
    expect(installForms).toHaveBeenCalledTimes(1);
    expect(dataSpy).toHaveBeenCalledTimes(2);
    expect(startSpy).toHaveBeenCalledTimes(1);
    expect(mountFooter).toHaveBeenCalledTimes(1);
    expect(installRouter).toHaveBeenCalledTimes(1);
    expect(renderRoute).toHaveBeenCalledTimes(1);
  });
});
