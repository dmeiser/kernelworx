import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ReportOrder, ReportTableModel } from '../types/reports';
import {
  buildCsvFromTable,
  downloadAsCSV,
  downloadAsXLSX,
  downloadBlob,
  downloadTableAsCSV,
  downloadTablesAsCSV,
  downloadTablesAsXLSX,
  formatCents,
  formatCentsDecimal,
  formatPhone,
  sanitizeReportValue,
  withExtension,
} from './reportExport';

const mockAoaToSheet = vi.fn();
const mockBookNew = vi.fn();
const mockBookAppendSheet = vi.fn();
const mockWriteFile = vi.fn();

vi.mock('xlsx', async () => ({
  default: {
    utils: {
      aoa_to_sheet: mockAoaToSheet,
      book_new: mockBookNew,
      book_append_sheet: mockBookAppendSheet,
    },
    writeFile: mockWriteFile,
  },
  utils: {
    aoa_to_sheet: mockAoaToSheet,
    book_new: mockBookNew,
    book_append_sheet: mockBookAppendSheet,
  },
  writeFile: mockWriteFile,
}));

let realXLSX: typeof import('xlsx');

beforeAll(async () => {
  realXLSX = await vi.importActual<typeof import('xlsx')>('xlsx');
});

beforeEach(() => {
  mockAoaToSheet.mockReset();
  mockBookNew.mockReset();
  mockBookAppendSheet.mockReset();
  mockWriteFile.mockReset();
  mockAoaToSheet.mockImplementation((rows) => realXLSX.utils.aoa_to_sheet(rows));
  mockBookNew.mockImplementation(() => realXLSX.utils.book_new());
  mockBookAppendSheet.mockImplementation((wb, ws, name) => realXLSX.utils.book_append_sheet(wb, ws, name));
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function orderFixture(overrides: Partial<ReportOrder> = {}): ReportOrder {
  return {
    orderId: 'order-1',
    customerName: 'John Doe',
    customerPhone: '555-0100',
    customerAddress: {
      street: '123 Main St',
      city: 'Springfield',
      state: 'IL',
      zipCode: '62701',
    },
    paymentMethod: 'CREDIT_CARD',
    lineItems: [
      { productId: 'prod-1', productName: 'Caramel Corn', quantity: 5, pricePerUnitCents: 600, subtotalCents: 3000 },
      { productId: 'prod-2', productName: 'Butter Corn', quantity: 3, pricePerUnitCents: 600, subtotalCents: 1800 },
    ],
    totalAmountCents: 4800,
    ...overrides,
  };
}

function captureDownloads(): { names: string[]; texts: string[] } {
  const names: string[] = [];
  const texts: string[] = [];
  vi.stubGlobal('URL', { createObjectURL: vi.fn(() => 'blob:mock-url'), revokeObjectURL: vi.fn() });
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    names.push(this.getAttribute('download') ?? '');
  });
  vi.spyOn(globalThis, 'Blob').mockImplementation(function (parts: BlobPart[]) {
    texts.push(parts.map(String).join(''));
    return { parts } as unknown as Blob;
  } as unknown as typeof Blob);
  return { names, texts };
}

describe('formatCents and formatPhone', () => {
  it('formats integer cents exactly without float division', () => {
    expect(formatCentsDecimal(0)).toBe('0.00');
    expect(formatCentsDecimal(5)).toBe('0.05');
    expect(formatCentsDecimal(1999)).toBe('19.99');
    expect(formatCentsDecimal(-105)).toBe('-1.05');
    expect(formatCentsDecimal(123456)).toBe('1234.56');
    expect(formatCentsDecimal(-123456)).toBe('-1234.56');
    expect(formatCents(0)).toBe('$0.00');
    expect(formatCents(5)).toBe('$0.05');
    expect(formatCents(1999)).toBe('$19.99');
    expect(formatCents(-105)).toBe('-$1.05');
    expect(formatCents(123456)).toBe('$1,234.56');
    expect(formatCents(-123456)).toBe('-$1,234.56');
    expect(formatCents(123456789)).toBe('$1,234,567.89');
  });

  it('formats 10- and 11-digit phones and preserves other formats', () => {
    expect(formatPhone('5550100123')).toBe('(555) 010-0123');
    expect(formatPhone('(555) 010-0123')).toBe('(555) 010-0123');
    expect(formatPhone('555.010.0123')).toBe('(555) 010-0123');
    expect(formatPhone('+1 555 010 0123')).toBe('(555) 010-0123');
    expect(formatPhone('15550100123')).toBe('(555) 010-0123');
    for (const raw of ['555010', '+123']) {
      expect(formatPhone(raw)).toBe(raw);
    }
    expect(formatPhone('')).toBe('');
    expect(formatPhone(null)).toBe('');
    expect(formatPhone(undefined)).toBe('');
  });
});

