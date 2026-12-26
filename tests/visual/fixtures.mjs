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

const LOOPBACK_FLOCI_ORIGINS = new Set(['http://localhost:4566', 'http://127.0.0.1:4566']);
const LIVE_BOOTSTRAP_API_RE = /^\/api\/(?:v1|ui)\/(?:health(?:\/|$)|me(?:\/|$)|account\/shell(?:\/|$)|shell(?:\/|$)|nav(?:\/|$))/;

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
    return !LIVE_BOOTSTRAP_API_RE.test(pathname);
  }
  return false;
}

function shouldFaultGraphqlBody(body, { url, pathname, routeSlug, state, liveFaultPattern, nextAccountCallCount }) {
  if (Array.isArray(body)) {
    let fault = false;
    for (const item of body) {
      const graphqlOpName = item?.operationName || '';
      const accountCallCount = graphqlOpName === 'GetMyAccount' ? nextAccountCallCount() : 1;
      if (shouldFaultLiveRequest({ url, pathname, routeSlug, state, liveFaultPattern, graphqlOpName, accountCallCount })) {
        fault = true;
      }
    }
    return fault;
  }
  const graphqlOpName = body?.operationName || '';
  const accountCallCount = graphqlOpName === 'GetMyAccount' ? nextAccountCallCount() : 1;
  return shouldFaultLiveRequest({ url, pathname, routeSlug, state, liveFaultPattern, graphqlOpName, accountCallCount });
}

export const VIEWPORTS = [
  { width: 360, height: 800, label: '360x800' },
  { width: 390, height: 844, label: '390x844' },
  { width: 820, height: 1180, label: '820x1180' },
  { width: 1024, height: 768, label: '1024x768' },
  { width: 1366, height: 768, label: '1366x768' },
  { width: 1440, height: 900, label: '1440x900' },
];

export const AXE_VIEWPORTS = new Set(['390x844', '1440x900']);

const DETERMINISTIC_QR_SVG = [
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 210 210" width="210" height="210">',
  '<rect width="210" height="210" fill="#ffffff"/>',
  '<rect x="10" y="10" width="70" height="70" fill="#000000"/>',
  '<rect x="20" y="20" width="50" height="50" fill="#ffffff"/>',
  '<rect x="30" y="30" width="30" height="30" fill="#000000"/>',
  '<rect x="130" y="10" width="70" height="70" fill="#000000"/>',
  '<rect x="140" y="20" width="50" height="50" fill="#ffffff"/>',
  '<rect x="150" y="30" width="30" height="30" fill="#000000"/>',
  '<rect x="10" y="130" width="70" height="70" fill="#000000"/>',
  '<rect x="20" y="140" width="50" height="50" fill="#ffffff"/>',
  '<rect x="30" y="150" width="30" height="30" fill="#000000"/>',
  '<rect x="95" y="15" width="10" height="10" fill="#000000"/>',
  '<rect x="110" y="25" width="10" height="20" fill="#000000"/>',
  '<rect x="95" y="55" width="20" height="10" fill="#000000"/>',
  '<rect x="15" y="95" width="20" height="10" fill="#000000"/>',
  '<rect x="45" y="95" width="30" height="10" fill="#000000"/>',
  '<rect x="90" y="90" width="30" height="30" fill="#000000"/>',
  '<rect x="100" y="100" width="10" height="10" fill="#ffffff"/>',
  '<rect x="135" y="95" width="20" height="10" fill="#000000"/>',
  '<rect x="170" y="95" width="25" height="10" fill="#000000"/>',
  '<rect x="95" y="135" width="10" height="25" fill="#000000"/>',
  '<rect x="115" y="145" width="20" height="10" fill="#000000"/>',
  '<rect x="145" y="135" width="20" height="20" fill="#000000"/>',
  '<rect x="175" y="145" width="20" height="20" fill="#000000"/>',
  '<rect x="95" y="175" width="30" height="20" fill="#000000"/>',
  '<rect x="140" y="175" width="20" height="20" fill="#000000"/>',
  '<rect x="175" y="180" width="20" height="15" fill="#000000"/>',
  '</svg>',
].join('');

export const QR_CODE_DATA_URL = `data:image/svg+xml;base64,${Buffer.from(DETERMINISTIC_QR_SVG).toString('base64')}`;

// 1x1 white PNG stub for any binary S3 presigned QR fetch interception.
export const QR_CODE_PNG_BUFFER = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=',
  'base64',
);

