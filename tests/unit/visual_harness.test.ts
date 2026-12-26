import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  buildOracleBaseKey,
  compareDomOracles,
  isIgnoredEntry,
  resolveSemanticRole,
  sanitizeOracleText,
} from '../../scripts/extract_dom_oracle.mjs';
import {
  compareAxeReports,
  getDomMaskSelectorsForRoute,
  getIgnoreRegions,
  getIgnoreSelectorsForRoute,
  validateCliAndSelectJobs,
} from '../../scripts/compare_visual_parity.mjs';
import { ROUTE_CATALOG, shouldFaultLiveRequest } from '../visual/fixtures.mjs';

const REPO_ROOT = path.resolve(import.meta.dirname, '..', '..');
const DIFF_MANIFEST_PATH = path.join(REPO_ROOT, 'tests', 'visual', 'diff_manifest.json');
const BASELINE_DOM_DIR = path.join(REPO_ROOT, 'tests', 'visual', 'baselines', 'dom');

function makeEntry(overrides = {}) {
  return {
    tag: 'button',
    role: 'button',
    testId: null,
    text: 'Save',
    selectorHint: 'button',
    rect: { x: 10, y: 20, width: 100, height: 40 },
    styles: {
      fontSize: '14px',
      fontWeight: '600',
      lineHeight: '20px',
      paddingTop: '8px',
      paddingRight: '16px',
      paddingBottom: '8px',
      paddingLeft: '16px',
      gap: '8px',
      borderRadius: '8px',
      boxShadow: 'none',
      color: 'rgb(0, 0, 0)',
      backgroundColor: 'rgb(255, 255, 255)',
    },
    ...overrides,
  };
}

function readDomBaseline(slug, state = 'populated', viewport = '1440x900') {
  const filePath = path.join(BASELINE_DOM_DIR, `${slug}__${state}__${viewport}.json`);
  return JSON.parse(fs.readFileSync(filePath, 'utf8'));
}

describe('extract_dom_oracle semantic helpers', () => {
  it('strips zero-width characters, normalizes loopback ports, and collapses whitespace', () => {
    expect(sanitizeOracleText('  Save\u200B\u200C\u200D\uFEFF  Order  ')).toBe('Save Order');
    expect(sanitizeOracleText('\u200B')).toBe('');
    expect(sanitizeOracleText('http://127.0.0.1:41767/o/camp-1/tok-1')).toBe('http://127.0.0.1:0/o/camp-1/tok-1');
    expect(sanitizeOracleText('http://localhost:5173/o/camp-1/tok-1')).toBe('http://127.0.0.1:0/o/camp-1/tok-1');
    expect(sanitizeOracleText('https://example.com:8443/path')).toBe('https://example.com:8443/path');
  });

  it('classifies radio, checkbox, select, link, and container roles semantically', () => {
    expect(resolveSemanticRole({ tag: 'input', inputType: 'radio' })).toBe('radio');
    expect(resolveSemanticRole({ tag: 'input', inputType: 'RADIO' })).toBe('radio');
    expect(resolveSemanticRole({ tag: 'input', inputType: 'checkbox' })).toBe('checkbox');
    expect(resolveSemanticRole({ tag: 'input', inputType: 'CHECKBOX' })).toBe('checkbox');
    expect(resolveSemanticRole({ tag: 'input', inputType: 'text' })).toBe('textbox');
    expect(resolveSemanticRole({ tag: 'select' })).toBe('combobox');
    expect(resolveSemanticRole({ tag: 'a', hasHref: true })).toBe('link');
    expect(resolveSemanticRole({ tag: 'a', hasHref: false })).toBe('a');
    expect(resolveSemanticRole({ tag: 'footer' })).toBe('contentinfo');
    expect(resolveSemanticRole({ tag: 'div', explicitRole: 'tab' })).toBe('tab');
    expect(resolveSemanticRole({ tag: 'div', isCard: true })).toBe('card');
  });

  it('keys containers without descendant text and omits raw tags from non-testid keys', () => {
    expect(buildOracleBaseKey({ testId: 'submit-btn', role: 'button', label: 'Save', isContainer: false })).toBe(
      'testid:submit-btn',
    );
    expect(buildOracleBaseKey({ testId: '', role: 'main', label: '', isContainer: true })).toBe('main|container');
    expect(buildOracleBaseKey({ testId: '', role: 'banner', label: 'Primary', isContainer: true })).toBe(
      'banner|Primary',
    );
    expect(buildOracleBaseKey({ testId: '', role: 'button', label: 'Save', isContainer: false })).toBe('button|Save');
    expect(buildOracleBaseKey({ testId: '', role: 'textbox', label: '', isContainer: false })).toBe('textbox|-');
  });
});