describe('downloadAsCSV and downloadAsXLSX', () => {
  it('exports full and partial phone/address fixtures with cents totals and quotes', async () => {
    const cap = captureDownloads();
    const rich = orderFixture({ customerName: 'Robert "Bob" Smith' });
    const partial = orderFixture({
      orderId: 'order-2',
      customerName: 'Jane Smith',
      customerPhone: undefined,
      customerAddress: { street: '456 Oak Ave' },
      lineItems: [
        { productId: 'p3', productName: 'Cheese Corn', quantity: 1, pricePerUnitCents: 800, subtotalCents: 800 },
      ],
      totalAmountCents: 800,
    });
    const noAddress = orderFixture({
      customerAddress: undefined,
      customerPhone: '555010',
      totalAmountCents: undefined,
      totalAmount: 0,
    });
    const addrOnlyCity = orderFixture({ customerAddress: { city: 'Boulder' } });

    downloadAsCSV([rich, partial, noAddress, addrOnlyCity], 'campaign-123');

    expect(cap.names).toEqual(['campaign-campaign-123.csv']);
    const csv = cap.texts[0]!;
    const lines = csv.split('\n');
    expect(lines[0]).toBe('"Name","Phone","Address","Butter Corn","Caramel Corn","Cheese Corn","Total"');
    expect(lines[1]).toContain('"Robert ""Bob"" Smith"');
    expect(lines[1]).toContain('"123 Main St, Springfield IL 62701"');
    expect(lines[1]).toContain('"48.00"');
    expect(lines[2]).toContain('"Jane Smith","","456 Oak Ave"');
    expect(lines[3]).toContain('"555010",""');
    expect(lines[4]).toContain('"Boulder"');

    mockWriteFile.mockClear();
    await expect(downloadAsXLSX([rich, partial, noAddress], 'campaign-123')).resolves.toBeUndefined();
    expect(mockWriteFile).toHaveBeenCalledWith(expect.anything(), 'campaign-campaign-123.xlsx');
    const rows = mockAoaToSheet.mock.calls[0]?.[0] as Array<Array<string | number>>;
    expect(rows[0]).toEqual(['Name', 'Phone', 'Address', 'Butter Corn', 'Caramel Corn', 'Cheese Corn', 'Total']);
    expect(rows[2][2]).toBe('456 Oak Ave');
    expect(rows[3]).toEqual(['John Doe', '555010', '', 3, 5, '', 0]);

    mockAoaToSheet.mockClear();
    await downloadAsXLSX([], 'empty');
    expect(mockAoaToSheet.mock.calls[0]?.[0]).toEqual([['Name', 'Phone', 'Address', 'Total']]);
  });

  it('defaults missing order totals to zero cents in both CSV and XLSX and auto-sizes columns', async () => {
    const cap = captureDownloads();
    downloadAsCSV([{ customerName: 'Zero Total', lineItems: [] }], 'zero');
    const csv = cap.texts[0]!;
    expect(csv).toContain('"0.00"');

    await downloadAsXLSX(
      [
        {
          customerName: 'A Very Long Customer Name That Should Not Be Truncated Beyond Reasonable Widths',
          lineItems: [],
        },
      ],
      'zero',
    );
    const rows = mockAoaToSheet.mock.calls.at(-1)?.[0] as (string | number)[][];
    expect(rows[1][3]).toBe(0);
    const ws = mockAoaToSheet.mock.results.at(-1)?.value as { '!cols'?: Array<{ wch: number }> };
    expect(ws['!cols']![0]!.wch).toBeLessThanOrEqual(50);
    expect(ws['!cols']![0]!.wch).toBeGreaterThan(10);
  });

  it('handles empty product names and non-finite header entries without throwing', async () => {
    await downloadAsXLSX(
      [orderFixture({ lineItems: [{ productName: '', quantity: 1, pricePerUnitCents: 600 }] })],
      'empty-prod',
    );
    const ws = mockAoaToSheet.mock.results.at(-1)?.value as Record<string, unknown>;
    delete ws.A1;
    await downloadAsXLSX([orderFixture()], 'campaign-missing-header');
  });
});

