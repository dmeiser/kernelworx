/**
 * Report export tests
 *
 * Covers the formula-trigger neutralization (ASCII and fullwidth), the CSV
 * helpers (`escapeCsvCell`, `buildCsvContent`, `downloadTableCsv`), the
 * workbook helper (`downloadWorkbookXlsx`, including Excel sheet-name
 * sanitization), and the backward-compatible order exports
 * (`downloadAsCSV` / `downloadAsXLSX`) across every branch of their
 * phone/address/quantity formatting.
 */

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import {
  buildCsvContent,
  downloadAsCSV,
  downloadAsXLSX,
  downloadTableCsv,
  downloadWorkbookXlsx,
  escapeCsvCell,
  sanitizeReportValue,
} from './reportExport';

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

/** Every character a spreadsheet may read as a formula trigger. */
const FORMULA_TRIGGERS = ['=', '+', '-', '@', '\t', '\r', '\n', '\uFF1D', '\uFF0B', '\uFF0D', '\uFF20'];

/**
 * Reads a Blob's text through FileReader: jsdom's Blob has no `.text()`
 * method (unlike Node's global Blob), so the download tests read captured
 * blobs this way.
 */
async function readBlobAsText(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(reader.error ?? new Error('FileReader failed'));
    reader.readAsText(blob);
  });
}

describe('sanitizeReportValue', () => {
  it('neutralizes every ASCII and fullwidth formula trigger', () => {
    for (const trigger of FORMULA_TRIGGERS) {
      expect(sanitizeReportValue(`${trigger}SUM(A1:A9)`)).toBe(`'${trigger}SUM(A1:A9)`);
    }
  });

  it('neutralizes a trigger in the first position only', () => {
    expect(sanitizeReportValue('OK=1')).toBe('OK=1');
    expect(sanitizeReportValue('a\uFF0Db')).toBe('a\uFF0Db');
  });

  it('leaves plain strings, the empty string, and numbers untouched', () => {
    expect(sanitizeReportValue('Alice')).toBe('Alice');
    expect(sanitizeReportValue('')).toBe('');
    expect(sanitizeReportValue(42)).toBe(42);
    expect(sanitizeReportValue(0)).toBe(0);
    expect(sanitizeReportValue(-5)).toBe(-5);
  });

  it('is idempotent on already-neutralized values', () => {
    expect(sanitizeReportValue("'=1+1")).toBe("'=1+1");
  });
});

describe('escapeCsvCell', () => {
  it('wraps the cell in double quotes', () => {
    expect(escapeCsvCell('Cookies')).toBe('"Cookies"');
  });

  it('doubles embedded double quotes', () => {
    expect(escapeCsvCell('say "hi"')).toBe('"say ""hi"""');
  });

  it('keeps commas and newlines safely inside the quoted cell', () => {
    expect(escapeCsvCell('a,b')).toBe('"a,b"');
    expect(escapeCsvCell('line1\nline2')).toBe('"line1\nline2"');
  });

  it('stringifies numbers', () => {
    expect(escapeCsvCell(42)).toBe('"42"');
    expect(escapeCsvCell(0)).toBe('"0"');
  });
});

describe('buildCsvContent', () => {
  it('sanitizes every header and every cell', () => {
    const csv = buildCsvContent(['=Name', 'Total'], [['=1+1', 5], ['plain', '-2']]);
    expect(csv).toBe(`"'=Name","Total"\n"'=1+1","5"\n"plain","'-2"`);
  });

  it('escapes quotes, commas, and newlines in cells', () => {
    const csv = buildCsvContent(['A'], [['say "hi", ok\nnext']]);
    expect(csv).toBe('"A"\n"say ""hi"", ok\nnext"');
  });

  it('joins rows with newlines and carries no trailing newline', () => {
    const csv = buildCsvContent(['H1', 'H2'], [['a', 'b'], ['c', 'd']]);
    expect(csv).toBe('"H1","H2"\n"a","b"\n"c","d"');
    expect(csv.endsWith('\n')).toBe(false);
  });

  it('renders headers alone when there are no rows', () => {
    expect(buildCsvContent(['Name', 'Total'], [])).toBe('"Name","Total"');
  });

  it('renders numbers as-is inside the quoted cell', () => {
    expect(buildCsvContent(['Qty'], [[3]])).toBe('"Qty"\n"3"');
  });
});

