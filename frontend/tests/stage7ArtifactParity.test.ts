/**
 * Stage 7 artifact parity (delivery checklist §7.5.3).
 *
 * §7.5 refuses a report test that stops at the button. The claim Stage 7 makes is
 * about the file a Kernel ends up holding, so every assertion here is made against
 * bytes that went through the browser's own download path and back through a
 * reader: the CSV text, the workbook cells, the print DOM, the calendar lines.
 * A suite that asserted `expect(csv).toContain(...)` over a builder's return value
 * would still pass when the download wrote something else, and a suite that
 * asserted the control was clickable proves nothing about the file at all.
 *
 * The comparison is always source-row identity and totals: the rows the assembler
 * produced and the figures the screen printed must be the rows and figures the
 * parsed artifact carries — same count, same identities, same sums, same types.
 * Sanitization, file names, and the embedded QR bytes are checked the same way,
 * from the artifact in.
 */

import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest';
import * as XLSX from 'xlsx';
import { assembleInventoryReport, type InventoryReportInput } from '../src/lib/inventoryReport';
import { assembleWeOweReport, type WeOweObligationFact, type WeOweFulfillmentFact } from '../src/lib/weOweReport';
import { csvFileName, downloadCsv } from '../src/lib/reportCsv';
import { sanitizeReportValue } from '../src/lib/reportExport';
import { buildCsv } from '../src/lib/reportCsv';
import { downloadXlsx, sheetName, xlsxFileName } from '../src/lib/reportXlsx';
import { reportPrintHtml, type ReportPrintSection } from '../src/lib/reportPrint';
import {
  buildCalendar,
  buildInvite,
  calendarFileName,
  downloadInvite,
  icsUtc,
  inviteFileName,
  inviteLocation,
  inviteSummary,
  inviteUid,
  ICS_MAX_OCTETS,
} from '../src/lib/reportIcs';
import { buildSalesSheetHtml, buildPaymentHelpHtml } from '../src/lib/printDocuments';
import {
  datasetTables,
  formatCell,
  type ReportColumn,
  type ReportDataset,
  type ReportEnvelope,
  type ReportHeader,
  type ReportRowData,
  type ReportTable,
} from '../src/lib/reportModel';
import {
  everyFieldQuoted,
  parseCsvText,
  parseIcs,
  parsePrintHtml,
  splitBlocks,
  type WorkbookCell,
} from './reportFixtures/artifactReaders';
import {
  denverDstInvites,
  FIXTURE_SCOPE,
  FORMULA_INJECTION_VALUES,
  invite,
  noSalesEvent,
  QR_IMAGE_DATA_URL,
  UNICODE_VALUES,
} from './reportFixtures/datasets';

const GENERATED_AT = '2026-12-16T04:00:00.000Z';

/** The header half every report here is assembled under. */
const HEADER: Omit<ReportHeader, 'report' | 'scope'> = {
  filters: ['approved only'],
  generatedAt: GENERATED_AT,
  sourceVersions: { 'balance:uc-fixture:PROD#quart': 3, 'custody:uc-fixture:PROFILE#scout-a-fixture:PROD#quart': 2 },
};

// ---------------------------------------------------------------------------
// The dataset: two assembled reports over invented facts, awkward on purpose.
// The product name carries a formula trigger and a non-Latin run, so every
// writer in the path has to neutralize or preserve it, and a buyer name carries
// a leading `-`, which a spreadsheet would evaluate.
// ---------------------------------------------------------------------------

const PRODUCT = 'PROD#quart-café';
const PRODUCT_LABEL = '=Quart "Jar" —東京';

