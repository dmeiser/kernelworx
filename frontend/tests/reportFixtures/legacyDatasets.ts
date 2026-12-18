/**
 * The legacy reporting fixtures (delivery checklist §8.1, §8.2.1-3).
 *
 * A legacy-parity test needs both halves of the comparison in one place: the raw
 * records the browser loads, and the answer `getUnitReport` gives for those same
 * records today. The second half is written by hand from the resolver's rules —
 * which sellers appear, which orders hang under them, the sales-first ordering, the
 * totals, and the empty shapes — because it is the thing being replaced and must
 * not be derived from the code under test.
 *
 * Everything here is synthetic: `PROFILE#`, `CAMPAIGN#`, `ORDER#` identifiers, the
 * 555 telephone exchange, no real names, no live host.
 */

import type { LegacyCampaignRow, LegacyOrderRow, LegacyUnitScope } from '../../src/lib/legacyReportLoader';
import type { LegacyScoutRecord } from '../../src/lib/legacyScoutDiscovery';

/** The unit and season the fixture report covers. */
export const legacyScope: LegacyUnitScope = {
  unitType: 'Pack',
  unitNumber: 42,
  city: 'Springfield',
  state: 'IL',
  campaignName: 'Popcorn Sale',
  campaignYear: 2025,
  catalogId: 'CATALOG#popcorn-2025',
};

/** A second unit, reachable only through an inactive campaign, for the scope picker. */
export const inactiveOnlyScope: LegacyUnitScope = {
  unitType: 'Troop',
  unitNumber: 7,
  city: 'Peoria',
  state: 'IL',
  campaignName: 'Fall',
  campaignYear: 2024,
  catalogId: 'CATALOG#fall-2024',
};

/** The caller's own profiles, as `listMyProfiles` answers them (no unit fields at all). */
export const legacyProfileRows: LegacyScoutRecord[] = [
  {
    profileId: 'PROFILE#ada',
    ownerAccountId: 'ACCOUNT#caller',
    sellerName: 'Ada Owned',
    isOwner: true,
    permissions: ['READ', 'WRITE'],
  },
  {
    profileId: 'PROFILE#dana',
    ownerAccountId: 'ACCOUNT#caller',
    sellerName: 'Dana Owned',
    isOwner: true,
    permissions: ['READ', 'WRITE'],
  },
];

/** The shares, as `listMyShares` answers them. Dana appears here too: the duplicate-share case. */
export const legacyShareRows: LegacyScoutRecord[] = [
  {
    profileId: 'PROFILE#beth',
    ownerAccountId: 'ACCOUNT#other',
    sellerName: 'Beth Reader',
    unitType: 'Pack',
    unitNumber: 42,
    isOwner: false,
    permissions: ['READ'],
  },
  {
    profileId: 'PROFILE#cai',
    ownerAccountId: 'ACCOUNT#other',
    sellerName: 'Cai Writer',
    unitType: 'Pack',
    unitNumber: 42,
    isOwner: false,
    permissions: ['WRITE'],
  },
  {
    profileId: 'PROFILE#dana',
    ownerAccountId: 'ACCOUNT#caller',
    sellerName: 'Dana Owned',
    unitType: 'Pack',
    unitNumber: 42,
    isOwner: true,
    permissions: ['READ', 'WRITE'],
  },
  {
    profileId: 'PROFILE#erin',
    ownerAccountId: 'ACCOUNT#other',
    sellerName: 'Erin Inactive',
    unitType: 'Pack',
    unitNumber: 42,
    isOwner: false,
    permissions: ['READ'],
  },
];

/** Builds a campaign row of the fixture unit. */
function campaign(
  campaignId: string,
  overrides: Partial<LegacyCampaignRow> & { profileId: string },
): LegacyCampaignRow {
  return {
    campaignId,
    campaignName: 'Popcorn Sale',
    campaignYear: 2025,
    catalogId: 'CATALOG#popcorn-2025',
    unitType: 'Pack',
    unitNumber: 42,
    city: 'Springfield',
    state: 'IL',
    isActive: true,
    ...overrides,
  };
}

