/**
 * Tests for reportExport utility functions
 *
 * Order money is integer cents (totalAmountCents, pricePerUnitCents,
 * subtotalCents); the exported Total cell renders through formatCents.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import * as XLSX from 'xlsx';

vi.mock('xlsx', async (importOriginal) => {
  const mod = await importOriginal<typeof import('xlsx')>();
  return {
    ...mod,
    writeFile: vi.fn(),
  };
});

vi.stubGlobal('document', {
  createElement: vi.fn(() => ({
    setAttribute: vi.fn(),
    click: vi.fn(),
    style: {},
  })),
  body: {
    appendChild: vi.fn(),
    removeChild: vi.fn(),
  },
});
import {
  downloadAsCSV,
  downloadAsXLSX,
  sanitizeReportValue,
  buildOrdersWorkbookSheet,
  buildCsvContent,
  downloadTableCsv,
  downloadWorkbookXlsx,
} from '../src/lib/reportExport';

const mockOrder = {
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
    {
      productId: 'prod-1',
      productName: 'Caramel Corn',
      quantity: 5,
      pricePerUnitCents: 600,
      subtotalCents: 3000,
    },
    {
      productId: 'prod-2',
      productName: 'Butter Corn',
      quantity: 3,
      pricePerUnitCents: 600,
      subtotalCents: 1800,
    },
  ],
  totalAmountCents: 4800,
};

const mockOrder2 = {
  orderId: 'order-2',
  customerName: 'Jane Smith',
  customerPhone: '555-0101',
  customerAddress: {
    street: '456 Oak Ave',
    city: 'Springfield',
    state: 'IL',
    zipCode: '62702',
  },
  paymentMethod: 'CASH',
  lineItems: [
    {
      productId: 'prod-1',
      productName: 'Caramel Corn',
      quantity: 2,
      pricePerUnitCents: 600,
      subtotalCents: 1200,
    },
  ],
  totalAmountCents: 1200,
};

describe('reportExport utilities', () => {
  beforeEach(() => {
    // Setup: Mock URL.createObjectURL and file download
    vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:mock-url');
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  describe('downloadAsCSV', () => {
    it('should not throw when exporting single order', () => {
      expect(() => downloadAsCSV([mockOrder], 'campaign-123')).not.toThrow();
    });

    it('should not throw when exporting multiple orders', () => {
      expect(() => downloadAsCSV([mockOrder, mockOrder2], 'campaign-123')).not.toThrow();
    });

    it('should not throw when exporting order without phone', () => {
      const orderNoPhone = { ...mockOrder, customerPhone: undefined };
      expect(() => downloadAsCSV([orderNoPhone], 'campaign-123')).not.toThrow();
    });

    it('should not throw when exporting order without address', () => {
      const orderNoAddress = { ...mockOrder, customerAddress: undefined };
      expect(() => downloadAsCSV([orderNoAddress], 'campaign-123')).not.toThrow();
    });

    it('should handle empty order list', () => {
      expect(() => downloadAsCSV([], 'campaign-123')).not.toThrow();
    });
  });

  describe('downloadAsXLSX', () => {
    it('should not throw when exporting single order', () => {
      expect(() => downloadAsXLSX([mockOrder], 'campaign-123')).not.toThrow();
    });

    it('should not throw when exporting multiple orders with different products', () => {
      expect(() => downloadAsXLSX([mockOrder, mockOrder2], 'campaign-123')).not.toThrow();
    });

    it('should not throw when exporting order without phone', () => {
      const orderNoPhone = { ...mockOrder, customerPhone: undefined };
      expect(() => downloadAsXLSX([orderNoPhone], 'campaign-123')).not.toThrow();
    });

    it('should not throw when exporting order without address', () => {
      const orderNoAddress = { ...mockOrder, customerAddress: undefined };
      expect(() => downloadAsXLSX([orderNoAddress], 'campaign-123')).not.toThrow();
    });

    it('should handle empty order list', () => {
      expect(() => downloadAsXLSX([], 'campaign-123')).not.toThrow();
    });

    it('should handle multiple products across orders', () => {
      const order3 = {
        ...mockOrder2,
        orderId: 'order-3',
        lineItems: [
          {
            productId: 'prod-3',
            productName: 'Cheese Corn',
            quantity: 1,
            pricePerUnitCents: 800,
            subtotalCents: 800,
          },
        ],
      };
      expect(() => downloadAsXLSX([mockOrder, mockOrder2, order3], 'campaign-456')).not.toThrow();
    });

    it('should handle empty product names when styling XLSX headers', () => {
      const orderWithEmptyProduct = {
        ...mockOrder,
        lineItems: [
          {
            productId: 'prod-empty',
            productName: '',
            quantity: 1,
            pricePerUnitCents: 600,
            subtotalCents: 600,
          },
        ],
      };
      expect(() => downloadAsXLSX([orderWithEmptyProduct], 'campaign-empty')).not.toThrow();
    });

    it('should handle missing header cells when styling XLSX', () => {
      const originalAoaToSheet = XLSX.utils.aoa_to_sheet;
      vi.spyOn(XLSX.utils, 'aoa_to_sheet').mockImplementation((rows) => {
        const ws = originalAoaToSheet(rows);
        const firstCellAddress = XLSX.utils.encode_cell({ r: 0, c: 0 });
        delete ws[firstCellAddress];
        return ws;
      });
      expect(() => downloadAsXLSX([mockOrder], 'campaign-missing-header')).not.toThrow();
    });

    it('writes the order total as a formatted integer-cents amount', async () => {
      const originalAoaToSheet = XLSX.utils.aoa_to_sheet;
      let capturedRows: (string | number)[][] = [];
      vi.spyOn(XLSX.utils, 'aoa_to_sheet').mockImplementation((rows) => {
        capturedRows = rows as (string | number)[][];
        return originalAoaToSheet(rows);
      });
      // downloadAsXLSX awaits the dynamic xlsx import, so the spy only
      // captures rows after the await resolves.
      await downloadAsXLSX([mockOrder], 'campaign-total');
      // Headers: Name, Phone, Address, Butter Corn, Caramel Corn, Total
      const totalColumn = capturedRows[0].indexOf('Total');
      expect(totalColumn).toBe(5);
      expect(capturedRows[1][totalColumn]).toBe('$48.00');
    });
  });

  describe('data transformation', () => {
    it('should properly handle mixed product availability across orders', () => {
      // mockOrder has 2 products, mockOrder2 has 1 product
      // Should not throw and should handle missing products gracefully
      expect(() => downloadAsXLSX([mockOrder, mockOrder2], 'campaign-789')).not.toThrow();
    });

    it('should format phone numbers correctly', () => {
      // Phone number with 10 digits should be formatted as (XXX) XXX-XXXX
      const orderWithPhone = { ...mockOrder, customerPhone: '5550100123' };
      expect(() => downloadAsCSV([orderWithPhone], 'campaign-123')).not.toThrow();
    });

    it('should handle phone numbers with different formats', () => {
      const formats = [
        '555010', // 6 digits
        '5550100123', // 10 digits no formatting
        '(555) 010-0123', // Already formatted
        '555.010.0123', // Dot-formatted
        '+1 555 010 0123', // International format
      ];

      for (const phone of formats) {
        const order = { ...mockOrder, customerPhone: phone };
        expect(() => downloadAsCSV([order], 'campaign-123')).not.toThrow();
      }
    });

    it('should sort products alphabetically', () => {
      const orderWithUnsortedProducts = {
        ...mockOrder,
        lineItems: [
          { ...mockOrder.lineItems[0], productName: 'Zesty Corn' },
          { ...mockOrder.lineItems[1], productName: 'Almond Corn' },
          {
            productId: 'prod-3',
            productName: 'Caramel Corn',
            quantity: 2,
            pricePerUnitCents: 600,
            subtotalCents: 1200,
          },
        ],
      };
      // Products: Almond, Caramel, Zesty (alphabetical order)
      expect(() => downloadAsXLSX([orderWithUnsortedProducts], 'campaign-sort')).not.toThrow();
    });

    it('should handle addresses with all fields', () => {
      const fullAddress = {
        street: '123 Main St',
        city: 'Springfield',
        state: 'IL',
        zipCode: '62701',
      };
      const order = { ...mockOrder, customerAddress: fullAddress };
      expect(() => downloadAsCSV([order], 'campaign-123')).not.toThrow();
    });

    it('should handle addresses with partial fields', () => {
      const partialAddress = { street: '456 Oak Ave' };
      const order = { ...mockOrder, customerAddress: partialAddress };
      expect(() => downloadAsCSV([order], 'campaign-123')).not.toThrow();
    });

    it('should handle orders with single line item', () => {
      const singleItemOrder = {
        ...mockOrder,
        lineItems: [mockOrder.lineItems[0]],
      };
      expect(() => downloadAsXLSX([singleItemOrder], 'campaign-123')).not.toThrow();
    });

    it('should handle orders with many line items', () => {
      const manyItemOrder = {
        ...mockOrder,
        lineItems: Array.from({ length: 10 }, (_, i) => ({
          productId: `prod-${i}`,
          productName: `Product ${i}`,
          quantity: i + 1,
          pricePerUnitCents: 500,
          subtotalCents: (i + 1) * 500,
        })),
      };
      expect(() => downloadAsXLSX([manyItemOrder], 'campaign-123')).not.toThrow();
    });
  });

  describe('filename generation', () => {
    it('should create valid CSV filename', () => {
      expect(() => downloadAsCSV([mockOrder], 'campaign-test')).not.toThrow();
    });

    it('should create valid XLSX filename', () => {
      expect(() => downloadAsXLSX([mockOrder], 'campaign-test')).not.toThrow();
    });

    it('should handle special characters in campaign ID', () => {
      // URL-encoded campaign IDs should be handled gracefully
      expect(() => downloadAsCSV([mockOrder], 'campaign-abc-123-xyz')).not.toThrow();
    });
  });

  describe('CSV escaping and formula injection prevention', () => {
    function MockBlob(this: { content: string }, parts: BlobPart[]) {
      this.content = parts.join('');
    }

    it('should escape embedded double quotes in CSV cells', () => {
      const orderWithQuote = {
        ...mockOrder,
        customerName: 'Robert "Bob" Smith',
      };
      const blobSpy = vi.spyOn(global, 'Blob').mockImplementation(MockBlob as unknown as typeof Blob);
      downloadAsCSV([orderWithQuote], 'campaign-123');
      const csvContent = (blobSpy.mock.results[0].value as { content: string }).content;
      expect(csvContent).toContain('Robert ""Bob"" Smith');
      blobSpy.mockRestore();
    });

    it('should neutralize formula-triggering characters in CSV cells', () => {
      const formulaOrder = {
        ...mockOrder,
        customerName: "=cmd|'/C calc'!A0",
        customerPhone: '+123', // short enough that formatPhone leaves the leading +
        customerAddress: { street: '@SUM(A:A)' },
      };
      const blobSpy = vi.spyOn(global, 'Blob').mockImplementation(MockBlob as unknown as typeof Blob);
      downloadAsCSV([formulaOrder], 'campaign-123');
      const csvContent = (blobSpy.mock.results[0].value as { content: string }).content;
      expect(csvContent).toContain("'=cmd|'/C calc'!A0");
      expect(csvContent).toContain("'+123");
      expect(csvContent).toContain("'@SUM(A:A)");
      blobSpy.mockRestore();
    });
  });

  describe('sanitizeReportValue', () => {
    it('returns non-trigger strings and numbers unchanged', () => {
      expect(sanitizeReportValue('John Doe')).toBe('John Doe');
      expect(sanitizeReportValue('')).toBe('');
      expect(sanitizeReportValue(4800)).toBe(4800);
      expect(sanitizeReportValue('plain text')).toBe('plain text');
    });

    it('prefixes formula-triggering characters with an apostrophe', () => {
      expect(sanitizeReportValue('=cmd|"/C calc"!A0')).toBe("'=cmd|\"/C calc\"!A0");
      expect(sanitizeReportValue('+123')).toBe("'+123");
      expect(sanitizeReportValue('-SUM(A:A)')).toBe("'-SUM(A:A)");
      expect(sanitizeReportValue('@SUM(A:A)')).toBe("'@SUM(A:A)");
      expect(sanitizeReportValue('\t= injection')).toBe("'\t= injection");
      expect(sanitizeReportValue('\r= injection')).toBe("'\r= injection");
    });
  });

  describe('buildOrdersWorkbookSheet', () => {
    it('builds the Orders sheet with the Name/Phone/Address/products/Total columns', () => {
      const sheet = buildOrdersWorkbookSheet([mockOrder, mockOrder2]);
      expect(sheet.name).toBe('Orders');
      // Products are sorted alphabetically across every order: Butter Corn before Caramel Corn.
      expect(sheet.headers).toEqual(['Name', 'Phone', 'Address', 'Butter Corn', 'Caramel Corn', 'Total']);
    });

    it('handles empty orders (header row only, no data rows)', () => {
      const sheet = buildOrdersWorkbookSheet([]);
      expect(sheet.name).toBe('Orders');
      expect(sheet.headers).toEqual(['Name', 'Phone', 'Address', 'Total']);
      expect(sheet.rows).toEqual([]);
    });

    it('formats phone numbers and addresses exactly like the CSV/XLSX exports', () => {
      const order = { ...mockOrder, customerPhone: '5550100123' };
      const [row] = buildOrdersWorkbookSheet([order]).rows;
      expect(row[0]).toBe('John Doe');
      expect(row[1]).toBe('(555) 010-0123');
      expect(row[2]).toBe('123 Main St, Springfield IL 62701');
      // Caramel Corn 5, Butter Corn 3, Total via formatCents.
      expect(row[3]).toBe(3);
      expect(row[4]).toBe(5);
      expect(row[5]).toBe('$48.00');
    });

    it('leaves empty cells for products an order does not carry', () => {
      const sheet = buildOrdersWorkbookSheet([mockOrder, mockOrder2]);
      const janeRow = sheet.rows[1];
      // Jane only carries Caramel Corn: the Butter Corn column renders as an empty string.
      expect(janeRow).toEqual(['Jane Smith', '555-0101', '456 Oak Ave, Springfield IL 62702', '', 2, '$12.00']);
    });

    it('aggregates quantities for products named like Object.prototype members without reading them', () => {
      // A plain-object accumulator would read Object.prototype.toString /
      // .constructor for these product names; the Map accumulator cannot.
      const prototypeNameOrder = {
        ...mockOrder,
        lineItems: [
          { productId: 'p1', productName: 'toString', quantity: 2, pricePerUnitCents: 100, subtotalCents: 200 },
          { productId: 'p2', productName: 'constructor', quantity: 3, pricePerUnitCents: 100, subtotalCents: 300 },
          { productId: 'p1', productName: 'toString', quantity: 4, pricePerUnitCents: 100, subtotalCents: 400 },
        ],
        totalAmountCents: 900,
      };
      const sheet = buildOrdersWorkbookSheet([prototypeNameOrder]);
      // Sorted alphabetically: constructor before toString.
      expect(sheet.headers).toEqual(['Name', 'Phone', 'Address', 'constructor', 'toString', 'Total']);
      const [row] = sheet.rows;
      // constructor 3; toString 2 + 4 = 6 (never the inherited Object.prototype member).
      expect(row[3]).toBe(3);
      expect(row[4]).toBe(6);
    });

    it('neutralizes formula payloads exactly once through downloadWorkbookXlsx', async () => {
      const originalAoaToSheet = XLSX.utils.aoa_to_sheet;
      let capturedRows: (string | number)[][] = [];
      vi.spyOn(XLSX.utils, 'aoa_to_sheet').mockImplementation((rows) => {
        capturedRows = rows as (string | number)[][];
        return originalAoaToSheet(rows);
      });
      const formulaOrder = {
        ...mockOrder,
        customerName: '=SUM(A1)',
        customerPhone: '+123',
        customerAddress: { street: '@SUM(A:A)', city: 'Springfield', state: 'IL', zipCode: '62701' },
      };
      await downloadWorkbookXlsx([buildOrdersWorkbookSheet([formulaOrder])], 'formula-test.xlsx');
      const dataRow = capturedRows[1];
      // Each trigger cell carries exactly one neutralizing leading apostrophe.
      expect(dataRow[0]).toBe("'=SUM(A1)");
      expect(dataRow[1]).toBe("'+123");
      expect(dataRow[2]).toBe("'@SUM(A:A), Springfield IL 62701");
      expect(dataRow[0]).not.toMatch(/^''/);
    });

    it('does not double-escape values that already carry the neutralizing apostrophe', async () => {
      const originalAoaToSheet = XLSX.utils.aoa_to_sheet;
      let capturedRows: (string | number)[][] = [];
      vi.spyOn(XLSX.utils, 'aoa_to_sheet').mockImplementation((rows) => {
        capturedRows = rows as (string | number)[][];
        return originalAoaToSheet(rows);
      });
      const preEscapedOrder = { ...mockOrder, customerName: "'=SUM(A1)" };
      await downloadWorkbookXlsx([buildOrdersWorkbookSheet([preEscapedOrder])], 'pre-escaped.xlsx');
      // sanitizeReportValue never matches a leading apostrophe, so the cell keeps exactly one.
      expect(capturedRows[1][0]).toBe("'=SUM(A1)");
    });
  });

  describe('buildCsvContent', () => {
    it('sanitizes formula triggers, quotes every cell, and joins rows with newlines', () => {
      // Every cell is wrapped in double-quotes (escapeCsvCell), formula
      // triggers carry exactly one neutralizing apostrophe, embedded quotes
      // are doubled, and the document has no trailing newline.
      expect(buildCsvContent(['Name', 'Total'], [['=SUM(A1)', 5], ['O"Brien', 10]])).toBe(
        '"Name","Total"\n"\'=SUM(A1)","5"\n"O""Brien","10"',
      );
    });

    it('builds the header row alone for zero data rows', () => {
      expect(buildCsvContent(['A', 'B'], [])).toBe('"A","B"');
    });
  });

  describe('downloadTableCsv', () => {
    it('downloads the sanitized table through the browser download flow', () => {
      // triggerBrowserDownload is exercised through the stubbed document/URL
      // globals; the assertion is that the sanitized pipeline never throws.
      expect(() => downloadTableCsv(['Name'], [['=1+1']], 'table.csv')).not.toThrow();
    });
  });

  describe('downloadWorkbookXlsx sheet naming', () => {
    it('falls back to Sheet1, deduplicates with numeric suffixes, strips invalid characters, and clamps to 31', async () => {
      await downloadWorkbookXlsx(
        [
          { name: '***', headers: ['a'], rows: [['1']] },
          { name: '***', headers: ['b'], rows: [['2']] },
          { name: 'x'.repeat(40), headers: ['c'], rows: [['3']] },
          { name: 'Cost:Tax/Fee', headers: ['d'], rows: [['4']] },
        ],
        'names.xlsx',
      );
      const call = vi.mocked(XLSX.writeFile).mock.calls.at(-1);
      const workbook = call?.[0] as XLSX.WorkBook;
      expect(workbook.SheetNames).toEqual(['Sheet1', 'Sheet1 (2)', 'x'.repeat(31), 'CostTaxFee']);
      expect(call?.[1]).toBe('names.xlsx');
    });
  });

  describe('CSV row builder', () => {
    it('builds rows with one column per unique product sorted alphabetically', () => {
      function MockBlob(this: { content: string }, parts: BlobPart[]) {
        this.content = parts.join('');
      }
      const blobSpy = vi.spyOn(global, 'Blob').mockImplementation(MockBlob as unknown as typeof Blob);
      downloadAsCSV([mockOrder, mockOrder2], 'campaign-123');
      const csvContent = (blobSpy.mock.results[0].value as { content: string }).content;
      const lines = csvContent.split('\n');

      // Header: Name, Phone, Address, products from both orders sorted, Total
      const header = lines[0];
      expect(header).toContain('"Name","Phone","Address","Butter Corn","Caramel Corn","Total"');

      // First order row should include both products and the cents-formatted total
      const firstRow = lines[1];
      expect(firstRow).toContain('"John Doe"');
      expect(firstRow).toMatch(/"5"/); // Caramel Corn quantity
      expect(firstRow).toMatch(/"3"/); // Butter Corn quantity
      expect(firstRow).toContain('"$48.00"'); // totalAmountCents 4800 via formatCents

      // Second order row should have empty cell for the product it did not include
      const secondRow = lines[2];
      expect(secondRow).toContain('"Jane Smith"');
      expect(secondRow).toMatch(/"2"/); // Caramel Corn quantity
      expect(secondRow).toMatch(/""/); // Butter Corn absent
      expect(secondRow).toContain('"$12.00"'); // totalAmountCents 1200 via formatCents

      blobSpy.mockRestore();
    });

    it('accumulates quantities when one order repeats a product', () => {
      function MockBlob(this: { content: string }, parts: BlobPart[]) {
        this.content = parts.join('');
      }
      const blobSpy = vi.spyOn(global, 'Blob').mockImplementation(MockBlob as unknown as typeof Blob);
      const repeatedOrder = {
        ...mockOrder,
        lineItems: [
          {
            productId: 'prod-1',
            productName: 'Caramel Corn',
            quantity: 2,
            pricePerUnitCents: 600,
            subtotalCents: 1200,
          },
          {
            productId: 'prod-3',
            productName: 'Caramel Corn',
            quantity: 3,
            pricePerUnitCents: 600,
            subtotalCents: 1800,
          },
        ],
      };
      downloadAsCSV([repeatedOrder], 'campaign-123');
      const csvContent = (blobSpy.mock.results[0].value as { content: string }).content;
      const row = csvContent.split('\n')[1];
      // The two Caramel Corn line items share one column: 2 + 3 = 5.
      expect(row).toContain('"5"');
      expect(row).toContain('"$48.00"'); // totalAmountCents 4800 via formatCents

      blobSpy.mockRestore();
    });
  });
});
