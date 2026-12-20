import type { GqlOrder, GqlAddress } from '../types';

type ReportOrder = Pick<GqlOrder, 'customerName' | 'customerPhone' | 'customerAddress' | 'lineItems' | 'totalAmount'>;

function formatPhone(phone?: string): string {
  if (!phone) return '';
  const digits = phone.replace(/\D/g, '');
  if (digits.length === 10) {
    return `(${digits.slice(0, 3)}) ${digits.slice(3, 6)}-${digits.slice(6)}`;
  }
  if (digits.length === 11) {
    const last10 = digits.slice(-10);
    return `(${last10.slice(0, 3)}) ${last10.slice(3, 6)}-${last10.slice(6)}`;
  }
  return phone;
}

function formatAddress(address?: GqlAddress | null): string {
  if (!address) return '';
  const cityStateZip = [address.city, address.state, address.zipCode].filter(Boolean).join(' ');
  return [address.street, cityStateZip].filter(Boolean).join(', ');
}

function getUniqueProducts(orders: ReportOrder[]): string[] {
  return Array.from(new Set(orders.flatMap((order) => order.lineItems.map((item) => item.productName)))).sort();
}

const FORMULA_TRIGGER_RE = /^(?:[\t\r\n]|\s*[=+\-@\u2212])/;

export function sanitizeReportValue(value: string | number): string | number {
  if (typeof value === 'string' && FORMULA_TRIGGER_RE.test(value.normalize('NFKC'))) {
    return `'${value}`;
  }
  return value;
}

function prepareReportData(orders: ReportOrder[]) {
  const allProducts = getUniqueProducts(orders);
  const headers: (string | number)[] = ['Name', 'Phone', 'Address', ...allProducts, 'Total'].map(sanitizeReportValue);

  const rows = [
    headers,
    ...orders.map((order) => {
      const quantities = order.lineItems.reduce<Record<string, number>>(
        (acc, item) => ({
          ...acc,
          [item.productName]: (acc[item.productName] || 0) + item.quantity,
        }),
        {},
      );

      const productCounts = allProducts.map((product) => quantities[product] || '');

      return [
        sanitizeReportValue(order.customerName),
        sanitizeReportValue(formatPhone(order.customerPhone ?? undefined)),
        sanitizeReportValue(formatAddress(order.customerAddress)),
        ...productCounts.map(sanitizeReportValue),
        order.totalAmount,
      ];
    }),
  ];

  return { headers, rows, allProducts };
}

function escapeCsvCell(value: string | number): string {
  const str = String(value);
  return `"${str.replace(/"/g, '""')}"`;
}

export function downloadAsCSV(orders: ReportOrder[], campaignId: string): void {
  const { rows } = prepareReportData(orders);

  const csv = rows.map((row) => row.map(escapeCsvCell).join(',')).join('\n');

  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
  const link = document.createElement('a');
  const url = URL.createObjectURL(blob);

  link.setAttribute('href', url);
  link.setAttribute('download', `campaign-${campaignId}.csv`);
  link.style.visibility = 'hidden';

  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}

export async function downloadAsXLSX(orders: ReportOrder[], campaignId: string): Promise<void> {
  const { rows } = prepareReportData(orders);

  const XLSX = await import('xlsx');

  const ws = XLSX.utils.aoa_to_sheet(rows);

  const colWidths = rows[0].map((_value: string | number, idx: number) => {
    let maxLength = String(rows[0][idx] || '').length;
    for (let i = 1; i < rows.length; i++) {
      const cellValue = String(rows[i][idx] || '');
      maxLength = Math.max(maxLength, cellValue.length);
    }
    return { wch: Math.min(maxLength + 2, 50) };
  });
  ws['!cols'] = colWidths;

  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(wb, ws, 'Orders');

  XLSX.writeFile(wb, `campaign-${campaignId}.xlsx`);
}

export function downloadBlob(blob: Blob, fileName: string): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = fileName;
  try {
    document.body.append(anchor);
    anchor.click();
  } finally {
    anchor.remove();
    URL.revokeObjectURL(url);
  }
}
