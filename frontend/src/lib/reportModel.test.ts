import { describe, it, expect } from 'vitest';
import {
  assembleReport,
  assertWholeCents,
  centsTotal,
  columnLabel,
  assertSameOrigin,
  compareNumber,
  compareText,
  coverageOf,
  dedupeByKey,
  isQuantityRowOpen,
  remainingQuantity,
  filterRows,
  formatCell,
  formatColumnCell,
  formatReportScope,
  qtyTotal,
  rowSheetCells,
  rowTextCells,
  sheetCellValue,
  stableSortRows,
  sumCents,
  sumQty,
  totalTextCells,
  type ReportColumn,
  type ReportRowData,
} from './reportModel';
import { assembleInventoryReport, type InventoryReportInput } from './inventoryReport';

const COLUMNS: readonly ReportColumn[] = [
  { key: 'seller', label: 'Seller', kind: 'id' },
  { key: 'salesCents', label: 'Approved sales', kind: 'cents' },
  { key: 'kernels', label: 'Kernels', kind: 'qty' },
  { key: 'note', label: 'Note', kind: 'text' },
  { key: 'closed', label: 'Closed', kind: 'bool' },
];

function sampleRows(): ReportRowData[] {
  return [
    { seller: 'sc-2', salesCents: 2500, kernels: 2, note: 'Ada', closed: true },
    { seller: 'sc-1', salesCents: 10001, kernels: 5, note: null, closed: false },
    { seller: 'sc-3', salesCents: -1, kernels: 0, note: 'Ada', closed: false },
  ];
}

const INVENTORY_INPUT: InventoryReportInput = {
  unitCampaignId: 'uc-1',
  balances: [{ unitCampaignId: 'uc-1', productId: 'p-1', kernelPhysicalQty: 3, councilOnOrderQty: 2 }],
  custody: [{ unitCampaignId: 'uc-1', productId: 'p-1', profileId: 'sc-1', withScoutQty: 4 }],
  allocations: [
    {
      unitCampaignId: 'uc-1',
      productId: 'p-1',
      showAndSellId: 'ev-1',
      status: 'OPEN',
      allocatedQty: 3,
      soldQty: 1,
      releasedQty: 0,
      remainingQty: 2,
    },
  ],
  obligations: [
    {
      unitCampaignId: 'uc-1',
      productId: 'p-1',
      status: 'OPEN',
      originalQty: 2,
      fulfilledQty: 0,
      cancelledQty: 0,
      reservedQty: 1,
      remainingQty: 2,
    },
  ],
  orderLines: [{ unitCampaignId: 'uc-1', productId: 'p-1', quantity: 5, fulfilledQuantity: 2 }],
};

describe('shared report types (§7.2.1)', () => {
  it('assembles any report under one header/table envelope', () => {
    const table = {
      columns: COLUMNS,
      rows: sampleRows(),
      totals: [
        centsTotal(sampleRows(), 'salesCents', 'Total sales'),
        qtyTotal(sampleRows(), 'kernels', 'Total kernels'),
      ],
    };
    const report = assembleReport(
      {
        report: 'unit-seller',
        scope: { unitCampaignId: 'uc-1' },
        filters: ['All sellers'],
        generatedAt: '2026-12-15T20:00:00Z',
        sourceVersions: { 'balance:uc-1:p-1': 3 },
      },
      table,
    );
    expect(report.header.report).toBe('unit-seller');
    expect(report.table.columns).toHaveLength(5);
    expect(report.table.rows).toHaveLength(3);
    expect(report.table.totals.map((total) => total.value)).toEqual([12500, 7]);
  });
});

describe('integer-cent money contract (§7.2.1)', () => {
  it('accepts whole cents including zero and negatives', () => {
    expect(assertWholeCents(0, 'price')).toBe(0);
    expect(assertWholeCents(-1, 'discrepancy')).toBe(-1);
    expect(sumCents([10000, 2500, 1], 'pool')).toBe(12501);
  });

  it('refuses fractional or non-finite money instead of rounding silently', () => {
    for (const bad of [33.33, 0.1, Number.NaN, Number.POSITIVE_INFINITY]) {
      expect(() => assertWholeCents(bad, 'share')).toThrow(/must be whole cents/);
    }
    expect(() => sumCents([100, 0.5], 'pool')).toThrow(TypeError);
    expect(() => formatCell('cents', 12.5)).toThrow(/must be whole cents/);
    expect(() => sheetCellValue('cents', 1.25)).toThrow(/must be whole cents/);
  });

  it('formats cents only at presentation time', () => {
    expect(formatCell('cents', 10001)).toBe('$100.01');
    expect(formatCell('cents', -1)).toBe('-$0.01');
    expect(sheetCellValue('cents', 10001)).toBe(10001);
    expect(formatCell('cents', null)).toBe('');
    expect(sheetCellValue('cents', null)).toBe('');
  });
});

