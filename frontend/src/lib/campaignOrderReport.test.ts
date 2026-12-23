/**
 * The migrated campaign Orders report (delivery checklist §8.2.4).
 *
 * Two claims, and each is checked against the thing the claim is about:
 *
 * 1. The dataset is complete. The table and both files are built from every Order
 *    page `listOrdersByCampaign` answers, and a page that fails ends the load rather
 *    than shortening the report. Checked through the shared loader with a scripted
 *    connection that records every cursor it was asked for.
 * 2. The file is unchanged. The CSV text, the workbook rows, the sheet name and both
 *    download names are compared against the bytes the shipped writers produced for
 *    the same rows (`legacyCampaignExports`), parsed by the same readers every other
 *    parity suite uses.
 */

import { describe, it, expect, vi, afterEach } from 'vitest';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';
import {
  campaignOrderCsvText,
  campaignOrderFileName,
  campaignOrderScreenQuantity,
  campaignOrderScreenTotal,
  campaignOrderTable,
  campaignOrderTableCsvText,
  campaignOrderTableWorkbookBytes,
  campaignOrderWorkbookBytes,
  campaignReportProductNames,
  downloadCampaignOrderCsv,
  downloadCampaignOrderTableCsv,
  downloadCampaignOrderTableWorkbook,
  downloadCampaignOrderWorkbook,
  formatCampaignReportAddress,
  formatCampaignReportPhone,
} from './campaignOrderReport';
import {
  sharedCampaignOrderFetcher,
  normalizeSharedCampaignOrder,
  type SharedCampaignOrder,
  type SharedCampaignOrderRow,
} from './sharedCampaignReportLoader';
import { loadReportDataset, ReportLoadError, type ReportPageFetcher } from './reportLoader';
import { REPORT_NARROWING_GUIDANCE } from './reportModel';
import { parseWorkbookRows, parseCsvText, everyFieldQuoted } from '../../tests/reportFixtures/artifactReaders';
import {
  legacyCampaignCsvBlobType,
  legacyCampaignCsvName,
  legacyCampaignCsvText,
  legacyCampaignXlsxName,
  legacyCampaignXlsxRows,
  legacyCampaignXlsxSheets,
} from '../../tests/reportFixtures/legacyCampaignExports';
import {
  reportsCampaignId,
  reportsCampaignUrlId,
  reportsOrders,
  reportsOrdersByPage,
} from '../../tests/reportFixtures/legacyCampaignOrders';
import { failingConnection, scriptedPages } from '../../tests/reportFixtures/legacyPages';

/** The fixture rows, loaded and normalized the way the page loads them. */
function loadedOrders(rows: readonly SharedCampaignOrderRow[] = reportsOrders): SharedCampaignOrder[] {
  return rows.map(normalizeSharedCampaignOrder);
}

describe('the campaign order dataset is complete', () => {
  it('walks every page of the campaign and keeps the read order', async () => {
    const pages = scriptedPages<SharedCampaignOrderRow>(reportsOrdersByPage);
    const dataset = await loadReportDataset<SharedCampaignOrderRow>(pages.fetch, {
      limit: 2,
      identity: (row) => String(row.orderId),
    });
    // Both cursors asked for: page one, then the cursor the first page handed out.
    expect(pages.asked).toEqual([null, 'token-1']);
    expect(dataset.rows.map((row) => row.orderId)).toEqual(reportsOrders.map((row) => row.orderId));
    expect(dataset.rows.length).toBe(4);
  });

  it('refuses to build a report from a page that failed', async () => {
    const failing = failingConnection<SharedCampaignOrderRow>('FORBIDDEN');
    await expect(
      loadReportDataset<SharedCampaignOrderRow>(failing.fetch as ReportPageFetcher<SharedCampaignOrderRow>, {
        limit: 2,
        retry: { attempts: 1, baseDelayMs: 0 },
      }),
    ).rejects.toBeInstanceOf(ReportLoadError);
  });

  it('refuses an Order row that cannot be a report row', () => {
    const broken: SharedCampaignOrderRow = { ...reportsOrders[0], lineItems: null };
    expect(() => normalizeSharedCampaignOrder(broken)).toThrow(/line items/);
  });

  it('refuses a page that hands back a row it already answered', async () => {
    // The same Order twice would double its quantities and its sales in every total.
    const duplicated = [[reportsOrders[0]], [reportsOrders[0], reportsOrders[1]], []];
    const pages = scriptedPages<SharedCampaignOrderRow>(duplicated);
    await expect(
      loadReportDataset<SharedCampaignOrderRow>(pages.fetch, { limit: 2, identity: (row) => String(row.orderId) }),
    ).rejects.toBeInstanceOf(ReportLoadError);
  });

  it('reads only `listOrdersByCampaign` — never a server report endpoint', async () => {
    const asked: string[] = [];
    const client = {
      query: async (request: { query: { definitions: readonly { operation?: string; name?: { value?: string } }[] } }) => {
        const operation = request.query.definitions.find((definition) => definition.operation !== undefined);
        asked.push(String(operation?.name?.value ?? ''));
        return { data: { listOrdersByCampaign: { orders: [], nextToken: null } } };
      },
    } as never;
    await sharedCampaignOrderFetcher(client, reportsCampaignId)(null, 50);
    expect(asked).toEqual(['ListOrdersByCampaign']);
  });
});

