/**
 * The print sheet for an assembled report (checklist §7.4.1, BROWSER §6).
 *
 * Print is the one control that produces no file, so what it must produce is a
 * document the screen cannot be contradicted by: the same rows, the same totals,
 * the same scope, filters, generation instant and record count the screen shows.
 * These checks read that document as text, because its value is not its markup —
 * it is that a figure printed on paper matches the figure on the screen.
 */

import { describe, expect, it } from 'vitest';
import { reportPrintHtml } from '../src/lib/reportPrint';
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
    // Money prints in dollars, quantities as numbers, and a null cell prints empty.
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
    // A table with no totals prints no totals row at all — an empty tfoot reads as zero.
    expect(html).not.toContain('<tfoot>');
  });
  it('prints which finalization a historical report describes', () => {
    // A printed sheet leaves the screen, and the version its figures were frozen at is
    // the one thing a reader cannot recover from the paper.
    const html = reportPrintHtml('Show & Sell', { ...ENVELOPE, header: { ...ENVELOPE.header, finalizationId: 'FINAL#2' } }, [
      { caption: 'Sales', table: ENVELOPE.table },
    ]);

    expect(html).toContain('<li>Finalization FINAL#2</li>');
  });

  it('escapes a value that carries markup', () => {
    // The sheet is a real HTML document opened in a browser; a product name or buyer
    // name containing a tag would otherwise be markup the reader's browser executes.
    const table = { ...ENVELOPE.table, rows: [{ ...ENVELOPE.table.rows[0], productId: '<script>' } as never] };
    const html = reportPrintHtml('Sellers', { ...ENVELOPE, table }, [{ caption: 'Sellers', table }]);

    expect(html).toContain('&lt;script&gt;');
    expect(html).not.toContain('<script>');
  });

  it('prints no heading for a table with no caption', () => {
    // A one-table report has nothing to name: the page title is the caption. An empty
    // <h2> is a blank heading on the sheet, and a screen-reader announcement of nothing.
    const html = reportPrintHtml('We Owe', { ...ENVELOPE, table: ENVELOPE.table }, [{ caption: '', table: ENVELOPE.table }]);

    expect(html).not.toContain('<h2>');
    expect(html).toContain('<table>');
  });

  
});