describe('filtering and stable sorting (§7.2.1)', () => {
  it('filters rows without changing their relative order or the source array', () => {
    const rows = sampleRows();
    const kept = filterRows(rows, (row) => row.note === 'Ada');
    expect(kept.map((row) => row.seller)).toEqual(['sc-2', 'sc-3']);
    expect(rows).toHaveLength(3);
  });

  it('keeps original read order when the sort key ties', () => {
    const rows = sampleRows();
    const snapshot = structuredClone(rows);
    const sorted = stableSortRows(rows, (a, b) => compareText(a.note, b.note));
    expect(sorted.map((row) => row.seller)).toEqual(['sc-2', 'sc-3', 'sc-1']);
    expect(rows).toEqual(snapshot);
  });

  it('orders numbers numerically and sorts absent values last', () => {
    const rows = [
      { id: 'b', qty: 2 },
      { id: 'a', qty: 10 },
      { id: 'c', qty: null },
    ];
    expect(stableSortRows(rows, (a, b) => compareNumber(a.qty, b.qty)).map((row) => row.id)).toEqual(['b', 'a', 'c']);
    expect(stableSortRows(rows, (a, b) => compareText(a.qty, b.qty)).map((row) => row.id)).toEqual(['a', 'b', 'c']);
  });
});

describe('column names, comparators, and totals over absent cells (§7.2.1)', () => {
  it('names a column, and falls back to the key when no column carries it', () => {
    expect(columnLabel(COLUMNS, 'salesCents')).toBe('Approved sales');
    expect(columnLabel(COLUMNS, 'notAColumn')).toBe('notAColumn');
  });

  it('orders absent values last in both comparators, and ties equal ones', () => {
    expect(compareText(null, null)).toBe(0);
    expect(compareText('a', 'a')).toBe(0);
    expect(compareText(null, 'a')).toBe(1);
    expect(compareText('a', null)).toBe(-1);
    expect(compareText('a', 'b')).toBe(-1);
    expect(compareText('b', 'a')).toBe(1);
    expect(compareNumber(2, 2)).toBe(0);
    expect(compareNumber(null, 1)).toBe(1);
    expect(compareNumber(1, null)).toBe(-1);
    expect(compareNumber(10, 2)).toBe(1);
    expect(compareText(1, '1')).toBe(0);
    expect(compareNumber('2', 2)).toBe(0);
  });

  it('totals rows that carry no value for the key as zero, not as a hole', () => {
    const rows: ReportRowData[] = [{ amount: 100 }, { other: 1 }, {}];
    expect(qtyTotal(rows, 'amount', 'Amount').value).toBe(100);
    expect(centsTotal(rows, 'amount', 'Amount').value).toBe(100);
    expect(qtyTotal([], 'amount', 'Amount').value).toBe(0);
  });
});

