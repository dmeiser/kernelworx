import * as XLSX from 'xlsx';
import { describe, expect, it, vi } from 'vitest';
import {
  LEGACY_ORDER_SHEET,
  LEGACY_SELLER_SHEET,
  legacyOrderDetailsTable,
  legacyRenderedTable,
  legacyOrderRows,
  legacyOrderTableItemCount,
  legacyReportFileName,
  legacyReportTableDimensions,
  legacySellerReportTable,
  writeLegacyWorkbook,
  type LegacyReportTable,
} from './legacyReportTables';
import { assembleLegacyUnitSummary, legacyProductNames, legacyDollars } from './legacyUnitSummary';
import { campaignMatchesScope, normalizeLegacyOrder } from './legacyReportLoader';
import { foldLegacyScouts } from './legacyScoutDiscovery';
import {
  legacyCampaignsByProfile,
  legacyOrdersByCampaign,
  legacyProfileRows,
  legacyScope,
  legacyShareRows,
} from '../../tests/reportFixtures/legacyDatasets';
import { ReportBudgetError, REPORT_MAX_ROWS } from './reportModel';
import type { LegacyUnitSummary } from './legacyUnitSummary';
import type { LegacyCampaignRow, LegacyOrderRow } from './legacyReportLoader';

function fixtureSummary(): LegacyUnitSummary {
  const campaigns = Object.values(legacyCampaignsByProfile)
    .flat()
    .filter((campaign) => campaignMatchesScope(campaign, legacyScope));
  const orders = campaigns
    .flatMap((campaign) => (legacyOrdersByCampaign[campaign.campaignId] ?? [[]]).flat())
    .map(normalizeLegacyOrder);
  return assembleLegacyUnitSummary({
    scope: legacyScope,
    scouts: foldLegacyScouts(legacyProfileRows, legacyShareRows).scouts,
    campaigns,
    orders,
  });
}

function summaryOf(sellers: { profileId: string; sellerName: string; orders: LegacyOrderRow[] }[]): LegacyUnitSummary {
  const campaigns: LegacyCampaignRow[] = sellers.map((seller) => ({
    campaignId: `CAMPAIGN#${seller.profileId}`,
    profileId: seller.profileId,
    campaignName: 'Popcorn Sale',
    campaignYear: 2025,
    catalogId: 'CATALOG#popcorn-2025',
    unitType: 'Pack',
    unitNumber: 42,
    city: 'Springfield',
    state: 'IL',
    isActive: true,
  }));
  return assembleLegacyUnitSummary({
    scope: legacyScope,
    scouts: foldLegacyScouts(
      sellers.map((seller) => ({
        profileId: seller.profileId,
        ownerAccountId: 'ACCOUNT#caller',
        sellerName: seller.sellerName,
        isOwner: true,
        permissions: ['READ', 'WRITE'],
      })),
      [],
    ).scouts,
    campaigns,
    orders: sellers.flatMap((seller) => seller.orders.map(normalizeLegacyOrder)),
  });
}

function workbookView(table: LegacyReportTable) {
  return legacyRenderedTable(table, 'workbook');
}
function screenView(table: LegacyReportTable) {
  return legacyRenderedTable(table, 'screen');
}

async function workbookRows(table: LegacyReportTable): Promise<{ name: string; rows: unknown[][] }[]> {
  const bytes = await writeLegacyWorkbook(table);
  const workbook = XLSX.read(new Uint8Array(bytes), { type: 'array' });
  return workbook.SheetNames.map((name) => ({
    name,
    rows: XLSX.utils.sheet_to_json<unknown[]>(workbook.Sheets[name] as XLSX.WorkSheet, {
      header: 1,
      raw: true,
      defval: '',
    }),
  }));
}