const USERS = {
  user: {
    sub: '00000000-0000-4000-8000-000000000001',
    username: 'alex.scout@example.com',
    email: 'alex.scout@example.com',
    givenName: 'Alex',
    familyName: 'Rivera',
    groups: [],
  },
  admin: {
    sub: '00000000-0000-4000-8000-000000000099',
    username: 'admin.kernel@example.com',
    email: 'admin.kernel@example.com',
    givenName: 'Jordan',
    familyName: 'Taylor',
    groups: ['ADMIN'],
  },
};

function base64Url(input) {
  return Buffer.from(input).toString('base64url');
}

function makeJwt(payload) {
  const header = base64Url(JSON.stringify({ alg: 'RS256', typ: 'JWT', kid: 'visual-key-1' }));
  const body = base64Url(JSON.stringify(payload));
  return `${header}.${body}.visual-signature`;
}

export function buildAmplifyStorageEntries(role) {
  if (!role || role === 'none') return {};
  const profile = USERS[role] || USERS.user;
  const prefix = `CognitoIdentityServiceProvider.${BUILD_CONFIG.clientId}`;
  const userPrefix = `${prefix}.${profile.username}`;
  const idToken = makeJwt({
    sub: profile.sub,
    'cognito:username': profile.username,
    'cognito:groups': profile.groups,
    email: profile.email,
    email_verified: true,
    given_name: profile.givenName,
    family_name: profile.familyName,
    mfa: true,
    aud: BUILD_CONFIG.clientId,
    iss: `https://cognito-idp.us-east-1.amazonaws.com/${BUILD_CONFIG.userPoolId}`,
    token_use: 'id',
    auth_time: FROZEN_EPOCH_SEC,
    iat: FROZEN_EPOCH_SEC,
    exp: EXP_EPOCH_SEC,
  });
  const accessToken = makeJwt({
    sub: profile.sub,
    username: profile.username,
    'cognito:groups': profile.groups,
    scope: 'openid email profile aws.cognito.signin.user.admin',
    mfa: true,
    client_id: BUILD_CONFIG.clientId,
    iss: `https://cognito-idp.us-east-1.amazonaws.com/${BUILD_CONFIG.userPoolId}`,
    token_use: 'access',
    auth_time: FROZEN_EPOCH_SEC,
    iat: FROZEN_EPOCH_SEC,
    exp: EXP_EPOCH_SEC,
  });

  return {
    [`${prefix}.LastAuthUser`]: profile.username,
    [`${userPrefix}.idToken`]: idToken,
    [`${userPrefix}.accessToken`]: accessToken,
    [`${userPrefix}.refreshToken`]: `visual-refresh-token-${role}`,
    [`${userPrefix}.clockDrift`]: '0',
    [`${userPrefix}.signInDetails`]: JSON.stringify({
      loginId: profile.email,
      authFlowType: 'USER_SRP_AUTH',
    }),
  };
}

export async function seedAuthSession(page, role) {
  const entries = buildAmplifyStorageEntries(role);
  await page.addInitScript((kv) => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    for (const [k, v] of Object.entries(kv)) {
      window.localStorage.setItem(k, v);
    }
  }, entries);
}

const PRODUCTS = [
  {
    __typename: 'Product',
    productId: 'PRODUCT#caramel',
    productName: 'Caramel Corn',
    description: 'Classic sweet caramel glaze popcorn tin.',
    price: 30,
    sortOrder: 1,
  },
  {
    __typename: 'Product',
    productId: 'PRODUCT#butter',
    productName: 'Butter Popcorn',
    description: 'Microwave movie theater butter packs.',
    price: 20,
    sortOrder: 2,
  },
  {
    __typename: 'Product',
    productId: 'PRODUCT#chocolate',
    productName: 'Chocolate Drizzle',
    description: 'Dark and milk chocolate drizzled kettle corn.',
    price: 25,
    sortOrder: 3,
  },
];

const MANAGED_CATALOG = {
  __typename: 'Catalog',
  catalogId: 'CATALOG#cat-1',
  catalogName: '2026 Council Popcorn Catalog',
  catalogType: 'ADMIN_MANAGED',
  isPublic: true,
  isDeleted: false,
  products: PRODUCTS,
  createdAt: '2026-08-01T12:00:00Z',
  updatedAt: '2026-09-15T12:00:00Z',
};