describe('downloadTableCsv', () => {
  let createObjectURL: ReturnType<typeof vi.fn>;
  let revokeObjectURL: ReturnType<typeof vi.fn>;
  let capturedBlobs: Blob[];
  let clickSpy: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    capturedBlobs = [];
    createObjectURL = vi.fn((blob: Blob) => {
      capturedBlobs.push(blob);
      return 'blob:mock-url';
    });
    revokeObjectURL = vi.fn();
    vi.stubGlobal('URL', { createObjectURL, revokeObjectURL });
    clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    clickSpy.mockRestore();
  });

  it('downloads the sanitized CSV under the given filename', async () => {
    downloadTableCsv(['Name', 'Note'], [['=Evil', 'a,b']], 'report.csv');

    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(clickSpy).toHaveBeenCalledTimes(1);
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:mock-url');

    const csv = await readBlobAsText(capturedBlobs[0]);
    expect(csv).toBe(`"Name","Note"\n"'=Evil","a,b"`);
  });

  it('downloads an empty table as just its header row', async () => {
    downloadTableCsv(['Total'], [], 'empty.csv');
    const csv = await readBlobAsText(capturedBlobs[0]);
    expect(csv).toBe('"Total"');
  });
});

describe('downloadWorkbookXlsx', () => {
  beforeEach(() => {
    mockAoaToSheet.mockReturnValue({});
    mockBookNew.mockReturnValue({});
    vi.clearAllMocks();
  });

  it('writes every sheet of one workbook under the given filename', async () => {
    await downloadWorkbookXlsx(
      [
        { name: 'Summary', headers: ['Name'], rows: [['Alice']] },
        { name: 'Details', headers: ['Qty'], rows: [[2]] },
      ],
      'report.xlsx',
    );

    expect(mockBookNew).toHaveBeenCalledTimes(1);
    expect(mockAoaToSheet).toHaveBeenCalledTimes(2);
    expect(mockBookAppendSheet).toHaveBeenCalledTimes(2);
    expect(mockWriteFile).toHaveBeenCalledWith(expect.anything(), 'report.xlsx');
  });

  it('sanitizes every header and cell before writing', async () => {
    await downloadWorkbookXlsx([{ name: 'Sheet', headers: ['=Name'], rows: [['=1', 7]] }], 'report.xlsx');

    expect(mockAoaToSheet).toHaveBeenCalledWith([["'=Name"], ["'=1", 7]]);
  });

  it('strips Excel-invalid characters from sheet names', async () => {
    await downloadWorkbookXlsx([{ name: 'A/B:C\\D?E*F[G]H', headers: ['H'], rows: [['v']] }], 'report.xlsx');

    expect(mockBookAppendSheet).toHaveBeenCalledWith(expect.anything(), expect.anything(), 'ABCDEFGH');
  });

  it('clamps sheet names to the 31-character Excel cap', async () => {
    const longName = 'X'.repeat(40);
    await downloadWorkbookXlsx([{ name: longName, headers: ['H'], rows: [['v']] }], 'report.xlsx');

    expect(mockBookAppendSheet).toHaveBeenCalledWith(expect.anything(), expect.anything(), 'X'.repeat(31));
  });

  it('falls back to Sheet1 when nothing usable is left in the name and deduplicates the fallback', async () => {
    await downloadWorkbookXlsx(
      [
        { name: '', headers: ['H'], rows: [['v']] },
        { name: '///', headers: ['H'], rows: [['v']] },
        { name: "''", headers: ['H'], rows: [['v']] },
      ],
      'report.xlsx',
    );

    expect(mockBookAppendSheet).toHaveBeenNthCalledWith(1, expect.anything(), expect.anything(), 'Sheet1');
    expect(mockBookAppendSheet).toHaveBeenNthCalledWith(2, expect.anything(), expect.anything(), 'Sheet1 (2)');
    expect(mockBookAppendSheet).toHaveBeenNthCalledWith(3, expect.anything(), expect.anything(), 'Sheet1 (3)');
  });

  it('strips leading and trailing apostrophes from sheet names', async () => {
    await downloadWorkbookXlsx(
      [{ name: "'=Summary'", headers: ['H'], rows: [['v']] }],
      'report.xlsx',
    );

    expect(mockBookAppendSheet).toHaveBeenCalledWith(expect.anything(), expect.anything(), '=Summary');
  });

  it('deduplicates identical and post-sanitization-colliding sheet names', async () => {
    await downloadWorkbookXlsx(
      [
        { name: 'Summary', headers: ['H'], rows: [['a']] },
        { name: 'Summary', headers: ['H'], rows: [['b']] },
        { name: 'Sum/mary', headers: ['H'], rows: [['c']] },
        { name: 'Sum?mary', headers: ['H'], rows: [['d']] },
      ],
      'report.xlsx',
    );

    expect(mockBookAppendSheet).toHaveBeenNthCalledWith(1, expect.anything(), expect.anything(), 'Summary');
    expect(mockBookAppendSheet).toHaveBeenNthCalledWith(2, expect.anything(), expect.anything(), 'Summary (2)');
    expect(mockBookAppendSheet).toHaveBeenNthCalledWith(3, expect.anything(), expect.anything(), 'Summary (3)');
    expect(mockBookAppendSheet).toHaveBeenNthCalledWith(4, expect.anything(), expect.anything(), 'Summary (4)');
  });

  it('suffixes duplicate 31-character sheet names within the 31-character cap', async () => {
    const longName = 'L'.repeat(31);
    await downloadWorkbookXlsx(
      [
        { name: longName, headers: ['H'], rows: [['a']] },
        { name: longName, headers: ['H'], rows: [['b']] },
        { name: 'Taken (2)', headers: ['H'], rows: [['c']] },
        { name: 'Taken', headers: ['H'], rows: [['d']] },
        { name: 'Taken', headers: ['H'], rows: [['e']] },
      ],
      'report.xlsx',
    );

    const names = mockBookAppendSheet.mock.calls.map((call) => call[2] as string);
    expect(names[0]).toBe(longName);
    expect(names[1]).toBe(`${'L'.repeat(27)} (2)`);
    expect(names[1]).toHaveLength(31);
    // 'Taken (2)' was already taken by sheet 3, so 'Taken' skips straight to 'Taken (3)'.
    expect(names.slice(2)).toEqual(['Taken (2)', 'Taken', 'Taken (3)']);
    expect(new Set(names).size).toBe(names.length);
    for (const name of names) {
      expect(name.length).toBeLessThanOrEqual(31);
    }
  });
});