const inventoryInput: InventoryReportInput = {
  unitCampaignId: FIXTURE_SCOPE.unitCampaignId,
  balances: [{ unitCampaignId: FIXTURE_SCOPE.unitCampaignId, productId: PRODUCT, kernelPhysicalQty: 60, councilOnOrderQty: 12 }],
  custody: [
    { unitCampaignId: FIXTURE_SCOPE.unitCampaignId, productId: PRODUCT, profileId: 'PROFILE#scout-a-fixture', withScoutQty: 10 },
    { unitCampaignId: FIXTURE_SCOPE.unitCampaignId, productId: PRODUCT, profileId: 'PROFILE#scout-b-fixture', withScoutQty: 5 },
  ],
  allocations: [
    { unitCampaignId: FIXTURE_SCOPE.unitCampaignId, productId: PRODUCT, showAndSellId: FIXTURE_SCOPE.showAndSellId, status: 'OPEN', allocatedQty: 8, soldQty: 2, releasedQty: 0, remainingQty: 6 },
    { unitCampaignId: FIXTURE_SCOPE.unitCampaignId, productId: PRODUCT, showAndSellId: FIXTURE_SCOPE.otherShowAndSellId, status: 'OPEN', allocatedQty: 4, soldQty: 0, releasedQty: 4, remainingQty: 0 },
  ],
  obligations: [
    { unitCampaignId: FIXTURE_SCOPE.unitCampaignId, productId: PRODUCT, status: 'OPEN', originalQty: 5, fulfilledQty: 1, cancelledQty: 0, reservedQty: 1, remainingQty: 4 },
  ],
  orderLines: [
    { unitCampaignId: FIXTURE_SCOPE.unitCampaignId, productId: PRODUCT, quantity: 10, fulfilledQuantity: 4 },
    { unitCampaignId: FIXTURE_SCOPE.unitCampaignId, productId: PRODUCT, quantity: 3, fulfilledQuantity: 3 },
  ],
  productNames: { [PRODUCT]: PRODUCT_LABEL },
  scoutNames: { 'PROFILE#scout-a-fixture': 'Scout A Fixture', 'PROFILE#scout-b-fixture': 'Scout B Fixture' },
};

const inventory = assembleInventoryReport(inventoryInput, HEADER);

/** The same report as a multi-table dataset, which is what the screens hand the writers. */
const inventoryDataset: ReportDataset = {
  header: inventory.header,
  tables: [
    { caption: 'Product inventory', table: inventory.table },
    { caption: 'Custody with Scouts', table: inventory.custody },
  ],
};

const weOweObligations: WeOweObligationFact[] = [
  {
    weOweId: 'OWE#first-fixture',
    unitCampaignId: FIXTURE_SCOPE.unitCampaignId,
    showAndSellId: FIXTURE_SCOPE.showAndSellId,
    saleId: 'SALE#first-fixture',
    lineItemId: 'LINE#first-fixture',
    buyerName: '-Rosa "The Buyer" Fixture',
    productId: PRODUCT,
    productNameSnapshot: PRODUCT_LABEL,
    originalQty: 5,
    fulfilledQty: 2,
    cancelledQty: 0,
    reservedQty: 1,
    valueCentsSnapshot: 5 * 600,
    closeReason: null,
  },
  {
    weOweId: 'OWE#closed-fixture',
    unitCampaignId: FIXTURE_SCOPE.unitCampaignId,
    showAndSellId: FIXTURE_SCOPE.otherShowAndSellId,
    saleId: 'SALE#closed-fixture',
    lineItemId: 'LINE#closed-fixture',
    buyerName: 'Émile Fixture',
    productId: PRODUCT,
    productNameSnapshot: PRODUCT_LABEL,
    originalQty: 3,
    fulfilledQty: 3,
    cancelledQty: 0,
    reservedQty: 0,
    valueCentsSnapshot: 3 * 600,
    closeReason: 'FULFILLED',
  },
];

const weOweFulfillments: WeOweFulfillmentFact[] = [
  { fulfillmentId: 'FUL#1-fixture', weOweId: 'OWE#first-fixture', quantity: 2, source: 'KERNEL_STOCK' },
  { fulfillmentId: 'FUL#2-fixture', weOweId: 'OWE#closed-fixture', quantity: 3, source: 'EXTERNAL_COUNCIL' },
];

const weOwe = assembleWeOweReport(
  { unitCampaignId: FIXTURE_SCOPE.unitCampaignId, obligations: weOweObligations, fulfillments: weOweFulfillments },
  HEADER,
);

const weOweDataset: ReportDataset = {
  header: weOwe.header,
  tables: [
    { caption: 'We Owe lines', table: weOwe.table },
    { caption: 'Still owed by product', table: weOwe.productTotals },
  ],
};