/** Every campaign the fixture's scouts have, keyed by profile. */
export const legacyCampaignsByProfile: Record<string, LegacyCampaignRow[]> = {
  'PROFILE#ada': [
    campaign('CAMPAIGN#ada-fall', { campaignId: 'CAMPAIGN#ada-fall', profileId: 'PROFILE#ada' }),
    // A different season of the same unit: a row the load must read and the scope must drop.
    campaign('CAMPAIGN#ada-spring', {
      campaignId: 'CAMPAIGN#ada-spring',
      profileId: 'PROFILE#ada',
      campaignName: 'Spring Sale',
      campaignYear: 2026,
    }),
    // No unit fields at all: no `unitCampaignKey`, so no unit report can contain it.
    campaign('CAMPAIGN#ada-nounit', {
      campaignId: 'CAMPAIGN#ada-nounit',
      profileId: 'PROFILE#ada',
      unitType: null,
      unitNumber: null,
      city: null,
      state: null,
    }),
  ],
  'PROFILE#beth': [campaign('CAMPAIGN#beth-fall', { campaignId: 'CAMPAIGN#beth-fall', profileId: 'PROFILE#beth' })],
  'PROFILE#cai': [campaign('CAMPAIGN#cai-fall', { campaignId: 'CAMPAIGN#cai-fall', profileId: 'PROFILE#cai' })],
  'PROFILE#dana': [campaign('CAMPAIGN#dana-fall', { campaignId: 'CAMPAIGN#dana-fall', profileId: 'PROFILE#dana' })],
  'PROFILE#erin': [
    campaign('CAMPAIGN#erin-fall', { campaignId: 'CAMPAIGN#erin-fall', profileId: 'PROFILE#erin', isActive: false }),
    campaign('CAMPAIGN#erin-troop-fall', {
      campaignId: 'CAMPAIGN#erin-troop-fall',
      profileId: 'PROFILE#erin',
      unitType: 'Troop',
      unitNumber: 7,
      city: 'Peoria',
      state: 'IL',
      campaignName: 'Fall',
      campaignYear: 2024,
      catalogId: 'CATALOG#fall-2024',
      isActive: false,
    }),
  ],
};

/** The campaigns of a scout the caller cannot read at all — cross-tenant and revoked access. */
export const legacyUnauthorizedCampaigns: Record<string, LegacyCampaignRow[]> = {
  // A share that was revoked: the scout is gone from `listMyShares`, so these rows are never read.
  'PROFILE#faye': [campaign('CAMPAIGN#faye-fall', { campaignId: 'CAMPAIGN#faye-fall', profileId: 'PROFILE#faye' })],
};

/** The campaign of another tenant's unit, which the caller's reads never answer. */
export const legacyCrossTenantCampaign: LegacyCampaignRow = campaign('CAMPAIGN#other-unit', {
  campaignId: 'CAMPAIGN#other-unit',
  profileId: 'PROFILE#ada',
  unitNumber: 999,
  catalogId: 'CATALOG#other-tenant',
});

/**
 * A campaign of the same unit and season on a different catalog. The unit key
 * matches; the catalog does not, which is the resolver's `catalogId` filter and
 * the reason two packs sharing a number, city, and season cannot report each
 * other's sales.
 */
export const legacyOtherCatalogCampaign: LegacyCampaignRow = campaign('CAMPAIGN#other-catalog', {
  campaignId: 'CAMPAIGN#other-catalog',
  profileId: 'PROFILE#ada',
  catalogId: 'CATALOG#other-tenant',
});

/** Builds an order line of the fixture catalog. */
function line(productName: string, quantity: number, pricePerUnit: number) {
  return {
    productId: `PRODUCT#${productName.toLowerCase().replace(/[^a-z0-9]+/g, '-')}`,
    productName,
    quantity,
    pricePerUnit,
    subtotal: Number((quantity * pricePerUnit).toFixed(2)),
  };
}

/** Builds an order row of the fixture campaign. */
function order(orderId: string, profileId: string, campaignId: string, customerName: string, lines: ReturnType<typeof line>[]): LegacyOrderRow {
  const totalAmount = Number(lines.reduce((sum, item) => sum + item.subtotal, 0).toFixed(2));
  return {
    orderId,
    profileId,
    campaignId,
    customerName,
    customerPhone: '555-0100',
    customerAddress: { street: '1 Main St', city: 'Springfield', state: 'IL', zipCode: '62701' },
    orderDate: '2025-09-04T10:00:00Z',
    paymentMethod: 'CASH',
    notes: null,
    status: 'NEW',
    totalAmount,
    lineItems: lines,
  };
}

