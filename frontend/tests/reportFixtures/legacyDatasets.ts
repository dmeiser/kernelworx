
import type { SharedCampaignRow, SharedCampaignOrderRow, SharedCampaignUnitScope } from '../../src/lib/sharedCampaignReportLoader';
import type { SharedCampaignScoutRecord } from '../../src/lib/sharedCampaignScoutDiscovery';

export const legacyScope: SharedCampaignUnitScope = {
  unitType: 'Pack',
  unitNumber: 42,
  city: 'Springfield',
  state: 'IL',
  campaignName: 'Popcorn Sale',
  campaignYear: 2025,
  catalogId: 'CATALOG#popcorn-2025',
};

export const inactiveOnlyScope: SharedCampaignUnitScope = {
  unitType: 'Troop',
  unitNumber: 7,
  city: 'Peoria',
  state: 'IL',
  campaignName: 'Fall',
  campaignYear: 2024,
  catalogId: 'CATALOG#fall-2024',
};

export const legacyProfileRows: SharedCampaignScoutRecord[] = [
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

export const legacyShareRows: SharedCampaignScoutRecord[] = [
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

function campaign(
  campaignId: string,
  overrides: Partial<SharedCampaignRow> & { profileId: string },
): SharedCampaignRow {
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

export const legacyCampaignsByProfile: Record<string, SharedCampaignRow[]> = {
  'PROFILE#ada': [
    campaign('CAMPAIGN#ada-fall', { campaignId: 'CAMPAIGN#ada-fall', profileId: 'PROFILE#ada' }),
    campaign('CAMPAIGN#ada-spring', {
      campaignId: 'CAMPAIGN#ada-spring',
      profileId: 'PROFILE#ada',
      campaignName: 'Spring Sale',
      campaignYear: 2026,
    }),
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

export const legacyUnauthorizedCampaigns: Record<string, SharedCampaignRow[]> = {
  'PROFILE#faye': [campaign('CAMPAIGN#faye-fall', { campaignId: 'CAMPAIGN#faye-fall', profileId: 'PROFILE#faye' })],
};

export const legacyCrossTenantCampaign: SharedCampaignRow = campaign('CAMPAIGN#other-unit', {
  campaignId: 'CAMPAIGN#other-unit',
  profileId: 'PROFILE#ada',
  unitNumber: 999,
  catalogId: 'CATALOG#other-tenant',
});

export const legacyOtherCatalogCampaign: SharedCampaignRow = campaign('CAMPAIGN#other-catalog', {
  campaignId: 'CAMPAIGN#other-catalog',
  profileId: 'PROFILE#ada',
  catalogId: 'CATALOG#other-tenant',
});

function line(productName: string, quantity: number, pricePerUnit: number) {
  return {
    productId: `PRODUCT#${productName.toLowerCase().replace(/[^a-z0-9]+/g, '-')}`,
    productName,
    quantity,
    pricePerUnit,
    subtotal: Number((quantity * pricePerUnit).toFixed(2)),
  };
}

function order(orderId: string, profileId: string, campaignId: string, customerName: string, lines: ReturnType<typeof line>[]): SharedCampaignOrderRow {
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

export const legacyOrdersByCampaign: Record<string, SharedCampaignOrderRow[][]> = {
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

export const legacyUnauthorizedOrders: SharedCampaignOrderRow[][] = [
  [order('ORDER#faye-1', 'PROFILE#faye', 'CAMPAIGN#faye-fall', 'Zed Holt', [line('Caramel', 4, 18.0)])],
];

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

export const legacyEmptyAnswer: LegacyAnswer = {
  unitType: 'Pack',
  unitNumber: 42,
  campaignName: 'Popcorn Sale',
  campaignYear: 2025,
  sellers: [],
  totalSales: 0,
  totalOrders: 0,
};

export const legacyMultiCampaignScout: SharedCampaignScoutRecord = {
  profileId: 'PROFILE#multi',
  ownerAccountId: 'ACCOUNT#caller',
  sellerName: 'Mia Multi',
  isOwner: true,
  permissions: ['READ', 'WRITE'],
};

export const legacyMultiCampaigns: Record<string, SharedCampaignRow[]> = {
  'PROFILE#multi': [
    campaign('CAMPAIGN#multi-a', { campaignId: 'CAMPAIGN#multi-a', profileId: 'PROFILE#multi' }),
    campaign('CAMPAIGN#multi-b', { campaignId: 'CAMPAIGN#multi-b', profileId: 'PROFILE#multi' }),
  ],
};

export const legacyMultiCampaignOrders: Record<string, SharedCampaignOrderRow[][]> = {
  'CAMPAIGN#multi-a': [
    [order('ORDER#multi-a-1', 'PROFILE#multi', 'CAMPAIGN#multi-a', 'Ada First', [line('Kettle Corn', 2, 12)])],
  ],
  'CAMPAIGN#multi-b': [
    [order('ORDER#multi-b-1', 'PROFILE#multi', 'CAMPAIGN#multi-b', 'Bea Second', [line('Caramel', 1, 12)])],
  ],
};

export const legacyEmptyNameProfileRows: SharedCampaignScoutRecord[] = [
  {
    profileId: 'PROFILE#blank-name',
    ownerAccountId: 'ACCOUNT#caller',
    sellerName: '',
    isOwner: true,
    permissions: ['READ', 'WRITE'],
  },
];
