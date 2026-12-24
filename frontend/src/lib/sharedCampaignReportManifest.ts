/**
 * The legacy report parity manifest (delivery checklist §8.2.5).
 *
 * A legacy report is judged by the file and screen a volunteer already has. This
 * manifest is the written-down contract for all five surfaces the migration has to
 * match — Unit Summary, Seller Report, Order Details, campaign CSV, and campaign
 * XLSX — and the constants the writers themselves read. A test compares each
 * surface's actual output against these entries, so changing a header, a sheet
 * name, a zero convention, or a sort rule is one deliberate edit with a test that
 * names what moved.
 *
 * What is deliberately *not* frozen here is the set of product columns: that is
 * data, not contract. Every table orders product columns by name and takes its
 * rows in the order the rules below name.
 */

/** How each surface with per-surface zero cells writes a quantity of zero. */
export const SHARED_CAMPAIGN_ZERO_CELLS = {
  orderWorkbook: '',
  orderScreen: '-',
  campaignWorkbook: '',
  campaignScreen: '-',
} as const;

/** What the campaign screen prints when an order has no phone number. */
export const SHARED_CAMPAIGN_SCREEN_EMPTY_PHONE = '—';

/** The Seller Report's contract: one row per seller, highest sales first; unsold products print 0 on both surfaces. */
export const SHARED_CAMPAIGN_SELLER_REPORT_MANIFEST = {
  surface: 'seller-report',
  workbookFirstColumn: 'Scout Name',
  screenFirstColumn: 'Scout',
  trailingColumns: ['Total Items', 'Total Sales'],
  sheetName: 'Seller Report',
  fileSuffix: 'Seller_Report',
  currency: 'dollars-at-row-boundary',
  sellerOrder: 'sales-descending-then-profile-id',
  productOrder: 'sorted-product-names',
  emptyState: 'header-plus-zero-totals-row',
} as const;

/** The Order Details report's contract: one row per visible order, plus a totals row. */
export const SHARED_CAMPAIGN_ORDER_DETAILS_MANIFEST = {
  surface: 'order-details',
  leadingColumns: ['Scout', 'Customer'],
  trailingColumns: ['Total'],
  sheetName: 'Order Details',
  fileSuffix: 'Order_Details',
  workbookZeroQuantity: SHARED_CAMPAIGN_ZERO_CELLS.orderWorkbook,
  screenZeroQuantity: SHARED_CAMPAIGN_ZERO_CELLS.orderScreen,
  filters: ['profileId', 'productName'],
  sellerOrder: 'sales-descending-then-profile-id',
  orderOrder: 'order-read-order',
  footerRule: 'sum-visible-rows',
  productOrder: 'sorted-product-names',
  emptyState: 'no-order-rows-zero-totals-row',
} as const;

/** The Unit Summary's contract: the five stat tiles and the top-sellers table. */
export const SHARED_CAMPAIGN_UNIT_SUMMARY_MANIFEST = {
  surface: 'unit-summary',
  tiles: ['Total Sellers', 'Total Orders', 'Total Items', 'Total Sales', 'Avg per Seller'],
  topSellerColumns: ['Rank', 'Seller', 'Items', 'Sales', '% of Total'],
  topSellerCount: 5,
  sellerOrder: 'sales-descending-then-profile-id',
  currency: 'cents-to-dollars-then-formatCurrency',
  shareRule: 'seller-sales-over-total-to-one-decimal-or-0.0',
  emptyState: 'scope-metadata-with-zero-sellers-orders-sales',
} as const;

/** The campaign CSV and workbook contract: the columns ReportsPage has always written. */
export const SHARED_CAMPAIGN_EXPORT_MANIFEST = {
  surface: 'campaign-csv-xlsx',
  leadingColumns: ['Name', 'Phone', 'Address'],
  trailingColumns: ['Total'],
  sheetName: 'Orders',
  filePrefix: 'campaign-',
  workbookZeroQuantity: SHARED_CAMPAIGN_ZERO_CELLS.campaignWorkbook,
  screenZeroQuantity: SHARED_CAMPAIGN_ZERO_CELLS.campaignScreen,
  screenEmptyPhone: SHARED_CAMPAIGN_SCREEN_EMPTY_PHONE,
  phoneRule: 'ten-or-eleven-digits-to-US-format-else-raw',
  addressRule: 'street-comma-city-state-zip-single-line',
  currency: 'dollars-number-in-file-formatCurrency-on-screen',
  everyCsvCellQuoted: true,
  csvRowSeparator: '\n',
  orderOrder: 'order-read-order',
  productOrder: 'sorted-product-names',
  emptyState: 'empty-message-and-no-download-buttons',
} as const;

/** Every legacy surface this wave migrates, keyed by its manifest entry. */
export const SHARED_CAMPAIGN_REPORT_MANIFEST = {
  'unit-summary': SHARED_CAMPAIGN_UNIT_SUMMARY_MANIFEST,
  'seller-report': SHARED_CAMPAIGN_SELLER_REPORT_MANIFEST,
  'order-details': SHARED_CAMPAIGN_ORDER_DETAILS_MANIFEST,
  'campaign-csv-xlsx': SHARED_CAMPAIGN_EXPORT_MANIFEST,
} as const;

/** Build the legacy download name for a unit summary, exactly as the page built it. */
export function sharedCampaignSummaryFileName(
  summary: { unitType: string; unitNumber: number; campaignName: string; campaignYear: number },
  suffix: string,
): string {
  return `${summary.unitType}_${summary.unitNumber}_${summary.campaignName}_${summary.campaignYear}_${suffix}.xlsx`;
}
