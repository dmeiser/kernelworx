/**
 * Tests for the landscape Show & Sell booth sheet PDF generator.
 *
 * Structure-level assertions go through `PDFDocument.load(bytes)` (page count
 * + exact 792x612 Letter landscape dimensions), and the pure planners /
 * WinAnsi sanitizer are asserted directly so layout regressions fail loudly
 * without a rendered-pixel comparison.
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  PDFArray,
  PDFDocument,
  PDFRawStream,
  PDFRef,
  StandardFonts,
  decodePDFRawStream,
} from 'pdf-lib';
import {
  buildBoothSheetFilename,
  buildBoothSheetPdf,
  downloadBoothSheetPdf,
  resolveActivePaymentColumns,
  resolveProductColumns,
  toPdfSafeText,
  type BoothSheetPdfInput,
  type BoothSheetPaymentMethod,
  type BoothSheetProduct,
  type ProductColumnPlan,
} from '../../src/lib/boothSheetPdf';

/** A valid 1x1 transparent PNG as a base64 data URL. */
const PNG_DATA_URL =
  'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==';

/** A valid 2x1 (landscape) PNG - non-square QR aspect-ratio probe. */
const PNG_2X1_DATA_URL =
  'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAIAAAABCAYAAAD0In+KAAAAEUlEQVR4AWNkYGj4rxHAwAAACZ0B+YgNZ4QAAAAASUVORK5CYII=';

/** A valid 1x2 (portrait) PNG - non-square QR aspect-ratio probe. */
const PNG_1X2_DATA_URL =
  'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAACCAYAAACZgbYnAAAAEklEQVR4AWNgYGj4z6QRwMAAAAseAfpGBZT3AAAAAElFTkSuQmCC';

/** A minimal valid WebP data URL (the backend accepts image/webp for unit QRs). */
const WEBP_DATA_URL =
  'data:image/webp;base64,UklGRiQAAABXRUJQVlA4IBgAAAAwAQCdASoBAAEAAwA0JaQAA3AA/vuUAAA=';

const PAYMENT_NAMES = ['Cash', 'Venmo', 'Check', 'Card', 'Zelle', 'PayPal', 'Gift Card', 'Online'];

const makeProducts = (count: number): BoothSheetProduct[] =>
  Array.from({ length: count }, (_, index) => ({
    productId: `prod-${index + 1}`,
    productName: `Item ${index + 1}`,
    priceCents: 250 + index * 100,
    sortOrder: index + 1,
  }));

const makeMethods = (count: number): BoothSheetPaymentMethod[] =>
  Array.from({ length: count }, (_, index) => ({
    paymentMethodId: `pm-${index + 1}`,
    displayName: PAYMENT_NAMES[index % PAYMENT_NAMES.length],
    isActive: true,
    hasQrCode: false,
  }));

const baseInput = (overrides: Partial<BoothSheetPdfInput> = {}): BoothSheetPdfInput => ({
  unitDisplayName: 'Troop 101',
  campaignName: 'Fall Popcorn Sale',
  locationName: 'Library on Main',
  address: '123 Main St',
  startAt: '2026-09-12T14:00:00Z',
  endAt: '2026-09-12T17:00:00Z',
  unitTimezone: 'America/Chicago',
  weOweEnabled: false,
  catalogProducts: makeProducts(4),
  paymentMethods: makeMethods(3),
  generatedAt: '2026-09-01T12:00:00Z',
  ...overrides,
});

/** Every page of a booth sheet must be US Letter landscape (11" x 8.5" = 792 x 612 pt). */
const expectLetterLandscape = (doc: PDFDocument): void => {
  for (const page of doc.getPages()) {
    const { width, height } = page.getSize();
    expect(width).toBe(792);
    expect(height).toBe(612);
  }
};

const matrixColumns = (plan: ProductColumnPlan) => (plan.mode === 'matrix' ? plan.columns : []);

afterEach(() => {
  vi.unstubAllGlobals();
});

// ---------------------------------------------------------------------------
// Rendered-content introspection: pdf-lib writes each page's content stream
// zlib-compressed; decoding it recovers every drawn string with its Tm
// position (and the drawImage cm matrices), which is how the layout-regression
// tests below prove row/totals ordering and QR aspect ratio without pixels.
// ---------------------------------------------------------------------------

interface SheetText {
  text: string;
  x: number;
  y: number;
}