describe('the campaign CSV is the shipped file', () => {
  it('writes the recorded bytes, cell for cell', () => {
    expect(campaignOrderCsvText(loadedOrders(), reportsCampaignUrlId)).toBe(legacyCampaignCsvText);
  });

  it('quotes every field and parses back to the recorded rows', () => {
    const lines = legacyCampaignCsvText.split('\n');
    for (const line of lines) expect(everyFieldQuoted(line)).toBe(true);
    expect(parseCsvText(campaignOrderCsvText(loadedOrders(), reportsCampaignUrlId))).toEqual(parseCsvText(legacyCampaignCsvText));
  });

  it('names the download and types the blob as the shipped writer did', () => {
    const downloads = captureDownloads();
    downloadCampaignOrderCsv(loadedOrders(), reportsCampaignUrlId);
    expect(downloads.names).toEqual([legacyCampaignCsvName]);
    expect(downloads.types).toEqual([legacyCampaignCsvBlobType]);
    downloads.restore();
  });
});

describe('the campaign workbook is the shipped file', () => {
  it('writes the recorded sheet name', async () => {
    const XLSX = await import('xlsx');
    const bytes = await campaignOrderWorkbookBytes(loadedOrders(), reportsCampaignUrlId);
    expect(XLSX.read(new Uint8Array(bytes), { type: 'array' }).SheetNames).toEqual([...legacyCampaignXlsxSheets]);
  });

  it('writes cells that keep their type, row for row', async () => {
    const bytes = await campaignOrderWorkbookBytes(loadedOrders(), reportsCampaignUrlId);
    expect(await parseWorkbookRows(bytes)).toEqual(legacyCampaignXlsxRows);
  });

  it('names the download as the shipped writer did', async () => {
    const downloads = captureDownloads();
    await downloadCampaignOrderWorkbook(loadedOrders(), reportsCampaignUrlId);
    expect(downloads.names).toEqual([legacyCampaignXlsxName]);
    downloads.restore();
  });
});

describe('the table both surfaces read', () => {
  it('puts every product of the campaign in a sorted column', () => {
    expect(campaignReportProductNames(loadedOrders())).toEqual(['Butter Corn', 'Café Caramel', 'Kettle Corn', 'Sampler Mix']);
    expect(campaignOrderTable(loadedOrders(), reportsCampaignUrlId).productNames).toEqual([
      'Butter Corn',
      'Café Caramel',
      'Kettle Corn',
      'Sampler Mix',
    ]);
  });

  it('answers an empty campaign with a header and no rows', () => {
    const empty = campaignOrderTable([], reportsCampaignUrlId);
    expect(empty.rows).toEqual([]);
    expect(empty.header).toEqual(['Name', 'Phone', 'Address', 'Total']);
    expect(campaignOrderCsvText([], reportsCampaignUrlId)).toBe('"Name","Phone","Address","Total"');
  });

  it('formats phone and address the way the file does, and leaves anything unparseable alone', () => {
    expect(formatCampaignReportPhone('15550104321')).toBe('(555) 010-4321');
    expect(formatCampaignReportPhone('555-0100')).toBe('555-0100');
    expect(formatCampaignReportPhone(null)).toBe('');
    expect(formatCampaignReportAddress({ street: null, city: 'Springfield', state: null, zipCode: null })).toBe('Springfield');
    expect(formatCampaignReportAddress(null)).toBe('');
  });

  it('keeps money a number in the file and prints it as money on the screen', () => {
    const [first] = campaignOrderTable(loadedOrders(), reportsCampaignUrlId).views;
    expect(first.totalDollars).toBe(42.34);
    expect(campaignOrderScreenTotal(first.totalDollars)).toBe('$42.34');
    expect(campaignOrderScreenQuantity(0)).toBe('-');
    expect(campaignOrderScreenQuantity(3)).toBe(3);
  });

  it('names both downloads from the campaign id in the URL', () => {
    expect(campaignOrderFileName(reportsCampaignUrlId, 'csv')).toBe('campaign-reports-demo.csv');
    expect(campaignOrderFileName(reportsCampaignUrlId, 'xlsx')).toBe('campaign-reports-demo.xlsx');
  });
});