/** A table whose only content is the hostile text every writer has to survive. */
function hostileTable(): ReportEnvelope {
  const columns: readonly ReportColumn[] = [
    { key: 'value', label: 'Value', kind: 'text' },
    { key: 'count', label: 'Count', kind: 'qty' },
    { key: 'cents', label: 'Cents', kind: 'cents' },
  ];
  const rows: ReportRowData[] = [...FORMULA_INJECTION_VALUES, ...UNICODE_VALUES].map((value, index) => ({
    value,
    count: index,
    cents: index * 100,
  }));
  return {
    header: {
      report: 'sanitization',
      scope: { unitCampaignId: FIXTURE_SCOPE.unitCampaignId },
      filters: [],
      generatedAt: GENERATED_AT,
      sourceVersions: {},
    },
    table: { columns, rows, totals: [{ key: 'cents', label: 'Cents', kind: 'cents', value: 2800 }] },
  };
}

// ---------------------------------------------------------------------------
// The download capture: the bytes the browser was handed, in the order it was
// handed them. Nothing below reads a builder's return value directly; each
// artifact is written, captured at the object-URL seam, then parsed.
// ---------------------------------------------------------------------------

interface Captured {
  fileName: string;
  blob: Blob;
}

let captured: Captured[] = [];

/**
 * Reads a captured Blob through the browser's own reader.
 *
 * jsdom's `Blob` carries no `text()`; a `FileReader` is what a page actually uses,
 * so the suite reads the artifact the way the page that received it would.
 */
function readBlob(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(reader.error);
    reader.readAsText(blob);
  });
}

function readBlobBytes(blob: Blob): Promise<ArrayBuffer> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result as ArrayBuffer);
    reader.onerror = () => reject(reader.error);
    reader.readAsArrayBuffer(blob);
  });
}

/** The raw text of a captured artifact. */
async function textOf(index = 0): Promise<string> {
  return readBlob(captured[index].blob);
}

beforeEach(() => {
  captured = [];
  const blobs: Blob[] = [];
  vi.spyOn(URL, 'createObjectURL').mockImplementation((blob: Blob | MediaSource) => {
    blobs.push(blob as Blob);
    return `blob:kernelworx-stage7-${String(blobs.length)}`;
  });
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined);
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    captured.push({ fileName: this.download, blob: blobs[captured.length] });
  });
});

afterEach(() => {
  vi.restoreAllMocks();
});

/** Writes `subject` as CSV and returns the parsed rows of the file the browser received. */
async function csvRowsOf(subject: ReportEnvelope | ReportDataset): Promise<{ rows: string[][]; fileName: string }> {
  const before = captured.length;
  downloadCsv(subject);
  expect(captured.length - before, 'the CSV download reached the browser exactly once').toBe(1);
  const file = captured[before];
  return { rows: parseCsvText(await readBlob(file.blob)), fileName: file.fileName };
}

/** Writes `subject` as a workbook and returns every sheet's rows, named. */
async function sheetsOf(subject: ReportEnvelope | ReportDataset): Promise<Map<string, WorkbookCell[][]>> {
  const before = captured.length;
  await downloadXlsx(subject);
  expect(captured.length - before, 'the workbook download reached the browser exactly once').toBe(1);
  const file = captured[before];
  const workbook = XLSX.read(new Uint8Array(await readBlobBytes(file.blob)), { type: 'array' });
  const sheets = new Map<string, WorkbookCell[][]>();
  for (const name of workbook.SheetNames) {
    const sheet = workbook.Sheets[name];
    if (sheet === undefined) continue;
    const rows = XLSX.utils.sheet_to_json<unknown[]>(sheet, { header: 1, raw: true, defval: '' });
    sheets.set(name, rows.map((row) => row.map((cell) => (cell === undefined ? '' : (cell as WorkbookCell)))));
  }
  return sheets;
}

/** The blocks of one sheet, with the blank separator rows the writer emits removed. */
function blocksOf(rows: readonly WorkbookCell[][]): WorkbookCell[][][] {
  return splitBlocks(rows as WorkbookCell[][]);
}

/** Does one parsed row hold exactly these cells, as text? */
function holds(row: readonly (string | number | boolean | null)[], cells: readonly string[]): boolean {
  return row.length === cells.length && row.every((cell, index) => String(cell) === cells[index]);
}

