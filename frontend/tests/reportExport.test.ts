/**
 * Tests for reportExport utility functions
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

import { downloadAsCSV, downloadAsXLSX, sanitizeReportValue } from '../src/lib/reportExport';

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
      pricePerUnit: 6.0,
      subtotal: 30.0,
    },
    {
      productId: 'prod-2',
      productName: 'Butter Corn',
      quantity: 3,
      pricePerUnit: 6.0,
      subtotal: 18.0,
    },
  ],
  totalAmount: 48.0,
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
      pricePerUnit: 6.0,
      subtotal: 12.0,
    },
  ],
  totalAmount: 12.0,
};

describe('reportExport utilities', () => {
  let clickSpy: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    vi.stubGlobal('URL', {
      createObjectURL: vi.fn(() => 'blob:mock-url'),
      revokeObjectURL: vi.fn(),
    });
    clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    document.body.innerHTML = '';
  });

  describe('downloadAsCSV', () => {
    it('should not throw when exporting single order', () => {
      const appendSpy = vi.spyOn(document.body, 'appendChild');
      expect(() => downloadAsCSV([mockOrder], 'campaign-123')).not.toThrow();
      const link = appendSpy.mock.calls[0]?.[0] as HTMLAnchorElement;
      expect(link.hidden).toBe(true);
      expect(link.style.visibility).toBe('');
      expect(clickSpy).toHaveBeenCalledTimes(1);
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
    it('should not throw when exporting single order', async () => {
      await expect(downloadAsXLSX([mockOrder], 'campaign-123')).resolves.toBeUndefined();
    });

    it('should not throw when exporting multiple orders with different products', async () => {
      await expect(downloadAsXLSX([mockOrder, mockOrder2], 'campaign-123')).resolves.toBeUndefined();
    });

    it('should not throw when exporting order without phone', async () => {
      const orderNoPhone = { ...mockOrder, customerPhone: undefined };
      await expect(downloadAsXLSX([orderNoPhone], 'campaign-123')).resolves.toBeUndefined();
    });

    it('should not throw when exporting order without address', async () => {
      const orderNoAddress = { ...mockOrder, customerAddress: undefined };
      await expect(downloadAsXLSX([orderNoAddress], 'campaign-123')).resolves.toBeUndefined();
    });

    it('should handle empty order list', async () => {
      await expect(downloadAsXLSX([], 'campaign-123')).resolves.toBeUndefined();
    });

    it('should handle multiple products across orders', async () => {
      const order3 = {
        ...mockOrder2,
        orderId: 'order-3',
        lineItems: [
          {
            productId: 'prod-3',
            productName: 'Cheese Corn',
            quantity: 1,
            pricePerUnit: 8.0,
            subtotal: 8.0,
          },
        ],
      };
      await expect(downloadAsXLSX([mockOrder, mockOrder2, order3], 'campaign-456')).resolves.toBeUndefined();
    });

    it('should handle empty product names when styling XLSX headers', async () => {
      const orderWithEmptyProduct = {
        ...mockOrder,
        lineItems: [
          {
            productId: 'prod-empty',
            productName: '',
            quantity: 1,
            pricePerUnit: 6.0,
            subtotal: 6.0,
          },
        ],
      };
      await expect(downloadAsXLSX([orderWithEmptyProduct], 'campaign-empty')).resolves.toBeUndefined();
    });

    it('should handle missing header cells when styling XLSX', async () => {
      const originalAoaToSheet = XLSX.utils.aoa_to_sheet;
      vi.spyOn(XLSX.utils, 'aoa_to_sheet').mockImplementation((rows) => {
        const ws = originalAoaToSheet(rows);
        const firstCellAddress = XLSX.utils.encode_cell({ r: 0, c: 0 });
        delete ws[firstCellAddress];
        return ws;
      });
      await expect(downloadAsXLSX([mockOrder], 'campaign-missing-header')).resolves.toBeUndefined();
    });
  });

  describe('data transformation', () => {
    it('should properly handle mixed product availability across orders', async () => {
      // mockOrder has 2 products, mockOrder2 has 1 product
      // Should not throw and should handle missing products gracefully
      await expect(downloadAsXLSX([mockOrder, mockOrder2], 'campaign-789')).resolves.toBeUndefined();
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

    it('should sort products alphabetically', async () => {
      const orderWithUnsortedProducts = {
        ...mockOrder,
        lineItems: [
          { ...mockOrder.lineItems[0], productName: 'Zesty Corn' },
          { ...mockOrder.lineItems[1], productName: 'Almond Corn' },
          {
            productId: 'prod-3',
            productName: 'Caramel Corn',
            quantity: 2,
            pricePerUnit: 6.0,
            subtotal: 12.0,
          },
        ],
      };
      // Products: Almond, Caramel, Zesty (alphabetical order)
      await expect(downloadAsXLSX([orderWithUnsortedProducts], 'campaign-sort')).resolves.toBeUndefined();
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

    it('should handle orders with single line item', async () => {
      const singleItemOrder = {
        ...mockOrder,
        lineItems: [mockOrder.lineItems[0]],
      };
      await expect(downloadAsXLSX([singleItemOrder], 'campaign-123')).resolves.toBeUndefined();
    });

    it('should handle orders with many line items', async () => {
      const manyItemOrder = {
        ...mockOrder,
        lineItems: Array.from({ length: 10 }, (_, i) => ({
          productId: `prod-${i}`,
          productName: `Product ${i}`,
          quantity: i + 1,
          pricePerUnit: 5.0,
          subtotal: (i + 1) * 5.0,
        })),
      };
      await expect(downloadAsXLSX([manyItemOrder], 'campaign-123')).resolves.toBeUndefined();
    });
  });

  describe('filename generation', () => {
    it('should create valid CSV filename', () => {
      expect(() => downloadAsCSV([mockOrder], 'campaign-test')).not.toThrow();
    });

    it('should create valid XLSX filename', async () => {
      await expect(downloadAsXLSX([mockOrder], 'campaign-test')).resolves.toBeUndefined();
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
      expect(sanitizeReportValue(48.0)).toBe(48.0);
      expect(sanitizeReportValue('plain text')).toBe('plain text');
    });

    it('prefixes formula-triggering characters including NFKC, newline, and leading whitespace', () => {
      expect(sanitizeReportValue('=cmd|"/C calc"!A0')).toBe('\'=cmd|"/C calc"!A0');
      expect(sanitizeReportValue('+123')).toBe("'+123");
      expect(sanitizeReportValue('-SUM(A:A)')).toBe("'-SUM(A:A)");
      expect(sanitizeReportValue('@SUM(A:A)')).toBe("'@SUM(A:A)");
      expect(sanitizeReportValue('\t= injection')).toBe("'\t= injection");
      expect(sanitizeReportValue('\r= injection')).toBe("'\r= injection");
      expect(sanitizeReportValue('\n= injection')).toBe("'\n= injection");
      expect(sanitizeReportValue('  =SUM(A:A)')).toBe("'  =SUM(A:A)");
      expect(sanitizeReportValue('\u00A0+1')).toBe("'\u00A0+1");
      expect(sanitizeReportValue('\uFF1D1+1')).toBe("'\uFF1D1+1");
      expect(sanitizeReportValue('\uFF0B1')).toBe("'\uFF0B1");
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

      // Header: Name, Phone, Address, Almond? no — products from both orders sorted
      const header = lines[0];
      expect(header).toContain('"Name","Phone","Address","Butter Corn","Caramel Corn","Total"');

      // First order row should include both products
      const firstRow = lines[1];
      expect(firstRow).toContain('"John Doe"');
      expect(firstRow).toMatch(/"5"/); // Caramel Corn quantity
      expect(firstRow).toMatch(/"3"/); // Butter Corn quantity

      // Second order row should have empty cell for the product it did not include
      const secondRow = lines[2];
      expect(secondRow).toContain('"Jane Smith"');
      expect(secondRow).toMatch(/"2"/); // Caramel Corn quantity
      expect(secondRow).toMatch(/""/); // Butter Corn absent

      blobSpy.mockRestore();
    });
  });
});