describe('compareDomOracles', () => {
  it('matches semantically identical elements across different HTML tags without tag diffs', () => {
    const base = { elements: { 'button|Save#0': makeEntry({ tag: 'div', role: 'button', text: 'Save' }) } };
    const candidate = { elements: { 'button|Save#0': makeEntry({ tag: 'button', role: 'button', text: 'Save' }) } };
    const result = compareDomOracles(base, candidate);
    expect(result.match).toBe(true);
    expect(result.diffs).toEqual([]);
  });

  it('flags heading level changes and input-vs-textarea swaps via semantic tag checks', () => {
    const headingBase = {
      elements: { 'heading|Title#0': makeEntry({ tag: 'h1', role: 'heading', text: 'Title' }) },
    };
    const headingCandidate = {
      elements: { 'heading|Title#0': makeEntry({ tag: 'h3', role: 'heading', text: 'Title' }) },
    };
    expect(compareDomOracles(headingBase, headingCandidate).diffs).toEqual([
      { key: 'heading|Title#0', kind: 'semantic', property: 'tag', expected: 'h1', actual: 'h3' },
    ]);

    const fieldBase = {
      elements: { 'textbox|Notes#0': makeEntry({ tag: 'input', role: 'textbox', text: 'Notes' }) },
    };
    const fieldCandidate = {
      elements: { 'textbox|Notes#0': makeEntry({ tag: 'textarea', role: 'textbox', text: 'Notes' }) },
    };
    expect(compareDomOracles(fieldBase, fieldCandidate).diffs).toEqual([
      { key: 'textbox|Notes#0', kind: 'semantic', property: 'tag', expected: 'input', actual: 'textarea' },
    ]);
  });

  it('ignores a key when the ignore selector matches either baseline or candidate', () => {
    const base = {
      elements: { 'testid:field#0': makeEntry({ testId: 'field', role: 'heading', text: 'Old Heading' }) },
    };
    const candidate = {
      elements: { 'testid:field#0': makeEntry({ testId: 'field', role: 'heading', text: 'New Heading' }) },
    };
    const result = compareDomOracles(base, candidate, { ignoreSelectors: ['role=heading:New Heading'] });
    expect(result.match).toBe(true);
    expect(result.ignoredCount).toBe(1);
  });

  it('matches container keys cleanly regardless of tag', () => {
    const base = {
      elements: {
        'contentinfo|container#0': makeEntry({ tag: 'div', role: 'contentinfo', text: '' }),
      },
    };
    const candidate = {
      elements: {
        'contentinfo|container#0': makeEntry({ tag: 'footer', role: 'contentinfo', text: '' }),
      },
    };
    expect(compareDomOracles(base, candidate).match).toBe(true);
  });

  it('enforces <= 0.5px tolerance for rect coordinates and px styles', () => {
    const base = { elements: { 'button|Save#0': makeEntry() } };
    const within = {
      elements: {
        'button|Save#0': makeEntry({
          rect: { x: 10.5, y: 19.5, width: 100.5, height: 39.5 },
          styles: { ...makeEntry().styles, fontSize: '14.5px', paddingTop: '7.5px' },
        }),
      },
    };
    expect(compareDomOracles(base, within, { tolerancePx: 0.5 }).match).toBe(true);

    const outside = {
      elements: {
        'button|Save#0': makeEntry({
          rect: { x: 10.51, y: 20, width: 100, height: 40 },
          styles: { ...makeEntry().styles, fontSize: '14.51px' },
        }),
      },
    };
    const result = compareDomOracles(base, outside, { tolerancePx: 0.5 });
    expect(result.match).toBe(false);
    expect(result.diffs.map((d) => `${d.kind}:${d.property}`)).toEqual(['rect:x', 'style:fontSize']);
  });
});