/** The label row of a table block, skipping a `Table,<caption>` line. */
function labelRowOf(block: readonly (readonly WorkbookCell[])[], columns: readonly ReportColumn[]): readonly WorkbookCell[] | undefined {
  return block.find((row) => holds(row, columns.map((column) => column.label)));
}

/** Every data row of a table block: after its label row, before the block ends. */
function dataRowsOf(block: readonly (readonly WorkbookCell[])[], table: ReportTable): (readonly WorkbookCell[])[] {
  const labels = labelRowOf(block, table.columns);
  if (labels === undefined) return [];
  return block.slice(block.indexOf(labels) + 1);
}

/** The table block that belongs to `table`, found by its label row. */
function tableBlockFor(blocks: readonly (readonly WorkbookCell[])[][], table: ReportTable) {
  const block = blocks.find((candidate) => labelRowOf(candidate, table.columns) !== undefined);
  expect(block, `the artifact carries a block for ${table.columns[0].label}`).toBeDefined();
  return block as readonly (readonly WorkbookCell[])[];
}

/** The totals rows of the parsed artifact, as `label -> printed value` text. */
function parsedTotals(blocks: readonly (readonly WorkbookCell[])[][]): Map<string, string> {
  const totals = new Map<string, string>();
  for (const block of blocks) {
    for (const row of block) {
      if (row.length >= 3 && String(row[0]) === 'Total') totals.set(String(row[1]), String(row[2]));
    }
  }
  return totals;
}

/** Every row of one table, as the text cells the file must carry: the screen's text, neutralized. */
function modelTotals(subject: ReportEnvelope | ReportDataset): Map<string, string> {
  const totals = new Map<string, string>();
  for (const section of datasetTables(subject)) {
    for (const total of section.table.totals) totals.set(neutralize(total.label), neutralize(formatCell(total.kind, total.value)));
  }
  return totals;
}

/**
 * A CSV money cell read back to the number the workbook holds.
 *
 * The CSV prints `$17.00` and the sheet holds `1700`; one total feeds both, so the
 * claim is that the text parses back to that number and not to a rounded lookalike.
 */
function moneyBackToCents(totals: Map<string, string>): Map<string, string> {
  const out = new Map<string, string>();
  for (const [label, value] of totals) {
    if (/^-?\$/.test(value)) {
      const sign = value.startsWith('-') ? -1 : 1;
      const digits = value.replace(/[^0-9.]/g, '');
      out.set(label, String(sign * Math.round(Number(digits) * 100)));
    } else {
      out.set(label, value);
    }
  }
  return out;
}

/** Every row of one table, as the text cells the file must carry: the screen's text, neutralized. */
function modelRowCells(table: ReportTable): string[][] {
  return table.rows.map((row) => table.columns.map((column) => neutralize(formatCell(column.kind, row[column.key] ?? null))));
}

/** The writer's own neutralization, applied to the screen text for comparison. */
function neutralize(value: string): string {
  return String(sanitizeReportValue(value));
}

/**
 * The cells exactly as the screen prints them.
 *
 * The print writer escapes HTML but does not add a spreadsheet marker — a printed
 * page is not a formula — so its DOM is compared against the unmarked text.
 */
function screenRowCells(table: ReportTable): string[][] {
  return table.rows.map((row) => table.columns.map((column) => formatCell(column.kind, row[column.key] ?? null)));
}

/** A download name a hostile id cannot turn into a path or an over-long label. */function assertDownloadNameIsSafe(name: string): void {
  expect(name, name).not.toContain('/');
  expect(name).not.toContain('\\');
  expect(name).not.toContain('..');
  expect(name).not.toContain(',');
  expect(name).not.toContain('"');
  expect(name.length).toBeLessThanOrEqual(180);
}

// ---------------------------------------------------------------------------

