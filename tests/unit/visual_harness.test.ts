import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { EventEmitter } from 'node:events';
import { describe, expect, it, vi } from 'vitest';
import {
  buildOracleBaseKey,
  compareDomOracles,
  extractDomOracle,
  formatComboboxLabel,
  isIgnoredEntry,
  resolveSemanticRole,
  sanitizeOracleText,
} from '../../scripts/extract_dom_oracle.mjs';
import {
  compareAxeReports,
  getDomMaskSelectorsForRoute,
  getIgnoreRegions,
  getIgnoreSelectorsForRoute,
  getReflowRulesForRoute,
  remapStorageStateForOrigin,
  validateCliAndSelectJobs,
} from '../../scripts/compare_visual_parity.mjs';
import { ROUTE_CATALOG, VIEWPORTS, shouldFaultLiveRequest } from '../visual/route_catalog.mjs';
import {
  FLOCI_DIST_CHECKS,
  countVisibleBusyIndicators,
  createLoadingRequestTracker,
  createNetworkActivityTracker,
  installDisableAnimations,
  verifyDistBuildConfig,
  waitForSettled,
} from '../visual/harness.mjs';
import {
  buildFlociDistChecks,
  planBuckets,
  resolveFlociStackConfig,
} from '../../scripts/run_floci_visual_parity.mjs';
import {
  ROUTE_CATALOG as FIXTURES_ROUTE_CATALOG,
  shouldFaultLiveRequest as fixturesShouldFaultLiveRequest,
} from '../visual/fixtures.mjs';

const REPO_ROOT = path.resolve(import.meta.dirname, '..', '..');
const DIFF_MANIFEST_PATH = path.join(REPO_ROOT, 'tests', 'visual', 'diff_manifest.json');
const TESTID_MANIFEST_PATH = path.join(REPO_ROOT, 'tests', 'visual', 'testid_manifest.json');
const BASELINE_DOM_DIR = path.join(REPO_ROOT, 'tests', 'visual', 'baselines', 'dom');

function escapeRegExp(value: string) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function buildTestIdEmitterPattern(value: string, exact: boolean): RegExp {
  const escaped = escapeRegExp(value);
  const closeQuote = exact ? `['"\`]` : '';
  return new RegExp(
    `(?:(?<!\\[)\\bdata-testid\\s*=\\s*['"\`]${escaped}${closeQuote}|['"]data-testid['"]\\s*:\\s*['"\`]${escaped}${closeQuote}|createCallout\\(\\s*['"][a-z-]+['"]\\s*,\\s*(?:[^()]|\\([^()]*\\))*?,\\s*['"\`]${escaped}${closeQuote}\\s*,?\\s*\\))`,
  );
}