/** Every order the fixture loads, keyed by campaign, in page-sized groups. */
export const legacyOrdersByCampaign: Record<string, LegacyOrderRow[][]> = {
  'CAMPAIGN#ada-fall': [
    [
      order('ORDER#ada-1', 'PROFILE#ada', 'CAMPAIGN#ada-fall', 'Nina Park', [
        line('Kettle Corn', 2, 12.0),
        line('Caramel', 1, 18.0),
      ]),
    ],
    [
      order('ORDER#ada-2', 'PROFILE#ada', 'CAMPAIGN#ada-fall', 'Omar Ruiz', [line('Sampler Mix', 2, 12.0)]),
    ],
  ],
  'CAMPAIGN#ada-spring': [[order('ORDER#ada-spring-1', 'PROFILE#ada', 'CAMPAIGN#ada-spring', 'Ivy West', [line('Kettle Corn', 9, 11.0)])]],
  'CAMPAIGN#beth-fall': [[order('ORDER#beth-1', 'PROFILE#beth', 'CAMPAIGN#beth-fall', 'Pia Shaw', [line('Kettle Corn', 3, 12.0)])]],
  'CAMPAIGN#cai-fall': [[order('ORDER#cai-1', 'PROFILE#cai', 'CAMPAIGN#cai-fall', 'Rae Cole', [line('Café Caramel', 1, 18.0)])]],
  'CAMPAIGN#dana-fall': [[order('ORDER#dana-1', 'PROFILE#dana', 'CAMPAIGN#dana-fall', 'Tom Reed', [line('Kettle Corn', 1, 12.0)])]],
  'CAMPAIGN#erin-fall': [[order('ORDER#erin-1', 'PROFILE#erin', 'CAMPAIGN#erin-fall', 'Uma Vale', [line('Sampler Mix', 1, 5.0)])]],
  'CAMPAIGN#erin-troop-fall': [],
  'CAMPAIGN#ada-nounit': [],
};

/** The orders of the unauthorized scout, which no authorized path ever reads. */
export const legacyUnauthorizedOrders: LegacyOrderRow[][] = [
  [order('ORDER#faye-1', 'PROFILE#faye', 'CAMPAIGN#faye-fall', 'Zed Holt', [line('Caramel', 4, 18.0)])],
];

/**
 * What `getUnitReport` answers for this fixture today, written from the resolver's
 * rules: sellers by sales first, each seller's orders under it, dollars, and an
 * `orders` array in the Campaign/Order read order. Erin's inactive campaign is in
 * the answer because the resolver queries the `unitCampaignKey` index and applies
 * no `isActive` filter.
 */
export interface LegacyAnswerOrder {
  orderId: string;
  customerName: string;
  orderDate: string;
  totalAmount: number;
  lineItems: { productId: string; productName: string; quantity: number; pricePerUnit: number; subtotal: number }[];
}

export interface LegacyAnswerSeller {
  profileId: string;
  sellerName: string;
  totalSales: number;
  orderCount: number;
  orders: LegacyAnswerOrder[];
}

export interface LegacyAnswer {
  unitType: string;
  unitNumber: number;
  campaignName: string;
  campaignYear: number;
  sellers: LegacyAnswerSeller[];
  totalSales: number;
  totalOrders: number;
}

/** The fixture report's dollar answer, in the endpoint's field order and ordering. */
export const legacyAnswer: LegacyAnswer = {
  unitType: 'Pack',
  unitNumber: 42,
  campaignName: 'Popcorn Sale',
  campaignYear: 2025,
  sellers: [
    {
      profileId: 'PROFILE#ada',
      sellerName: 'Ada Owned',
      totalSales: 66.0,
      orderCount: 2,
      orders: [
        {
          orderId: 'ORDER#ada-1',
          customerName: 'Nina Park',
          orderDate: '2025-09-04T10:00:00Z',
          totalAmount: 42.0,
          lineItems: [
            { productId: 'PRODUCT#kettle-corn', productName: 'Kettle Corn', quantity: 2, pricePerUnit: 12.0, subtotal: 24.0 },
            { productId: 'PRODUCT#caramel', productName: 'Caramel', quantity: 1, pricePerUnit: 18.0, subtotal: 18.0 },
          ],
        },
        {
          orderId: 'ORDER#ada-2',
          customerName: 'Omar Ruiz',
          orderDate: '2025-09-04T10:00:00Z',
          totalAmount: 24.0,
          lineItems: [
            { productId: 'PRODUCT#sampler-mix', productName: 'Sampler Mix', quantity: 2, pricePerUnit: 12.0, subtotal: 24.0 },
          ],
        },
      ],
    },
    {
      profileId: 'PROFILE#beth',
      sellerName: 'Beth Reader',
      totalSales: 36.0,
      orderCount: 1,
      orders: [
        {
          orderId: 'ORDER#beth-1',
          customerName: 'Pia Shaw',
          orderDate: '2025-09-04T10:00:00Z',
          totalAmount: 36.0,
          lineItems: [
            { productId: 'PRODUCT#kettle-corn', productName: 'Kettle Corn', quantity: 3, pricePerUnit: 12.0, subtotal: 36.0 },
          ],
        },
      ],
    },
    {
      profileId: 'PROFILE#cai',
      sellerName: 'Cai Writer',
      totalSales: 18.0,
      orderCount: 1,
      orders: [
        {
          orderId: 'ORDER#cai-1',
          customerName: 'Rae Cole',
          orderDate: '2025-09-04T10:00:00Z',
          totalAmount: 18.0,
          lineItems: [
            { productId: 'PRODUCT#caf-caramel', productName: 'Café Caramel', quantity: 1, pricePerUnit: 18.0, subtotal: 18.0 },
          ],
        },
      ],
    },
    {
      profileId: 'PROFILE#dana',
      sellerName: 'Dana Owned',
      totalSales: 12.0,
      orderCount: 1,
      orders: [
        {
          orderId: 'ORDER#dana-1',
          customerName: 'Tom Reed',
          orderDate: '2025-09-04T10:00:00Z',
          totalAmount: 12.0,
          lineItems: [
            { productId: 'PRODUCT#kettle-corn', productName: 'Kettle Corn', quantity: 1, pricePerUnit: 12.0, subtotal: 12.0 },
          ],
        },
      ],
    },
    {
      profileId: 'PROFILE#erin',
      sellerName: 'Erin Inactive',
      totalSales: 5.0,
      orderCount: 1,
      orders: [
        {
          orderId: 'ORDER#erin-1',
          customerName: 'Uma Vale',
          orderDate: '2025-09-04T10:00:00Z',
          totalAmount: 5.0,
          lineItems: [
            { productId: 'PRODUCT#sampler-mix', productName: 'Sampler Mix', quantity: 1, pricePerUnit: 5.0, subtotal: 5.0 },
          ],
        },
      ],
    },
  ],
  totalSales: 137.0,
  totalOrders: 6,
};

