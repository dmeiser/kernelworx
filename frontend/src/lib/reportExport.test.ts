/**
 * The primitives the browser report writers share.
 *
 * `sanitizeReportValue` is the formula guard: a name a volunteer typed that starts
 * with `=`, `+`, `-`, `@`, a tab or a carriage return must reach a spreadsheet as
 * text, not as a formula the reader's machine runs. `downloadBlob` is the download
 * seam: the object URL is revoked even when the click itself fails, because a blob
 * URL never revoked keeps a customer list addressable for the life of the tab.
 */

import { readFileSync } from 'node:fs';
import { describe, it, expect, vi } from 'vitest';
import {
  downloadBlob,
  escapeHtml,
  quoteCsvCell,
  sanitizeReportValue,
  XLSX_MIME,
  xlsxBlob,
  xlsxColumnWidths,
} from './reportExport';

describe('sanitizeReportValue', () => {
  it('returns non-trigger strings and numbers unchanged', () => {
    expect(sanitizeReportValue('John Doe')).toBe('John Doe');
    expect(sanitizeReportValue('')).toBe('');
    expect(sanitizeReportValue(48.0)).toBe(48.0);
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

  it.each([
    ['LF (U+000A)', '\n=SUM(A1)'],
    ['fullwidth equals (U+FF1D)', '\uFF1DSUM(A1)'],
    ['fullwidth plus (U+FF0B)', '\uFF0B1+1'],
    ['fullwidth hyphen-minus (U+FF0D)', '\uFF0DSUM(A1)'],
    ['fullwidth commercial at (U+FF20)', '\uFF20SUM(A1)'],
    ['small equals (U+FE66)', '\uFE66SUM(A1)'],
    ['small plus (U+FE62)', '\uFE621+1'],
    ['small hyphen-minus (U+FE63)', '\uFE63SUM(A1)'],
    ['small commercial at (U+FE6B)', '\uFE6BSUM(A1)'],
    ['superscript plus (U+207A)', '\u207A1+1'],
    ['superscript minus (U+207B)', '\u207BSUM(A1)'],
    ['superscript equals (U+207C)', '\u207CSUM(A1)'],
    ['subscript plus (U+208A)', '\u208A1+1'],
    ['subscript minus (U+208B)', '\u208BSUM(A1)'],
    ['subscript equals (U+208C)', '\u208CSUM(A1)'],
    ['minus sign (U+2212)', '\u2212SUM(A1)'],
    ['leading space (U+0020) + equals', ' =SUM(A1)'],
    ['leading NBSP (U+00A0) + equals', '\u00A0=SUM(A1)'],
    ['leading ideographic space (U+3000) + equals', '\u3000=SUM(A1)'],
    ['leading space + fullwidth equals (U+FF1D)', ' \uFF1DSUM(A1)'],
    ['leading ideographic space (U+3000) + fullwidth plus (U+FF0B)', '\u3000\uFF0B1+1'],
  ])('neutralizes %s formula trigger prefix', (_name, input) => {
    expect(sanitizeReportValue(input)).toBe(`'${input}`);
  });
});

describe('downloadBlob', () => {
  it('names the download and revokes the object URL', () => {
    const revoked: string[] = [];
    const clicked: string[] = [];
    vi.stubGlobal('URL', {
      createObjectURL: vi.fn(() => 'blob:issued'),
      revokeObjectURL: vi.fn((url: string) => revoked.push(url)),
    });
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      clicked.push(this.download);
    });

    downloadBlob(new Blob(['x'], { type: 'text/csv' }), 'campaign-1.csv');

    expect(clicked).toEqual(['campaign-1.csv']);
    expect(revoked).toEqual(['blob:issued']);
    expect(document.querySelector('a[href="blob:issued"]')).toBeNull();
    click.mockRestore();
    vi.unstubAllGlobals();
  });

  it('revokes the URL even when the click fails', () => {
    const revoked: string[] = [];
    vi.stubGlobal('URL', {
      createObjectURL: vi.fn(() => 'blob:issued-again'),
      revokeObjectURL: vi.fn((url: string) => revoked.push(url)),
    });
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {
      throw new Error('the download was blocked');
    });

    expect(() => downloadBlob(new Blob(['x']), 'campaign-2.csv')).toThrow('the download was blocked');
    expect(revoked).toEqual(['blob:issued-again']);
    click.mockRestore();
    vi.unstubAllGlobals();
  });
});

describe('shared export and HTML escaping helpers', () => {
  it('builds XLSX blobs for both ArrayBuffer and Uint8Array with the shared MIME type', async () => {
    const buffer = new Uint8Array([1, 2, 3]).buffer;
    const bytes = new Uint8Array([4, 5, 6]);
    const fromBuffer = xlsxBlob(buffer);
    const fromBytes = xlsxBlob(bytes);
    expect(fromBuffer.type).toBe(XLSX_MIME);
    expect(fromBytes.type).toBe(XLSX_MIME);
    expect(fromBuffer.size).toBe(3);
    expect(fromBytes.size).toBe(3);
  });

  it('quotes CSV cells and doubles embedded quotes', () => {
    expect(quoteCsvCell('Robert "Bob" Smith')).toBe('"Robert ""Bob"" Smith"');
    expect(quoteCsvCell(42)).toBe('"42"');
    expect(quoteCsvCell('plain, value')).toBe('"plain, value"');
  });

  it('escapes HTML special characters including single quotes', () => {
    expect(escapeHtml(`<a href="x" title='y'>&</a>`)).toBe('&lt;a href=&quot;x&quot; title=&#39;y&#39;&gt;&amp;&lt;/a&gt;');
  });

  it('computes XLSX column widths with optional minimum width and max cap', () => {
    expect(xlsxColumnWidths([])).toEqual([]);
    expect(xlsxColumnWidths([['Name', 'Note'], ['Ada', 'x'.repeat(200)]])).toEqual([{ wch: 6 }, { wch: 50 }]);
    expect(xlsxColumnWidths([['Name', 'Note'], ['Ada', 'x'.repeat(200)]], 8)).toEqual([{ wch: 8 }, { wch: 50 }]);
  });

  it('keeps XLSX MIME, workbook assembly, CSV quoting, HTML escaping, and scope formatting single-sourced', () => {
    const xlsxMimeLiteral = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';
    expect(XLSX_MIME).toBe(xlsxMimeLiteral);
    const filesUsingSharedExport = [
      'src/lib/reportArtifacts.ts',
      'src/lib/reportXlsx.ts',
      'src/lib/campaignOrderReport.ts',
      'src/lib/sharedCampaignReportTables.ts',
      'src/lib/reportCsv.ts',
      'src/lib/reportPrint.ts',
      'src/lib/printDocuments.ts',
      'src/pages/CampaignReportsPage.tsx',
      'src/components/ReportMeta.tsx',
    ];
    for (const file of filesUsingSharedExport) {
      const source = readFileSync(file, 'utf8');
      expect(source, file).not.toContain(xlsxMimeLiteral);
      expect(source, file).not.toMatch(/replace\(\/"\/g,\s*'""'\)/);
      expect(source, file).not.toMatch(/function\s+(?:escapeHtml|escapeText|quoteField|escapeCsvCell)\b/);
      if (file !== 'src/lib/reportXlsx.ts') {
        expect(source, file).not.toMatch(/\b(?:book_new|aoa_to_sheet)\b/);
      }
      if (file === 'src/lib/reportPrint.ts' || file === 'src/components/ReportMeta.tsx') {
        expect(source, file).not.toContain('REPORT_SCOPE_FIELDS');
      }
    }
  });
});