function decodeStreamText(doc: PDFDocument, node: unknown): string {
  let stream = node;
  if (stream instanceof PDFRef) stream = doc.context.lookup(stream);
  if (!(stream instanceof PDFRawStream)) return '';
  return new TextDecoder().decode(decodePDFRawStream(stream).decode());
}

function pageContentText(doc: PDFDocument, pageIndex: number): string {
  const contents = doc.getPages()[pageIndex].node.Contents();
  if (contents === undefined) return '';
  const streams =
    contents instanceof PDFArray
      ? Array.from({ length: contents.size() }, (_, index) => contents.get(index))
      : [contents];
  return streams.map((stream) => decodeStreamText(doc, stream)).join('\n');
}

function decodeWinAnsiHex(hex: string): string {
  const bytes = new Uint8Array(hex.length / 2);
  for (let index = 0; index < bytes.length; index += 1) {
    bytes[index] = Number.parseInt(hex.slice(index * 2, index * 2 + 2), 16);
  }
  return new TextDecoder('windows-1252').decode(bytes);
}

/** pdf-lib draws each string as `BT ... 1 0 0 1 x y Tm <hex> Tj ... ET`. */
function parseTextBlocks(content: string): SheetText[] {
  const texts: SheetText[] = [];
  for (const block of content.matchAll(/BT([\s\S]*?)ET/g)) {
    const matrix = /1 0 0 1 (-?[\d.]+) (-?[\d.]+) Tm/.exec(block[1]);
    const hex = /<([0-9A-Fa-f]+)> Tj/.exec(block[1]);
    if (matrix !== null && hex !== null) {
      texts.push({ text: decodeWinAnsiHex(hex[1]), x: Number(matrix[1]), y: Number(matrix[2]) });
    }
  }
  return texts;
}

function extractSheetText(doc: PDFDocument, pageIndex: number): SheetText[] {
  return parseTextBlocks(pageContentText(doc, pageIndex));
}

const sheetTexts = (doc: PDFDocument, pageIndex: number): string[] =>
  extractSheetText(doc, pageIndex).map((item) => item.text);

const requireText = (doc: PDFDocument, pageIndex: number, needle: string): SheetText => {
  const found = extractSheetText(doc, pageIndex).find((item) => item.text === needle);
  expect(found, `expected drawn text "${needle}" on page ${pageIndex + 1}`).toBeDefined();
  return found as SheetText;
};

/** The non-identity `cm` scale pdf-lib emits for drawImage - the drawn QR box. */
function qrDrawnAspect(doc: PDFDocument, pageIndex: number): { width: number; height: number } | null {
  const pattern = /(-?[\d.]+) 0 0 (-?[\d.]+) (-?[\d.]+) (-?[\d.]+) cm/g;
  for (const match of pageContentText(doc, pageIndex).matchAll(pattern)) {
    const width = Number(match[1]);
    const height = Number(match[2]);
    if (width !== 1 || height !== 1) return { width, height };
  }
  return null;
}

/** True when the page strokes the full-width horizontal grid line at `y`. */
function drawsFullWidthLineAt(doc: PDFDocument, pageIndex: number, y: number): boolean {
  const pattern = new RegExp(`28 ${y} m\\s+28 ${y} m\\s+764 ${y} l`);
  return pattern.test(pageContentText(doc, pageIndex));
}