describe('formula neutralization', () => {
  it('neutralizes every formula trigger character and NFKC equivalents', () => {
    for (const bad of [
      '=1',
      '+1',
      '-1',
      '=-10',
      '-1+1',
      '-@SUM',
      '@x',
      '\tx',
      '\rx',
      '\nx',
      '  =2',
      '＝cmd',
      '-$1.2',
      '-$1.23.4',
      '-$',
      ' -$1.00',
    ]) {
      expect(String(sanitizeReportValue(bad)).startsWith("'")).toBe(true);
    }
    expect(sanitizeReportValue('plain')).toBe('plain');
    expect(sanitizeReportValue(-5)).toBe(-5);
  });

  it('exempts canonical negative USD currency strings from formula prefixing', () => {
    for (const currency of ['-$0.00', '-$1.05', '-$1,234.56', '-$1234567.89']) {
      expect(sanitizeReportValue(currency)).toBe(currency);
      expect(sanitizeReportValue(`  ${currency}`)).toBe(`'  ${currency}`);
    }
  });

  it('escapes CSV quotes and formula prefixes across name, phone, and address', async () => {
    const cap = captureDownloads();
    downloadAsCSV(
      [
        orderFixture({
          customerName: "=cmd|'/C calc'!A0",
          customerPhone: '+123',
          customerAddress: { street: '@SUM(A:A)' },
        }),
      ],
      'campaign-123',
    );
    const csv = cap.texts[0]!;
    expect(csv).toContain("'=cmd|'/C calc'!A0");
    expect(csv).toContain("'+123");
    expect(csv).toContain("'@SUM(A:A)");
  });
});

describe('shared download helpers', () => {
  it('adds missing extensions case-insensitively and downloads blobs via an anchor', () => {
    expect(withExtension('report', '.csv')).toBe('report.csv');
    expect(withExtension('report.CSV', '.csv')).toBe('report.CSV');
    expect(withExtension('report.xlsx', '.xlsx')).toBe('report.xlsx');
    const cap = captureDownloads();
    downloadBlob(new Blob(['x']), 'a.ics');
    expect(cap.names).toEqual(['a.ics']);
  });
});