describe('isIgnoredEntry', () => {
  it('excludes container entries from text: matching while matching non-containers', () => {
    const container = makeEntry({ tag: 'main', role: 'main', text: 'Shared Campaigns' });
    const footer = makeEntry({ tag: 'footer', role: 'contentinfo', text: 'Shared Campaigns' });
    const button = makeEntry({ tag: 'button', role: 'button', text: 'Shared Campaigns' });

    expect(isIgnoredEntry('main|container#0', container, ['text:Shared Campaigns'])).toBe(false);
    expect(isIgnoredEntry('contentinfo|container#0', footer, ['text:Shared Campaigns'])).toBe(false);
    expect(isIgnoredEntry('button|Shared Campaigns#0', button, ['text:Shared Campaigns'])).toBe(true);
  });

  it('supports data-testid, selectorHint, role, tag, and custom matchers', () => {
    const entry = makeEntry({
      tag: 'button',
      role: 'button',
      testId: 'consume-scout-custody-toggle',
      selectorHint: '[data-testid="consume-scout-custody-toggle"]',
    });
    expect(isIgnoredEntry('k', entry, ['[data-testid="consume-scout-custody-toggle"]'])).toBe(true);
    expect(isIgnoredEntry('k', entry, ['role:button'])).toBe(true);
    expect(isIgnoredEntry('k', entry, ['button'])).toBe(true);
    expect(isIgnoredEntry('k', entry, [], [(key) => key === 'k'])).toBe(true);
    expect(isIgnoredEntry('k', entry, ['role:heading'])).toBe(false);
  });
});

describe('getIgnoreRegions', () => {
  const manifest = {
    intentionalChanges: [
      {
        id: 'masked',
        routes: ['/accept-invite'],
        maskPixels: true,
        selectors: ['text:Accept Scout Profile Invite', '[data-testid="new-widget"]'],
      },
      {
        id: 'unmasked',
        routes: ['/accept-invite'],
        maskPixels: false,
        selectors: ['text:Do Not Mask'],
      },
    ],
  };

  it('unions, clamps, and deduplicates matched rects from base and candidate oracles', () => {
    const baseOracle = {
      elements: {
        'heading|Accept Scout Profile Invite#0': makeEntry({
          tag: 'h1',
          role: 'heading',
          text: 'Accept Scout Profile Invite',
          rect: { x: -5, y: 10.2, width: 100.2, height: 30.1 },
        }),
        'button|Do Not Mask#0': makeEntry({
          text: 'Do Not Mask',
          rect: { x: 50, y: 50, width: 50, height: 20 },
        }),
      },
    };
    const candidateOracle = {
      elements: {
        'heading|Accept Scout Profile Invite#0': makeEntry({
          tag: 'h1',
          role: 'heading',
          text: 'Accept Scout Profile Invite',
          rect: { x: -5, y: 10.2, width: 100.2, height: 30.1 },
        }),
        'testid:new-widget#0': makeEntry({
          testId: 'new-widget',
          text: 'Widget',
          rect: { x: 350, y: 800, width: 100, height: 100 },
        }),
        'testid:offscreen#0': makeEntry({
          testId: 'new-widget',
          text: 'Offscreen',
          rect: { x: 500, y: 900, width: 20, height: 20 },
        }),
      },
    };

    const regions = getIgnoreRegions(manifest, '/accept-invite', baseOracle, candidateOracle, {
      width: 390,
      height: 844,
    });
    expect(regions).toEqual([
      { x1: 0, y1: 10, x2: 96, y2: 41 },
      { x1: 350, y1: 800, x2: 390, y2: 844 },
    ]);
    expect(getIgnoreRegions(manifest, '/other', baseOracle, candidateOracle, { width: 390, height: 844 })).toEqual([]);
  });
});

describe('compareAxeReports', () => {
  it('passes on equal or improved reports and fails on new, expanded, or escalated violations', () => {
    const base = {
      violations: [
        { id: 'color-contrast', impact: 'serious', nodeCount: 2 },
        { id: 'label', impact: 'minor', nodeCount: 1 },
      ],
    };
    expect(compareAxeReports(base, { violations: [{ id: 'color-contrast', impact: 'serious', nodeCount: 1 }] }).pass).toBe(
      true,
    );

    const regressed = compareAxeReports(base, {
      violations: [
        { id: 'color-contrast', impact: 'critical', nodeCount: 3 },
        { id: 'aria-roles', impact: 'moderate', nodeCount: 1 },
      ],
    });
    expect(regressed.pass).toBe(false);
    expect(regressed.regressions.map((r) => `${r.kind}:${r.id}`)).toEqual([
      'node-count-increased:color-contrast',
      'impact-increased:color-contrast',
      'new-violation:aria-roles',
    ]);
  });
});

