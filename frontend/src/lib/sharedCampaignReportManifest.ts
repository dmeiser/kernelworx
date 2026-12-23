export const SHARED_CAMPAIGN_ZERO_CELLS = {
  orderWorkbook: '',
  orderScreen: '-',
  campaignWorkbook: '',
  campaignScreen: '-',
} as const;

export const SHARED_CAMPAIGN_SCREEN_EMPTY_PHONE = '—';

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

export const SHARED_CAMPAIGN_REPORT_MANIFEST = {
  'unit-summary': SHARED_CAMPAIGN_UNIT_SUMMARY_MANIFEST,
  'seller-report': SHARED_CAMPAIGN_SELLER_REPORT_MANIFEST,
  'order-details': SHARED_CAMPAIGN_ORDER_DETAILS_MANIFEST,
  'campaign-csv-xlsx': SHARED_CAMPAIGN_EXPORT_MANIFEST,
} as const;

export function sharedCampaignSummaryFileName(
  summary: { unitType: string; unitNumber: number; campaignName: string; campaignYear: number },
  suffix: string,
): string {
  return `${summary.unitType}_${summary.unitNumber}_${summary.campaignName}_${summary.campaignYear}_${suffix}.xlsx`;
}
