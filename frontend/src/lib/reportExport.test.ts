/**
 * Report export tests
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { downloadAsCSV, downloadAsXLSX, formatCents, formatCentsDecimal } from './reportExport';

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