describe('tests/visual/diff_manifest.json', () => {
  it('declares valid §9.3 entries without volatile dev footer stamp and matches baseline DOM selectors', () => {
    const manifest = JSON.parse(fs.readFileSync(DIFF_MANIFEST_PATH, 'utf8'));
    const ids = manifest.intentionalChanges.map((entry: { id: string }) => entry.id);
    expect(ids).not.toContain('volatile_dev_footer_stamp');
    expect(ids).toEqual([
      'retired_shared_campaign_nav',
      'unified_accept_invite_copy',
      'order_editor_custody_toggle',
    ]);

    for (const entry of manifest.intentionalChanges) {
      expect(entry.maskPixels).toBe(true);
      expect(entry.routes.length).toBeGreaterThan(0);
      expect(entry.selectors.length).toBeGreaterThan(0);
    }

    const homeOracle = readDomBaseline('home');
    const homeSelectors = manifest.intentionalChanges.find(
      (entry: { id: string }) => entry.id === 'retired_shared_campaign_nav',
    ).selectors;
    expect(
      Object.entries(homeOracle.elements).some(([key, el]) => isIgnoredEntry(key, el, homeSelectors)),
      'Expected retired_shared_campaign_nav selectors to match home nav entries',
    ).toBe(true);
    expect(
      Object.entries(homeOracle.elements).some(([key, el]) =>
        isIgnoredEntry(key, el, ['role=button:Shared Campaigns']),
      ),
    ).toBe(true);
    expect(
      Object.entries(homeOracle.elements).some(([key, el]) =>
        isIgnoredEntry(key, el, ['role=button:Campaign Reports']),
      ),
    ).toBe(true);
    for (const replacement of [
      'role=button:Units',
      'role=link:Units',
      'role=button:Unit Campaigns',
      'role=link:Unit Campaigns',
    ]) {
      expect(homeSelectors).toContain(replacement);
    }

    const userDataOracle = readDomBaseline('admin-user-data');
    const sharedTab = userDataOracle.elements['tab|Shared Campaigns (1)#0'];
    expect(sharedTab).toBeDefined();
    expect(isIgnoredEntry('tab|Shared Campaigns (1)#0', sharedTab, homeSelectors)).toBe(false);
    const userDataRegions = getIgnoreRegions(manifest, '/admin/user-data/acc-1', userDataOracle, userDataOracle, {
      width: 1440,
      height: 900,
    });
    expect(
      userDataRegions.some(
        (r: { x1: number; y1: number }) =>
          r.x1 === Math.floor(sharedTab.rect.x) && r.y1 === Math.floor(sharedTab.rect.y),
      ),
    ).toBe(false);

    const inviteOracle = readDomBaseline('accept-invite');
    const inviteSelectors = manifest.intentionalChanges.find(
      (entry: { id: string }) => entry.id === 'unified_accept_invite_copy',
    ).selectors;
    expect(inviteSelectors).toEqual(['h1']);
    expect(
      isIgnoredEntry(
        'heading|Accept Scout Profile Invite#0',
        inviteOracle.elements['heading|Accept Scout Profile Invite#0'],
        inviteSelectors,
      ),
    ).toBe(true);
    expect(
      isIgnoredEntry(
        'heading|Accept Invite Code#0',
        makeEntry({ tag: 'h1', role: 'heading', text: 'Accept Invite Code' }),
        inviteSelectors,
      ),
    ).toBe(true);
    expect(isIgnoredEntry('heading|KernelWorx#0', inviteOracle.elements['heading|KernelWorx#0'], inviteSelectors)).toBe(
      false,
    );
    const inviteInput = inviteOracle.elements['textbox|Enter the code from your invite#0'];
    expect(inviteInput).toBeDefined();
    expect(isIgnoredEntry('textbox|Enter the code from your invite#0', inviteInput, inviteSelectors)).toBe(false);
    expect(getDomMaskSelectorsForRoute(manifest, '/accept-invite')).toEqual(['main p', 'main span:has(> strong)']);
    expect(inviteOracle.domMaskRects?.['main p']?.length).toBeGreaterThan(0);
    expect(inviteOracle.domMaskRects?.['main span:has(> strong)']?.length).toBeGreaterThan(0);
    const candidateInviteOracle = {
      ...inviteOracle,
      domMaskRects: {
        ...inviteOracle.domMaskRects,
        'main p': [{ x: 607, y: 240, width: 460, height: 32 }],
      },
    };
    const inviteRegions = getIgnoreRegions(manifest, '/accept-invite', inviteOracle, candidateInviteOracle, {
      width: 1440,
      height: 900,
    });
    expect(inviteRegions).toContainEqual({ x1: 607, y1: 240, x2: 1067, y2: 272 });
    expect(
      inviteRegions.some(
        (r: { x1: number; y1: number }) =>
          r.x1 === Math.floor(inviteOracle.domMaskRects['main p'][0].x) &&
          r.y1 === Math.floor(inviteOracle.domMaskRects['main p'][0].y),
      ),
    ).toBe(true);

    const custodyEntry = manifest.intentionalChanges.find(
      (entry: { id: string }) => entry.id === 'order_editor_custody_toggle',
    );
    const catalogPaths = new Set(ROUTE_CATALOG.map((r) => r.path));
    for (const routePath of custodyEntry.routes) {
      expect(catalogPaths.has(routePath)).toBe(true);
      expect(getIgnoreSelectorsForRoute(manifest, routePath)).toContain(
        '[data-testid="consume-scout-custody-toggle"]',
      );
    }
  });
});

