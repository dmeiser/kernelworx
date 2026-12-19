/**
 * The primitives the browser report writers share.
 *
 * `sanitizeReportValue` is the formula guard: a name a volunteer typed that starts
 * with `=`, `+`, `-`, `@`, a tab or a carriage return must reach a spreadsheet as
 * text, not as a formula the reader's machine runs. `downloadBlob` is the download
 * seam: the object URL is revoked even when the click itself fails, because a blob
 * URL never revoked keeps a customer list addressable for the life of the tab.
 */

import { describe, it, expect, vi } from 'vitest';
import { downloadBlob, sanitizeReportValue } from './reportExport';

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