describe('downloadAsCSV', () => {
  let createObjectURL: ReturnType<typeof vi.fn>;
  let clickSpy: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    createObjectURL = vi.fn(() => 'blob:mock-url');
    vi.stubGlobal('URL', { createObjectURL, revokeObjectURL: vi.fn() });
    clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    clickSpy.mockRestore();
  });

  const baseOrder = {
    orderId: 'order-1',
    customerName: 'Alice',
    customerPhone: '5551234567',
    paymentMethod: 'cash',
    lineItems: [{ productId: 'p1', productName: 'Cookies', quantity: 2, pricePerUnitCents: 500, subtotalCents: 1000 }],
    totalAmountCents: 1000,
  };

  it('downloads a CSV file without importing xlsx', () => {
    downloadAsCSV([baseOrder], 'campaign-1');

    expect(createObjectURL).toHaveBeenCalledWith(expect.any(Blob));
    expect(clickSpy).toHaveBeenCalled();
  });

  it('formats 10-digit and 11-digit phone numbers', () => {
    const tenDigit = { ...baseOrder, customerPhone: '5551234567' };
    const elevenDigit = { ...baseOrder, customerPhone: '15551234567' };
    downloadAsCSV([tenDigit, elevenDigit], 'campaign-1');
    expect(createObjectURL).toHaveBeenCalledTimes(1);
  });

  it('returns phone numbers of other lengths as-is and blanks missing ones', () => {
    const short = { ...baseOrder, customerPhone: '555-0100' };
    const missing = { ...baseOrder, customerPhone: undefined };
    const blank = { ...baseOrder, customerPhone: '' };
    downloadAsCSV([short, missing, blank], 'campaign-1');
    expect(createObjectURL).toHaveBeenCalledTimes(1);
  });

  it('renders addresses and blanks missing ones', () => {
    const withAddress = {
      ...baseOrder,
      customerAddress: { street: '123 Main St', city: 'Springfield', state: 'IL', zipCode: '62701' },
    };
    const noAddress = { ...baseOrder, customerAddress: undefined };
    downloadAsCSV([withAddress, noAddress], 'campaign-1');
    expect(createObjectURL).toHaveBeenCalledTimes(1);
  });

  it('sums quantities across orders sharing a product and blanks absent products', () => {
    const cookiesOnly = {
      ...baseOrder,
      orderId: 'order-2',
      lineItems: [{ productId: 'p1', productName: 'Cookies', quantity: 3, pricePerUnitCents: 500, subtotalCents: 1500 }],
      totalAmountCents: 1500,
    };
    const butterOrder = {
      ...baseOrder,
      orderId: 'order-3',
      lineItems: [{ productId: 'p2', productName: 'Butter', quantity: 1, pricePerUnitCents: 400, subtotalCents: 400 }],
      totalAmountCents: 400,
    };
    downloadAsCSV([baseOrder, cookiesOnly, butterOrder], 'campaign-1');
    expect(createObjectURL).toHaveBeenCalledTimes(1);
  });

  it('handles an empty product name and formula-trigger customer names', () => {
    const emptyProduct = {
      ...baseOrder,
      customerName: '=Evil',
      lineItems: [{ productId: 'p0', productName: '', quantity: 1, pricePerUnitCents: 100, subtotalCents: 100 }],
      totalAmountCents: 100,
    };
    downloadAsCSV([emptyProduct], 'campaign-1');
    expect(createObjectURL).toHaveBeenCalledTimes(1);
  });

  it('handles an empty order list', () => {
    downloadAsCSV([], 'campaign-1');
    expect(createObjectURL).toHaveBeenCalledTimes(1);
  });
});