const USER_CATALOG = {
  __typename: 'Catalog',
  catalogId: 'CATALOG#cat-2',
  catalogName: 'Pack 3149 Fall Extras',
  catalogType: 'USER_CREATED',
  isPublic: false,
  isDeleted: false,
  products: PRODUCTS.slice(0, 2),
  createdAt: '2026-09-01T12:00:00Z',
  updatedAt: '2026-09-10T12:00:00Z',
};

const OWN_PROFILE = {
  __typename: 'SellerProfile',
  profileId: 'PROFILE#prof-1',
  ownerAccountId: 'ACCOUNT#00000000-0000-4000-8000-000000000001',
  sellerName: 'Avery Rivera',
  createdAt: '2026-08-15T12:00:00Z',
  updatedAt: '2026-10-01T12:00:00Z',
  isOwner: true,
  permissions: ['READ', 'WRITE'],
  latestCampaign: {
    __typename: 'CampaignSummary',
    campaignId: 'CAMPAIGN#camp-1',
    campaignName: 'Fall 2026 Popcorn',
    campaignYear: 2026,
    isActive: true,
  },
};

const SHARED_PROFILE_WRITE = {
  __typename: 'SellerProfile',
  profileId: 'PROFILE#prof-2',
  ownerAccountId: 'ACCOUNT#00000000-0000-4000-8000-000000000002',
  sellerName: 'Blake Chen',
  unitType: 'Pack',
  unitNumber: 3149,
  createdAt: '2026-08-20T12:00:00Z',
  updatedAt: '2026-10-02T12:00:00Z',
  isOwner: false,
  permissions: ['READ', 'WRITE'],
  latestCampaign: {
    __typename: 'CampaignSummary',
    campaignId: 'CAMPAIGN#camp-2',
    campaignName: 'Fall 2026 Popcorn',
    campaignYear: 2026,
    isActive: true,
  },
};

const SHARED_PROFILE_READ = {
  __typename: 'SellerProfile',
  profileId: 'PROFILE#prof-3',
  ownerAccountId: 'ACCOUNT#00000000-0000-4000-8000-000000000003',
  sellerName: 'Charlie Patel',
  unitType: 'Pack',
  unitNumber: 3149,
  createdAt: '2026-08-22T12:00:00Z',
  updatedAt: '2026-10-03T12:00:00Z',
  isOwner: false,
  permissions: ['READ'],
  latestCampaign: null,
};

const CAMPAIGN = {
  __typename: 'Campaign',
  campaignId: 'CAMPAIGN#camp-1',
  profileId: 'PROFILE#prof-1',
  campaignName: 'Fall 2026 Popcorn',
  campaignYear: 2026,
  startDate: '2026-09-01T00:00:00Z',
  endDate: '2026-11-30T00:00:00Z',
  catalogId: 'CATALOG#cat-1',
  unitType: 'Pack',
  unitNumber: 3149,
  city: 'Denver',
  state: 'CO',
  sharedCampaignCode: null,
  isActive: true,
  createdAt: '2026-09-01T12:00:00Z',
  updatedAt: '2026-10-10T12:00:00Z',
  totalOrders: 3,
  totalRevenue: 165,
  catalog: {
    __typename: 'Catalog',
    catalogId: 'CATALOG#cat-1',
    catalogName: '2026 Council Popcorn Catalog',
    products: PRODUCTS,
  },
};

const INACTIVE_CAMPAIGN = {
  ...CAMPAIGN,
  campaignId: 'CAMPAIGN#camp-old',
  campaignName: 'Fall 2025 Popcorn',
  campaignYear: 2025,
  startDate: '2025-09-01T00:00:00Z',
  endDate: '2025-11-30T00:00:00Z',
  isActive: false,
  totalOrders: 12,
  totalRevenue: 480,
};

