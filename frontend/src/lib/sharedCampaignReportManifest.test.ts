/**
 * Semantic parity against the legacy manifest (delivery checklist §8.2.5).
 *
 * §8.2.4 proved the campaign files are byte-for-byte what the shipped writers
 * produced. This suite holds all five migrated surfaces to the written manifest —
 * Unit Summary, Seller Report, Order Details, campaign CSV, and campaign XLSX —
 * over the same records the endpoint answers for (`legacyAnswer`). Where the
 * endpoint answers totals and ordering, the browser summary is compared to the
 * endpoint's own recorded answer; where a surface writes a file, the check parses
 * the generated workbook rather than trusting the table it came from.
 */

import { describe, it, expect } from 'vitest';
import {
  SHARED_CAMPAIGN_EXPORT_MANIFEST,
  SHARED_CAMPAIGN_ORDER_DETAILS_MANIFEST,
  SHARED_CAMPAIGN_REPORT_MANIFEST,
  SHARED_CAMPAIGN_SELLER_REPORT_MANIFEST,
  sharedCampaignSummaryFileName,
} from './sharedCampaignReportManifest';
import {
  assembleSharedCampaignUnitSummary,
  sharedCampaignDollars,
  sharedCampaignProductNames,
  sharedCampaignScopeLabel,
  sharedCampaignTopSellers,
  sellerItemCount,
  sellerShareOfTotal,
  type SharedCampaignUnitSummary,
} from './sharedCampaignUnitSummary';
import { campaignMatchesScope, loadSharedCampaignOrders, normalizeSharedCampaignOrder } from './sharedCampaignReportLoader';
import { foldSharedCampaignScouts } from './sharedCampaignScoutDiscovery';
import {
  sharedCampaignOrderDetailsTable,
  sharedCampaignRenderedTable,
  sharedCampaignSellerReportTable,
  writeSharedCampaignWorkbook,
} from './sharedCampaignReportTables';
import { campaignOrderCsvText, campaignOrderScreenQuantity, campaignOrderTable, campaignOrderWorkbookBytes } from './campaignOrderReport';
import { parseCsvRecord, parseWorkbookRows } from '../../tests/reportFixtures/artifactReaders';
import {
  legacyAnswer,
  legacyCampaignsByProfile,
  legacyEmptyAnswer,
  legacyOrdersByCampaign,
  legacyProfileRows,
  legacyScope,
  legacyShareRows,
} from '../../tests/reportFixtures/legacyDatasets';
import { scriptedPages } from '../../tests/reportFixtures/legacyPages';
import { reportsCampaignUrlId, reportsOrders } from '../../tests/reportFixtures/legacyCampaignOrders';
import {
  legacyCampaignCsvName,
  legacyCampaignCsvText,
  legacyCampaignXlsxName,
  legacyCampaignXlsxSheets,
  legacyCampaignXlsxRows,
} from '../../tests/reportFixtures/legacyCampaignExports';

const scouts = foldSharedCampaignScouts(legacyProfileRows, legacyShareRows).scouts;
const inScope = Object.values(legacyCampaignsByProfile)
  .flat()
  .filter((campaign) => campaignMatchesScope(campaign, legacyScope));

/** The fixture unit assembled from its raw Campaign and Order pages. */
async function fixtureSummary(): Promise<SharedCampaignUnitSummary> {
  const loaded = await loadSharedCampaignOrders(
    inScope,
    (campaignId) => scriptedPages(legacyOrdersByCampaign[campaignId] ?? [[]]).fetch,
    { revalidateAccess: async (profileIds) => new Set(profileIds) },
  );
  return assembleSharedCampaignUnitSummary({
    scope: legacyScope,
    scouts,
    campaigns: inScope,
    orders: loaded.orders,
    source: { scouts: scouts.length, campaigns: inScope.length, orders: loaded.source.orderRows },
  });
}

