export const FROZEN_TIME = '2026-10-15T14:00:00Z';
export const FROZEN_EPOCH_SEC = Math.floor(Date.parse(FROZEN_TIME) / 1000);
export const EXP_EPOCH_SEC = FROZEN_EPOCH_SEC + 365 * 24 * 3600;

export const BUILD_CONFIG = {
  userPoolId: 'us-east-1_VisualPool',
  clientId: 'visual-client-id',
  cognitoDomain: 'login.visual.local',
  appSyncApiKey: 'visual-baseline-public-key',
  appSyncEndpoint: 'https://visual-baseline.appsync-api.us-east-1.amazonaws.com/graphql',
  buildTime: FROZEN_TIME,
  gitCommit: 'visual00',
  gitBranch: 'visual',
};

export const VIEWPORTS = [
  { width: 360, height: 800, label: '360x800' },
  { width: 390, height: 844, label: '390x844' },
  { width: 820, height: 1180, label: '820x1180' },
  { width: 1024, height: 768, label: '1024x768' },
  { width: 1366, height: 768, label: '1366x768' },
  { width: 1440, height: 900, label: '1440x900' },
];

export const AXE_VIEWPORTS = new Set(['390x844', '1440x900']);

// Keep auth bootstrap and sidebar shell resolved so loading/error states
// render inside the target route instead of stalling ProtectedRoute.
export const BOOTSTRAP_OPS = new Set(['GetMyAccount', 'ListMySharedCampaigns']);

export const PAGE_BOOTSTRAP_OPS = {
  'scouts-orders': new Set(['GetCampaign', 'GetProfile']),
  'scouts-summary': new Set(['GetCampaign', 'GetProfile']),
  'scouts-reports': new Set(['GetCampaign', 'GetProfile']),
  'scouts-settings': new Set(['GetCampaign', 'GetProfile']),
  'scouts-order-edit': new Set(['GetCampaign', 'GetProfile']),
  'admin-user-data': new Set([]),
};

export const PAGE_ERROR_BOOTSTRAP_OPS = {
  // Keep GetProfile resolved on error so the campaign-list ErrorAlert renders instead of ProfileNotFoundState.
  'scouts-campaigns': new Set(['GetProfile']),
};

export const ACCOUNT_ME_API_RE = /^\/api\/(?:v1|ui)\/(?:me|account\/me)(?:\/|$)/;
const LIVE_BOOTSTRAP_API_RE =
  /^\/api\/(?:v1|ui)\/(?:health(?:\/|$)|account\/shell(?:\/|$)|shell(?:\/|$)|nav(?:\/|$)|(?:campaigns|profiles)\/[^/]+\/(?:shell|nav)(?:\/|$)|scouts\/[^/]+\/campaigns\/[^/]+\/(?:shell|nav)(?:\/|$))/;
const LIVE_UI_BOOTSTRAP_API_RE =
  /^\/api\/ui\/(?:admin\/shell(?:\/|$)|admin\/users\/[^/]+\/shell(?:\/|$)|campaigns\/[^/]+\/(?:reports|settings)(?:\/|$))/;
const CAMPAIGNS_SHELL_API_RE = /^\/api\/ui\/profiles\/[^/]+\/campaigns-shell(?:\/|$)/;
const PROFILE_DETAIL_API_RE = /^\/api\/(?:v1|ui)\/profiles\/[^/]+\/?$/;
const CAMPAIGN_DETAIL_API_RE = /^\/api\/(?:v1|ui)\/campaigns\/[^/]+\/?$/;

