
import { describe, expect, it } from 'vitest';
import { reportPrintHtml } from '../src/lib/reportPrint';
import { WE_OWE_COLUMNS } from '../src/lib/weOweReport';
import type { ReportEnvelope } from '../src/lib/reportModel';

const ENVELOPE: ReportEnvelope = {
  header: {
    report: 'inventory',
    scope: { unitCampaignId: 'UNITCAMP#fall', profileId: 'PROFILE#devon' },
    filters: ['product popcorn'],
    generatedAt: '2026-03-04T15:00:00.000Z',
    sourceVersions: { 'balance:a': 3, 'custody:b': 1 },
    finalizationId: 'FINAL#2',
  },
  table: {
    columns: [
      { key: 'productId', label: 'Product', kind: 'id' },
      { key: 'kernelPhysicalQty', label: 'Kernel stock', kind: 'qty' },
      { key: 'valueCents', label: 'Value', kind: 'cents' },
    ],
    rows: [
      { productId: 'PROD#cheese', kernelPhysicalQty: 30, valueCents: 4500 },
      { productId: 'PROD#caramel', kernelPhysicalQty: null, valueCents: 0 },
    ],
    totals: [
      { key: 'kernelPhysicalQty', label: 'Kernel stock', kind: 'qty', value: 30 },
      { key: 'valueCents', label: 'Value', kind: 'cents', value: 4500 },
    ],
  },
};

describe('reportPrintHtml', () => {
  it('carries the report’s own header line: scope, filters, generation, records, and finalization', () => {
    const html = reportPrintHtml('Inventory and Council Needs', ENVELOPE, [{ caption: 'Products', table: ENVELOPE.table }]);

    expect(html).toContain('<h1>Inventory and Council Needs</h1>');
    expect(html).toContain('Scope Unit Campaign UNITCAMP#fall · Profile PROFILE#devon');
    expect(html).toContain('Filters product popcorn');
    expect(html).toContain('Generated 2026-03-04T15:00:00.000Z');
    expect(html).toContain('Assembled from 2 source records');
    expect(html).toContain('Finalization FINAL#2');
  });

  it('prints every section with its caption, its rows, and the totals it was assembled with', () => {
    const custody = {
      columns: [
        { key: 'profileId', label: 'Scout', kind: 'text' as const },
        { key: 'withScoutQty', label: 'With Scout', kind: 'qty' as const },
      ],
      rows: [{ profileId: 'Devon Scout', withScoutQty: 10 }],
      totals: [{ key: 'withScoutQty', label: 'With Scout', kind: 'qty' as const, value: 10 }],
    };

    const html = reportPrintHtml('Inventory', ENVELOPE, [
      { caption: 'Products', table: ENVELOPE.table },
      { caption: 'With Scout', table: custody },
    ]);

    expect(html).toContain('<h2 id="section-1">Products</h2>');
    expect(html).toContain('<h2 id="section-2">With Scout</h2>');
    expect(html).toContain('<td>PROD#cheese</td>');
    expect(html).toContain('<td>Devon Scout</td>');
    expect(html).toContain('<td>$45.00</td>');
    expect(html).toContain('<td></td>');
    expect(html).toContain('<tfoot><tr><td>Total</td><td>30</td><td>$45.00</td></tr></tfoot>');
    expect(html).toContain('<tfoot><tr><td>Total</td><td>10</td></tr></tfoot>');
  });

  it('escapes what a customer typed, so a name cannot become markup on the sheet', () => {
    const table = {
      columns: [{ key: 'buyerName', label: 'Buyer', kind: 'text' as const }],
      rows: [{ buyerName: '<img src=x onerror=alert(1)>' }],
      totals: [],
    };

    const html = reportPrintHtml('We Owe', { ...ENVELOPE, table }, [{ caption: 'Obligations', table }]);

    expect(html).toContain('&lt;img src=x onerror=alert(1)&gt;');
    expect(html).not.toContain('<img src=x');
    expect(html).not.toContain('<tfoot>');
  });
  it('prints which finalization a historical report describes', () => {
    const html = reportPrintHtml('Show & Sell', { ...ENVELOPE, header: { ...ENVELOPE.header, finalizationId: 'FINAL#2' } }, [
      { caption: 'Sales', table: ENVELOPE.table },
    ]);

    expect(html).toContain('<li>Finalization FINAL#2</li>');
  });

  it('escapes a value that carries markup', () => {
    const table = { ...ENVELOPE.table, rows: [{ ...ENVELOPE.table.rows[0], productId: '<script>' } as never] };
    const html = reportPrintHtml('Sellers', { ...ENVELOPE, table }, [{ caption: 'Sellers', table }]);

    expect(html).toContain('&lt;script&gt;');
    expect(html).not.toContain('<script>');
  });

  it('escapes single quotes along with HTML markup characters', () => {
    const table = {
      columns: [{ key: 'buyerName', label: 'Buyer', kind: 'text' as const }],
      rows: [{ buyerName: "O'Brien & Co" }],
      totals: [],
    };

    const html = reportPrintHtml('We Owe', { ...ENVELOPE, table }, [{ caption: 'Obligations', table }]);

    expect(html).toContain('<td>O&#39;Brien &amp; Co</td>');
  });

  it('prints no heading for a table with no caption', () => {
    const html = reportPrintHtml('We Owe', { ...ENVELOPE, table: ENVELOPE.table }, [{ caption: '', table: ENVELOPE.table }]);

    expect(html).not.toContain('<h2>');
    expect(html).toContain('<table>');
  });

  it('applies column display formatters instead of printing raw enum tokens', () => {
    const table = {
      columns: WE_OWE_COLUMNS,
      rows: [
        {
          showAndSellId: 'ev-1',
          productId: 'p-1',
          productName: 'Caramel',
          buyerName: 'Ada',
          originalQty: 2,
          fulfilledQty: 2,
          cancelledQty: 0,
          remainingQty: 0,
          reservedQty: 0,
          coveredQty: 0,
          uncoveredQty: 0,
          kernelFulfilledQty: 2,
          externalFulfilledQty: 0,
          status: 'CLOSED',
          closeReason: 'FULFILLED',
          valueCents: 0,
        },
        {
          showAndSellId: 'ev-1',
          productId: 'p-2',
          productName: 'Cheese',
          buyerName: 'Bo',
          originalQty: 2,
          fulfilledQty: 0,
          cancelledQty: 0,
          remainingQty: 2,
          reservedQty: 1,
          coveredQty: 1,
          uncoveredQty: 1,
          kernelFulfilledQty: 0,
          externalFulfilledQty: 0,
          status: 'OPEN',
          closeReason: '',
          valueCents: 1000,
        },
      ],
      totals: [],
    };

    const html = reportPrintHtml('We Owe', { ...ENVELOPE, table }, [{ caption: 'Obligations', table }]);

    expect(html).toContain('<td>Closed</td>');
    expect(html).toContain('<td>Fulfilled</td>');
    expect(html).toContain('<td>Open</td>');
    expect(html).not.toContain('<td>CLOSED</td>');
    expect(html).not.toContain('<td>FULFILLED</td>');
    expect(html).not.toContain('<td>OPEN</td>');
  });
});
