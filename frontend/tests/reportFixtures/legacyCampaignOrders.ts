import type { SharedCampaignOrderRow } from '../../src/lib/sharedCampaignReportLoader';

export const reportsCampaignId = 'CAMPAIGN#reports-demo';

export const reportsCampaignUrlId = reportsCampaignId.replace('CAMPAIGN#', '');

export const reportsOrdersByPage: SharedCampaignOrderRow[][] = [
  [
    {
      orderId: 'ORDER#reports-1',
      profileId: 'PROFILE#reports-scout',
      campaignId: reportsCampaignId,
      customerName: 'Nina Park',
      customerPhone: '555-0100',
      customerAddress: { street: '1 Main St', city: 'Springfield', state: 'IL', zipCode: '62701' },
      orderDate: '2025-09-04T10:00:00Z',
      paymentMethod: 'CASH',
      notes: null,
      status: 'NEW',
      totalAmount: 42.34,
      lineItems: [
        { productId: 'PRODUCT#kettle-corn', productName: 'Kettle Corn', quantity: 2, pricePerUnit: 12.0, subtotal: 24.0 },
        { productId: 'PRODUCT#cafe-caramel', productName: 'Café Caramel', quantity: 1, pricePerUnit: 18.34, subtotal: 18.34 },
      ],
    },
    {
      orderId: 'ORDER#reports-2',
      profileId: 'PROFILE#reports-scout',
      campaignId: reportsCampaignId,
      customerName: '=HYPERLINK("http://evil.example","Omar")',
      customerPhone: null,
      customerAddress: null,
      orderDate: '2025-09-05T11:30:00Z',
      paymentMethod: 'CARD',
      notes: null,
      status: 'NEW',
      totalAmount: 11.0,
      lineItems: [{ productId: 'PRODUCT#sampler-mix', productName: 'Sampler Mix', quantity: 1, pricePerUnit: 11.0, subtotal: 11.0 }],
    },
  ],
  [
    {
      orderId: 'ORDER#reports-3',
      profileId: 'PROFILE#reports-scout',
      campaignId: reportsCampaignId,
      customerName: 'Ivy West',
      // Eleven digits with a country code, which the file reprints from the last ten.
      customerPhone: '12025550143',
      // An address with only a city: the file prints the city alone, the screen
      // prints no street line at all.
      customerAddress: { street: null, city: 'Springfield', state: null, zipCode: null },
      orderDate: '2025-09-06T09:15:00Z',
      paymentMethod: 'CASH',
      notes: null,
      status: 'NEW',
      totalAmount: 36.0,
      lineItems: [
        { productId: 'PRODUCT#kettle-corn', productName: 'Kettle Corn', quantity: 3, pricePerUnit: 12.0, subtotal: 36.0 },
        // A line nobody sold anything of: the file leaves that column empty for this
        // row and totals it as a number.
        { productId: 'PRODUCT#butter-corn', productName: 'Butter Corn', quantity: 0, pricePerUnit: 12.0, subtotal: 0 },
      ],
    },
    {
      orderId: 'ORDER#reports-4',
      profileId: 'PROFILE#reports-scout',
      campaignId: reportsCampaignId,
      // An `@`-prefixed name: a formula trigger Excel also evaluates, so the file
      // neutralizes it to text while the screen prints it as read.
      customerName: '@SUM(A:A)',
      customerPhone: '555-0100',
      customerAddress: { street: null, city: null, state: null, zipCode: null },
      orderDate: '2025-09-07T14:45:00Z',
      paymentMethod: 'CASH',
      notes: null,
      status: 'NEW',
      totalAmount: 0,
      lineItems: [{ productId: 'PRODUCT#butter-corn', productName: 'Butter Corn', quantity: 0, pricePerUnit: 12.0, subtotal: 0 }],
    },
  ],
];

export const reportsOrders: SharedCampaignOrderRow[] = reportsOrdersByPage.flat();