describe('the Seller Report', () => {
  it('lays out Scout, one column per unit product, item count, sales, then the totals row', () => {
    const table = legacySellerReportTable(fixtureSummary());
    expect(table.sheetName).toBe(LEGACY_SELLER_SHEET);
    expect(table.fileName).toBe('Pack_42_Popcorn Sale_2025_Seller_Report.xlsx');
    expect(workbookView(table).header).toEqual([
      'Scout Name',
      'Café Caramel',
      'Caramel',
      'Kettle Corn',
      'Sampler Mix',
      'Total Items',
      'Total Sales',
    ]);
    expect(workbookView(table).rows).toEqual([
      ['Ada Owned', 0, 1, 2, 2, 5, 66],
      ['Beth Reader', 0, 0, 3, 0, 3, 36],
      ['Cai Writer', 1, 0, 0, 0, 1, 18],
      ['Dana Owned', 0, 0, 1, 0, 1, 12],
      ['Erin Inactive', 0, 0, 0, 1, 1, 5],
    ]);
    expect(workbookView(table).totalsRow).toEqual(['Total', 1, 1, 6, 3, 11, 137]);
  });

  it('writes the golden workbook: the parsed file equals the table the screen prints', async () => {
    const table = legacySellerReportTable(fixtureSummary());
    const [sheet] = await workbookRows(table);
    expect(sheet?.name).toBe(LEGACY_SELLER_SHEET);
    const view = workbookView(table);
    expect(sheet?.rows).toEqual([view.header, ...view.rows, view.totalsRow]);
  });

  it('keeps quantities and money as numbers, so the file still sums a column', async () => {
    const [sheet] = await workbookRows(legacySellerReportTable(fixtureSummary()));
    const quantities = (sheet?.rows[1] ?? []).slice(1, 5);
    expect(quantities.every((cell) => typeof cell === 'number')).toBe(true);
    expect(typeof sheet?.rows[1]?.[6]).toBe('number');
  });

  it('carries a Unicode product name through the header and the sheet unchanged', async () => {
    const table = legacySellerReportTable(fixtureSummary());
    expect(legacyProductNames(fixtureSummary())).toContain('Café Caramel');
    const [sheet] = await workbookRows(table);
    expect(sheet?.rows[0]).toContain('Café Caramel');
  });

  it('neutralizes a formula-like seller, customer, or product name instead of shipping a formula', async () => {
    const summary = summaryOf([
      {
        profileId: 'PROFILE#evil',
        sellerName: '=SUM(1,2)',
        orders: [
          {
            orderId: 'ORDER#evil',
            profileId: 'PROFILE#evil',
            campaignId: 'CAMPAIGN#PROFILE#evil',
            customerName: '-4+3',
            orderDate: '2025-09-04T10:00:00Z',
            paymentMethod: 'CASH',
            totalAmount: 12,
            lineItems: [
              {
                productId: 'P',
                productName: "@cmd|'C\\WINDOWS\\system32\\calc.exe'!A0",
                quantity: 1,
                pricePerUnit: 12,
                subtotal: 12,
              },
            ],
          },
        ],
      },
    ]);
    const sellerTable = legacySellerReportTable(summary);
    expect(workbookView(sellerTable).header[0]).toBe('Scout Name');
    expect(workbookView(sellerTable).rows[0][0]).toBe("'=SUM(1,2)");
    expect(screenView(sellerTable).header[0]).toBe('Scout');
    expect(screenView(sellerTable).rows[0][0]).toBe('=SUM(1,2)');
    expect(screenView(sellerTable).header[1]).toBe("@cmd|'C\\WINDOWS\\system32\\calc.exe'!A0");

    const orderTable = legacyOrderDetailsTable(summary);
    expect(workbookView(orderTable).header).toEqual([
      'Scout',
      'Customer',
      "'@cmd|'C\\WINDOWS\\system32\\calc.exe'!A0",
      'Total',
    ]);
    expect(workbookView(orderTable).rows[0][0]).toBe("'=SUM(1,2)");
    expect(workbookView(orderTable).rows[0][1]).toBe("'-4+3");
    expect(screenView(orderTable).rows[0][0]).toBe('=SUM(1,2)');
    expect(screenView(orderTable).rows[0][1]).toBe('-4+3');
    const [sheet] = await workbookRows(orderTable);
    expect(sheet.rows[1][0]).toBe("'=SUM(1,2)");
  });

  it('orders several sellers by sales, the same rows the workbook writes', () => {
    const table = legacySellerReportTable(fixtureSummary());
    expect(table.rows.map((row) => row[0])).toEqual([
      'Ada Owned',
      'Beth Reader',
      'Cai Writer',
      'Dana Owned',
      'Erin Inactive',
    ]);
  });

  it('prints an unsold product as 0 on both surfaces, as both shipped builders do', () => {
    const table = legacySellerReportTable(fixtureSummary());
    expect(workbookView(table).rows[1]).toEqual(['Beth Reader', 0, 0, 3, 0, 3, 36]);
    expect(screenView(table).rows[1]).toEqual(['Beth Reader', 0, 0, 3, 0, 3, 36]);
  });

  it('still writes the columns and the totals row for a unit with no sales', async () => {
    const empty = summaryOf([{ profileId: 'PROFILE#solo', sellerName: 'Solo Scout', orders: [] }]);
    const table = legacySellerReportTable(empty);
    expect(table.rows).toEqual([]);
    expect(workbookView(table).header).toEqual(['Scout Name', 'Total Items', 'Total Sales']);
    expect(workbookView(table).totalsRow).toEqual(['Total', 0, 0]);
    const [sheet] = await workbookRows(table);
    const view = workbookView(table);
    expect(sheet?.rows).toEqual([view.header, view.totalsRow]);
  });
});