const ORDERS = [
  {
    __typename: 'Order',
    orderId: 'ORDER#camp-1#ord-1',
    profileId: 'PROFILE#prof-1',
    campaignId: 'CAMPAIGN#camp-1',
    customerName: 'Morgan Ellis',
    customerPhone: '3035550101',
    customerAddress: {
      __typename: 'Address',
      street: '142 Pine St',
      city: 'Denver',
      state: 'CO',
      zipCode: '80202',
    },
    orderDate: '2026-10-12T16:30:00Z',
    paymentMethod: 'Cash',
    lineItems: [
      {
        __typename: 'LineItem',
        productId: 'PRODUCT#caramel',
        productName: 'Caramel Corn',
        quantity: 2,
        pricePerUnit: 30,
        subtotal: 60,
      },
    ],
    totalAmount: 60,
    notes: 'Leave on porch.',
    createdAt: '2026-10-12T16:30:00Z',
    updatedAt: '2026-10-12T16:30:00Z',
    status: 'CONFIRMED',
  },
  {
    __typename: 'Order',
    orderId: 'ORDER#camp-1#ord-2',
    profileId: 'PROFILE#prof-1',
    campaignId: 'CAMPAIGN#camp-1',
    customerName: 'Quinn Harper',
    customerPhone: '3035550144',
    customerAddress: {
      __typename: 'Address',
      street: '88 Oak Ave',
      city: 'Denver',
      state: 'CO',
      zipCode: '80203',
    },
    orderDate: '2026-10-14T18:00:00Z',
    paymentMethod: 'Venmo',
    lineItems: [
      {
        __typename: 'LineItem',
        productId: 'PRODUCT#butter',
        productName: 'Butter Popcorn',
        quantity: 2,
        pricePerUnit: 20,
        subtotal: 40,
      },
      {
        __typename: 'LineItem',
        productId: 'PRODUCT#chocolate',
        productName: 'Chocolate Drizzle',
        quantity: 1,
        pricePerUnit: 25,
        subtotal: 25,
      },
    ],
    totalAmount: 65,
    notes: null,
    createdAt: '2026-10-14T18:00:00Z',
    updatedAt: '2026-10-14T18:00:00Z',
    status: 'NEW',
  },
  {
    __typename: 'Order',
    orderId: 'ORDER#camp-1#ord-3',
    profileId: 'PROFILE#prof-1',
    campaignId: 'CAMPAIGN#camp-1',
    customerName: 'Sam Brooks',
    customerPhone: '3035550199',
    customerAddress: null,
    orderDate: '2026-10-15T11:15:00Z',
    paymentMethod: 'Check',
    lineItems: [
      {
        __typename: 'LineItem',
        productId: 'PRODUCT#butter',
        productName: 'Butter Popcorn',
        quantity: 2,
        pricePerUnit: 20,
        subtotal: 40,
      },
    ],
    totalAmount: 40,
    notes: 'Neighbor pickup.',
    createdAt: '2026-10-15T11:15:00Z',
    updatedAt: '2026-10-15T11:15:00Z',
    status: null,
  },
];

const PAYMENT_METHODS = [
  { __typename: 'PaymentMethod', name: 'Cash', qrCodeUrl: null },
  { __typename: 'PaymentMethod', name: 'Check', qrCodeUrl: null },
  { __typename: 'PaymentMethod', name: 'Venmo', qrCodeUrl: QR_CODE_DATA_URL },
  { __typename: 'PaymentMethod', name: 'Zelle', qrCodeUrl: null },
];

const SHARED_CAMPAIGN = {
  __typename: 'SharedCampaign',
  sharedCampaignCode: 'FALL2026',
  catalogId: 'CATALOG#cat-1',
  catalog: {
    __typename: 'Catalog',
    catalogId: 'CATALOG#cat-1',
    catalogName: '2026 Council Popcorn Catalog',
  },
  campaignName: 'Fall 2026 Popcorn',
  campaignYear: 2026,
  startDate: '2026-09-01T00:00:00Z',
  endDate: '2026-11-30T00:00:00Z',
  unitType: 'Pack',
  unitNumber: 3149,
  city: 'Denver',
  state: 'CO',
  createdBy: 'ACCOUNT#00000000-0000-4000-8000-000000000001',
  createdByName: 'Alex Rivera',
  creatorMessage: 'Join Pack 3149 for the Fall 2026 popcorn sale!',
  description: 'Pack-wide fall sale',
  isActive: true,
  createdAt: '2026-08-25T12:00:00Z',
};

const INVITES = [
  {
    __typename: 'ProfileInvite',
    inviteCode: 'SCOUTINV1234',
    profileId: 'PROFILE#prof-1',
    permissions: ['READ', 'WRITE'],
    expiresAt: '2026-10-29T14:00:00Z',
    createdAt: '2026-10-15T12:00:00Z',
    createdByAccountId: 'ACCOUNT#00000000-0000-4000-8000-000000000001',
  },
];