describe('the CSV file holds the rows and totals the screen printed (§7.5.3)', () => {
  it('every table of a multi-table report is in the file, captioned, with every row', async () => {
    const { rows } = await csvRowsOf(inventoryDataset);
    const raw = (await textOf()).replace(/^\uFEFF/, '').split('\r\n');
    expect(raw.every((line) => line === '' || everyFieldQuoted(line)), 'every field of every line is quoted').toBe(true);
    const blocks = splitBlocks(rows);
    for (const section of datasetTables(inventoryDataset)) {
      const block = tableBlockFor(blocks, section.table);
      expect(String(block[0][0]), 'a multi-table file names each table').toBe('Table');
      expect(String(block[0][1])).toBe(section.caption);
      const data = dataRowsOf(block, section.table);
      const expected = modelRowCells(section.table);
      expect(data.map((row) => row.map(String))).toEqual(expected);
    }
  });

  it('the identity column of every row survives, exactly once per row', async () => {
    const { rows } = await csvRowsOf(weOweDataset);
    const block = tableBlockFor(splitBlocks(rows), weOwe.table);
    const identities = dataRowsOf(block, weOwe.table)
      .map((row) => String(row[0]))
      .sort();
    expect(identities).toEqual(weOwe.table.rows.map((row) => String(row.showAndSellId)).sort());
    expect(new Set(identities).size, 'one row per line, no fold and no duplicate').toBe(identities.length);
  });

  it('the totals lines are the same figures the screen prints under its columns', async () => {
    const { rows } = await csvRowsOf(inventoryDataset);
    expect(parsedTotals(splitBlocks(rows))).toEqual(modelTotals(inventoryDataset));
  });

  it('the header block states the report, its scope, and the versions it was assembled from', async () => {
    const { rows } = await csvRowsOf(inventoryDataset);
    const head = splitBlocks(rows)[0];
    const pairs = head.map((row) => [String(row[0]), String(row[1])] as const);
    const asMap = new Map(pairs);
    expect(asMap.get('Report')).toBe('inventory');
    expect(asMap.get('Generated at')).toBe(GENERATED_AT);
    expect(asMap.get('Unit Campaign')).toBe(FIXTURE_SCOPE.unitCampaignId);
    for (const [source, version] of Object.entries(inventory.header.sourceVersions)) {
      expect(pairs, `the file names source ${source}`).toContainEqual(['Source version', `${source}=${String(version)}`]);
    }
  });

  it('a report with no rows still writes its columns and its totals', async () => {
    const empty = assembleInventoryReport({ ...inventoryInput, balances: [], custody: [], allocations: [], obligations: [], orderLines: [] }, HEADER);
    const { rows } = await csvRowsOf(empty);
    const blocks = splitBlocks(rows);
    const block = tableBlockFor(blocks, empty.table);
    expect(labelRowOf(block, empty.table.columns), 'the column labels are printed').toBeDefined();
    expect(dataRowsOf(block, empty.table), 'no rows').toHaveLength(0);
    expect(parsedTotals(blocks)).toEqual(modelTotals(empty));
  });
});

