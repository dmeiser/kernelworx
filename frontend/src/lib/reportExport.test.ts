/**
 * Report export tests
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import {
  buildCsvFromTable,
  downloadAsCSV,
  downloadAsXLSX,
  downloadTableAsCSV,
  downloadTablesAsCSV,
  downloadTableAsXLSX,
  formatCents,
  formatCentsDecimal,
  sanitizeReportValue,
} from './reportExport';
import type { ReportTableModel } from '../types/reports';

const mockAoaToSheet = vi.fn();
const mockBookNew = vi.fn();
const mockBookAppendSheet = vi.fn();
const mockWriteFile = vi.fn();

vi.mock('xlsx', async () => {
  return {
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
  };
});

describe('downloadAsCSV', () => {
  it('downloads a CSV file without importing xlsx', () => {
    vi.stubGlobal('URL', {
      createObjectURL: vi.fn(() => 'blob:mock-url'),
      revokeObjectURL: vi.fn(),
    });

    const orders = [
      {
        orderId: 'order-1',
        customerName: 'Alice',
        customerPhone: '5551234567',
        paymentMethod: 'cash',
        lineItems: [{ productId: 'p1', productName: 'Cookies', quantity: 2, pricePerUnit: 5, subtotal: 10 }],
        totalAmount: 10,
      },
    ];

    const blobSpy = vi.spyOn(globalThis, 'Blob');
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

    downloadAsCSV(orders, 'campaign-1');

    const csvParts = blobSpy.mock.calls[0]?.[0] as string[];
    expect(csvParts.join('')).toContain('"10.00"');
    expect(URL.createObjectURL).toHaveBeenCalledWith(expect.any(Blob));
    expect(clickSpy).toHaveBeenCalled();
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:mock-url');

    vi.unstubAllGlobals();
    blobSpy.mockRestore();
    clickSpy.mockRestore();
  });
});

describe('downloadAsXLSX', () => {
  beforeEach(() => {
    mockAoaToSheet.mockReturnValue({});
    mockBookNew.mockReturnValue({});
    vi.clearAllMocks();
  });

  it('dynamically imports xlsx and writes an Excel file', async () => {
    const orders = [
      {
        orderId: 'order-1',
        customerName: 'Alice',
        customerPhone: '5551234567',
        paymentMethod: 'cash',
        lineItems: [
          { productId: 'p1', productName: 'Cookies', quantity: 2, pricePerUnit: 5, subtotal: 10 },
          { productId: 'p2', productName: 'constructor', quantity: 1, pricePerUnit: 3, subtotal: 3 },
          { productId: 'p3', productName: 'toString', quantity: 4, pricePerUnit: 2, subtotal: 8 },
        ],
        totalAmountCents: 2105,
      },
    ];

    await downloadAsXLSX(orders, 'campaign-1');

    expect(mockAoaToSheet).toHaveBeenCalled();
    const rows = mockAoaToSheet.mock.calls[0]?.[0] as unknown[][];
    expect(rows[0]).toEqual(['Name', 'Phone', 'Address', 'Cookies', 'constructor', 'toString', 'Total']);
    expect(rows[1]).toEqual(['Alice', '(555) 123-4567', '', 2, 1, 4, 21.05]);
    expect(mockBookNew).toHaveBeenCalled();
    expect(mockBookAppendSheet).toHaveBeenCalled();
    expect(mockWriteFile).toHaveBeenCalledWith(expect.anything(), 'campaign-campaign-1.xlsx');
  });

  it('defaults missing order totals to zero cents in both CSV and XLSX exports', async () => {
    vi.stubGlobal('URL', { createObjectURL: vi.fn(() => 'blob:z'), revokeObjectURL: vi.fn() });
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    const blobSpy = vi.spyOn(globalThis, 'Blob');
    downloadAsCSV([{ customerName: 'Zero Total', lineItems: [] }], 'zero');
    const parts = blobSpy.mock.calls[0]?.[0] as string[];
    expect(parts.join('')).toContain('"0.00"');

    await downloadAsXLSX([{ customerName: 'Zero Total', lineItems: [] }], 'zero');
    const rows = mockAoaToSheet.mock.calls.at(-1)?.[0] as (string | number)[][];
    expect(rows[1]).toEqual(['Zero Total', '', '', 0]);
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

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
    ],
    footer: ['Total', '@SUM(A1)', 3],
  };

  beforeEach(() => {
    mockAoaToSheet.mockReset();
    mockBookNew.mockReset();
    mockBookAppendSheet.mockReset();
    mockWriteFile.mockReset();
    mockAoaToSheet.mockImplementation((rows) => ({ rows }));
    mockBookNew.mockReturnValue({ sheets: [] });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('builds sanitized CSV with every header, data, and footer cell protected', () => {
    const csv = buildCsvFromTable(table);
    const lines = csv.split('\n');
    expect(lines).toHaveLength(4);
    expect(lines[0]).toBe(`"Seller","'=Formula","Qty"`);
    expect(lines[1]).toBe(`"'+Alice","","3"`);
    expect(lines[2]).toBe(`"Bob ""B""","","0"`);
    expect(lines[3]).toBe(`"Total","'@SUM(A1)","3"`);

    const noFooter: ReportTableModel = { ...table, footer: undefined };
    expect(buildCsvFromTable(noFooter).split('\n')).toHaveLength(3);
  });

  it('neutralizes every formula trigger character and NFKC equivalents', () => {
    for (const bad of ['=1', '+1', '-1', '@x', '\tx', '\rx', '\nx', '  =2', '＝cmd']) {
      expect(String(sanitizeReportValue(bad)).startsWith("'")).toBe(true);
    }
    expect(sanitizeReportValue('plain')).toBe('plain');
    expect(sanitizeReportValue(-5)).toBe(-5);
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

  it('exports multi-sheet XLSX with sanitized cells and safe sheet names via dynamic import', async () => {
    const longName = 'A'.repeat(40);
    await downloadTableAsXLSX(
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
    expect(firstRows[3]).toEqual(['Total', "'@SUM(A1)", 3]);

    const sheetNames = mockBookAppendSheet.mock.calls.map((call) => call[2]);
    expect(sheetNames).toEqual(['Sellers Report', 'BadNameWithChars', 'A'.repeat(31)]);
    expect(mockWriteFile).toHaveBeenCalledWith(expect.anything(), 'workbook.xlsx');

    await downloadTableAsXLSX([{ ...table, title: '***', sheetName: undefined }], 'named.xlsx');
    expect(mockBookAppendSheet.mock.calls[3]?.[2]).toBe('Sheet');
    expect(mockWriteFile).toHaveBeenCalledWith(expect.anything(), 'named.xlsx');
  });
});