describe('Unit Summary parity', () => {
  it('reproduces the endpoint answer: counts, dollars, seller order, and scope label', async () => {
    const summary = await fixtureSummary();
    const manifest = SHARED_CAMPAIGN_REPORT_MANIFEST['unit-summary'];
    expect(summary.unitType).toBe(legacyAnswer.unitType);
    expect(summary.totalOrders).toBe(legacyAnswer.totalOrders);
    expect(sharedCampaignDollars(summary.totalSalesCents)).toBe(legacyAnswer.totalSales);
    expect(summary.sellers.map((seller) => seller.profileId)).toEqual(legacyAnswer.sellers.map((seller) => seller.profileId));
    expect(summary.sellers.map((seller) => sharedCampaignDollars(seller.totalSalesCents))).toEqual(
      legacyAnswer.sellers.map((seller) => seller.totalSales),
    );
    expect(summary.sellers.reduce((sum, seller) => sum + sellerItemCount(seller), 0)).toBe(summary.totalItems);
    expect(sharedCampaignScopeLabel(summary)).toBe(`${summary.unitType} ${summary.unitNumber} - ${summary.campaignName} ${summary.campaignYear}`);
    expect(sharedCampaignTopSellers(summary)).toHaveLength(Math.min(manifest.topSellerCount, summary.sellers.length));
    for (const seller of summary.sellers) {
      const share = sellerShareOfTotal(seller, summary);
      expect(share).toBeCloseTo((seller.totalSalesCents / summary.totalSalesCents) * 100, 6);
    }
  });

  it('answers an empty scope with scope metadata and zeros', () => {
    const empty = assembleSharedCampaignUnitSummary({
      scope: legacyScope,
      scouts,
      campaigns: [],
      orders: [],
    });
    expect(empty.sellers).toEqual([]);
    expect(empty.totalOrders).toBe(legacyEmptyAnswer.totalOrders);
    expect(sharedCampaignDollars(empty.totalSalesCents)).toBe(legacyEmptyAnswer.totalSales);
    expect(sharedCampaignProductNames(empty)).toEqual([]);
  });
});

describe('Seller Report parity', () => {
  it('matches the manifest headers, sheet, filename, zeros, and totals in the parsed workbook', async () => {
    const summary = await fixtureSummary();
    const manifest = SHARED_CAMPAIGN_SELLER_REPORT_MANIFEST;
    const table = sharedCampaignSellerReportTable(summary);
    const products = sharedCampaignProductNames(summary);

    // Independent golden values pin the manifest itself, so both writer and test
    // cannot drift together from the shipped sheet names or headers.
    expect(manifest.sheetName).toBe('Seller Report');
    expect(manifest.workbookFirstColumn).toBe('Scout Name');
    expect(manifest.screenFirstColumn).toBe('Scout');
    expect(manifest.trailingColumns).toEqual(['Total Items', 'Total Sales']);

    expect(table.workbookHeader).toEqual([manifest.workbookFirstColumn, ...products, ...manifest.trailingColumns]);
    expect(table.screenHeader).toEqual([manifest.screenFirstColumn, ...products, ...manifest.trailingColumns]);
    expect(table.sheetName).toBe('Seller Report');
    expect(table.fileName).toBe(sharedCampaignSummaryFileName(summary, manifest.fileSuffix));

    // Zero-quantity cells stay numbers here, not dashes or blanks, on both surfaces.
    const screen = sharedCampaignRenderedTable(table, 'screen');
    expect(screen.rows).toEqual(table.rows);
    expect(table.totalsRow.at(-1)).toBe(sharedCampaignDollars(summary.totalSalesCents));

    const XLSX = await import('xlsx');
    const parsed = XLSX.read(await writeSharedCampaignWorkbook(table), { type: 'array' });
    expect(parsed.SheetNames).toEqual(['Seller Report']);
    const rows = await parseWorkbookRows(XLSX.write(parsed, { type: 'array', bookType: 'xlsx' }) as ArrayBuffer);
    expect(rows[0]).toEqual(table.workbookHeader);
    expect(rows.at(-1)).toEqual(table.totalsRow);
    for (const row of rows) expect(row.length).toBe(rows[0].length);
    expect(rows.length).toBe(summary.sellers.length + 2);
  });
});