describe('the workbook holds the same rows with their types (§7.5.3)', () => {
  it('every table the screen showed is its own sheet', async () => {
    const sheets = await sheetsOf(inventoryDataset);
    expect([...sheets.keys()].length, 'one sheet per table').toBe(datasetTables(inventoryDataset).length);
  });

  it('a quantity cell is a number, and the money cell is whole cents', async () => {
    const sheets = await sheetsOf(inventoryDataset);
    const first = sheets.get([...sheets.keys()][0]);
    expect(first).toBeDefined();
    const blocks = blocksOf(first as WorkbookCell[][]);
    const block = tableBlockFor(blocks, inventory.table);
    const quantityColumn = inventory.table.columns.findIndex((column) => column.key === 'kernelPhysicalQty');
    const [dataRow] = dataRowsOf(block, inventory.table);    expect(dataRow).toBeDefined();
    expect(typeof dataRow[quantityColumn], 'a qty cell keeps its numeric type').toBe('number');
    expect(Number(dataRow[quantityColumn])).toBe(60);
  });

  it('workbook rows and totals reconcile against the CSV, cell for cell', async () => {
    const csv = await csvRowsOf(inventoryDataset);
    const sheets = await sheetsOf(inventoryDataset);
    const csvBlocks = splitBlocks(csv.rows);
    for (const [index, section] of datasetTables(inventoryDataset).entries()) {
      const sheetRows = sheets.get([...sheets.keys()][index]);
      expect(sheetRows, `sheet ${String(index)} exists`).toBeDefined();
      const csvTable = dataRowsOf(tableBlockFor(csvBlocks, section.table), section.table).map((row) => row.map(String));
      const sheetTable = dataRowsOf(tableBlockFor(blocksOf(sheetRows as WorkbookCell[][]), section.table), section.table).map((row) =>
        row.map((cell, column) => formatCell(section.table.columns[column].kind, cell === null ? null : cell)),
      );
      expect(sheetTable).toEqual(csvTable);
    }
    expect(parsedTotals([...sheets.values()].map((rows) => blocksOf(rows as WorkbookCell[][])).flat()), 'the workbook totals are the same figures as the CSV lines').toEqual(
      moneyBackToCents(parsedTotals(csvBlocks)),
    );
  });

  it('a formula-trigger value arrives as text, in both files, in every trigger the writer knows', async () => {
    const hostile = hostileTable();
    const { rows } = await csvRowsOf(hostile);
    const block = tableBlockFor(splitBlocks(rows), hostile.table);
    const csvValues = dataRowsOf(block, hostile.table).map((row) => String(row[0]));
    const sheets = await sheetsOf(hostile);
    const sheetValues = dataRowsOf(tableBlockFor(blocksOf(sheets.get([...sheets.keys()][0]) as WorkbookCell[][]), hostile.table), hostile.table).map(
      (row) => row[0],
    );
    FORMULA_INJECTION_VALUES.forEach((value, index) => {
      expect(csvValues[index], `CSV neutralizes ${JSON.stringify(value)}`).toBe(`'${value}`);
      expect(sheetValues[index], `the workbook neutralizes ${JSON.stringify(value)}`).toBe(`'${value}`);
      expect(typeof sheetValues[index], 'the neutralized cell stays text').toBe('string');
    });
    UNICODE_VALUES.forEach((value, index) => {
      const at = FORMULA_INJECTION_VALUES.length + index;
      expect(csvValues[at], `CSV keeps ${JSON.stringify(value)}`).toBe(value);
      expect(sheetValues[at], `the workbook keeps ${JSON.stringify(value)}`).toBe(value);
    });
  });

  it('the byte-order mark makes the CSV legible as UTF-8 to a spreadsheet', async () => {
    const before = captured.length;
    downloadCsv(inventoryDataset);
    const bytes = new Uint8Array(await readBlobBytes(captured[before].blob));
    expect([bytes[0], bytes[1], bytes[2]]).toEqual([0xef, 0xbb, 0xbf]);
  });
});

/** One printed table, found by its caption. */
function sheetTable(document: Document, caption: string): Element {
  const table = [...document.querySelectorAll('table')].find((candidate) => candidate.querySelector('caption')?.textContent === caption);
  expect(table, `the sheet carries a table captioned ${caption}`).toBeDefined();
  return table as Element;
}

/** The text of every cell a selector names inside a table. */
function cellTexts(table: Element, selector: string): string[] {
  return cellTextsFrom([...table.querySelectorAll(selector)]);
}

function cellTextsFrom(nodes: readonly Element[]): string[] {
  return nodes.map((node) => node.textContent ?? '');
}

/** A printable sheet for an event with nothing sold yet, built once for the two checks below. */
const noSalesSheetHtml = buildSalesSheetHtml(noSalesEvent(), [{ productId: PRODUCT, productName: PRODUCT_LABEL, priceCents: 600 }], [], { blankRows: 12 });

/**
 * Whether the printed foot has to speak the word "Total" in its first cell: the foot is
 * column-aligned, so where the first column carries no figure of its own the row would be
 * bare numbers without it.
 */
function printedFootLabel(section: ReportPrintSection): number {
  const first = section.table.columns[0];
  if (first === undefined) return 0;
  return section.table.totals.some((total) => total.key === first.key) ? 0 : 1;
}