/** The empty answer of the same shape: no sellers, zero totals, scope metadata kept. */
export const legacyEmptyAnswer: LegacyAnswer = {
  unitType: 'Pack',
  unitNumber: 42,
  campaignName: 'Popcorn Sale',
  campaignYear: 2025,
  sellers: [],
  totalSales: 0,
  totalOrders: 0,
};

/**
 * One scout holding two campaigns that are both *in scope* for one unit.
 *
 * Ada already has two campaigns of Pack 42 / Springfield / IL, but hers differ by
 * season, and the scope filter keeps only one of them — so nothing in the existing
 * fixture shows how the Order Details rows lay out across campaigns of the unit the
 * report is about. The base table read answers a profile's campaigns ordered by
 * `campaignId`, which is the only order the browser report can promise, and these
 * two rows are the pair that pins it.
 */
export const legacyMultiCampaignScout: LegacyScoutRecord = {
  profileId: 'PROFILE#multi',
  ownerAccountId: 'ACCOUNT#caller',
  sellerName: 'Mia Multi',
  isOwner: true,
  permissions: ['READ', 'WRITE'],
};

export const legacyMultiCampaigns: Record<string, LegacyCampaignRow[]> = {
  'PROFILE#multi': [
    campaign('CAMPAIGN#multi-a', { campaignId: 'CAMPAIGN#multi-a', profileId: 'PROFILE#multi' }),
    campaign('CAMPAIGN#multi-b', { campaignId: 'CAMPAIGN#multi-b', profileId: 'PROFILE#multi' }),
  ],
};

export const legacyMultiCampaignOrders: Record<string, LegacyOrderRow[][]> = {
  'CAMPAIGN#multi-a': [
    [order('ORDER#multi-a-1', 'PROFILE#multi', 'CAMPAIGN#multi-a', 'Ada First', [line('Kettle Corn', 2, 12)])],
  ],
  'CAMPAIGN#multi-b': [
    [order('ORDER#multi-b-1', 'PROFILE#multi', 'CAMPAIGN#multi-b', 'Bea Second', [line('Caramel', 1, 12)])],
  ],
};

/**
 * A profile whose `sellerName` is the empty string.
 *
 * The schema types the name non-null (`SellerProfile.sellerName: String!`, and the
 * share loader skips a profile without one), so a read can answer `''` but never
 * null. The legacy endpoint keeps an empty name as empty
 * (`profile.get("sellerName", "Unknown")` defaults only an *absent* attribute), and
 * that is the parity case this row exists for: an empty name has to reach the report
 * row as an empty name.
 */
export const legacyEmptyNameProfileRows: LegacyScoutRecord[] = [
  {
    profileId: 'PROFILE#blank-name',
    ownerAccountId: 'ACCOUNT#caller',
    sellerName: '',
    isOwner: true,
    permissions: ['READ', 'WRITE'],
  },
];