const SHARES = [
  {
    __typename: 'Share',
    shareId: 'SHARE#prof-1#acc-2',
    profileId: 'PROFILE#prof-1',
    targetAccountId: 'ACCOUNT#00000000-0000-4000-8000-000000000002',
    targetAccount: {
      __typename: 'Account',
      accountId: 'ACCOUNT#00000000-0000-4000-8000-000000000002',
      email: 'casey.helper@example.com',
      givenName: 'Casey',
      familyName: 'Morgan',
    },
    permissions: ['READ', 'WRITE'],
    createdAt: '2026-09-20T12:00:00Z',
    createdByAccountId: 'ACCOUNT#00000000-0000-4000-8000-000000000001',
  },
];

const ADMIN_USERS = [
  {
    __typename: 'AdminUser',
    accountId: 'ACCOUNT#acc-1',
    email: 'alex.scout@example.com',
    displayName: 'Alex Rivera',
    status: 'CONFIRMED',
    enabled: true,
    emailVerified: true,
    isAdmin: false,
    createdAt: '2026-08-01T12:00:00Z',
    lastModifiedAt: '2026-10-10T12:00:00Z',
  },
  {
    __typename: 'AdminUser',
    accountId: 'ACCOUNT#acc-2',
    email: 'casey.helper@example.com',
    displayName: 'Casey Morgan',
    status: 'CONFIRMED',
    enabled: true,
    emailVerified: true,
    isAdmin: false,
    createdAt: '2026-08-12T12:00:00Z',
    lastModifiedAt: '2026-10-11T12:00:00Z',
  },
];

function buildAccountData(role) {
  const user = USERS[role] || USERS.user;
  return {
    __typename: 'Account',
    accountId: `ACCOUNT#${user.sub}`,
    email: user.email,
    givenName: user.givenName,
    familyName: user.familyName,
    city: 'Denver',
    state: 'CO',
    unitType: 'Pack',
    unitNumber: 3149,
    preferences: JSON.stringify({ showReadOnlyProfiles: true }),
    createdAt: '2026-08-01T12:00:00Z',
    updatedAt: '2026-10-10T12:00:00Z',
  };
}

function buildPopulatedData(role) {
  return {
    GetMyAccount: { getMyAccount: buildAccountData(role) },
    ListMyProfiles: {
      listMyProfiles: {
        __typename: 'ProfileConnection',
        profiles: [OWN_PROFILE],
        nextToken: null,
      },
    },
    ListMyShares: { listMyShares: [SHARED_PROFILE_WRITE, SHARED_PROFILE_READ] },
    GetProfile: { getProfile: OWN_PROFILE },
    ListCampaignsByProfile: {
      listCampaignsByProfile: {
        __typename: 'CampaignConnection',
        campaigns: [CAMPAIGN, INACTIVE_CAMPAIGN],
        nextToken: null,
      },
    },
    GetCampaign: { getCampaign: CAMPAIGN },
    ListOrdersByCampaign: {
      listOrdersByCampaign: {
        __typename: 'OrderConnection',
        orders: ORDERS,
        nextToken: null,
      },
    },
    GetOrder: { getOrder: ORDERS[0] },
    ListManagedCatalogs: { listManagedCatalogs: [MANAGED_CATALOG] },
    ListMyCatalogs: { listMyCatalogs: [USER_CATALOG] },
    ListCatalogsInUse: { listCatalogsInUse: ['CATALOG#cat-1'] },
    GetCatalog: { getCatalog: MANAGED_CATALOG },
    ListInvitesByProfile: { listInvitesByProfile: INVITES },
    ListSharesByProfile: { listSharesByProfile: SHARES },
    ListMySharedCampaigns: { listMySharedCampaigns: [SHARED_CAMPAIGN] },
    GetSharedCampaign: { getSharedCampaign: SHARED_CAMPAIGN },
    GetMyPaymentMethods: { myPaymentMethods: PAYMENT_METHODS },
    GetPaymentMethodsForProfile: { paymentMethodsForProfile: PAYMENT_METHODS },
    GetCampaignPublicOrderSettings: {
      getCampaignPublicOrderSettings: {
        __typename: 'CampaignPublicOrderSettings',
        enabled: true,
        shareToken: 'tok-1',
        allowedPaymentMethods: ['Cash', 'Check', 'Venmo'],
        acknowledgedAt: '2026-10-01T12:00:00Z',
        ackVersion: 1,
        publicOrderCount: 4,
        campaignId: 'CAMPAIGN#camp-1',
        campaignName: 'Fall 2026 Popcorn',
        campaignState: 'CO',
      },
    },
    AdminListUsers: {
      adminListUsers: {
        __typename: 'AdminUserConnection',
        users: ADMIN_USERS,
        nextToken: null,
      },
    },
    AdminSearchUser: { adminSearchUser: ADMIN_USERS },
    AdminGetUserProfiles: { adminGetUserProfiles: [OWN_PROFILE] },
    AdminGetUserCatalogs: { adminGetUserCatalogs: [USER_CATALOG, MANAGED_CATALOG] },
    AdminGetUserCampaigns: { adminGetUserCampaigns: [CAMPAIGN] },
    AdminGetUserSharedCampaigns: { adminGetUserSharedCampaigns: [SHARED_CAMPAIGN] },
    AdminGetProfileShares: { adminGetProfileShares: SHARES },
    PublicGetOrderOffer: {
      publicGetOrderOffer: {
        __typename: 'PublicOrderOffer',
        sellerName: 'Avery Rivera',
        campaignId: 'camp-1',
        campaignName: 'Fall 2026 Popcorn',
        products: PRODUCTS,
        paymentMethods: [
          { __typename: 'PaymentMethod', name: 'Cash', qrCodeUrl: null },
          { __typename: 'PaymentMethod', name: 'Venmo', qrCodeUrl: QR_CODE_DATA_URL },
        ],
        remainingOrders: 496,
        isSoldOut: false,
      },
    },
    PublicGetOrderReceipt: {
      publicGetOrderReceipt: {
        __typename: 'PublicOrderReceipt',
        sellerName: 'Avery Rivera',
        orderId: 'ORDER#camp-1#ord-1',
        orderDate: '2026-10-12T16:30:00Z',
        lineItems: ORDERS[0].lineItems,
        totalAmount: 60,
        paymentMethodName: 'Cash',
        status: 'NEW',
        buyerFirstName: 'Morgan',
        buyerLastName: 'Ellis',
      },
    },
  };
}