describe('Order Details parity', () => {
  it('matches the manifest headers, filename, per-surface zeros, and filters', async () => {
    const summary = await fixtureSummary();
    const manifest = SHARED_CAMPAIGN_ORDER_DETAILS_MANIFEST;
    const table = sharedCampaignOrderDetailsTable(summary);
    const products = sharedCampaignProductNames(summary);

    expect(manifest.sheetName).toBe('Order Details');
    expect(manifest.leadingColumns).toEqual(['Scout', 'Customer']);
    expect(manifest.trailingColumns).toEqual(['Total']);

    expect(table.workbookHeader).toEqual([...manifest.leadingColumns, ...products, ...manifest.trailingColumns]);
    expect(table.sheetName).toBe('Order Details');
    expect(table.fileName).toBe(sharedCampaignSummaryFileName(summary, manifest.fileSuffix));

    const workbook = sharedCampaignRenderedTable(table, 'workbook');
    const screen = sharedCampaignRenderedTable(table, 'screen');
    for (const row of [...workbook.rows, workbook.totalsRow, ...screen.rows, screen.totalsRow]) {
      expect(row.length).toBe(table.workbookHeader.length);
    }
    // Every row has at least one product, and any other product is '' in the file, '-' on screen.
    for (let row = 0; row < table.rows.length; row += 1) {
      for (let col = 2; col < 2 + products.length; col += 1) {
        if (table.rows[row][col] === 0) {
          expect(workbook.rows[row][col]).toBe('');
          expect(screen.rows[row][col]).toBe('-');
        } else {
          expect(workbook.rows[row][col]).toBe(table.rows[row][col]);
          expect(screen.rows[row][col]).toBe(table.rows[row][col]);
        }
      }
    }

    // A filtered view sums the rows it shows, not the whole unit.
    const firstSeller = summary.sellers[0];
    const filtered = sharedCampaignOrderDetailsTable(summary, { profileId: firstSeller.profileId });
    expect(filtered.rows.length).toBe(firstSeller.orderCount);
    expect(filtered.totalsRow.at(-1)).toBe(sharedCampaignDollars(firstSeller.totalSalesCents));

    // An empty filter result is a header plus a zero totals row.
    const none = sharedCampaignOrderDetailsTable(summary, { productName: 'No Such Product' });
    expect(none.rows).toEqual([]);
    expect(none.totalsRow.at(-1)).toBe(0);
  });
});

describe('campaign CSV and XLSX parity', () => {
  const loadedCampaignOrders = reportsOrders.map(normalizeSharedCampaignOrder);

  it('matches the manifest on the campaign CSV: quoted cells, leading/trailing columns, name', () => {
    const manifest = SHARED_CAMPAIGN_EXPORT_MANIFEST;
    const text = campaignOrderCsvText(loadedCampaignOrders, reportsCampaignUrlId);
    const parsed = text.split('\n').map(parseCsvRecord);
    expect(text).toBe(legacyCampaignCsvText);
    expect(legacyCampaignCsvName).toBe(`${manifest.filePrefix}${reportsCampaignUrlId}.csv`);
    expect(text.split('\n').every((line) => line.startsWith('"') && line.endsWith('"'))).toBe(manifest.everyCsvCellQuoted);
    expect(parsed[0].slice(0, 3)).toEqual([...manifest.leadingColumns]);
    expect(parsed[0].at(-1)).toBe(manifest.trailingColumns[0]);
    expect(parsed.map((row) => row.length)).toEqual(parsed.map(() => parsed[0].length));
  });

  it('matches the manifest on the campaign workbook: sheet, filename, cell types, and totals', async () => {
    const manifest = SHARED_CAMPAIGN_EXPORT_MANIFEST;
    const bytes = await campaignOrderWorkbookBytes(loadedCampaignOrders, reportsCampaignUrlId);
    const XLSX = await import('xlsx');
    const parsed = XLSX.read(new Uint8Array(bytes), { type: 'array' });
    const rows = await parseWorkbookRows(bytes);
    expect(parsed.SheetNames).toEqual(['Orders']);
    expect(legacyCampaignXlsxSheets).toEqual(['Orders']);
    expect(legacyCampaignXlsxName).toBe(`${manifest.filePrefix}${reportsCampaignUrlId}.xlsx`);
    expect(rows).toEqual(legacyCampaignXlsxRows);
    // Money is a number in every row of the file, never a formatted string.
    for (const row of rows.slice(1)) expect(typeof row.at(-1)).toBe('number');
  });

  it('writes the manifest empty-phone placeholder and screen zero dash on the assembled view', () => {
    const table = campaignOrderTable(loadedCampaignOrders, reportsCampaignUrlId);
    const noPhone = table.views.find((view) => view.orderId === 'ORDER#reports-2');
    expect(SHARED_CAMPAIGN_EXPORT_MANIFEST.screenEmptyPhone).toBe('—');
    expect(noPhone?.screenPhone).toBe(SHARED_CAMPAIGN_EXPORT_MANIFEST.screenEmptyPhone);
    expect(campaignOrderScreenQuantity(0)).toBe(SHARED_CAMPAIGN_EXPORT_MANIFEST.screenZeroQuantity);
    expect(SHARED_CAMPAIGN_EXPORT_MANIFEST.screenZeroQuantity).toBe('-');
  });

  it('keeps the empty campaign state: header only and no data rows', () => {
    const table = campaignOrderTable([], reportsCampaignUrlId);
    expect(table.rows).toEqual([]);
    expect(table.header).toEqual(['Name', 'Phone', 'Address', 'Total']);
  });
});