export function shouldFaultLiveRequest({
  url = null,
  pathname = url ? url.pathname : '',
  routeSlug = '',
  state = 'error',
  liveFaultPattern = null,
  graphqlOpName = '',
  accountCallCount = 1,
}) {
  if (liveFaultPattern instanceof RegExp) return liveFaultPattern.test(pathname);
  if (typeof liveFaultPattern === 'function') {
    const targetUrl = url instanceof URL ? url : new URL(pathname || '/', 'http://127.0.0.1');
    return Boolean(liveFaultPattern(targetUrl, { routeSlug, state, graphqlOpName, accountCallCount }));
  }
  if (pathname.endsWith('/graphql')) {
    if (graphqlOpName === 'GetMyAccount' && routeSlug === 'account-settings') {
      return accountCallCount > 1;
    }
    if (BOOTSTRAP_OPS.has(graphqlOpName)) return false;
    if (PAGE_BOOTSTRAP_OPS[routeSlug]?.has(graphqlOpName)) return false;
    if (state === 'error' && PAGE_ERROR_BOOTSTRAP_OPS[routeSlug]?.has(graphqlOpName)) return false;
    return true;
  }
  if (pathname.startsWith('/api/public/')) return true;
  if (pathname.startsWith('/api/v1/') || pathname.startsWith('/api/ui/')) {
    if (ACCOUNT_ME_API_RE.test(pathname)) {
      return routeSlug === 'account-settings' && accountCallCount > 1;
    }
    if (LIVE_BOOTSTRAP_API_RE.test(pathname) || LIVE_UI_BOOTSTRAP_API_RE.test(pathname)) return false;
    if (state === 'error' && CAMPAIGNS_SHELL_API_RE.test(pathname)) return false;
    if (
      PROFILE_DETAIL_API_RE.test(pathname) &&
      (PAGE_BOOTSTRAP_OPS[routeSlug]?.has('GetProfile') ||
        (state === 'error' && PAGE_ERROR_BOOTSTRAP_OPS[routeSlug]?.has('GetProfile')))
    ) {
      return false;
    }
    if (CAMPAIGN_DETAIL_API_RE.test(pathname) && PAGE_BOOTSTRAP_OPS[routeSlug]?.has('GetCampaign')) {
      return false;
    }
    return true;
  }
  return false;
}