function buildEmptyData(role) {
  return {
    ...buildPopulatedData(role),
    ListMyProfiles: {
      listMyProfiles: {
        __typename: 'ProfileConnection',
        profiles: [],
        nextToken: null,
      },
    },
    ListMyShares: { listMyShares: [] },
    ListCampaignsByProfile: {
      listCampaignsByProfile: {
        __typename: 'CampaignConnection',
        campaigns: [],
        nextToken: null,
      },
    },
    ListOrdersByCampaign: {
      listOrdersByCampaign: {
        __typename: 'OrderConnection',
        orders: [],
        nextToken: null,
      },
    },
    ListManagedCatalogs: { listManagedCatalogs: [] },
    ListMyCatalogs: { listMyCatalogs: [] },
    ListCatalogsInUse: { listCatalogsInUse: [] },
    GetCatalog: {
      getCatalog: {
        ...MANAGED_CATALOG,
        products: [],
      },
    },
    ListInvitesByProfile: { listInvitesByProfile: [] },
    ListSharesByProfile: { listSharesByProfile: [] },
    ListMySharedCampaigns: { listMySharedCampaigns: [] },
    GetMyPaymentMethods: { myPaymentMethods: [] },
    GetPaymentMethodsForProfile: { paymentMethodsForProfile: [] },
    AdminSearchUser: { adminSearchUser: [] },
    AdminGetUserProfiles: { adminGetUserProfiles: [] },
    AdminGetUserCatalogs: { adminGetUserCatalogs: [] },
    AdminGetUserCampaigns: { adminGetUserCampaigns: [] },
    AdminGetUserSharedCampaigns: { adminGetUserSharedCampaigns: [] },
    AdminGetProfileShares: { adminGetProfileShares: [] },
    PublicGetOrderOffer: {
      publicGetOrderOffer: {
        __typename: 'PublicOrderOffer',
        sellerName: 'Avery Rivera',
        campaignId: 'camp-1',
        campaignName: 'Fall 2026 Popcorn',
        products: [],
        paymentMethods: [],
        remainingOrders: 500,
        isSoldOut: false,
      },
    },
  };
}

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

const PAGE_ERROR_BOOTSTRAP_OPS = {
  // Keep GetProfile resolved on error so the campaign-list ErrorAlert renders instead of ProfileNotFoundState.
  'scouts-campaigns': new Set(['GetProfile']),
};