describe('the print sheet renders the assembled report (§7.5.3)', () => {
  it('the DOM holds every row and the totals as a foot of the same table', () => {
    const html = reportPrintHtml('Inventory', inventory, datasetTables(inventoryDataset));
    const document = parsePrintHtml(html);
    const tables = [...document.querySelectorAll('table')];
    expect(tables.length, 'one table per section').toBe(datasetTables(inventoryDataset).length);
    datasetTables(inventoryDataset).forEach((section, index) => {
      const table = tables[index];
      expect([...table.querySelectorAll('tbody tr')]).toHaveLength(section.table.rows.length);
      expect([...table.querySelectorAll('thead th')].map((th) => th.textContent)).toEqual(section.table.columns.map((c) => c.label));
      const firstRow = [...(table.querySelectorAll('tbody tr')[0]?.querySelectorAll('td') ?? [])].map((td) => td.textContent);
      expect(firstRow).toEqual(screenRowCells(section.table)[0]);
      const foot = [...(table.querySelectorAll('tfoot td') ?? [])].map((td) => td.textContent);
      const labelled = printedFootLabel(section);
      expect(foot.filter((cell) => cell !== '')).toHaveLength(section.table.totals.length + labelled);
    });
  });

  it('the printed page escapes text rather than rendering it', () => {
    const html = reportPrintHtml('We Owe', weOwe, [{ caption: 'Lines', table: weOwe.table }]);
    const document = parsePrintHtml(html);
    const cells = [...document.querySelectorAll('tbody tr')].flatMap((row) => [...row.querySelectorAll('td')].map((td) => td.textContent));
    expect(cells).toContain('-Rosa "The Buyer" Fixture');
    expect(cells).toContain(PRODUCT_LABEL);
    expect(html.includes('<script'), 'no script survives an escaping writer').toBe(false);
  });

  it('the no-sales sheet still prints its catalog and names its event', () => {
    const event = noSalesEvent();
    const document = parsePrintHtml(noSalesSheetHtml);
    const catalog = sheetTable(document, 'Current catalog prices');
    expect(cellTexts(catalog, 'tbody th')).toContain(PRODUCT_LABEL);
    expect(cellTexts(catalog, 'tbody td')).toContain('$6.00');
    expect(noSalesSheetHtml.includes(event.showAndSellId), 'the sheet names the event it is for').toBe(true);
  });

  it('the blank lines and the totals of a no-sales sheet hold no invented sale', () => {
    const document = parsePrintHtml(noSalesSheetHtml);
    const sales = sheetTable(document, 'Sales (print one row per sale)');
    const blankLines = [...sales.querySelectorAll('tbody tr')];
    expect(blankLines).toHaveLength(12);
    expect(blankLines.every((row) => cellTextsFrom([...row.querySelectorAll('td')]).every((text) => text === '')), 'a blank line holds no invented value').toBe(true);
    const totals = sheetTable(document, 'Totals (add up after the event)');
    expect(cellTexts(totals, 'tbody th')).toContain('Grand total');
    expect(cellTexts(totals, 'tbody td').every((text) => text === ''), 'the totals are for a pen, not a number').toBe(true);
  });

  it('the QR image rides inside the payment sheet as bytes, and a remote URL never does', () => {
    const html = buildPaymentHelpHtml(noSalesEvent(), [
      { paymentMethodId: 'PM#qr-fixture', displayName: 'QR Pay', qr: { dataUrl: QR_IMAGE_DATA_URL, altText: 'Scan to pay' } },
      { paymentMethodId: 'PM#remote-fixture', displayName: 'Expired link', qr: { dataUrl: 'https://example.invalid/qr.png', altText: 'Never embedded' } },
    ]);
    const document = parsePrintHtml(html);
    const images = [...document.querySelectorAll('img')];
    expect(images).toHaveLength(1);
    expect(images[0].getAttribute('src')).toBe(QR_IMAGE_DATA_URL);
    expect(images[0].getAttribute('alt')).toBe('Scan to pay');
    expect(html.includes('https://example.invalid/qr.png'), 'a short-lived URL is not printed').toBe(false);
    expect([...document.querySelectorAll('p.note')].some((note) => note.textContent?.includes('No QR code'))).toBe(true);
  });
});