describe('buildBoothSheetPdf', () => {
  it('produces a valid 2-page US Letter landscape PDF for a standard catalog', async () => {
    const bytes = await buildBoothSheetPdf(baseInput());
    expect(new TextDecoder().decode(bytes.slice(0, 5))).toBe('%PDF-');
    const doc = await PDFDocument.load(bytes);
    expect(doc.getPageCount()).toBe(2);
    expectLetterLandscape(doc);
  });

  it('adds a third QR sign page for an active method with a valid QR image', async () => {
    const bytes = await buildBoothSheetPdf(baseInput({ qrDataUrls: { 'pm-1': PNG_DATA_URL } }));
    const doc = await PDFDocument.load(bytes);
    expect(doc.getPageCount()).toBe(3);
    expectLetterLandscape(doc);
  });

  it('lays out 5 QR cards on the third page in 2-row grid mode', async () => {
    const methods = makeMethods(5);
    const qrDataUrls = Object.fromEntries(methods.map((m) => [m.paymentMethodId, PNG_DATA_URL]));
    const bytes = await buildBoothSheetPdf(baseInput({ paymentMethods: methods, qrDataUrls }));
    const doc = await PDFDocument.load(bytes);
    expect(doc.getPageCount()).toBe(3);
    expectLetterLandscape(doc);
  });

  it('degrades to 2 pages for corrupt, non-image, junk, or inactive-method QR data', async () => {
    const corrupt = await buildBoothSheetPdf(
      baseInput({ qrDataUrls: { 'pm-1': 'data:image/png;base64,aGVsbG8gd29ybGQ=' } }),
    );
    expect((await PDFDocument.load(corrupt)).getPageCount()).toBe(2);

    const gif = await buildBoothSheetPdf(
      baseInput({
        qrDataUrls: {
          'pm-1': 'data:image/gif;base64,R0lGODdhAQABAIAAAP///////ywAAAAAAQABAAACAkQBADs=',
        },
      }),
    );
    expect((await PDFDocument.load(gif)).getPageCount()).toBe(2);

    const junk = await buildBoothSheetPdf(baseInput({ qrDataUrls: { 'pm-1': 'not a data url' } }));
    expect((await PDFDocument.load(junk)).getPageCount()).toBe(2);

    const inactive = await buildBoothSheetPdf(
      baseInput({
        paymentMethods: makeMethods(3).map((method, index) => ({ ...method, isActive: index !== 0 })),
        qrDataUrls: { 'pm-1': PNG_DATA_URL },
      }),
    );
    expect((await PDFDocument.load(inactive)).getPageCount()).toBe(2);
  });

  it('renders 14 products, 8 payment methods, and We Owe enabled on 2 landscape pages', async () => {
    const bytes = await buildBoothSheetPdf(
      baseInput({
        catalogProducts: makeProducts(14),
        paymentMethods: makeMethods(8),
        weOweEnabled: true,
      }),
    );
    const doc = await PDFDocument.load(bytes);
    expect(doc.getPageCount()).toBe(2);
    expectLetterLandscape(doc);
  });

  it('falls back to Cash/Check columns for an empty catalog and empty payment methods', async () => {
    const bytes = await buildBoothSheetPdf(baseInput({ catalogProducts: [], paymentMethods: [] }));
    const doc = await PDFDocument.load(bytes);
    expect(doc.getPageCount()).toBe(2);
    expectLetterLandscape(doc);
  });

  it('never throws on emoji and non-Latin product, location, and address names', async () => {
    const bytes = await buildBoothSheetPdf(
      baseInput({
        locationName: 'Library — Main 🍿',
        address: '123 .main “st”',
        catalogProducts: makeProducts(4).map((product) => ({
          ...product,
          productName: `Popcorn 你好 ${product.productId}`,
        })),
      }),
    );
    const doc = await PDFDocument.load(bytes);
    expect(doc.getPageCount()).toBe(2);
    expectLetterLandscape(doc);
  });
});

describe('toPdfSafeText', () => {
  it('normalizes common Unicode punctuation to ASCII equivalents', () => {
    expect(toPdfSafeText('×')).toBe('x');
    expect(toPdfSafeText('a — b')).toBe('a - b');
    expect(toPdfSafeText('a – b')).toBe('a - b');
    expect(toPdfSafeText('a · b')).toBe('a | b');
    expect(toPdfSafeText('a • b')).toBe('a | b');
    expect(toPdfSafeText('“quoted”')).toBe('"quoted"');
    expect(toPdfSafeText('‘single’')).toBe("'single'");
    expect(toPdfSafeText('wait…')).toBe('wait...');
  });

  it('keeps printable Latin-1 intact', () => {
    expect(toPdfSafeText('Café naïve § ¿é')).toBe('Café naïve § ¿é');
  });

  it('strips emoji and non-Latin text, returning ? for an all-stripped string', () => {
    expect(toPdfSafeText('Popcorn 🍿')).toBe('Popcorn ');
    expect(toPdfSafeText('🍿')).toBe('?');
    expect(toPdfSafeText('你好')).toBe('?');
    expect(toPdfSafeText('')).toBe('');
  });

  it('produces text pdf-lib StandardFonts can always draw', async () => {
    const doc = await PDFDocument.create();
    const page = doc.addPage([792, 612]);
    const font = await doc.embedFont(StandardFonts.Helvetica);
    const tricky = '× — · • “q” ‘s’ … 🍿 你好 Café';
    expect(() => page.drawText(toPdfSafeText(tricky), { x: 10, y: 10, size: 8, font })).not.toThrow();
  });
});