describe('validateCliAndSelectJobs', () => {
  it('enforces mutual exclusion between --dist and --url', () => {
    expect(() => validateCliAndSelectJobs({})).toThrow(/exactly one/i);
    expect(() => validateCliAndSelectJobs({ dist: 'frontend/dist', url: 'http://127.0.0.1:8080' })).toThrow(
      /exactly one/i,
    );
  });

  it('rejects unknown filters and empty selections', () => {
    expect(() => validateCliAndSelectJobs({ dist: 'frontend/dist', route: 'no-such-route' })).toThrow(/--route/);
    expect(() => validateCliAndSelectJobs({ dist: 'frontend/dist', state: 'bogus' })).toThrow(/--state/);
    expect(() => validateCliAndSelectJobs({ dist: 'frontend/dist', viewport: '390x800' })).toThrow(/--viewport/);
    expect(() => validateCliAndSelectJobs({ dist: 'frontend/dist', route: 'landing', state: 'loading' })).toThrow(
      /No visual parity jobs/,
    );
  });

  it('rejects storage-state flags in --dist mode', () => {
    expect(() => validateCliAndSelectJobs({ dist: 'frontend/dist', 'storage-state': '/tmp/user.json' })).toThrow(
      /--url live mode/,
    );
  });

  it('requires valid role-scoped storage state for authenticated live routes and allows public-only runs', () => {
    const fakeState = { cookies: [], origins: [] };
    const loader = () => fakeState;
    expect(() =>
      validateCliAndSelectJobs({ url: 'http://127.0.0.1:8080', route: 'home' }, { loadStorageState: loader }),
    ).toThrow(/--storage-state-user/);
    expect(() =>
      validateCliAndSelectJobs(
        {
          url: 'http://127.0.0.1:8080',
          route: 'admin',
          'storage-state-user': '/tmp/user.json',
        },
        { loadStorageState: loader },
      ),
    ).toThrow(/--storage-state-admin/);
    expect(() =>
      validateCliAndSelectJobs({
        url: 'http://127.0.0.1:8080',
        route: 'home',
        'storage-state-user': '/tmp/does-not-exist-kw-visual.json',
      }),
    ).toThrow(/Unable to read --storage-state-user/);
    const authed = validateCliAndSelectJobs(
      {
        url: 'http://127.0.0.1:8080',
        route: 'home,admin',
        'storage-state-user': '/tmp/user.json',
        'storage-state-admin': '/tmp/admin.json',
      },
      { loadStorageState: loader },
    );
    expect(authed.userStorageState).toEqual(fakeState);
    expect(authed.adminStorageState).toEqual(fakeState);
    const pub = validateCliAndSelectJobs({
      url: 'http://127.0.0.1:8080',
      route: 'landing',
      'allow-origin': 'http://localhost:4566/extra',
    });
    expect(pub.liveMode).toBe(true);
    expect(pub.allowedLiveOrigins).toEqual(['http://localhost:4566']);
    expect(pub.jobs.length).toBe(6);
  });
});