export const ROUTE_CATALOG = [
  { slug: 'landing', path: '/', auth: 'none', states: ['populated'] },
  { slug: 'login', path: '/login', auth: 'none', states: ['populated'] },
  { slug: 'signup', path: '/signup', auth: 'none', states: ['populated'] },
  { slug: 'forgot-password', path: '/forgot-password', auth: 'none', states: ['populated'] },
  { slug: 'privacy', path: '/privacy', auth: 'none', states: ['populated'] },
  { slug: 'story', path: '/story', auth: 'none', states: ['populated'] },
  {
    slug: 'public-order',
    path: '/o/camp-1/tok-1',
    auth: 'none',
    states: ['loading', 'empty', 'populated', 'error'],
    readySelector: 'meta[name="robots"]',
  },
  {
    slug: 'public-receipt',
    path: '/r/camp-1/ord-1/rtok-1',
    auth: 'none',
    states: ['loading', 'populated', 'error'],
    readySelector: 'meta[name="robots"]',
  },

  { slug: 'home', path: '/home', auth: 'user', states: ['populated'] },
  { slug: 'scouts', path: '/scouts', auth: 'user', states: ['loading', 'empty', 'populated', 'error'] },
  { slug: 'scouts-campaigns', path: '/scouts/prof-1/campaigns', auth: 'user', states: ['loading', 'empty', 'populated', 'error'] },
  { slug: 'scouts-manage', path: '/scouts/prof-1/manage', auth: 'user', states: ['loading', 'populated', 'error'] },
  { slug: 'scouts-orders', path: '/scouts/prof-1/campaigns/camp-1/orders', auth: 'user', states: ['loading', 'empty', 'populated', 'error'] },
  { slug: 'scouts-order-new', path: '/scouts/prof-1/campaigns/camp-1/orders/new', auth: 'user', states: ['populated'] },
  { slug: 'scouts-order-edit', path: '/scouts/prof-1/campaigns/camp-1/orders/ord-1/edit', auth: 'user', states: ['loading', 'populated'] },
  { slug: 'scouts-summary', path: '/scouts/prof-1/campaigns/camp-1/summary', auth: 'user', states: ['loading', 'empty', 'populated', 'error'] },
  {
    slug: 'scouts-reports',
    path: '/scouts/prof-1/campaigns/camp-1/reports',
    auth: 'user',
    states: ['loading', 'empty', 'populated', 'error'],
    // ReportsPage collapses the order table (and its spinner) by default below the md (900px) breakpoint.
    expectLoadingIndicator: (viewport) => viewport.width >= 900,
  },
  { slug: 'scouts-settings', path: '/scouts/prof-1/campaigns/camp-1/settings', auth: 'user', states: ['loading', 'populated'] },
  { slug: 'create-campaign', path: '/create-campaign', auth: 'user', states: ['empty', 'populated'] },
  { slug: 'catalogs', path: '/catalogs', auth: 'user', states: ['loading', 'empty', 'populated', 'error'] },
  { slug: 'catalog-preview', path: '/catalogs/cat-1/preview', auth: 'user', states: ['loading', 'empty', 'populated', 'error'] },
  { slug: 'payment-methods', path: '/payment-methods', auth: 'user', states: ['loading', 'populated', 'error'] },
  { slug: 'settings', path: '/settings', auth: 'user', states: ['populated'] },
  { slug: 'account-settings', path: '/account/settings', auth: 'user', states: ['loading', 'populated', 'error'] },
  { slug: 'accept-invite', path: '/accept-invite', auth: 'user', states: ['populated'] },
  {
    slug: 'admin',
    path: '/admin',
    auth: 'admin',
    states: ['loading', 'empty', 'populated', 'error'],
    setup: async (page, state) => {
      if (state === 'populated') return;
      // Default Users tab uses lazy search only; switch to Catalogs to exercise ListManagedCatalogs states.
      await page.getByRole('tab', { name: 'Catalogs' }).waitFor({ state: 'visible', timeout: 10000 });
      await page.getByRole('tab', { name: 'Catalogs' }).click();
    },
  },
  { slug: 'admin-user-data', path: '/admin/user-data/acc-1', auth: 'admin', states: ['loading', 'empty', 'populated', 'error'] },

  {
    slug: 'dialog-create-profile',
    path: '/scouts',
    auth: 'user',
    states: ['populated'],
    dialog: async (page) => {
      await page.getByRole('button', { name: 'Create Scout' }).click();
      await page.getByRole('dialog').first().waitFor({ state: 'visible' });
    },
  },
  {
    slug: 'dialog-delete-confirm',
    path: '/scouts/prof-1/manage',
    auth: 'user',
    states: ['populated'],
    dialog: async (page) => {
      await page.getByRole('button', { name: 'Delete Scout' }).click();
      await page.getByRole('dialog').first().waitFor({ state: 'visible' });
    },
  },
  {
    slug: 'dialog-transfer-ownership',
    path: '/scouts/prof-1/manage',
    auth: 'user',
    states: ['populated'],
    dialog: async (page) => {
      await page.getByRole('button', { name: 'Transfer Ownership' }).first().click();
      await page.getByRole('dialog').first().waitFor({ state: 'visible' });
    },
  },
  {
    slug: 'dialog-create-catalog',
    path: '/catalogs',
    auth: 'user',
    states: ['populated'],
    dialog: async (page) => {
      await page.getByRole('button', { name: 'New Catalog' }).click();
      await page.getByRole('dialog').first().waitFor({ state: 'visible' });
    },
  },
  {
    slug: 'dialog-add-payment-method',
    path: '/payment-methods',
    auth: 'user',
    states: ['populated'],
    dialog: async (page) => {
      await page.getByRole('button', { name: 'Add Payment Method' }).click();
      await page.getByRole('dialog').first().waitFor({ state: 'visible' });
    },
  },
  {
    slug: 'dialog-edit-profile',
    path: '/account/settings',
    auth: 'user',
    states: ['populated'],
    dialog: async (page) => {
      await page.getByRole('button', { name: 'Edit Profile' }).click();
      await page.getByRole('dialog').first().waitFor({ state: 'visible' });
    },
  },
  {
    slug: 'dialog-qr-upload',
    path: '/payment-methods',
    auth: 'user',
    states: ['populated'],
    dialog: async (page) => {
      await page.getByRole('button', { name: 'Upload QR code for Zelle' }).click();
      await page.getByRole('dialog').first().waitFor({ state: 'visible' });
    },
  },
  {
    slug: 'dialog-admin-purge',
    path: '/admin',
    auth: 'admin',
    states: ['populated'],
    dialog: async (page) => {
      await page.getByLabel('Search User').fill('alex');
      await page.getByRole('button', { name: 'Search' }).click();
      await page.getByRole('button', { name: 'Delete user alex.scout@example.com' }).click();
      await page.getByRole('dialog').first().waitFor({ state: 'visible' });
    },
  },
];

export const SMOKE_ROUTE_PATHS = ['/', '/login', '/scouts', '/catalogs', '/payment-methods', '/admin'];
export const SMOKE_VIEWPORTS = ['390x844', '1440x900'];