describe('screen/CSV/XLSX/print parity (§7.2.1)', () => {
  it('feeds all four surfaces the identical cells and totals', () => {
    const rows = sampleRows();
    const table = {
      columns: COLUMNS,
      rows,
      totals: [centsTotal(rows, 'salesCents', 'Total sales'), qtyTotal(rows, 'kernels', 'Total kernels')],
    };

    const screen = rows.map((row) => rowTextCells(COLUMNS, row));
    const csv = rows.map((row) => rowTextCells(COLUMNS, row));
    const print = rows.map((row) => rowTextCells(COLUMNS, row));
    const xlsx = rows.map((row) => rowSheetCells(COLUMNS, row));

    expect(csv).toEqual(screen);
    expect(print).toEqual(screen);
    expect(screen.map((cells) => cells[1])).toEqual(['$25.00', '$100.01', '-$0.01']);
    expect(screen.map((cells) => cells[3])).toEqual(['Ada', '', 'Ada']);
    expect(screen.map((cells) => cells[4])).toEqual(['Yes', 'No', 'No']);

    const workbookTotal = xlsx.reduce((total, cells) => total + Number(cells[1]), 0);
    const totalLine = totalTextCells(COLUMNS, table.totals);
    expect(workbookTotal).toBe(12500);
    expect(totalLine).toEqual(['', '$125.00', '7', '', '']);
    expect(screen.map((cells) => cells[0])).toEqual(rows.map((row) => row.seller));
  });

  it('keeps an assembler output identical across screen, CSV, XLSX, and print', () => {
    const report = assembleInventoryReport(INVENTORY_INPUT, {
      generatedAt: '2026-12-15T20:00:00Z',
      filters: [],
      sourceVersions: { 'balance:uc-1:p-1': 1 },
    });
    const { columns, rows, totals } = report.table;
    const screen = rows.map((row) => rowTextCells(columns, row));
    const xlsx = rows.map((row) => rowSheetCells(columns, row));
    expect(xlsx[0][columns.findIndex((column) => column.key === 'actualDemandQty')]).toBe(4);
    expect(screen[0][columns.findIndex((column) => column.key === 'physicalStockNeed')]).toBe('2');
    expect(totalTextCells(columns, totals)).toHaveLength(columns.length);
  });

  it('applies optional column display formatters across text and sheet cells', () => {
    const columns: readonly ReportColumn[] = [
      { key: 'state', label: 'State', kind: 'text', format: (value) => (value === 'OPEN' ? 'Open' : String(value ?? '')) },
    ];
    expect(formatColumnCell(columns[0], 'OPEN')).toBe('Open');
    expect(rowTextCells(columns, { state: 'OPEN' })).toEqual(['Open']);
    expect(rowSheetCells(columns, { state: 'OPEN' })).toEqual(['Open']);
  });
});

describe('the shared origin guard and row folding (review round 2)', () => {
  it('refuses a row whose origin is not the scope the report answers for', () => {
    expect(() => assertSameOrigin('uc-2', 'uc-1', 'Order line order-9')).toThrow(
      /Order line order-9 belongs to Unit Campaign uc-2, not uc-1/,
    );
    expect(() => assertSameOrigin(null, 'uc-1', 'Order line order-9')).toThrow(/names no originating Unit Campaign/);
    expect(() => assertSameOrigin('ev-2', 'ev-1', 'Sale sale-9', 'Show & Sell event')).toThrow(
      /belongs to Show & Sell event ev-2/,
    );
    assertSameOrigin('uc-1', 'uc-1', 'Order line order-9');
  });

  it('folds a row a second read answered again, and counts what it could not judge', () => {
    const keyed = [
      { row: { id: 'a', stable: true }, key: 'a' },
      { row: { id: 'a', stable: true }, key: 'a' },
      { row: { id: 'b', stable: false }, key: 'b1' },
      { row: { id: 'b', stable: false }, key: 'b2' },
    ];
    const folded = dedupeByKey(keyed, (row) => row.stable);
    expect(folded.unique.map((entry) => entry.key)).toEqual(['a', 'b1', 'b2']);
    expect(folded.duplicates).toBe(1);
    expect(folded.unidentified).toBe(2);
  });

  it('sums quantities without touching the money rule', () => {
    expect(sumQty([1, 2, 3])).toBe(6);
    expect(sumQty([])).toBe(0);
  });
});

describe('the shared quantity arithmetic (third verdict)', () => {
  it('answers one remainder, one coverage, and one openness for every report', () => {
    const row = { originalQty: 5, fulfilledQty: 1, cancelledQty: 1 };
    expect(remainingQuantity(row)).toBe(3);
    expect(coverageOf(3, 9)).toEqual({ coveredQty: 3, uncoveredQty: 0 });
    expect(coverageOf(3, 1)).toEqual({ coveredQty: 1, uncoveredQty: 2 });
    expect(isQuantityRowOpen(0, 2)).toBe(true);
    expect(isQuantityRowOpen(0, 0)).toBe(false);
    expect(isQuantityRowOpen(4, 0)).toBe(true);
  });
});

describe('formatReportScope', () => {
  it('joins present scope fields in canonical order and returns empty when none are set', () => {
    const base = {
      report: 'inventory',
      filters: [],
      generatedAt: '2026-03-04T15:00:00.000Z',
      sourceVersions: {},
    };
    expect(formatReportScope({ ...base, scope: {} })).toBe('');
    expect(
      formatReportScope({
        ...base,
        scope: { unitId: 'u-1', unitCampaignId: 'uc-1', profileId: 'p-1', showAndSellId: 'ss-1' },
      }),
    ).toBe('Unit u-1 · Unit Campaign uc-1 · Profile p-1 · Show & Sell ss-1');
  });
});