function collectProductionFiles(dir: string, out: string[] = []) {
  if (!fs.existsSync(dir)) return out;
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const fullPath = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      collectProductionFiles(fullPath, out);
    } else if (entry.isFile() && !/\.(test|spec)\.[cm]?[jt]sx?$/.test(entry.name)) {
      out.push(fullPath);
    }
  }
  return out;
}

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
    expect(sanitizeOracleText('http://[::1]:4173/o/camp-1/tok-1')).toBe('http://127.0.0.1:0/o/camp-1/tok-1');
    expect(sanitizeOracleText('https://example.com:8443/path')).toBe('https://example.com:8443/path');
  });

  it('classifies radio, checkbox, switch, select, link, drawer, and generic roles semantically', () => {
    expect(resolveSemanticRole({ tag: 'input', inputType: 'radio' })).toBe('radio');
    expect(resolveSemanticRole({ tag: 'input', inputType: 'RADIO' })).toBe('radio');
    expect(resolveSemanticRole({ tag: 'input', inputType: 'checkbox' })).toBe('checkbox');
    expect(resolveSemanticRole({ tag: 'input', inputType: 'CHECKBOX' })).toBe('checkbox');
    expect(resolveSemanticRole({ tag: 'input', inputType: 'checkbox', isSwitch: true })).toBe('switch');
    expect(resolveSemanticRole({ tag: 'input', inputType: 'text' })).toBe('textbox');
    expect(resolveSemanticRole({ tag: 'select' })).toBe('combobox');
    expect(resolveSemanticRole({ tag: 'a', hasHref: true })).toBe('link');
    expect(resolveSemanticRole({ tag: 'a', hasHref: false })).toBe('generic');
    expect(resolveSemanticRole({ tag: 'div' })).toBe('generic');
    expect(resolveSemanticRole({ tag: 'span' })).toBe('generic');
    expect(resolveSemanticRole({ tag: 'p' })).toBe('generic');
    expect(resolveSemanticRole({ tag: 'label' })).toBe('generic');
    expect(resolveSemanticRole({ tag: 'footer' })).toBe('contentinfo');
    expect(resolveSemanticRole({ tag: 'div', explicitRole: 'tab' })).toBe('tab');
    expect(resolveSemanticRole({ tag: 'div', isCard: true })).toBe('card');
    expect(resolveSemanticRole({ tag: 'div', isDrawerNav: true })).toBe('navigation');
  });

  it('formats combobox labels uniformly across Select, Autocomplete, and native select', () => {
    expect(formatComboboxLabel({ label: 'State', value: 'CO' })).toBe('State: CO');
    expect(formatComboboxLabel({ label: 'Payment Method', value: 'Cash' })).toBe('Payment Method: Cash');
    expect(formatComboboxLabel({ label: 'State CO', value: 'CO' })).toBe('State CO');
    expect(formatComboboxLabel({ label: '', value: 'Caramel Corn' })).toBe('Caramel Corn');
    expect(formatComboboxLabel({ label: 'Unit Type', value: '' })).toBe('Unit Type');
    expect(formatComboboxLabel({ label: '', value: '', placeholder: 'Select state' })).toBe('Select state');
  });

  it('re-exports route catalog helpers from fixtures.mjs for compatibility', () => {
    expect(FIXTURES_ROUTE_CATALOG).toBe(ROUTE_CATALOG);
    expect(fixturesShouldFaultLiveRequest).toBe(shouldFaultLiveRequest);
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
      'retired_shared_campaign_surfaces',
      'unified_accept_invite_copy',
      'scouts_join_unit_campaign_cta',
      'settings_nav_active_on_account_settings',
      'order_editor_custody_toggle',
      'dynamic_campaign_share_pixels',
      'dynamic_account_id_pixel',
    ]);

    for (const entry of manifest.intentionalChanges) {
      expect(entry.maskPixels).toBe(true);
      expect(entry.routes.length).toBeGreaterThan(0);
      if (entry.pixelOnly) {
        expect((entry.domMaskSelectors || []).length).toBeGreaterThan(0);
      } else {
        expect(entry.selectors.length).toBeGreaterThan(0);
      }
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
      'role=button:Join Unit',
      'role=link:Join Unit',
      'role=button:Unit Campaigns',
      'role=link:Unit Campaigns',
    ]) {
      expect(homeSelectors).toContain(replacement);
    }

    const userDataOracle = readDomBaseline('admin-user-data');
    const sharedTab = userDataOracle.elements['tab|Shared Campaigns (1)#0'];
    expect(sharedTab).toBeDefined();
    expect(isIgnoredEntry('tab|Shared Campaigns (1)#0', sharedTab, homeSelectors)).toBe(false);

    const surfacesEntry = manifest.intentionalChanges.find(
      (entry: { id: string }) => entry.id === 'retired_shared_campaign_surfaces',
    );
    expect(surfacesEntry.routes).toEqual(['/home', '/catalogs/cat-1/preview', '/admin/user-data/acc-1']);
    expect(surfacesEntry.selectors).toContain('role=link:Create Shared Campaign');
    expect(surfacesEntry.selectors).toContain('role=columnheader:Shared Code');
    for (const removed of ['role=tab:Shares', 'role=button:Create Campaign', 'role=link:Create Campaign']) {
      expect(surfacesEntry.selectors).not.toContain(removed);
    }
    for (const replacement of [
      'role=heading:Units',
      'role=button:Units Manage your scouting units and campaigns.',
      'role=link:Units',
    ]) {
      expect(surfacesEntry.selectors).toContain(replacement);
    }
    expect(surfacesEntry.domMaskSelectors).toContain(
      'main .kw-quick-actions > .kw-quick-action-item:nth-child(4) .kw-card',
    );
    expect(
      isIgnoredEntry(
        'button|Shared Campaigns Join or manage shared fundraising campaigns.#0',
        homeOracle.elements['button|Shared Campaigns Join or manage shared fundraising campaigns.#0'],
        surfacesEntry.selectors,
      ),
    ).toBe(true);
    expect(
      isIgnoredEntry('heading|Shared Campaigns#0', homeOracle.elements['heading|Shared Campaigns#0'], surfacesEntry.selectors),
    ).toBe(true);
    expect(homeOracle.domMaskRects?.['main .MuiGrid-container > .MuiGrid-root:nth-child(4) .MuiCard-root']?.length).toBe(1);
    const homeRegions = getIgnoreRegions(manifest, '/home', homeOracle, homeOracle, { width: 1440, height: 900 });
    expect(homeRegions.some((r: { x1: number; y1: number }) => r.x1 === 1146 && r.y1 === 401)).toBe(true);

    const catalogPreviewOracle = readDomBaseline('catalog-preview');
    expect(
      isIgnoredEntry(
        'button|Create Shared Campaign#0',
        catalogPreviewOracle.elements['button|Create Shared Campaign#0'],
        surfacesEntry.selectors,
      ),
    ).toBe(true);

    expect(isIgnoredEntry('tab|Shared Campaigns (1)#0', sharedTab, surfacesEntry.selectors)).toBe(true);
    const userDataEmptyOracle = readDomBaseline('admin-user-data', 'empty');
    expect(
      isIgnoredEntry(
        'tab|Shared Campaigns (0)#0',
        userDataEmptyOracle.elements['tab|Shared Campaigns (0)#0'],
        surfacesEntry.selectors,
      ),
    ).toBe(true);
    const userDataRegions = getIgnoreRegions(manifest, '/admin/user-data/acc-1', userDataOracle, userDataOracle, {
      width: 1440,
      height: 900,
    });
    expect(
      userDataRegions.some(
        (r: { x1: number; y1: number }) =>
          r.x1 === Math.floor(sharedTab.rect.x) && r.y1 === Math.floor(sharedTab.rect.y),
      ),
    ).toBe(true);

    const inviteOracle = readDomBaseline('accept-invite');
    const inviteSelectors = manifest.intentionalChanges.find(
      (entry: { id: string }) => entry.id === 'unified_accept_invite_copy',
    ).selectors;
    expect(inviteSelectors).toEqual([
      'h1',
      'role=tablist:Invite type',
      'role=tab:Scout Share Invite',
      'role=tab:Unit Admin Invite',
      'role=tab:Unit Campaign Invite',
    ]);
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
    const inviteInput = inviteOracle.elements['textbox|Invite Code#0'];
    expect(inviteInput).toBeDefined();
    expect(isIgnoredEntry('textbox|Invite Code#0', inviteInput, inviteSelectors)).toBe(false);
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

    const campaignSettingsRoute = '/scouts/prof-1/campaigns/camp-1/settings';
    const campaignSettingsOracle = readDomBaseline('scouts-settings');
    expect(getIgnoreSelectorsForRoute(manifest, campaignSettingsRoute)).not.toContain('[data-testid="share-qr"]');
    expect(getIgnoreSelectorsForRoute(manifest, campaignSettingsRoute)).not.toContain('[data-testid="share-url"]');
    expect(getDomMaskSelectorsForRoute(manifest, campaignSettingsRoute)).toEqual([
      '[data-testid="share-qr"]',
      '[data-testid="share-url"]',
    ]);
    const campaignSettingsRegions = getIgnoreRegions(
      manifest,
      campaignSettingsRoute,
      campaignSettingsOracle,
      campaignSettingsOracle,
      { width: 1440, height: 900 },
    );
    // Includes share-qr, share-url, and the 2 desktop sidebar reflowRules (Accept Invite, Settings).
    expect(campaignSettingsRegions).toHaveLength(4);

    const accountSettingsRoute = '/account/settings';
    expect(getIgnoreSelectorsForRoute(manifest, accountSettingsRoute)).not.toContain(
      '[data-visual-mask="account-id-value"]',
    );
    expect(getDomMaskSelectorsForRoute(manifest, accountSettingsRoute)).toEqual([
      '[data-visual-mask="account-id-value"]',
    ]);
    const accountCandidateOracle = {
      ...readDomBaseline('account-settings'),
      domMaskRects: {
        '[data-visual-mask="account-id-value"]': [{ x: 340, y: 740, width: 280, height: 20 }],
      },
    };
    const accountRegions = getIgnoreRegions(
      manifest,
      accountSettingsRoute,
      readDomBaseline('account-settings'),
      accountCandidateOracle,
      { width: 1440, height: 900 },
    );
    expect(accountRegions).toContainEqual({ x1: 340, y1: 740, x2: 620, y2: 760 });

    const syntheticPixelOnly = {
      intentionalChanges: [
        {
          id: 'pixel_only_test',
          routes: ['/synthetic'],
          pixelOnly: true,
          selectors: ['[data-testid="masked-only"]'],
          domMaskSelectors: ['[data-testid="masked-only"]'],
        },
      ],
    };
    expect(getIgnoreSelectorsForRoute(syntheticPixelOnly, '/synthetic')).toEqual([]);
    expect(getDomMaskSelectorsForRoute(syntheticPixelOnly, '/synthetic')).toEqual(['[data-testid="masked-only"]']);
    const syntheticOracle = {
      elements: {
        'testid:masked-only#0': makeEntry({
          testId: 'masked-only',
          selectorHint: '[data-testid="masked-only"]',
          rect: { x: 10, y: 20, width: 50, height: 30 },
        }),
      },
    };
    expect(
      getIgnoreRegions(syntheticPixelOnly, '/synthetic', syntheticOracle, syntheticOracle, {
        width: 1440,
        height: 900,
      }),
    ).toEqual([{ x1: 10, y1: 20, x2: 60, y2: 50 }]);
  });

  it('enforces existence, semantics, styles, other axes, and signed delta bounds for reflowRules', () => {
    const manifest = JSON.parse(fs.readFileSync(DIFF_MANIFEST_PATH, 'utf8'));
    const desktopRules = getReflowRulesForRoute(manifest, '/catalogs/cat-1/preview', '1024x768');
    expect(desktopRules.some((r: { selector?: string }) => r.selector === 'key=button|Create Campaign#0')).toBe(true);
    expect(desktopRules.some((r: { domMaskSelector?: string }) => Boolean(r.domMaskSelector))).toBe(false);

    const mobileMasks = getDomMaskSelectorsForRoute(manifest, '/catalogs/cat-1/preview', '360x800');
    expect(mobileMasks).toContain('#kw-catalog-preview > .kw-paper:nth-of-type(3)');
    expect(getDomMaskSelectorsForRoute(manifest, '/catalogs/cat-1/preview', '1024x768')).not.toContain(
      '#kw-catalog-preview > .kw-paper:nth-of-type(3)',
    );

    const sharesRules = getReflowRulesForRoute(manifest, '/admin/user-data/acc-1', '1024x768');
    const baseShares = {
      elements: {
        'tab|Shares#0': makeEntry({
          role: 'tab',
          text: 'Shares',
          rect: { x: 789.25, y: 261.28, width: 90, height: 48 },
        }),
      },
    };
    const validShares = {
      elements: {
        'tab|Shares#0': makeEntry({
          role: 'tab',
          text: 'Shares',
          rect: { x: 611.73, y: 261.28, width: 90, height: 48 },
        }),
      },
    };
    expect(compareDomOracles(baseShares, validShares, { reflowRules: sharesRules }).match).toBe(true);

    expect(compareDomOracles(baseShares, { elements: {} }, { reflowRules: sharesRules }).diffs[0].kind).toBe('missing');

    const badTextShares = {
      elements: {
        'tab|Shares#0': makeEntry({
          role: 'tab',
          text: 'Renamed',
          rect: { x: 611.73, y: 261.28, width: 90, height: 48 },
        }),
      },
    };
    expect(compareDomOracles(baseShares, badTextShares, { reflowRules: sharesRules }).diffs[0].property).toBe('text');

    const badStyleShares = {
      elements: {
        'tab|Shares#0': makeEntry({
          role: 'tab',
          text: 'Shares',
          rect: { x: 611.73, y: 261.28, width: 90, height: 48 },
          styles: { fontSize: '20px' },
        }),
      },
    };
    expect(compareDomOracles(baseShares, badStyleShares, { reflowRules: sharesRules }).diffs[0].property).toBe(
      'fontSize',
    );

    const driftedYShares = {
      elements: {
        'tab|Shares#0': makeEntry({
          role: 'tab',
          text: 'Shares',
          rect: { x: 611.73, y: 263.28, width: 90, height: 48 },
        }),
      },
    };
    expect(compareDomOracles(baseShares, driftedYShares, { reflowRules: sharesRules }).diffs[0].property).toBe('y');

    const outOfRangeShares = {
      elements: {
        'tab|Shares#0': makeEntry({
          role: 'tab',
          text: 'Shares',
          rect: { x: 590, y: 261.28, width: 90, height: 48 },
        }),
      },
    };
    expect(compareDomOracles(baseShares, outOfRangeShares, { reflowRules: sharesRules }).diffs[0].property).toBe('x');

    const baseMobile = {
      elements: {
        'button|Create Campaign#0': makeEntry({
          role: 'button',
          text: 'Create Campaign',
          rect: { x: 64, y: 251.2, width: 156, height: 32 },
        }),
      },
      domMaskRects: {},
    };
    const candidateMobile = {
      elements: {
        'button|Create Campaign#0': makeEntry({
          role: 'button',
          text: 'Create Campaign',
          rect: { x: 48, y: 251.2, width: 156, height: 32 },
        }),
      },
      domMaskRects: {
        '#kw-catalog-preview > .kw-paper:nth-of-type(3)': [{ x: 24, y: 323.2, width: 312, height: 300 }],
      },
    };
    const mobileRegions = getIgnoreRegions(manifest, '/catalogs/cat-1/preview', baseMobile, candidateMobile, {
      width: 360,
      height: 800,
      label: '360x800',
    });
    expect(mobileRegions).toContainEqual({ x1: 64, y1: 251, x2: 220, y2: 284 });
    expect(mobileRegions).toContainEqual({ x1: 48, y1: 251, x2: 204, y2: 284 });
    expect(mobileRegions).toContainEqual({ x1: 24, y1: 323, x2: 336, y2: 624 });
    expect(mobileRegions).toContainEqual({ x1: 24, y1: 355, x2: 336, y2: 656 });
  });
  it('enforces finite bounds for every reflowRules axis and baselineShiftY in diff_manifest.json', () => {
    const manifest = JSON.parse(fs.readFileSync(DIFF_MANIFEST_PATH, 'utf8'));
    const validAxes = new Set(['x', 'y', 'width', 'height']);
    for (const entry of manifest.intentionalChanges) {
      for (const rule of entry.reflowRules || []) {
        if (rule.selector !== undefined) {
          expect(rule.axes && typeof rule.axes === 'object', `${entry.id} reflow rule missing axes`).toBe(true);
          expect(Object.keys(rule.axes).length, `${entry.id} reflow rule has empty axes`).toBeGreaterThan(0);
        }
        for (const [axis, bounds] of Object.entries(
          (rule.axes || {}) as Record<string, { min?: number; max?: number }>,
        )) {
          expect(validAxes.has(axis), `${entry.id} unexpected reflow axis ${axis}`).toBe(true);
          expect(Number.isFinite(bounds.min), `${entry.id}:${axis} min must be finite`).toBe(true);
          expect(Number.isFinite(bounds.max), `${entry.id}:${axis} max must be finite`).toBe(true);
          expect((bounds.min as number) <= (bounds.max as number), `${entry.id}:${axis} min > max`).toBe(true);
        }
        if (rule.baselineShiftY !== undefined) {
          expect(Number.isFinite(rule.baselineShiftY), `${entry.id} baselineShiftY must be finite`).toBe(true);
        }
      }
    }
  });

  it('keeps getDomMaskSelectorsForRoute in parity with getIgnoreRegions and getReflowRulesForRoute', () => {
    const manifest = {
      intentionalChanges: [
        {
          id: 'rule_mask_false',
          routes: ['/parity'],
          maskPixels: false,
          domMaskSelectors: ['.entry-ignored'],
          reflowRules: [
            {
              routes: ['/parity'],
              viewports: ['390x844'],
              domMaskSelector: '.rule-mobile',
              maskPixels: true,
            },
            {
              routes: ['/parity'],
              domMaskSelector: '.rule-all-viewports',
              maskPixels: true,
            },
            {
              routes: ['/parity'],
              domMaskSelector: '.rule-unmasked',
              maskPixels: false,
            },
          ],
        },
        {
          id: 'rule_mask_omitted',
          routes: ['/parity'],
          domMaskSelectors: ['.entry-ignored-omitted'],
          reflowRules: [
            {
              routes: ['/parity'],
              viewports: ['390x844'],
              domMaskSelector: '.rule-mobile-omitted',
              maskPixels: true,
            },
          ],
        },
      ],
    };

    expect(getDomMaskSelectorsForRoute(manifest, '/parity', '390x844')).toEqual([
      '.rule-mobile',
      '.rule-all-viewports',
      '.rule-mobile-omitted',
    ]);
    expect(getDomMaskSelectorsForRoute(manifest, '/parity', '1440x900')).toEqual(['.rule-all-viewports']);
    expect(getDomMaskSelectorsForRoute(manifest, '/parity', null)).toEqual(['.rule-all-viewports']);
    expect(getReflowRulesForRoute(manifest, '/parity', null).map((r: { domMaskSelector: string }) => r.domMaskSelector))
      .toEqual(['.rule-all-viewports', '.rule-unmasked']);

    const oracle = {
      elements: {},
      domMaskRects: {
        '.entry-ignored': [{ x: 1, y: 1, width: 10, height: 10 }],
        '.entry-ignored-omitted': [{ x: 2, y: 2, width: 10, height: 10 }],
        '.rule-mobile': [{ x: 10, y: 20, width: 30, height: 40 }],
        '.rule-all-viewports': [{ x: 50, y: 60, width: 70, height: 80 }],
        '.rule-unmasked': [{ x: 90, y: 100, width: 10, height: 10 }],
        '.rule-mobile-omitted': [{ x: 110, y: 120, width: 20, height: 30 }],
      },
    };
    const mobileRegions = getIgnoreRegions(manifest, '/parity', oracle, oracle, {
      width: 390,
      height: 844,
      label: '390x844',
    });
    expect(mobileRegions).toEqual([
      { x1: 10, y1: 20, x2: 40, y2: 60 },
      { x1: 50, y1: 60, x2: 120, y2: 140 },
      { x1: 110, y1: 120, x2: 130, y2: 150 },
    ]);
    const desktopRegions = getIgnoreRegions(manifest, '/parity', oracle, oracle, {
      width: 1440,
      height: 900,
      label: '1440x900',
    });
    expect(desktopRegions).toEqual([{ x1: 50, y1: 60, x2: 120, y2: 140 }]);
  });

  it('keeps every non-retired data-testid from testid_manifest.json in templates, islands, or shell source', () => {
    const testidManifest = JSON.parse(fs.readFileSync(TESTID_MANIFEST_PATH, 'utf8'));
    const diffManifest = JSON.parse(fs.readFileSync(DIFF_MANIFEST_PATH, 'utf8'));
    const retiredTestIds = new Set<string>();
    for (const entry of diffManifest.intentionalChanges) {
      if (!entry.id.startsWith('retired_shared_campaign_')) continue;
      for (const selector of [...(entry.selectors || []), ...(entry.domMaskSelectors || [])]) {
        const match = /^\[data-testid="([^"]+)"\]$/.exec(selector);
        if (match) retiredTestIds.add(match[1]);
      }
    }

    const sourceFiles = [
      path.join(REPO_ROOT, 'src', 'templates'),
      path.join(REPO_ROOT, 'frontend', 'src', 'islands'),
      path.join(REPO_ROOT, 'frontend', 'src', 'shell'),
    ].flatMap((dir) => collectProductionFiles(dir));
    const sourceContents = sourceFiles.map((filePath) => fs.readFileSync(filePath, 'utf8'));

    for (const entry of testidManifest.testIds as Array<{ id: string }>) {
      if (retiredTestIds.has(entry.id)) continue;
      const pattern = buildTestIdEmitterPattern(entry.id, true);
      expect(
        sourceContents.some((content) => pattern.test(content)),
        `Missing static data-testid "${entry.id}" in templates/islands/shell`,
      ).toBe(true);
    }
    for (const entry of testidManifest.dynamicTestIds as Array<{ id: string }>) {
      if (retiredTestIds.has(entry.id)) continue;
      const prefix = entry.id.split('${')[0];
      expect(prefix.length, `Dynamic data-testid "${entry.id}" has empty prefix`).toBeGreaterThan(0);
      const pattern = buildTestIdEmitterPattern(prefix, false);
      expect(
        sourceContents.some((content) => pattern.test(content)),
        `Missing dynamic data-testid prefix "${prefix}" (from "${entry.id}") in templates/islands/shell`,
      ).toBe(true);
    }

    expect(buildTestIdEmitterPattern('order-total', true).test(`form.querySelector('[data-testid="order-total"]')`)).toBe(
      false,
    );
    expect(
      buildTestIdEmitterPattern('no-email-continue', true).test(
        `['[data-testid="no-email-continue"]', handleNoEmailContinue]`,
      ),
    ).toBe(false);
    expect(
      buildTestIdEmitterPattern('product-row-', false).test(`form.querySelectorAll('[data-testid^="product-row-"]')`),
    ).toBe(false);
    expect(
      buildTestIdEmitterPattern('new-password', true).test(`{ id: 'kw-signup-password', autocomplete: 'new-password' }`),
    ).toBe(false);
    expect(
      buildTestIdEmitterPattern('payment-no-qr', true).test(
        `createCallout('error', 'something', 'other-id'); const x = 'payment-no-qr';`,
      ),
    ).toBe(false);
  });

  it('enforces semantic oracle invariants across captured baselines', () => {
    const rawTagRoles = new Set(['div', 'span', 'p', 'label']);
    for (const file of fs.readdirSync(BASELINE_DOM_DIR).filter((name) => name.endsWith('.json'))) {
      const oracle = JSON.parse(fs.readFileSync(path.join(BASELINE_DOM_DIR, file), 'utf8'));
      for (const [key, entry] of Object.entries(oracle.elements as Record<string, { role: string }>)) {
        expect(rawTagRoles.has(entry.role), `${file}:${key} leaked raw role ${entry.role}`).toBe(false);
      }
    }

    for (const vp of VIEWPORTS) {
      const pubVals = Object.values(readDomBaseline('public-order', 'populated', vp.label).elements) as Array<{
        role: string;
      }>;
      expect(pubVals.filter((e) => e.role === 'radio').length).toBeGreaterThan(0);

      const settingsVals = Object.values(readDomBaseline('scouts-settings', 'populated', vp.label).elements) as Array<{
        role: string;
      }>;
      expect(settingsVals.filter((e) => e.role === 'checkbox').length).toBeGreaterThan(0);
      expect(settingsVals.filter((e) => e.role === 'switch').length).toBeGreaterThan(0);
    }

    const orderEdit = readDomBaseline('scouts-order-edit');
    const stateBox = orderEdit.elements['combobox|State: CO#0'];
    expect(stateBox).toBeDefined();
    expect(stateBox.rect.width).toBeGreaterThan(39);
    expect(stateBox.styles.paddingTop).toBe('9px');
    expect(stateBox.styles.paddingLeft).toBe('14px');
    expect(stateBox.styles.paddingRight).toBe('43px');

    const editProfile = readDomBaseline('dialog-edit-profile');
    const unitTypeBox = editProfile.elements['combobox|Unit Type: Pack#0'];
    expect(unitTypeBox).toBeDefined();
    expect(unitTypeBox.styles.paddingLeft).toBe('12px');
    expect(unitTypeBox.styles.paddingRight).toBe('32px');

    const settingsElements = Object.values(readDomBaseline('scouts-settings').elements) as Array<{
      role: string;
      rect: { width: number; height: number };
    }>;
    const switchEl = settingsElements.find((e) => e.role === 'switch');
    const checkboxEl = settingsElements.find((e) => e.role === 'checkbox');
    expect(switchEl?.rect.width).toBeLessThan(45);
    expect(checkboxEl?.rect.width).toBeLessThanOrEqual(26);

    const login = readDomBaseline('login');
    expect(login.elements['textbox|Email#0']).toBeDefined();
    expect(login.elements['textbox|Email#0'].styles.paddingLeft).toBe('12px');
    expect(login.elements['textbox|Email#0'].styles.paddingRight).toBe('12px');
    expect(login.elements['textbox|Password#0']).toBeDefined();

    for (const route of ROUTE_CATALOG.filter((r) => r.auth !== 'none' && !r.dialog)) {
      const desktop = readDomBaseline(route.slug, 'populated', '1440x900');
      expect(desktop.elements['navigation|container#0'], `${route.slug} desktop nav`).toBeDefined();
      const mobile = readDomBaseline(route.slug, 'populated', '390x844');
      const leakedDrawer = Object.values(mobile.elements as Record<string, { role: string; tag: string }>).some(
        (e) => e.role === 'navigation' && e.tag === 'div',
      );
      expect(leakedDrawer, `${route.slug} mobile leaked closed drawer`).toBe(false);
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

  it('rejects live-only flags in --dist mode', () => {
    expect(() => validateCliAndSelectJobs({ dist: 'frontend/dist', 'storage-state': '/tmp/user.json' })).toThrow(
      /--url live mode/,
    );
    expect(() => validateCliAndSelectJobs({ dist: 'frontend/dist', 'allow-origin': 'http://localhost:4566' })).toThrow(
      /--allow-origin is only valid in --url live mode/,
    );
    expect(() => validateCliAndSelectJobs({ dist: 'frontend/dist', 'empty-url': 'http://127.0.0.1:8081' })).toThrow(
      /--empty-url is only valid in --url live mode/,
    );
  });

  it('validates --url and --empty-url schemes and forbids query strings or fragments', () => {
    expect(() => validateCliAndSelectJobs({ url: 'file:///tmp/index.html', route: 'landing' })).toThrow(/protocol/);
    expect(() => validateCliAndSelectJobs({ url: 'http://127.0.0.1:8080?x=1', route: 'landing' })).toThrow(
      /query strings and fragments/,
    );
    expect(() => validateCliAndSelectJobs({ url: 'http://127.0.0.1:8080#top', route: 'landing' })).toThrow(
      /query strings and fragments/,
    );
    expect(() =>
      validateCliAndSelectJobs({
        url: 'http://127.0.0.1:8080',
        'empty-url': 'http://127.0.0.1:8081?seed=empty',
        route: 'landing',
      }),
    ).toThrow(/--empty-url/);
    const withEmpty = validateCliAndSelectJobs({
      url: 'http://127.0.0.1:8080/',
      'empty-url': 'http://127.0.0.1:8081/',
      route: 'landing',
    });
    expect(withEmpty.baseUrl).toBe('http://127.0.0.1:8080');
    expect(withEmpty.emptyBaseUrl).toBe('http://127.0.0.1:8081');
    expect(withEmpty.allowedLiveOrigins).toContain('http://127.0.0.1:8081');
  });

  it('remaps storageState origins for --empty-url runs without mutating the source', () => {
    const source = {
      cookies: [],
      origins: [{ origin: 'http://127.0.0.1:8080', localStorage: [{ name: 'tok', value: 'abc' }] }],
    };
    const remapped = remapStorageStateForOrigin(source, 'http://127.0.0.1:8081');
    expect(remapped.origins).toEqual([
      { origin: 'http://127.0.0.1:8081', localStorage: [{ name: 'tok', value: 'abc' }] },
    ]);
    expect(source.origins).toHaveLength(1);
    const same = remapStorageStateForOrigin(source, 'http://127.0.0.1:8080');
    expect(same.origins).toEqual([source.origins[0]]);

    const multi = {
      cookies: [],
      origins: [
        { origin: 'https://other.example.com', localStorage: [{ name: 'tok', value: 'wrong' }] },
        { origin: 'https://app.example.com', localStorage: [{ name: 'tok', value: 'preferred' }] },
      ],
    };
    const preferred = remapStorageStateForOrigin(multi, 'https://empty.example.com', 'https://app.example.com');
    expect(preferred.origins).toEqual([
      { origin: 'https://empty.example.com', localStorage: [{ name: 'tok', value: 'preferred' }] },
    ]);
    const loopbackFromHttps = remapStorageStateForOrigin(multi, 'http://127.0.0.1:8081', 'https://app.example.com');
    expect(loopbackFromHttps.origins[0].origin).toBe('http://127.0.0.1:8081');
    expect(() =>
      remapStorageStateForOrigin(multi, 'http://insecure.example.com', 'https://app.example.com'),
    ).toThrow(/downgrade/i);
  });

  it('rejects non-http(s) protocols in --allow-origin', () => {
    expect(() =>
      validateCliAndSelectJobs({
        url: 'http://127.0.0.1:8080',
        route: 'landing',
        'allow-origin': 'ftp://localhost:4566',
      }),
    ).toThrow(/--allow-origin protocol/);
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

    const paymentRoute = ROUTE_CATALOG.find((r) => r.slug === 'payment-methods');
    expect(paymentRoute?.states).toEqual(['loading', 'populated', 'error']);
    expect(validateCliAndSelectJobs({ dist: 'frontend/dist' }).jobs).toHaveLength(456);
    const buckets = planBuckets({});
    const emptyBuckets = buckets.filter((b) => b.mode.startsWith('empty-'));
    for (const bucket of emptyBuckets) {
      expect(bucket.routes).not.toContain('payment-methods');
    }
  });
});

describe('shouldFaultLiveRequest', () => {
  it('faults public, UI, account settings, and GraphQL data calls while sparing bootstrap endpoints', () => {
    expect(shouldFaultLiveRequest({ pathname: '/api/public/offers/1' })).toBe(true);
    expect(shouldFaultLiveRequest({ pathname: '/api/v1/account/settings' })).toBe(true);
    expect(shouldFaultLiveRequest({ pathname: '/api/ui/scouts' })).toBe(true);
    expect(shouldFaultLiveRequest({ pathname: '/api/v1/health' })).toBe(false);
    expect(shouldFaultLiveRequest({ pathname: '/api/ui/health' })).toBe(false);
    expect(shouldFaultLiveRequest({ pathname: '/api/ui/shell' })).toBe(false);
    expect(shouldFaultLiveRequest({ pathname: '/api/v1/shell' })).toBe(false);
    expect(shouldFaultLiveRequest({ pathname: '/api/ui/nav' })).toBe(false);
    expect(shouldFaultLiveRequest({ pathname: '/api/v1/nav' })).toBe(false);
    expect(shouldFaultLiveRequest({ pathname: '/api/v1/me', routeSlug: 'scouts' })).toBe(false);
    expect(shouldFaultLiveRequest({ pathname: '/api/ui/account/me', routeSlug: 'scouts' })).toBe(false);
    expect(shouldFaultLiveRequest({ pathname: '/api/v1/account/me', routeSlug: 'scouts' })).toBe(false);
    expect(
      shouldFaultLiveRequest({ pathname: '/api/v1/account/me', routeSlug: 'account-settings', accountCallCount: 1 }),
    ).toBe(false);
    expect(
      shouldFaultLiveRequest({ pathname: '/api/v1/account/me', routeSlug: 'account-settings', accountCallCount: 2 }),
    ).toBe(true);
    expect(
      shouldFaultLiveRequest({ pathname: '/api/ui/account/me', routeSlug: 'account-settings', accountCallCount: 2 }),
    ).toBe(true);
    expect(shouldFaultLiveRequest({ pathname: '/api/ui/account/shell' })).toBe(false);
    expect(shouldFaultLiveRequest({ pathname: '/api/ui/account/settings', routeSlug: 'account-settings', accountCallCount: 1 })).toBe(true);
    expect(shouldFaultLiveRequest({ pathname: '/api/ui/admin/shell', routeSlug: 'admin' })).toBe(false);
    expect(shouldFaultLiveRequest({ pathname: '/api/ui/admin/users/acc-1/shell', routeSlug: 'admin-user-data' })).toBe(false);
    expect(shouldFaultLiveRequest({ pathname: '/api/ui/campaigns/camp-1/reports', routeSlug: 'scouts-reports' })).toBe(false);
    expect(shouldFaultLiveRequest({ pathname: '/api/v1/campaigns/camp-1/orders', routeSlug: 'scouts-reports' })).toBe(true);
    expect(shouldFaultLiveRequest({ pathname: '/api/ui/campaigns/camp-1/settings', routeSlug: 'scouts-settings' })).toBe(false);
    expect(shouldFaultLiveRequest({ pathname: '/api/v1/campaigns/camp-1/public-settings', routeSlug: 'scouts-settings' })).toBe(true);
    expect(shouldFaultLiveRequest({ pathname: '/api/ui/profiles/prof-1/shell', routeSlug: 'scouts-campaigns', state: 'error' })).toBe(false);
    expect(
      shouldFaultLiveRequest({ pathname: '/api/ui/profiles/prof-1/campaigns-shell', routeSlug: 'scouts-campaigns', state: 'error' }),
    ).toBe(false);
    expect(
      shouldFaultLiveRequest({ pathname: '/api/ui/profiles/prof-1/campaigns-shell', routeSlug: 'scouts-campaigns', state: 'loading' }),
    ).toBe(true);
    expect(
      shouldFaultLiveRequest({ pathname: '/api/ui/profiles/PROFILE%23prof-1/campaigns-shell', routeSlug: 'scouts-campaigns', state: 'loading' }),
    ).toBe(true);
    expect(
      shouldFaultLiveRequest({ pathname: '/api/ui/campaigns/by-profile/prof-1', routeSlug: 'scouts-campaigns', state: 'error' }),
    ).toBe(true);
    expect(
      shouldFaultLiveRequest({ pathname: '/api/ui/campaigns/by-profile/prof-1', routeSlug: 'scouts-campaigns', state: 'loading' }),
    ).toBe(true);
    expect(
      shouldFaultLiveRequest({ pathname: '/api/ui/profiles/prof-1', routeSlug: 'scouts-campaigns', state: 'error' }),
    ).toBe(false);
    expect(shouldFaultLiveRequest({ pathname: '/api/v1/campaigns/camp-1/nav' })).toBe(false);
    expect(shouldFaultLiveRequest({ pathname: '/api/ui/scouts/prof-1/campaigns/camp-1/shell' })).toBe(false);
    expect(shouldFaultLiveRequest({ pathname: '/api/v1/profiles/prof-1', routeSlug: 'scouts-orders' })).toBe(false);
    expect(shouldFaultLiveRequest({ pathname: '/api/v1/campaigns/camp-1', routeSlug: 'scouts-orders' })).toBe(false);
    expect(
      shouldFaultLiveRequest({ pathname: '/api/v1/profiles/prof-1', routeSlug: 'scouts-campaigns', state: 'error' }),
    ).toBe(false);
    expect(
      shouldFaultLiveRequest({ pathname: '/api/v1/profiles/prof-1', routeSlug: 'scouts-campaigns', state: 'loading' }),
    ).toBe(true);
    expect(shouldFaultLiveRequest({ pathname: '/api/v1/profiles/prof-1', routeSlug: 'scouts-manage' })).toBe(true);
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

describe('verifyDistBuildConfig', () => {
  it('validates both default and Floci dist bundles', async () => {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'kw-dist-check-'));
    try {
      const assetsDir = path.join(tmpDir, 'assets');
      fs.mkdirSync(assetsDir, { recursive: true });
      fs.writeFileSync(
        path.join(assetsDir, 'index.js'),
        [
          'const a = "us-east-1_VisualPool";',
          'const b = "visual-client-id";',
          'const c = "2026-10-15T14:00:00Z";',
          'const d = "visual00";',
          'const e = "visual";',
          'const f = "/__floci/cognito";',
        ].join('\n'),
        'utf8',
      );
      await expect(verifyDistBuildConfig(tmpDir)).resolves.toBeUndefined();
      await expect(verifyDistBuildConfig(tmpDir, { expected: FLOCI_DIST_CHECKS })).resolves.toBeUndefined();

      fs.writeFileSync(
        path.join(assetsDir, 'index.js'),
        'const c = "2026-10-15T14:00:00Z"; const d = "visual00"; const e = "visual";',
        'utf8',
      );
      await expect(verifyDistBuildConfig(tmpDir, { expected: FLOCI_DIST_CHECKS })).rejects.toThrow(
        /VITE_COGNITO_ENDPOINT=\/__floci\/cognito/,
      );

      fs.writeFileSync(
        path.join(assetsDir, 'index.js'),
        [
          'const a = "us-east-1_StalePool";',
          'const b = "stale-client-id";',
          'const c = "2026-10-15T14:00:00Z";',
          'const d = "visual00";',
          'const e = "visual";',
          'const f = "/__floci/cognito";',
        ].join('\n'),
        'utf8',
      );
      const flociChecks = buildFlociDistChecks({
        cognitoUserPoolId: 'us-east-1_VisualPool',
        cognitoClientId: 'visual-client-id',
      });
      await expect(verifyDistBuildConfig(tmpDir, { expected: flociChecks })).rejects.toThrow(
        /VITE_COGNITO_USER_POOL_ID=us-east-1_VisualPool/,
      );
      await expect(
        verifyDistBuildConfig(tmpDir, {
          expected: buildFlociDistChecks({
            cognitoUserPoolId: 'us-east-1_StalePool',
            cognitoClientId: 'stale-client-id',
          }),
        }),
      ).resolves.toBeUndefined();
    } finally {
      fs.rmSync(tmpDir, { recursive: true, force: true });
    }
  });

  it('resolves Floci API and Cognito config from env vars first, then tofu outputs', () => {
    let tofuCalls = 0;
    const fromEnv = resolveFlociStackConfig({
      env: {
        FLOCI_REST_API_ID: 'env-api',
        FLOCI_COGNITO_USER_POOL_ID: 'us-east-1_EnvPool',
        FLOCI_COGNITO_CLIENT_ID: 'env-client',
      },
      readTofuOutputs: () => {
        tofuCalls += 1;
        return {};
      },
    });
    expect(fromEnv).toEqual({
      apiId: 'env-api',
      cognitoUserPoolId: 'us-east-1_EnvPool',
      cognitoClientId: 'env-client',
    });
    expect(tofuCalls).toBe(0);

    const fromTofu = resolveFlociStackConfig({
      env: {},
      readTofuOutputs: () => ({
        rest_api_id: 'tofu-api',
        cognito_user_pool_id: 'us-east-1_TofuPool',
        cognito_client_id: 'tofu-client',
      }),
    });
    expect(fromTofu).toEqual({
      apiId: 'tofu-api',
      cognitoUserPoolId: 'us-east-1_TofuPool',
      cognitoClientId: 'tofu-client',
    });

    expect(() =>
      resolveFlociStackConfig({
        env: { FLOCI_REST_API_ID: 'env-api', FLOCI_COGNITO_CLIENT_ID: 'env-client' },
        readTofuOutputs: () => ({}),
      }),
    ).toThrow(/cognito_user_pool_id/);
    expect(() =>
      resolveFlociStackConfig({
        env: { FLOCI_REST_API_ID: 'env-api', FLOCI_COGNITO_USER_POOL_ID: 'us-east-1_EnvPool' },
        readTofuOutputs: () => ({}),
      }),
    ).toThrow(/cognito_client_id/);
  });
});

describe('createLoadingRequestTracker and waitForSettled', () => {
  it('waits for exempted shell requests to finish and stalled panel requests to start before settling', async () => {
    vi.useFakeTimers();
    try {
      class MockPage extends EventEmitter {
        busyCount = 0;

        url() {
          return 'http://localhost:4173/scouts/prof-1/campaigns/camp-1/settings';
        }

        async evaluate() {
          return { progressBars: this.busyCount, htmxRequests: 0 };
        }

        locator() {
          return {
            first: () => ({ waitFor: async () => {} }),
            count: async () => 0,
          };
        }

        async waitForTimeout(ms: number) {
          await new Promise((resolve) => setTimeout(resolve, ms));
        }
      }

      const page = new MockPage();
      const tracker = createLoadingRequestTracker(page, { routeSlug: 'scouts-settings', liveMode: true });
      const shellReq = { url: () => 'http://localhost:4173/api/ui/campaigns/camp-1/settings', method: () => 'GET' };
      const panelReq = { url: () => 'http://localhost:4173/api/v1/campaigns/camp-1/public-settings', method: () => 'GET' };

      page.busyCount = 1;
      page.emit('request', shellReq);
      expect(tracker.pendingExemptCount()).toBe(1);
      expect(tracker.stalledCount()).toBe(0);

      let settled = false;
      const settlePromise = waitForSettled(page, 'loading', false, {
        auth: 'user',
        routeSlug: 'scouts-settings',
        expectLoadingIndicator: true,
        loadingTracker: tracker,
      }).then(() => {
        settled = true;
      });

      await vi.advanceTimersByTimeAsync(200);
      expect(settled).toBe(false);

      // cspell:ignore requestfinished requestfailed
      page.emit('requestfinished', shellReq);
      expect(tracker.pendingExemptCount()).toBe(0);
      await vi.advanceTimersByTimeAsync(200);
      expect(settled).toBe(false);

      page.emit('request', panelReq);
      expect(tracker.stalledCount()).toBe(1);
      await vi.advanceTimersByTimeAsync(500);
      await settlePromise;
      expect(settled).toBe(true);
      tracker.detach();
    } finally {
      vi.useRealTimers();
    }
  });

  it('tracks API, Floci, and GraphQL requests in createNetworkActivityTracker and stops after detach', () => {
    const page = new EventEmitter();
    const tracker = createNetworkActivityTracker(page);
    const apiReq = { url: () => 'http://localhost:4173/api/ui/campaigns/camp-1/public-settings' };
    const flociReq = { url: () => 'http://localhost:4173/__floci/cognito' };
    const graphqlReq = { url: () => 'http://localhost:4173/graphql' };
    const cognitoUsEastReq = { url: () => 'https://cognito-idp.us-east-1.amazonaws.com/' };
    const cognitoUsWestReq = { url: () => 'https://cognito-idp.us-west-2.amazonaws.com/' };
    const ignoredReqs = [
      { url: () => 'data:image/png;base64,AAAA' },
      { url: () => 'blob:http://localhost:4173/1234' },
      { url: () => 'about:blank' },
      { url: () => 'not-a-valid-url' },
      { url: () => 'http://localhost:4173/assets/app.js' },
      { url: () => 'https://cognito-idp.us-east-1.amazonaws.com.evil.example/' },
      { url: () => 'https://cognito-idp.bad.sub.amazonaws.com/' },
    ];

    for (const req of ignoredReqs) page.emit('request', req);
    expect(tracker.pendingCount()).toBe(0);

    page.emit('request', apiReq);
    page.emit('request', flociReq);
    page.emit('request', graphqlReq);
    page.emit('request', cognitoUsEastReq);
    page.emit('request', cognitoUsWestReq);
    expect(tracker.pendingCount()).toBe(5);

    // cspell:ignore requestfinished requestfailed
    page.emit('requestfinished', apiReq);
    expect(tracker.pendingCount()).toBe(4);
    page.emit('requestfailed', flociReq);
    expect(tracker.pendingCount()).toBe(3);
    page.emit('requestfinished', cognitoUsEastReq);
    page.emit('requestfailed', cognitoUsWestReq);
    expect(tracker.pendingCount()).toBe(1);

    tracker.detach();
    page.emit('request', apiReq);
    page.emit('requestfinished', graphqlReq);
    expect(tracker.pendingCount()).toBe(1);
  });

  it('waits for a post-delay quiet window when a lazy request starts during the resize delay', async () => {
    vi.useFakeTimers();
    try {
      const lazyReq = { url: () => 'http://localhost:4173/api/ui/campaigns/camp-1/public-settings' };
      let emittedLazy = false;

      class MockPage extends EventEmitter {
        url() {
          return 'http://localhost:4173/scouts/prof-1/campaigns/camp-1/settings';
        }

        async evaluate() {
          return { progressBars: 0, htmxRequests: 0 };
        }

        locator() {
          return {
            first: () => ({ waitFor: async () => {} }),
            count: async () => 0,
          };
        }

        async waitForTimeout(ms: number) {
          if (ms === 120 && !emittedLazy) {
            emittedLazy = true;
            this.emit('request', lazyReq);
          }
          await new Promise((resolve) => setTimeout(resolve, ms));
        }
      }

      const page = new MockPage();
      const networkTracker = createNetworkActivityTracker(page);
      let settled = false;
      const settlePromise = waitForSettled(page, 'populated', false, {
        auth: 'user',
        routeSlug: 'scouts-settings',
        networkTracker,
      }).then(() => {
        settled = true;
      });

      await vi.advanceTimersByTimeAsync(500);
      expect(emittedLazy).toBe(true);
      expect(networkTracker.pendingCount()).toBe(1);
      expect(settled).toBe(false);

      // cspell:ignore requestfinished
      page.emit('requestfinished', lazyReq);
      expect(networkTracker.pendingCount()).toBe(0);

      await vi.advanceTimersByTimeAsync(20);
      expect(settled).toBe(false);

      await vi.advanceTimersByTimeAsync(50);
      await settlePromise;
      expect(settled).toBe(true);
      networkTracker.detach();
    } finally {
      vi.useRealTimers();
    }
  });

  it('counts non-visible .htmx-request and .htmx-settling elements while filtering progress bars by visibility', async () => {
    const prevWindow = (globalThis as { window?: unknown }).window;
    const prevDocument = (globalThis as { document?: unknown }).document;
    const hiddenProgress = {
      style: { display: 'none', visibility: 'visible', opacity: '1' },
      getBoundingClientRect: () => ({ width: 24, height: 24 }),
    };
    const visibleProgress = {
      style: { display: 'block', visibility: 'visible', opacity: '1' },
      getBoundingClientRect: () => ({ width: 24, height: 24 }),
    };
    const hiddenHeadRequest = {
      style: { display: 'none', visibility: 'hidden', opacity: '0' },
      getBoundingClientRect: () => ({ width: 0, height: 0 }),
    };
    const zeroSizeSettling = {
      style: { display: 'block', visibility: 'visible', opacity: '1' },
      getBoundingClientRect: () => ({ width: 0, height: 0 }),
    };
    const queriedSelectors: string[] = [];
    (globalThis as { window?: unknown }).window = {
      getComputedStyle: (el: { style: Record<string, string> }) => el.style,
    };
    (globalThis as { document?: unknown }).document = {
      querySelectorAll: (sel: string) => {
        queriedSelectors.push(sel);
        if (sel === '[role="progressbar"]') return [hiddenProgress, visibleProgress];
        if (sel === '.htmx-request, .htmx-settling') return [hiddenHeadRequest, zeroSizeSettling];
        return [];
      },
    };
    try {
      const page = { evaluate: async (fn: () => unknown) => fn() };
      const counts = await countVisibleBusyIndicators(page);
      expect(counts).toEqual({ progressBars: 1, htmxRequests: 2 });
      expect(queriedSelectors).toEqual(['[role="progressbar"]', '.htmx-request, .htmx-settling']);
    } finally {
      (globalThis as { window?: unknown }).window = prevWindow;
      (globalThis as { document?: unknown }).document = prevDocument;
    }
  });
});

describe('installDisableAnimations', () => {
  it('serves animations-off CSS via a same-origin stylesheet link instead of an inline style tag', async () => {
    let routePattern: string | undefined;
    let routeHandler: ((route: { fulfill: (opts: unknown) => unknown }) => unknown) | undefined;
    let initScript: (() => void) | undefined;

    const page = {
      route: async (
        pattern: string,
        handler: (route: { fulfill: (opts: unknown) => unknown }) => unknown,
      ) => {
        routePattern = pattern;
        routeHandler = handler;
      },
      addInitScript: async (fn: () => void) => {
        initScript = fn;
      },
    };

    await installDisableAnimations(page);

    expect(routePattern).toBe('**/__kw_disable_animations.css');
    let fulfilled: Record<string, unknown> | undefined;
    await routeHandler!({
      fulfill: async (opts: Record<string, unknown>) => {
        fulfilled = opts;
      },
    });
    expect(fulfilled?.status).toBe(200);
    expect(fulfilled?.contentType).toBe('text/css; charset=utf-8');
    expect(String(fulfilled?.body)).toContain('animation-duration: 0s !important');

    const prevDocument = globalThis.document;
    const appended: Array<Record<string, unknown>> = [];
    const listeners: Record<string, () => void> = {};
    const fakeDocument = {
      head: { appendChild: (el: Record<string, unknown>) => appended.push(el) },
      documentElement: null,
      getElementById: (id: string) => appended.find((el) => el.id === id) ?? null,
      createElement: () => ({}) as Record<string, unknown>,
      addEventListener: (event: string, cb: () => void) => {
        listeners[event] = cb;
      },
    };
    (globalThis as { document?: unknown }).document = fakeDocument;
    try {
      initScript!();
      listeners.DOMContentLoaded();
      expect(appended).toHaveLength(1);
      expect(appended[0]).toMatchObject({
        id: '__kw_disable_animations__',
        rel: 'stylesheet',
        href: '/__kw_disable_animations.css',
      });
    } finally {
      if (prevDocument === undefined) {
        delete (globalThis as { document?: unknown }).document;
      } else {
        (globalThis as { document?: unknown }).document = prevDocument;
      }
    }
  });
});

describe('extractDomOracle', () => {
  it('uses only selectedOptions[0] text when walking a select inside a td cell', async () => {
    const optA = { nodeType: 1, tagName: 'OPTION', childNodes: [{ nodeType: 3, nodeValue: 'Butter Popcorn' }], getAttribute: () => null };
    const optB = { nodeType: 1, tagName: 'OPTION', childNodes: [{ nodeType: 3, nodeValue: 'Caramel Corn' }], getAttribute: () => null };
    const selectEl = {
      nodeType: 1,
      tagName: 'SELECT',
      selectedOptions: [optB],
      childNodes: [optA, optB],
      matches: () => false,
      closest: () => null,
      getAttribute: () => null,
      hasAttribute: () => false,
      classList: { contains: () => false },
      getBoundingClientRect: () => ({ x: 10, y: 20, width: 120, height: 24, left: 10, top: 20, right: 130, bottom: 44 }),
    };
    const tdEl = {
      nodeType: 1,
      tagName: 'TD',
      childNodes: [selectEl],
      matches: () => false,
      closest: () => null,
      getAttribute: () => null,
      hasAttribute: () => false,
      classList: { contains: () => false },
      getBoundingClientRect: () => ({ x: 10, y: 20, width: 140, height: 32, left: 10, top: 20, right: 150, bottom: 52 }),
    };
    const prevWindow = (globalThis as { window?: unknown }).window;
    const prevDocument = (globalThis as { document?: unknown }).document;
    (globalThis as { window?: unknown }).window = {
      innerWidth: 1024,
      innerHeight: 768,
      location: { pathname: '/scouts/prof-1/campaigns/camp-1/orders/ord-1/edit' },
      getComputedStyle: () => ({
        display: 'block',
        visibility: 'visible',
        opacity: '1',
        fontSize: '14px',
        fontWeight: '400',
        lineHeight: '20px',
        paddingTop: '0px',
        paddingRight: '0px',
        paddingBottom: '0px',
        paddingLeft: '0px',
        gap: '0px',
        borderRadius: '0px',
        boxShadow: 'none',
        color: 'rgb(0, 0, 0)',
        backgroundColor: 'rgba(0, 0, 0, 0)',
      }),
    };
    (globalThis as { document?: unknown }).document = {
      querySelectorAll: (sel: string) => (sel.includes('td') ? [tdEl] : []),
      getElementById: () => null,
    };
    try {
      const page = { evaluate: async (fn: (arg: unknown) => unknown, arg: unknown) => fn(arg) };
      const oracle = (await extractDomOracle(page)) as { elements: Record<string, { role: string; text: string }> };
      expect(oracle.elements['cell|Caramel Corn#0']).toMatchObject({ role: 'cell', text: 'Caramel Corn' });
      expect(Object.keys(oracle.elements).some((k) => k.includes('Butter Popcorn'))).toBe(false);
    } finally {
      (globalThis as { window?: unknown }).window = prevWindow;
      (globalThis as { document?: unknown }).document = prevDocument;
    }
  });

  it('supports one-sided reflow bounds, null viewport filtering, and rule-level maskPixels', () => {
    const manifest = {
      intentionalChanges: [
        {
          id: 'rule_only_mask',
          routes: ['/synthetic'],
          maskPixels: false,
          reflowRules: [
            {
              routes: ['/synthetic'],
              viewports: ['390x844'],
              selector: 'key=button|OnlyMobile#0',
              maskPixels: true,
              axes: { x: { min: 10 }, y: { max: -5 } },
            },
          ],
        },
      ],
    };
    expect(getReflowRulesForRoute(manifest, '/synthetic', null)).toEqual([]);
    expect(getReflowRulesForRoute(manifest, '/synthetic', '390x844')).toHaveLength(1);
    const oracle = {
      elements: {
        'button|OnlyMobile#0': {
          tag: 'button',
          role: 'button',
          text: 'OnlyMobile',
          rect: { x: 20, y: 100, width: 80, height: 30 },
          styles: {},
        },
      },
    };
    const regions = getIgnoreRegions(manifest, '/synthetic', oracle, oracle, {
      width: 390,
      height: 844,
      label: '390x844',
    });
    expect(regions).toHaveLength(1);
    const candidate = {
      elements: {
        'button|OnlyMobile#0': {
          tag: 'button',
          role: 'button',
          text: 'OnlyMobile',
          rect: { x: 45, y: 80, width: 80, height: 30 },
          styles: {},
        },
      },
    };
    expect(
      compareDomOracles(oracle, candidate, {
        tolerancePx: 0.5,
        reflowRules: getReflowRulesForRoute(manifest, '/synthetic', '390x844'),
      }).diffs,
    ).toEqual([]);
  });
});
