/**
 * The campaign Orders-report fixture (delivery checklist §8.2.4, §8.2.5).
 *
 * `ReportsPage` answers one campaign's orders as a screen table, a CSV, and a
 * workbook. The parity question there is not arithmetic — it is every formatting
 * and layout rule the shipped page and writer already have, including the ones that
 * look accidental: what an absent phone looks like in each surface, which cells a
 * zero quantity leaves, how a name that starts with `=` reaches a spreadsheet, and
 * what the columns are when a product appears on only one order.
 *
 * So the rows carry the cases, one per rule, and the recorded legacy answer beside
 * them (in `legacyCampaignExports`) is what the shipped writer actually produced for
 * them — captured by running
 * the shipped writer, never hand-written. Everything here is synthetic: `CAMPAIGN#`,
 * `ORDER#`, `PROFILE#` identifiers and the 555 exchange.
 */

import type { SharedCampaignOrderRow } from '../../src/lib/sharedCampaignReportLoader';

/** The campaign these orders belong to, and the id the URL carries for it. */
export const reportsCampaignId = 'CAMPAIGN#reports-demo';

/** The same campaign id without its prefix, which is how the URL carries it. */
export const reportsCampaignUrlId = reportsCampaignId.replace('CAMPAIGN#', '');

/**
 * The campaign's orders, in the page-sized groups `listOrdersByCampaign` answers.
 *
 * Two pages on purpose: the shipped page read one page and stopped, so a fixture
 * that fits a single page cannot show the migration fixed anything.
 */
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
      // A name that is a spreadsheet formula trigger, and no phone and no address at
      // all: the file writes both as empty cells, the screen writes a dash for the
      // phone and one for the address.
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

/** Every order of the fixture campaign, in read order. */
export const reportsOrders: SharedCampaignOrderRow[] = reportsOrdersByPage.flat();