const FIXTURE_ERROR = {
  data: null,
  errors: [{ message: 'Failed to load fixture data', extensions: { code: 'INTERNAL_ERROR' } }],
};

const ALLOWED_PROTOCOLS = new Set(['data:', 'blob:', 'about:']);

function resolveAccountSettingsOverride(state, accountCallCount) {
  // Let AuthContext's initial GetMyAccount call resolve so ProtectedRoute mounts the page.
  if (accountCallCount <= 1) return null;
  if (state === 'loading') return { stall: true };
  if (state === 'error') return FIXTURE_ERROR;
  return null;
}

function resolveFaultState(operationName, state, routeSlug, populated) {
  if (PAGE_BOOTSTRAP_OPS[routeSlug]?.has(operationName)) {
    return { data: populated[operationName] };
  }
  if (state === 'error' && PAGE_ERROR_BOOTSTRAP_OPS[routeSlug]?.has(operationName)) {
    return { data: populated[operationName] };
  }
  return state === 'loading' ? { stall: true } : FIXTURE_ERROR;
}

function resolveOperationResponse(operationName, state, role, routeSlug, accountCallCount) {
  const populated = buildPopulatedData(role);
  if (operationName === 'GetMyAccount' && routeSlug === 'account-settings') {
    const override = resolveAccountSettingsOverride(state, accountCallCount);
    if (override) return override;
  }
  if (BOOTSTRAP_OPS.has(operationName)) {
    return { data: populated[operationName] };
  }
  if (state === 'loading' || state === 'error') {
    return resolveFaultState(operationName, state, routeSlug, populated);
  }
  if (state === 'empty') {
    const empty = buildEmptyData(role);
    return { data: empty[operationName] ?? populated[operationName] ?? {} };
  }
  return { data: populated[operationName] ?? {} };
}

function isS3Host(hostname) {
  return hostname.endsWith('.s3.amazonaws.com') || (hostname.includes('.s3.') && hostname.endsWith('.amazonaws.com'));
}

function isCognitoHost(hostname) {
  return hostname.startsWith('cognito-idp.') && hostname.endsWith('.amazonaws.com');
}

function createCognitoHandler(role) {
  return async (route) => {
    const target = route.request().headers()['x-amz-target'] || '';
    if (target.endsWith('.GetUser')) {
      await route.fulfill({
        status: 200,
        contentType: 'application/x-amz-json-1.1',
        body: JSON.stringify({
          Username: (USERS[role] || USERS.user).username,
          PreferredMfaSetting: 'SOFTWARE_TOKEN_MFA',
          UserMFASettingList: ['SOFTWARE_TOKEN_MFA'],
        }),
      });
      return;
    }
    if (target.endsWith('.ListWebAuthnCredentials')) {
      await route.fulfill({
        status: 200,
        contentType: 'application/x-amz-json-1.1',
        body: JSON.stringify({ Credentials: [] }),
      });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: 'application/x-amz-json-1.1',
      body: JSON.stringify({}),
    });
  };
}

function createGraphqlHandler({ state, role, routeSlug, stalledResolvers }) {
  let accountCallCount = 0;
  return async (route) => {
    const request = route.request();
    if (request.method() === 'OPTIONS') {
      await route.fulfill({ status: 204, body: '' });
      return;
    }
    let body;
    try {
      body = request.postDataJSON();
    } catch {
      await route.fulfill({
        status: 400,
        contentType: 'application/json',
        body: JSON.stringify({ errors: [{ message: 'Invalid JSON payload' }] }),
      });
      return;
    }

    const handleOne = async (op) => {
      const opName = op?.operationName || '';
      if (opName === 'GetMyAccount') accountCallCount += 1;
      const result = resolveOperationResponse(opName, state, role, routeSlug, accountCallCount);
      if (result.stall) {
        await new Promise((resolve) => {
          stalledResolvers.push(resolve);
        });
        return { aborted: true };
      }
      return {
        aborted: false,
        payload: result.errors
          ? { data: result.data ?? null, errors: result.errors }
          : { data: result.data },
      };
    };

    try {
      if (Array.isArray(body)) {
        const results = await Promise.all(body.map(handleOne));
        if (results.some((r) => r.aborted)) {
          await route.abort('aborted').catch(() => {});
          return;
        }
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify(results.map((r) => r.payload)),
        });
        return;
      }

      const result = await handleOne(body);
      if (result.aborted) {
        await route.abort('aborted').catch(() => {});
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(result.payload),
      });
    } catch {
      await route.abort('aborted').catch(() => {});
    }
  };
}