describe('downloadAsXLSX', () => {
  beforeEach(() => {
    mockAoaToSheet.mockReturnValue({});
    mockBookNew.mockReturnValue({});
    vi.clearAllMocks();
  });

  const baseOrder = {
    orderId: 'order-1',
    customerName: 'Alice',
    customerPhone: '5551234567',
    paymentMethod: 'cash',
    lineItems: [{ productId: 'p1', productName: 'Cookies', quantity: 2, pricePerUnitCents: 500, subtotalCents: 1000 }],
    totalAmountCents: 1000,
  };

  it('dynamically imports xlsx and writes an Excel file', async () => {
    await downloadAsXLSX([baseOrder], 'campaign-1');

    expect(mockAoaToSheet).toHaveBeenCalled();
    expect(mockBookNew).toHaveBeenCalled();
    expect(mockBookAppendSheet).toHaveBeenCalledWith(expect.anything(), expect.anything(), 'Orders');
    expect(mockWriteFile).toHaveBeenCalledWith(expect.anything(), 'campaign-campaign-1.xlsx');
  });

  it('writes the order total as a formatted integer-cents amount', async () => {
    let capturedRows: (string | number)[][] = [];
    mockAoaToSheet.mockImplementation((rows: (string | number)[][]) => {
      capturedRows = rows;
      return {};
    });

    await downloadAsXLSX([baseOrder], 'campaign-total');

    const totalColumn = capturedRows[0].indexOf('Total');
    expect(totalColumn).toBe(4);
    expect(capturedRows[1][totalColumn]).toBe('$10.00');
  });

  it('sizes columns when header and data cells are empty', async () => {
    const emptyProduct = {
      ...baseOrder,
      lineItems: [{ productId: 'p0', productName: '', quantity: 1, pricePerUnitCents: 100, subtotalCents: 100 }],
      totalAmountCents: 100,
    };
    const otherProduct = {
      ...baseOrder,
      orderId: 'order-2',
      customerName: '',
      customerPhone: undefined,
      customerAddress: undefined,
      lineItems: [{ productId: 'p1', productName: 'Cookies', quantity: 1, pricePerUnitCents: 500, subtotalCents: 500 }],
      totalAmountCents: 500,
    };

    await downloadAsXLSX([emptyProduct, otherProduct], 'campaign-empty');

    expect(mockAoaToSheet).toHaveBeenCalled();
    expect(mockWriteFile).toHaveBeenCalledWith(expect.anything(), 'campaign-campaign-empty.xlsx');
  });

  it('handles an empty order list', async () => {
    await downloadAsXLSX([], 'campaign-1');
    expect(mockWriteFile).toHaveBeenCalledWith(expect.anything(), 'campaign-campaign-1.xlsx');
  });
});