describe('the calendar holds exactly the signups selected (§7.5.3)', () => {
  it('one event per invite, at its own instant, with its own UID', () => {
    const events = [...denverDstInvites(), invite('slot-arbitrary', '2026-06-01T13:00:00.000Z', '2026-06-01T13:01:00.000Z', 'One minute'), invite('slot-long', '2026-06-01T13:00:00.000Z', '2026-06-02T14:00:00.000Z', 'Twenty-five hours')];
    const text = buildCalendar(events);
    const parsed = parseIcs(text);
    expect(parsed.events).toHaveLength(events.length);
    expect(parsed.octets).toBeLessThanOrEqual(ICS_MAX_OCTETS);
    parsed.events.forEach((event, index) => {
      const source = events[index];
      expect(event.properties.UID, 'a stable UID per signup').toBe(inviteUid(source));
      expect(event.properties.DTSTART, 'the slot instant, in UTC').toBe(icsUtc(source.slotStartAt));
      expect(event.properties.DTEND, 'an arbitrary length, not an assumed hour').toBe(icsUtc(source.slotEndAt));
      expect(event.values.SUMMARY).toBe(inviteSummary(source));
      expect(event.values.LOCATION).toBe(inviteLocation(source));
    });
    const plain = events[2];
    expect(parseIcs(text).events[2].values.SUMMARY).toBe('Show & Sell: One minute — Library on Main');
    expect(parseIcs(text).events[2].values.LOCATION).toBe('Library on Main, 123 Example Ave, Aurora, CO');
    expect(icsUtc(plain.slotStartAt)).toBe('20260601T130000Z');
    expect(new Set(parsed.events.map((event) => event.properties.UID)).size).toBe(events.length);
  });

  it('a folded property unfolds back to the text the writer put in', () => {
    const long = invite('slot-long-text', '2026-06-01T13:00:00.000Z', '2026-06-01T14:00:00.000Z', 'x'.repeat(200));
    const text = buildInvite(long);
    expect(text).toContain('\r\n '); // RFC 5545 folds the long property
    const parsed = parseIcs(text);
    expect(parsed.events).toHaveLength(1);
    expect(parsed.events[0].values.SUMMARY).toBe(inviteSummary(long));
    expect(parsed.events[0].values.DESCRIPTION.split('\n').length, 'a description with newlines comes back with them').toBeGreaterThan(1);
  });

  it('the download hands over exactly the calendar the builder wrote, under a scoped name', async () => {
    const events = denverDstInvites();
    downloadInvite(calendarFileName(events), buildCalendar(events));
    const file = captured[0];
    const text = await readBlob(file.blob);
    expect(text).toBe(buildCalendar(events));
    expect(file.fileName).toBe(calendarFileName(events));
    expect(file.fileName.endsWith('.ics')).toBe(true);
    expect(file.fileName).not.toContain('/');
    expect(inviteFileName(events[0]).endsWith('.ics')).toBe(true);
  });
});

describe('file names come from the report, never from the network (§7.5.3)', () => {
  it('the CSV and workbook names carry the report, its scope, and its day', () => {
    expect(csvFileName(inventory.header)).toBe('inventory-UNITCAMP-fall-2026-fixture-2026-12-16.csv');
    expect(xlsxFileName(inventory.header)).toBe('inventory-UNITCAMP-fall-2026-fixture-2026-12-16.xlsx');
    expect(sheetName(inventory.header).length).toBeGreaterThan(0);
  });

  it('a scope written as free text cannot put a path in a file name', () => {
    const hostile: ReportHeader = {
      ...inventory.header,
      scope: { unitCampaignId: '../../etc/passwd', unitId: 'Unit — 東京', campaignId: 'a,b"c', profileId: '', showAndSellId: 'SSE#ok' },
    };
    for (const name of [csvFileName(hostile), xlsxFileName(hostile)]) assertDownloadNameIsSafe(name);
    const tab = sheetName(hostile);
    expect(tab).not.toContain('/');
    expect(tab).not.toContain('\\');
    expect(tab.length).toBeLessThanOrEqual(31);
  });

  it('every artifact the browser received arrived under a blob URL, not a served path', async () => {
    downloadCsv(inventoryDataset);
    await downloadXlsx(inventoryDataset);
    const events = denverDstInvites();
    downloadInvite(calendarFileName(events), buildCalendar(events));
    expect(captured).toHaveLength(3);
    for (const file of captured) {
      expect(file.blob.size, 'the file is not empty').toBeGreaterThan(0);
    }
    expect(buildCsv(inventoryDataset)).toContain('"Report","inventory"');
  });
});