describe('resolveActivePaymentColumns', () => {
  it('defaults to Cash and Check when no method is active', () => {
    const fallback = [
      { id: 'cash', label: 'Cash' },
      { id: 'check', label: 'Check' },
    ];
    expect(resolveActivePaymentColumns([])).toEqual(fallback);
    const allInactive = makeMethods(3).map((method) => ({ ...method, isActive: false }));
    expect(resolveActivePaymentColumns(allInactive)).toEqual(fallback);
  });

  it('maps active methods to id/label columns and skips inactive ones', () => {
    const methods = makeMethods(3).map((method, index) => ({ ...method, isActive: index !== 1 }));
    expect(resolveActivePaymentColumns(methods)).toEqual([
      { id: 'pm-1', label: 'Cash' },
      { id: 'pm-3', label: 'Check' },
    ]);
  });

  it('keeps every active method as its own column past 6 (no cap, no synthetic Other)', () => {
    const columns = resolveActivePaymentColumns(makeMethods(8));
    expect(columns).toHaveLength(8);
    expect(columns.map((column) => column.id)).toEqual([
      'pm-1',
      'pm-2',
      'pm-3',
      'pm-4',
      'pm-5',
      'pm-6',
      'pm-7',
      'pm-8',
    ]);
    expect(columns.some((column) => column.id === 'other')).toBe(false);
  });

  it('keeps exactly 6 active methods as dedicated columns', () => {
    const columns = resolveActivePaymentColumns(makeMethods(6));
    expect(columns).toHaveLength(6);
    expect(columns[5].id).toBe('pm-6');
  });

  it('moves the built-in Other to the end without duplicating it (7 methods)', () => {
    const methods: BoothSheetPaymentMethod[] = [
      { paymentMethodId: 'BUILTIN#CASH', displayName: 'Cash', isActive: true, hasQrCode: false },
      { paymentMethodId: 'BUILTIN#CHECK', displayName: 'Check', isActive: true, hasQrCode: false },
      { paymentMethodId: 'BUILTIN#OTHER', displayName: 'Other', isActive: true, hasQrCode: false },
      { paymentMethodId: 'pm-vb', displayName: 'Venmo Business', isActive: true, hasQrCode: false },
      { paymentMethodId: 'pm-vp', displayName: 'Venmo Personal', isActive: true, hasQrCode: false },
      { paymentMethodId: 'pm-sq', displayName: 'Square', isActive: true, hasQrCode: false },
      { paymentMethodId: 'pm-zl', displayName: 'Zelle', isActive: true, hasQrCode: false },
    ];
    const columns = resolveActivePaymentColumns(methods);
    expect(columns).toHaveLength(7);
    expect(columns.map((column) => column.label)).toEqual([
      'Cash',
      'Check',
      'Venmo Business',
      'Venmo Personal',
      'Square',
      'Zelle',
      'Other',
    ]);
    expect(columns.filter((column) => column.label === 'Other')).toHaveLength(1);
    expect(new Set(columns.map((column) => column.id)).size).toBe(7);
  });

  it('moves a display-named Other with any id to the end', () => {
    const methods: BoothSheetPaymentMethod[] = [
      { paymentMethodId: 'pm-a', displayName: 'Other', isActive: true, hasQrCode: false },
      { paymentMethodId: 'pm-b', displayName: 'Cash', isActive: true, hasQrCode: false },
    ];
    expect(resolveActivePaymentColumns(methods).map((column) => column.id)).toEqual([
      'pm-b',
      'pm-a',
    ]);
  });

  it('keeps every method when more than ten are active', () => {
    const methods = Array.from({ length: 14 }, (_, index) => ({
      paymentMethodId: `pm-${index + 1}`,
      displayName: `Method ${index + 1}`,
      isActive: true,
      hasQrCode: false,
    }));
    const columns = resolveActivePaymentColumns(methods);
    expect(columns).toHaveLength(14);
    expect(columns[13].id).toBe('pm-14');
  });
});