describe('the Order Details', () => {
  it('lists Scout, Customer, one column per product, and the order total', () => {
    const table = legacyOrderDetailsTable(fixtureSummary());
    expect(table.sheetName).toBe(LEGACY_ORDER_SHEET);
    expect(table.fileName).toBe('Pack_42_Popcorn Sale_2025_Order_Details.xlsx');
    expect(workbookView(table).header).toEqual([
      'Scout',
      'Customer',
      'Café Caramel',
      'Caramel',
      'Kettle Corn',
      'Sampler Mix',
      'Total',
    ]);
    expect(workbookView(table).rows).toEqual([
      ['Ada Owned', 'Nina Park', '', 1, 2, '', 42],
      ['Ada Owned', 'Omar Ruiz', '', '', '', 2, 24],
      ['Beth Reader', 'Pia Shaw', '', '', 3, '', 36],
      ['Cai Writer', 'Rae Cole', 1, '', '', '', 18],
      ['Dana Owned', 'Tom Reed', '', '', 1, '', 12],
      ['Erin Inactive', 'Uma Vale', '', '', '', 1, 5],
    ]);
    expect(workbookView(table).totalsRow).toEqual(['Total', '', 1, 1, 6, 3, 137]);
  });

  it('writes a dash on screen and an empty cell in the file for the same zero quantity', () => {
    const table = legacyOrderDetailsTable(fixtureSummary());
    expect(workbookView(table).rows[1]).toEqual(['Ada Owned', 'Omar Ruiz', '', '', '', 2, 24]);
    expect(screenView(table).rows[1]).toEqual(['Ada Owned', 'Omar Ruiz', '-', '-', '-', 2, 24]);
  });

  it('parses back to the same rows and totals the table holds', async () => {
    const table = legacyOrderDetailsTable(fixtureSummary());
    const view = workbookView(table);
    const [sheet] = await workbookRows(table);
    expect(sheet?.rows).toEqual([view.header, ...view.rows, view.totalsRow]);
    expect(await writeLegacyWorkbook(table)).toBeInstanceOf(Uint8Array);
  });

  it('totals a product named like an inherited object property as an ordinary name', async () => {
    const summary = summaryOf([
      {
        profileId: 'PROFILE#proto',
        sellerName: 'Proto Scout',
        orders: [
          {
            orderId: 'ORDER#proto',
            profileId: 'PROFILE#proto',
            campaignId: 'CAMPAIGN#PROFILE#proto',
            customerName: 'Ada Key',
            orderDate: '2025-09-04T10:00:00Z',
            paymentMethod: 'CASH',
            totalAmount: 24,
            lineItems: [{ productId: 'P1', productName: 'constructor', quantity: 2, pricePerUnit: 12, subtotal: 24 }],
          },
          {
            orderId: 'ORDER#proto-2',
            profileId: 'PROFILE#proto',
            campaignId: 'CAMPAIGN#PROFILE#proto',
            customerName: 'Omar Key',
            orderDate: '2025-09-05T10:00:00Z',
            paymentMethod: 'CASH',
            totalAmount: 12,
            lineItems: [{ productId: 'P2', productName: 'toString', quantity: 1, pricePerUnit: 12, subtotal: 12 }],
          },
        ],
      },
    ]);
    const sellerTable = legacySellerReportTable(summary);
    expect(workbookView(sellerTable).header).toEqual([
      'Scout Name',
      'constructor',
      'toString',
      'Total Items',
      'Total Sales',
    ]);
    expect(workbookView(sellerTable).rows[0]).toEqual(['Proto Scout', 2, 1, 3, 36]);
    expect(workbookView(sellerTable).totalsRow).toEqual(['Total', 2, 1, 3, 36]);
    const orderTable = legacyOrderDetailsTable(summary);
    expect(workbookView(orderTable).rows[0]).toEqual(['Proto Scout', 'Ada Key', 2, '', 24]);
    expect(workbookView(orderTable).totalsRow).toEqual(['Total', '', 2, 1, 36]);
    const [sheet] = await workbookRows(orderTable);
    const view = workbookView(orderTable);
    expect(sheet?.rows).toEqual([view.header, ...view.rows, view.totalsRow]);
  });

  it('keeps a negative quantity in the file and prints the dash on screen, as the shipped page does', () => {
    const summary = summaryOf([
      {
        profileId: 'PROFILE#neg',
        sellerName: 'Ned Negative',
        orders: [
          {
            orderId: 'ORDER#neg',
            profileId: 'PROFILE#neg',
            campaignId: 'CAMPAIGN#PROFILE#neg',
            customerName: 'Ada Back',
            orderDate: '2025-09-04T10:00:00Z',
            paymentMethod: 'CASH',
            totalAmount: -12,
            lineItems: [{ productId: 'P', productName: 'Kettle Corn', quantity: -1, pricePerUnit: 12, subtotal: -12 }],
          },
        ],
      },
    ]);
    const table = legacyOrderDetailsTable(summary);
    expect(workbookView(table).rows[0]).toEqual(['Ned Negative', 'Ada Back', -1, -12]);
    expect(screenView(table).rows[0]).toEqual(['Ned Negative', 'Ada Back', '-', -12]);
  });

  it('groups the rows by seller in report order, and reconciles the item count to the summary', () => {
    const summary = fixtureSummary();
    const rows = legacyOrderRows(summary);
    expect(rows.map((row) => `${row.sellerName}/${row.orderId}`)).toEqual([
      'Ada Owned/ORDER#ada-1',
      'Ada Owned/ORDER#ada-2',
      'Beth Reader/ORDER#beth-1',
      'Cai Writer/ORDER#cai-1',
      'Dana Owned/ORDER#dana-1',
      'Erin Inactive/ORDER#erin-1',
    ]);
    expect(legacyOrderTableItemCount(summary)).toBe(summary.totalItems);
  });

  it('filters to one seller or one product without changing the report total', () => {
    const summary = fixtureSummary();
    const oneSeller = legacyOrderDetailsTable(summary, { profileId: 'PROFILE#beth' });
    expect(workbookView(oneSeller).rows).toEqual([['Beth Reader', 'Pia Shaw', '', '', 3, '', 36]]);
    expect(workbookView(oneSeller).totalsRow).toEqual(['Total', '', 0, 0, 3, 0, 36]);
    const oneProduct = legacyOrderDetailsTable(summary, { productName: 'Café Caramel' });
    expect(workbookView(oneProduct).rows).toEqual([['Cai Writer', 'Rae Cole', 1, '', '', '', 18]]);
    expect(workbookView(oneProduct).totalsRow).toEqual(['Total', '', 1, 0, 0, 0, 18]);
    expect(legacyOrderRows(summary, { profileId: 'PROFILE#nobody' })).toEqual([]);
  });

  it('shows only the rows the caller may read: a scout outside the report has none', () => {
    const summary = fixtureSummary();
    const rows = legacyOrderRows(summary);
    expect(rows.some((row) => row.profileId === 'PROFILE#faye')).toBe(false);
    expect(rows.some((row) => row.customerName === 'Zed Holt')).toBe(false);
  });

  it('checks quantity columns via a Set instead of calling quantityColumns.includes per cell', () => {
    const table = legacyOrderDetailsTable(fixtureSummary());
    const includesSpy = vi.spyOn(table.quantityColumns, 'includes');
    const workbook = legacyRenderedTable(table, 'workbook');
    const screen = legacyRenderedTable(table, 'screen');
    expect(includesSpy).not.toHaveBeenCalled();
    expect(workbook.rows[1]).toEqual(['Ada Owned', 'Omar Ruiz', '', '', '', 2, 24]);
    expect(screen.rows[1]).toEqual(['Ada Owned', 'Omar Ruiz', '-', '-', '-', 2, 24]);
  });

  it('derives the download name from the report scope, as the current file is named', () => {
    const summary = fixtureSummary();
    expect(legacyReportFileName(summary, 'Seller_Report')).toBe('Pack_42_Popcorn Sale_2025_Seller_Report.xlsx');
    expect(legacyReportFileName(summary, 'Order_Details')).toBe('Pack_42_Popcorn Sale_2025_Order_Details.xlsx');
  });

  it('keeps the order total exact in dollars after the cents round trip', () => {
    const summary = summaryOf([
      {
        profileId: 'PROFILE#cents',
        sellerName: 'Cents Scout',
        orders: [
          {
            orderId: 'ORDER#cents',
            profileId: 'PROFILE#cents',
            campaignId: 'CAMPAIGN#PROFILE#cents',
            customerName: 'Ada Dime',
            orderDate: '2025-09-04T10:00:00Z',
            paymentMethod: 'CARD',
            totalAmount: 0.07,
            lineItems: [
              { productId: 'P', productName: 'Sampler Mix', quantity: 1, pricePerUnit: 0.07, subtotal: 0.07 },
            ],
          },
        ],
      },
    ]);
    const table = legacyOrderDetailsTable(summary);
    expect(table.rows[0]?.[3]).toBe(0.07);
    expect(legacyDollars(7)).toBe(0.07);
  });
});