export async function installNetworkMocks(
  target,
  {
    state = 'populated',
    role = 'user',
    routeSlug = '',
    candidateOrigin = '',
    liveMode = false,
    allowedLiveOrigins = [],
    liveFaultPattern = null,
  } = {},
) {
  const stalledResolvers = [];
  const blockedRequests = [];
  const registeredRoutes = [];
  const allowedOrigins = new Set([candidateOrigin, ...allowedLiveOrigins].filter(Boolean));

  const addRoute = async (matcher, handler) => {
    registeredRoutes.push([matcher, handler]);
    await target.route(matcher, handler);
  };

  // Register catch-all first: Playwright evaluates routes in reverse registration order.
  await addRoute(
    (url) => !ALLOWED_PROTOCOLS.has(url.protocol),
    async (route, request) => {
      const parsed = new URL(request.url());
      const isAllowedLive =
        liveMode &&
        (LOOPBACK_FLOCI_ORIGINS.has(parsed.origin) ||
          isCognitoHost(parsed.hostname) ||
          isS3Host(parsed.hostname));
      if (allowedOrigins.has(parsed.origin) || isAllowedLive) {
        await route.continue();
        return;
      }
      blockedRequests.push(parsed.href);
      await route.abort('blockedbyclient');
    },
  );

  if (liveMode) {
    if (state === 'loading' || state === 'error') {
      let accountCallCount = 0;
      const nextAccountCallCount = () => {
        accountCallCount += 1;
        return accountCallCount;
      };
      await addRoute(
        (url) =>
          !ALLOWED_PROTOCOLS.has(url.protocol) &&
          (Boolean(liveFaultPattern) || url.pathname.startsWith('/api/') || url.pathname.endsWith('/graphql')),
        async (route, request) => {
          if (request.method() === 'OPTIONS') {
            await route.fallback();
            return;
          }
          const parsedUrl = new URL(request.url());
          const pathname = parsedUrl.pathname;
          const isGraphql = pathname.endsWith('/graphql');
          let body = null;
          let shouldFault;
          if (isGraphql) {
            try {
              body = request.postDataJSON();
            } catch {
              body = null;
            }
            shouldFault = shouldFaultGraphqlBody(body, {
              url: parsedUrl,
              pathname,
              routeSlug,
              state,
              liveFaultPattern,
              nextAccountCallCount,
            });
          } else {
            shouldFault = shouldFaultLiveRequest({
              url: parsedUrl,
              pathname,
              routeSlug,
              state,
              liveFaultPattern,
            });
          }
          if (!shouldFault) {
            await route.fallback();
            return;
          }
          if (state === 'loading') {
            await new Promise((resolve) => {
              stalledResolvers.push(resolve);
            });
            await route.abort('aborted').catch(() => {});
            return;
          }
          if (isGraphql) {
            const payload = Array.isArray(body) ? body.map(() => FIXTURE_ERROR) : FIXTURE_ERROR;
            await route.fulfill({
              status: 200,
              contentType: 'application/json',
              body: JSON.stringify(payload),
            });
            return;
          }
          await route.fulfill({
            status: 500,
            contentType: 'application/json',
            body: JSON.stringify({ error: 'Injected visual fixture failure' }),
          });
        },
      );
    }
  } else {
    await addRoute(
      (url) => isS3Host(url.hostname),
      async (route) => {
        await route.fulfill({
          status: 200,
          contentType: 'image/png',
          body: QR_CODE_PNG_BUFFER,
        });
      },
    );
    await addRoute((url) => isCognitoHost(url.hostname), createCognitoHandler(role));
    await addRoute(
      (url) => url.pathname.endsWith('/graphql'),
      createGraphqlHandler({ state, role, routeSlug, stalledResolvers }),
    );
  }

  const cleanup = async () => {
    while (stalledResolvers.length > 0) {
      const resolve = stalledResolvers.pop();
      resolve();
    }
    await Promise.all(registeredRoutes.map(([matcher, handler]) => target.unroute(matcher, handler).catch(() => {})));
  };

  return { cleanup, blockedRequests };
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
  { slug: 'payment-methods', path: '/payment-methods', auth: 'user', states: ['loading', 'empty', 'populated', 'error'] },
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