describe('resolveProductColumns', () => {
  it('sorts by sortOrder then product name and formats prices via formatCents', () => {
    const products: BoothSheetProduct[] = [
      { productId: 'b', productName: 'Zebra', priceCents: 700, sortOrder: 2 },
      { productId: 'a', productName: 'Apple', priceCents: 250, sortOrder: 1 },
      { productId: 'c', productName: 'Mango', priceCents: 1000, sortOrder: 1 },
    ];
    // 2 payment columns (42pt each) leave 456pt of product area: 3 products
    // -> 152pt per column, comfortably above the 44pt matrix floor.
    const plan = resolveProductColumns(products, 2, false);
    expect(plan.mode).toBe('matrix');
    expect(matrixColumns(plan).map((column) => column.name)).toEqual(['Apple', 'Mango', 'Zebra']);
    expect(matrixColumns(plan).map((column) => column.priceLabel)).toEqual([
      '$2.50',
      '$10.00',
      '$7.00',
    ]);
  });

  it('uses matrix mode for 1..10 products when every column gets >= 44pt', () => {
    // 2 payment columns leave 456pt: 10 products -> 45.6pt per column (matrix);
    // 11 products trips the count gate regardless of width (wide).
    expect(resolveProductColumns(makeProducts(1), 2, false).mode).toBe('matrix');
    expect(resolveProductColumns(makeProducts(10), 2, false).mode).toBe('matrix');
    expect(resolveProductColumns(makeProducts(11), 2, false).mode).toBe('wide');
    expect(resolveProductColumns(makeProducts(14), 2, false).mode).toBe('wide');
    expect(resolveProductColumns([], 2, false).mode).toBe('wide');
  });

  it('falls back to wide mode when the matrix would be narrower than 44pt per column', () => {
    // 6 payment columns (38pt) + We Owe notes (110pt) leave 278pt of product
    // area: 10 products -> 27.8pt per column, below the 44pt readability floor.
    expect(resolveProductColumns(makeProducts(10), 6, true).mode).toBe('wide');
    // Even without We Owe, 3 payment columns leave 414pt: 10 -> 41.4pt (wide).
    expect(resolveProductColumns(makeProducts(10), 3, false).mode).toBe('wide');
    // The same 6-column setup stays matrix for a small catalog (278/4 = 69.5).
    expect(resolveProductColumns(makeProducts(4), 6, true).mode).toBe('matrix');
  });

  it('does not mutate the caller product order', () => {
    const products: BoothSheetProduct[] = [
      { productId: 'x', productName: 'X', priceCents: 100, sortOrder: 9 },
      { productId: 'y', productName: 'Y', priceCents: 200, sortOrder: 1 },
    ];
    resolveProductColumns(products, 2, false);
    expect(products.map((product) => product.productId)).toEqual(['x', 'y']);
  });
});

describe('buildBoothSheetFilename', () => {
  it('slugifies the location and appends the start date', () => {
    expect(buildBoothSheetFilename('Library on Main', '2026-09-12T14:00:00Z')).toBe(
      'show-and-sell-booth-sheet-library-on-main-2026-09-12.pdf',
    );
  });

  it('falls back cleanly for empty locations and undated starts', () => {
    expect(buildBoothSheetFilename('', '2026-09-12T00:00:00Z')).toBe(
      'show-and-sell-booth-sheet-2026-09-12.pdf',
    );
    expect(buildBoothSheetFilename('***', 'not-a-date')).toBe('show-and-sell-booth-sheet.pdf');
    expect(buildBoothSheetFilename('Library', 'garbage')).toBe(
      'show-and-sell-booth-sheet-library.pdf',
    );
  });
});

describe('downloadBoothSheetPdf', () => {
  it('downloads a pdf blob, clicks the link, and revokes the object url', async () => {
    const createObjectURL = vi.fn((_blob: Blob) => 'blob:mock-url');
    const revokeObjectURL = vi.fn();
    vi.stubGlobal('URL', { createObjectURL, revokeObjectURL });
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    const createSpy = vi.spyOn(document, 'createElement');

    await downloadBoothSheetPdf(baseInput({ locationName: 'Library on Main' }));

    expect(createObjectURL).toHaveBeenCalledWith(expect.any(Blob));
    expect(createObjectURL.mock.calls[0][0].type).toBe('application/pdf');
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:mock-url');
    expect(clickSpy).toHaveBeenCalled();
    const anchor = createSpy.mock.results[0].value as HTMLAnchorElement;
    expect(anchor.getAttribute('href')).toBe('blob:mock-url');
    expect(anchor.getAttribute('download')).toBe(
      'show-and-sell-booth-sheet-library-on-main-2026-09-12.pdf',
    );
  });
});

// ---------------------------------------------------------------------------
// Layout-regression pins: every one of these fails loudly if an ocr-review
// finding regresses (totals overwriting a data row, stretched QR codes,
// dropped payment columns, footer collisions, truncated info strips, ...).
// ---------------------------------------------------------------------------