describe('shouldFaultLiveRequest', () => {
  it('faults public, UI, account settings, and GraphQL data calls while sparing bootstrap endpoints', () => {
    expect(shouldFaultLiveRequest({ pathname: '/api/public/offers/1' })).toBe(true);
    expect(shouldFaultLiveRequest({ pathname: '/api/v1/account/settings' })).toBe(true);
    expect(shouldFaultLiveRequest({ pathname: '/api/ui/scouts' })).toBe(true);
    expect(shouldFaultLiveRequest({ pathname: '/api/v1/health' })).toBe(false);
    expect(shouldFaultLiveRequest({ pathname: '/api/ui/shell' })).toBe(false);
    expect(shouldFaultLiveRequest({ pathname: '/api/v1/me' })).toBe(false);
    expect(shouldFaultLiveRequest({ pathname: '/graphql', graphqlOpName: 'ListProfiles', routeSlug: 'scouts' })).toBe(
      true,
    );
    expect(
      shouldFaultLiveRequest({ pathname: '/graphql', graphqlOpName: 'GetMyAccount', routeSlug: 'scouts' }),
    ).toBe(false);
    expect(
      shouldFaultLiveRequest({
        pathname: '/graphql',
        graphqlOpName: 'ListMySharedCampaigns',
        routeSlug: 'scouts',
      }),
    ).toBe(false);
    expect(
      shouldFaultLiveRequest({ pathname: '/graphql', graphqlOpName: 'GetCampaign', routeSlug: 'scouts-orders' }),
    ).toBe(false);
    expect(
      shouldFaultLiveRequest({
        pathname: '/graphql',
        graphqlOpName: 'GetProfile',
        routeSlug: 'scouts-campaigns',
        state: 'error',
      }),
    ).toBe(false);
    expect(
      shouldFaultLiveRequest({
        pathname: '/graphql',
        graphqlOpName: 'GetProfile',
        routeSlug: 'scouts-campaigns',
        state: 'loading',
      }),
    ).toBe(true);
    expect(
      shouldFaultLiveRequest({
        pathname: '/graphql',
        graphqlOpName: 'GetMyAccount',
        routeSlug: 'account-settings',
        accountCallCount: 1,
      }),
    ).toBe(false);
    expect(
      shouldFaultLiveRequest({
        pathname: '/graphql',
        graphqlOpName: 'GetMyAccount',
        routeSlug: 'account-settings',
        accountCallCount: 2,
      }),
    ).toBe(true);
    const seenPredicateArgs: Array<{ isUrl: boolean; origin: string; search: string; ctx: Record<string, unknown> }> =
      [];
    expect(
      shouldFaultLiveRequest({
        url: new URL('https://api.example.com/custom?tab=1'),
        routeSlug: 'scouts',
        state: 'error',
        graphqlOpName: 'ListProfiles',
        accountCallCount: 1,
        liveFaultPattern: (url: URL, ctx: Record<string, unknown>) => {
          seenPredicateArgs.push({ isUrl: url instanceof URL, origin: url.origin, search: url.search, ctx });
          return url.pathname === '/custom';
        },
      }),
    ).toBe(true);
    expect(seenPredicateArgs).toEqual([
      {
        isUrl: true,
        origin: 'https://api.example.com',
        search: '?tab=1',
        ctx: { routeSlug: 'scouts', state: 'error', graphqlOpName: 'ListProfiles', accountCallCount: 1 },
      },
    ]);
    expect(
      shouldFaultLiveRequest({ pathname: '/api/v1/custom', liveFaultPattern: /^\/api\/v1\/custom$/ }),
    ).toBe(true);
    expect(
      shouldFaultLiveRequest({ pathname: '/api/v1/other', liveFaultPattern: /^\/api\/v1\/custom$/ }),
    ).toBe(false);
  });
});