describe('the legacy workbook budget', () => {
  /** A summary whose Order Details hold `count` orders: enough rows to exceed the WORK-621 row budget. */
  function overBudgetSummary(count: number): LegacyUnitSummary {
    return summaryOf([
      {
        profileId: 'PROFILE#crowd',
        sellerName: 'Crowd Scout',
        orders: Array.from({ length: count }, (_, index) => ({
          orderId: `ORDER#crowd-${String(index)}`,
          profileId: 'PROFILE#crowd',
          campaignId: 'CAMPAIGN#PROFILE#crowd',
          customerName: `Buyer ${String(index)}`,
          orderDate: '2025-09-04T10:00:00Z',
          paymentMethod: 'CASH',
          totalAmount: 10,
          lineItems: [{ productId: 'P', productName: 'Kettle Corn', quantity: 1, pricePerUnit: 10, subtotal: 10 }],
        })),
      },
    ]);
  }

  it('refuses an over-budget workbook before rendering or writing, with the measured budget message', async () => {
    const table = legacyOrderDetailsTable(overBudgetSummary(REPORT_MAX_ROWS + 1));
    const reasons = table.rows.length + 2;
    const mapSpy = vi.spyOn(table.rows, 'map');
    let thrown: unknown;
    try {
      await writeLegacyWorkbook(table);
    } catch (cause) {
      thrown = cause;
    }
    expect(thrown).toBeInstanceOf(ReportBudgetError);
    expect(mapSpy).not.toHaveBeenCalled();
    const error = thrown as ReportBudgetError;
    expect(error.message).toContain('too large to export as a spreadsheet');
    expect(error.message).toContain(`${reasons.toLocaleString('en-US')} rows exceed the ${REPORT_MAX_ROWS.toLocaleString('en-US')}-row limit`);
    expect(error.message).toContain('Narrow the available filters or reduce the selected scope, then try again.');
    // The refusal carries the measured budget, not a plain generic failure.
    expect(error.budget.rows).toBe(reasons);
    expect(error.budget.exceeded).toBe(true);
    expect(legacyReportTableDimensions(table)).toEqual({
      tableCount: 1,
      rows: reasons,
      columns: table.workbookHeader.length,
      cells: reasons * table.workbookHeader.length,
    });
  });

  it('still writes a workbook at the exact row budget', async () => {
    const table = legacyOrderDetailsTable(overBudgetSummary(REPORT_MAX_ROWS - 2));
    expect(await writeLegacyWorkbook(table)).toBeInstanceOf(Uint8Array);
  });
});