describe('table report exports', () => {
  const table: ReportTableModel = {
    id: 't1',
    title: 'Sellers Report',
    fileName: 'sellers-report',
    headers: ['Seller', '=Formula', 'Qty'],
    rows: [
      ['+Alice', null, 3],
      ['Bob "B"', undefined, 0],
      ['Negative', '-$12.50', 4],
    ],
    footer: ['Total', '@SUM(A1)', 3],
  };

  it('builds sanitized CSV with every header, data, and footer cell protected', () => {
    const csv = buildCsvFromTable(table);
    const lines = csv.split('\n');
    expect(lines).toHaveLength(5);
    expect(lines[0]).toBe(`"Seller","'=Formula","Qty"`);
    expect(lines[1]).toBe(`"'+Alice","","3"`);
    expect(lines[2]).toBe(`"Bob ""B""","","0"`);
    expect(lines[3]).toBe(`"Negative","-$12.50","4"`);
    expect(lines[4]).toBe(`"Total","'@SUM(A1)","3"`);

    const noFooter: ReportTableModel = { ...table, footer: undefined };
    expect(buildCsvFromTable(noFooter).split('\n')).toHaveLength(4);
  });

  it('downloads table CSV with .csv extension appended or preserved and supports multi-table CSV', () => {
    const createObjectURL = vi.fn(() => 'blob:table-csv');
    const revokeObjectURL = vi.fn();
    vi.stubGlobal('URL', { createObjectURL, revokeObjectURL });
    const downloads: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      downloads.push(this.getAttribute('download') ?? '');
    });

    downloadTableAsCSV(table);
    downloadTableAsCSV({ ...table, fileName: 'already.csv' });
    downloadTablesAsCSV([table], 'bundle');
    downloadTablesAsCSV([table], 'bundle.csv');

    expect(downloads).toEqual(['sellers-report.csv', 'already.csv', 'bundle.csv', 'bundle.csv']);
    expect(createObjectURL).toHaveBeenCalledTimes(4);
    expect(revokeObjectURL).toHaveBeenCalledTimes(4);
  });

  it('exports multi-sheet XLSX with sanitized cells, safe names, and auto-sized columns', async () => {
    const longName = 'A'.repeat(40);
    await downloadTablesAsXLSX(
      [
        table,
        { ...table, id: 't2', title: '***', fileName: 'x', sheetName: 'Bad:Name/With*Chars' },
        { ...table, id: 't3', title: `${longName}:Extra`, fileName: 'y', sheetName: undefined },
      ],
      'workbook',
    );

    expect(mockAoaToSheet).toHaveBeenCalledTimes(3);
    const firstRows = mockAoaToSheet.mock.calls[0]?.[0] as (string | number)[][];
    expect(firstRows[0]).toEqual(['Seller', "'=Formula", 'Qty']);
    expect(firstRows[1]).toEqual(["'+Alice", '', 3]);
    expect(firstRows[4]).toEqual(['Total', "'@SUM(A1)", 3]);

    const sheetNames = mockBookAppendSheet.mock.calls.map((call) => call[2]);
    expect(sheetNames).toEqual(['Sellers Report', 'BadNameWithChars', 'A'.repeat(31)]);
    const wb = mockBookNew.mock.results[0]?.value as { Sheets: Record<string, { '!cols'?: unknown[] }> };
    for (const name of sheetNames) {
      expect(wb.Sheets[name]!['!cols']).toBeDefined();
    }
    expect(mockWriteFile).toHaveBeenCalledWith(expect.anything(), 'workbook.xlsx');

    await downloadTablesAsXLSX(
      [{ ...table, title: '***', sheetName: undefined, rows: [['short-row']], footer: undefined }],
      'named.xlsx',
    );
    expect(mockBookAppendSheet.mock.calls[3]?.[2]).toBe('Sheet');
    expect(mockWriteFile).toHaveBeenCalledWith(expect.anything(), 'named.xlsx');
  });

  it('deduplicates sheet names case-insensitively through the real SheetJS book_append_sheet', async () => {
    const longBase = 'L'.repeat(31);
    const names = ['Sheet', 'sheet', 'SHEET', "'Quoted'", 'Sheet', longBase, longBase, '***', "'***'"];
    const tables = names.map((sheetName, idx) => ({
      ...table,
      id: `dedup-${idx}`,
      sheetName,
      title: sheetName,
    }));

    await downloadTablesAsXLSX(tables, 'dedup');

    const wb = mockBookNew.mock.results[0]?.value as import('xlsx').WorkBook;
    expect(mockBookAppendSheet).toHaveBeenCalledTimes(names.length);
    expect(Object.keys(wb.Sheets)).toHaveLength(names.length);
    expect(wb.SheetNames).toEqual([
      'Sheet',
      'sheet (2)',
      'SHEET (3)',
      'Quoted',
      'Sheet (4)',
      longBase,
      `${'L'.repeat(27)} (2)`,
      'Sheet (5)',
      'Sheet (6)',
    ]);
    expect(wb.SheetNames.every((n) => n.length <= 31)).toBe(true);
    expect(new Set(wb.SheetNames.map((n) => n.toLowerCase())).size).toBe(wb.SheetNames.length);
  });

  it('skips writing XLSX files when shouldWrite returns false after loading xlsx', async () => {
    await downloadAsXLSX([orderFixture()], 'cancelled-campaign', () => false);
    await downloadTablesAsXLSX([table], 'cancelled-workbook', () => false);
    expect(mockWriteFile).not.toHaveBeenCalled();

    await downloadAsXLSX([orderFixture()], 'allowed-campaign', () => true);
    await downloadTablesAsXLSX([table], 'allowed-workbook', () => true);
    expect(mockWriteFile).toHaveBeenCalledTimes(2);
  });
});