describe('the text a volunteer typed cannot become a formula', () => {
  it('doubles an embedded quote and neutralizes a triggering product name in the header', () => {
    const quoted = normalizeSharedCampaignOrder({
      ...reportsOrders[0],
      orderId: 'ORDER#quotes',
      customerName: 'Robert "Bob" Smith',
      lineItems: [{ productId: 'PRODUCT#shell', productName: '=Shell Corn', quantity: 1, pricePerUnit: 6.0, subtotal: 6.0 }],
      totalAmount: 6.0,
    });
    const csv = campaignOrderCsvText([quoted], reportsCampaignUrlId);
    expect(csv).toContain('"Robert ""Bob"" Smith"');
    expect(csv).toContain(`"'=Shell Corn"`);
    expect(campaignOrderTable([quoted], reportsCampaignUrlId).header).toContain("'=Shell Corn");
    // The screen prints the label as the catalog holds it; React escapes the text.
    expect(campaignOrderTable([quoted], reportsCampaignUrlId).screenHeader).toContain('=Shell Corn');
  });

  it('gives every product of the campaign one column, in sorted order', () => {
    const second = normalizeSharedCampaignOrder({
      ...reportsOrders[1],
      orderId: 'ORDER#zesty',
      customerName: 'Zed Holt',
      lineItems: [{ productId: 'PRODUCT#zesty', productName: 'Zesty Corn', quantity: 1, pricePerUnit: 6.0, subtotal: 6.0 }],
      totalAmount: 6.0,
    });
    const table = campaignOrderTable([normalizeSharedCampaignOrder(reportsOrders[0]), second], reportsCampaignUrlId);
    expect(table.productNames).toEqual(['Café Caramel', 'Kettle Corn', 'Zesty Corn']);
    // The order that sold none of Zesty Corn still carries that column, empty.
    expect(table.rows[0][table.productNames.indexOf('Zesty Corn') + 3]).toBe('');
  });
});

describe('no browser reporting code calls a server report endpoint', () => {
  const sources = [
    'campaignOrderReport.ts',
    'sharedCampaignReportLoader.ts',
    'sharedCampaignReportTables.ts',
    'sharedCampaignScoutDiscovery.ts',
    'reportLoader.ts',
    'reportExport.ts',
  ];

  it('names no `requestCampaignReport` or campaign-report download anywhere in the frontend', () => {
    // The hand-written frontend, not the generated type file: `src/types` mirrors the
    // SDL, and the retired field's type is still in the SDL until §8.3 removes it.
    const scanned = ['src/lib', 'src/pages', 'src/hooks', 'src/components']
      .flatMap(listTypeScriptFiles)
      // Shipped code only: these suites name the endpoint in the check that forbids it.
      .filter((file) => !file.endsWith('.test.ts') && !file.endsWith('.test.tsx'));
    // The scan is only worth running if it actually reads the pages it claims to.
    expect(scanned).toContain('src/pages/ReportsPage.tsx');
    const offenders = scanned
      .filter((file) => /requestCampaignReport|REQUEST_CAMPAIGN_REPORT|requestUnitReportExport|reportUrl/.test(readFileSync(file, 'utf8')));
    expect(offenders).toEqual([]);
  });

  it('the migrated modules are all present and scanned', () => {
    for (const name of sources) expect(readFileSync(join('src', 'lib', name), 'utf8').length).toBeGreaterThan(0);
  });
});

/** Every frontend `.ts`/`.tsx` file, repo-relative. */
function listTypeScriptFiles(dir: string): string[] {
  return readdirSources(dir).filter((file) => /\.tsx?$/.test(file));
}

function readdirSources(dir: string): string[] {
  const found: string[] = [];
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) found.push(...readdirSources(full));
    else found.push(full);
  }
  return found;
}

/** Records every `downloadBlob` hand-off: the download name and the blob type. */
function captureDownloads(): { names: string[]; types: string[]; restore: () => void } {
  const names: string[] = [];
  const types: Blob[] = [];
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    names.push(this.getAttribute('download') ?? this.download);
  });
  vi.stubGlobal('URL', {
    createObjectURL: vi.fn((blob: Blob) => {
      types.push(blob);
      return 'blob:captured';
    }),
    revokeObjectURL: vi.fn(),
  });
  return {
    names,
    get types() {
      return types.map((blob) => blob.type);
    },
    restore: () => {
      click.mockRestore();
      vi.unstubAllGlobals();
    },
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('dataset budget on the legacy serializers', () => {
  it('refuses CSV and workbook serialization for an oversize order set', async () => {
    const one = normalizeSharedCampaignOrder(reportsOrders[0]);
    const oversized = Array.from({ length: 6_000 }, () => one);

    expect(() => campaignOrderCsvText(oversized, reportsCampaignUrlId)).toThrow(REPORT_NARROWING_GUIDANCE);
    await expect(campaignOrderWorkbookBytes(oversized, reportsCampaignUrlId)).rejects.toThrow(
      REPORT_NARROWING_GUIDANCE,
    );
  });

  it('reuses a pre-built CampaignOrderTable for CSV and workbook exports', async () => {
    const orders = loadedOrders();
    const table = campaignOrderTable(orders, reportsCampaignUrlId);
    expect(campaignOrderTableCsvText(table)).toBe(campaignOrderCsvText(orders, reportsCampaignUrlId));
    expect(await parseWorkbookRows(await campaignOrderTableWorkbookBytes(table))).toEqual(legacyCampaignXlsxRows);

    const downloads = captureDownloads();
    downloadCampaignOrderTableCsv(table);
    await downloadCampaignOrderTableWorkbook(table);
    expect(downloads.names).toEqual([legacyCampaignCsvName, legacyCampaignXlsxName]);
    downloads.restore();
  });
});