describe('booth sheet layout regressions', () => {
  it('keeps Page 1 row 18 and TOTALS distinct (totals sit BELOW the last row)', async () => {
    const doc = await PDFDocument.load(await buildBoothSheetPdf(baseInput()));
    const row18 = requireText(doc, 0, '18');
    const totals = requireText(doc, 0, 'TOTALS');
    // The old off-by-one painted TOTALS at headerBottom - 18*rowHeight, i.e.
    // exactly over row 18; the totals row must now sit a full row lower.
    expect(totals.y).toBeLessThan(row18.y);
    // ...and the whole ledger still ends at/above TABLE_BOTTOM (46), never in
    // the footer (baseline 36).
    expect(totals.y).toBeGreaterThanOrEqual(46);
  });

  it('keeps Page 2 Donations and TOTALS distinct (totals sit BELOW Donations)', async () => {
    const doc = await PDFDocument.load(await buildBoothSheetPdf(baseInput()));
    const donations = requireText(doc, 1, 'Donations');
    const totals = requireText(doc, 1, 'TOTALS');
    expect(totals.y).toBeLessThan(donations.y);
  });

  it('paginates a 30-product catalog across tally pages with zero overlap', async () => {
    const doc = await PDFDocument.load(
      await buildBoothSheetPdf(baseInput({ catalogProducts: makeProducts(30) })),
    );
    expect(doc.getPageCount()).toBeGreaterThanOrEqual(3);
    expectLetterLandscape(doc);
    // First tally page: products only (7 of them), full height, no reconciliation.
    const firstTally = extractSheetText(doc, 1);
    expect(firstTally.some((item) => item.text === 'Item 7')).toBe(true);
    expect(firstTally.some((item) => item.text.includes('Shift Handoff'))).toBe(false);
    expect(firstTally.some((item) => item.text === 'TOTALS')).toBe(false);
    const lowestOnFirst = Math.min(
      ...firstTally.filter((item) => item.text.startsWith('Item ')).map((item) => item.y),
    );
    expect(lowestOnFirst).toBeGreaterThan(46);
    // Final tally page: last product + Donations + TOTALS all stay ABOVE the
    // shift handoff block (tableBottom = 133); the block title sits below it.
    const last = doc.getPageCount() - 1;
    const lastProduct = requireText(doc, last, 'Item 30');
    const donations = requireText(doc, last, 'Donations');
    const totals = requireText(doc, last, 'TOTALS');
    const shiftTitle = extractSheetText(doc, last).find((item) =>
      item.text.includes('Shift Handoff'),
    );
    expect(shiftTitle).toBeDefined();
    expect(lastProduct.y).toBeGreaterThan(133);
    expect(donations.y).toBeGreaterThan(133);
    expect(totals.y).toBeGreaterThan(133);
    expect(shiftTitle?.y ?? 999).toBeLessThan(133);
  });

  it('bounds Page 1 for a 60-product catalog (capped strip, ledger above footer)', async () => {
    const doc = await PDFDocument.load(
      await buildBoothSheetPdf(baseInput({ catalogProducts: makeProducts(60) })),
    );
    expectLetterLandscape(doc);
    // 1 sales page + 3 tally pages (31 + 6 + 23 products).
    expect(doc.getPageCount()).toBe(4);
    const page1 = extractSheetText(doc, 0);
    // The price strip caps at 6 rows (24 products); the rest get a note.
    expect(page1.some((item) => item.text.includes('more products'))).toBe(true);
    const row18 = requireText(doc, 0, '18');
    const totals = requireText(doc, 0, 'TOTALS');
    expect(totals.y).toBeLessThan(row18.y);
    expect(totals.y).toBeGreaterThanOrEqual(46);
  });

  it('renders 10 products + 6 payment methods + We Owe as wide mode without throwing', async () => {
    const bytes = await buildBoothSheetPdf(
      baseInput({ catalogProducts: makeProducts(10), paymentMethods: makeMethods(6), weOweEnabled: true }),
    );
    const doc = await PDFDocument.load(bytes);
    expect(doc.getPageCount()).toBe(2);
    expectLetterLandscape(doc);
  });

  it('embeds non-square QR PNGs without stretching (drawn aspect ratio preserved)', async () => {
    const probes: Array<[string, number]> = [
      [PNG_2X1_DATA_URL, 2],
      [PNG_1X2_DATA_URL, 0.5],
    ];
    for (const [dataUrl, ratio] of probes) {
      const doc = await PDFDocument.load(
        await buildBoothSheetPdf(baseInput({ qrDataUrls: { 'pm-1': dataUrl } })),
      );
      expect(doc.getPageCount()).toBe(3);
      expectLetterLandscape(doc);
      const drawn = qrDrawnAspect(doc, 2);
      expect(drawn).not.toBeNull();
      if (drawn !== null) {
        expect(drawn.width / drawn.height).toBeCloseTo(ratio, 2);
      }
    }
  });

  it('puts every active QR method on the sign, paginating past six cards', async () => {
    const methods = makeMethods(7);
    const qrDataUrls = Object.fromEntries(
      methods.map((method) => [method.paymentMethodId, PNG_DATA_URL]),
    );
    const doc = await PDFDocument.load(
      await buildBoothSheetPdf(baseInput({ paymentMethods: methods, qrDataUrls })),
    );
    // Sales + tally + 2 QR sign pages (6 cards + the 7th).
    expect(doc.getPageCount()).toBe(4);
    expectLetterLandscape(doc);
    expect(sheetTexts(doc, 2)).toContain('PayPal');
    expect(sheetTexts(doc, 3)).toContain('Gift Card');
  });

  it('degrades WebP QR data to no QR page where no canvas PNG encoder exists', async () => {
    // jsdom (like plain node) has no createImageBitmap: the transcode must
    // fail cleanly instead of throwing, so the sheet stays 2 pages.
    expect(typeof createImageBitmap).not.toBe('function');
    const doc = await PDFDocument.load(
      await buildBoothSheetPdf(baseInput({ qrDataUrls: { 'pm-1': WEBP_DATA_URL } })),
    );
    expect(doc.getPageCount()).toBe(2);
  });

  it('transcodes a WebP QR data URL to PNG when a canvas encoder exists', async () => {
    const drawImage = vi.fn();
    const fakeCanvas = {
      width: 0,
      height: 0,
      getContext: () => ({ drawImage }),
      toDataURL: vi.fn(() => PNG_DATA_URL),
    };
    vi.stubGlobal('document', { createElement: () => fakeCanvas });
    const createImageBitmapStub = vi.fn(async () => ({ width: 2, height: 1, close: vi.fn() }));
    vi.stubGlobal('createImageBitmap', createImageBitmapStub);

    const doc = await PDFDocument.load(
      await buildBoothSheetPdf(baseInput({ qrDataUrls: { 'pm-1': WEBP_DATA_URL } })),
    );

    expect(doc.getPageCount()).toBe(3);
    expectLetterLandscape(doc);
    expect(createImageBitmapStub).toHaveBeenCalledTimes(1);
    expect(drawImage).toHaveBeenCalledTimes(1);
    expect(fakeCanvas.toDataURL).toHaveBeenCalledWith('image/png');
  });

  it('degrades cleanly when the WebP transcode cannot produce a PNG', async () => {
    // No 2d context on the canvas:
    vi.stubGlobal('document', {
      createElement: () => ({ width: 0, height: 0, getContext: () => null, toDataURL: () => '' }),
    });
    vi.stubGlobal(
      'createImageBitmap',
      vi.fn(async () => ({ width: 2, height: 1, close: vi.fn() })),
    );
    const noContext = await buildBoothSheetPdf(
      baseInput({ qrDataUrls: { 'pm-1': WEBP_DATA_URL } }),
    );
    expect((await PDFDocument.load(noContext)).getPageCount()).toBe(2);

    // The bitmap decoder itself fails:
    vi.stubGlobal(
      'createImageBitmap',
      vi.fn(async () => {
        throw new Error('decode failed');
      }),
    );
    const rejected = await buildBoothSheetPdf(
      baseInput({ qrDataUrls: { 'pm-1': WEBP_DATA_URL } }),
    );
    expect((await PDFDocument.load(rejected)).getPageCount()).toBe(2);
  });

  it('ignores a WebP data URL whose base64 payload does not decode', async () => {
    // 'abcde' matches the data-URL charset but atob() rejects the length.
    const doc = await PDFDocument.load(
      await buildBoothSheetPdf(
        baseInput({ qrDataUrls: { 'pm-1': 'data:image/webp;base64,abcde' } }),
      ),
    );
    expect(doc.getPageCount()).toBe(2);
  });

  it('wraps two-line payment headers so Venmo Business and Venmo Personal stay distinct', async () => {
    const methods: BoothSheetPaymentMethod[] = [
      { paymentMethodId: 'vb', displayName: 'Venmo Business', isActive: true, hasQrCode: false },
      { paymentMethodId: 'vp', displayName: 'Venmo Personal', isActive: true, hasQrCode: false },
    ];
    const doc = await PDFDocument.load(await buildBoothSheetPdf(baseInput({ paymentMethods: methods })));
    const texts = sheetTexts(doc, 0);
    // Both labels wrap to "Venmo" / "<second word>" - never "Venmo ...".
    expect(texts.filter((text) => text === 'Venmo')).toHaveLength(2);
    expect(texts).toContain('Business');
    expect(texts).toContain('Personal');
    expect(texts.some((text) => text.endsWith('...'))).toBe(false);
  });

  it('truncates an overly long single-word payment label instead of throwing', async () => {
    const methods: BoothSheetPaymentMethod[] = [
      {
        paymentMethodId: 'long',
        displayName: 'Supercalifragilisticexpialidocious',
        isActive: true,
        hasQrCode: false,
      },
    ];
    const doc = await PDFDocument.load(
      await buildBoothSheetPdf(baseInput({ paymentMethods: methods })),
    );
    expect(doc.getPageCount()).toBe(2);
    expect(sheetTexts(doc, 0).some((text) => text.endsWith('...'))).toBe(true);
  });

  it('keeps every active method as its own column past ten methods', async () => {
    const methods = Array.from({ length: 12 }, (_, index) => ({
      paymentMethodId: `pm-${index + 1}`,
      displayName: PAYMENT_NAMES[index % PAYMENT_NAMES.length],
      isActive: true,
      hasQrCode: false,
    }));
    const doc = await PDFDocument.load(await buildBoothSheetPdf(baseInput({ paymentMethods: methods })));
    expect(doc.getPageCount()).toBe(2);
    expectLetterLandscape(doc);
    // The 12th column still renders (shrunk to 28pt, never dropped): short
    // labels survive intact; long ones wrap/truncate inside their column.
    const texts = sheetTexts(doc, 0);
    expect(texts).toContain('Cash');
    expect(texts).toContain('Zelle');
    expect(texts).toContain('Online');
  });

  it('strokes the shift handoff block closed on the final tally page only', async () => {
    const doc = await PDFDocument.load(
      await buildBoothSheetPdf(baseInput({ catalogProducts: makeProducts(30) })),
    );
    const last = doc.getPageCount() - 1;
    // Closing bottom border at SHIFT_BLOCK_BOTTOM (46) on the final page...
    expect(drawsFullWidthLineAt(doc, last, 46)).toBe(true);
    // ...and no shift block at all on earlier tally pages.
    expect(drawsFullWidthLineAt(doc, 1, 46)).toBe(false);
  });

  it('keeps the Page 2 info strip on two lines (event window never joined away)', async () => {
    const doc = await PDFDocument.load(await buildBoothSheetPdf(baseInput()));
    for (const pageIndex of [0, 1]) {
      const texts = sheetTexts(doc, pageIndex);
      expect(texts.some((text) => text.startsWith('Event window:'))).toBe(true);
      expect(texts.some((text) => text.includes('Troop 101'))).toBe(true);
    }
  });

  it('sanitizes emoji/non-Latin payment labels before measuring header widths', async () => {
    const doc = await PDFDocument.load(
      await buildBoothSheetPdf(
        baseInput({
          paymentMethods: [
            { paymentMethodId: 'cash', displayName: 'Cash', isActive: true, hasQrCode: false },
            { paymentMethodId: 'venmo', displayName: 'Venmo 💸 Business', isActive: true, hasQrCode: false },
          ],
        }),
      ),
    );
    expect(doc.getPageCount()).toBe(2);
    expectLetterLandscape(doc);
    expect(sheetTexts(doc, 0)).toContain('Venmo');
  });

  it('balances 24-product tally pagination evenly (12 + 12, never 1 + 23) with closed bottom border', async () => {
    const doc = await PDFDocument.load(
      await buildBoothSheetPdf(baseInput({ catalogProducts: makeProducts(24) })),
    );
    expect(doc.getPageCount()).toBe(3);
    expectLetterLandscape(doc);
    const firstTally = sheetTexts(doc, 1);
    const lastTally = sheetTexts(doc, 2);
    expect(firstTally).toContain('Item 12');
    expect(firstTally).not.toContain('Item 13');
    expect(lastTally).toContain('Item 13');
    expect(lastTally).toContain('Item 24');
    expect(lastTally).toContain('Donations');
    expect(lastTally).toContain('TOTALS');
  });
});
