/**
 * Landscape (11" x 8.5") Show & Sell booth sheet PDF generator.
 *
 * Builds a 2+-page US Letter landscape workbook (792 x 612 pt per page) for
 * Scouts and parents working a Show & Sell booth:
 *
 * 1. Booth Sales Sheet - a per-customer transaction ledger with one quantity
 *    column per catalog product (or a wide "Items & Quantities" column with a
 *    price reference strip for catalogs over 10 products) and one checkbox
 *    column per active payment method, so a sale is recorded by checking a
 *    box: no circling, no letter-key lookup.
 * 2. Inventory Count & Quick Tally - a product x payment-method tally sheet
 *    for hash marks during a rush or start/end inventory reconciliation, plus
 *    a shift handoff & cash box reconciliation table.
 * 3. Payment QR sign(s) - large scannable QR cards, included ONLY when at
 *    least one active payment method carries a decodable PNG/JPEG/WebP data
 *    URL; more than 6 cards paginate onto additional landscape pages.
 *
 * Sharp edges:
 *
 * - `pdf-lib` is imported dynamically inside {@link buildBoothSheetPdf} so the
 *   main app bundle never pays for it on initial load.
 * - pdf-lib StandardFonts THROW on characters outside WinAnsi (emoji, non-Latin
 *   scripts, ...), so every string drawn through the sheet passes through
 *   {@link toPdfSafeText} first. PDF generation must never throw on a
 *   user-entered unit/location/product name.
 * - `pdf-lib` embeds PNG/JPEG natively but NOT WebP (which the backend accepts
 *   for unit QR uploads): WebP data URLs are transcoded to PNG in the browser
 *   via createImageBitmap + canvas, and degrade to "no QR card" (never a
 *   throw) wherever no canvas PNG encoder exists.
 */
import type { Color, PDFDocument, PDFImage, PDFPage, PDFFont } from 'pdf-lib';
import { formatCents } from './money';
import { formatPrintTimestamp } from './printSheets';

// ---------------------------------------------------------------------------
// Public input types
// ---------------------------------------------------------------------------

/** One catalog product to appear as a column (matrix mode) or price-strip entry (wide mode). */
export interface BoothSheetProduct {
  productId: string;
  productName: string;
  priceCents: number;
  sortOrder: number;
}

/** One payment method; active methods become checkbox columns on the sales sheet. */
export interface BoothSheetPaymentMethod {
  paymentMethodId: string;
  displayName: string;
  isActive: boolean;
  hasQrCode: boolean;
}

export interface BoothSheetPdfInput {
  unitDisplayName: string;
  campaignName: string;
  locationName: string;
  address?: string | null;
  startAt: string;
  endAt: string;
  unitTimezone: string;
  weOweEnabled: boolean;
  catalogProducts: BoothSheetProduct[];
  paymentMethods: BoothSheetPaymentMethod[];
  /** Optional offline-safe base64 data URLs keyed by paymentMethodId (PNG, JPEG, or WebP). */
  qrDataUrls?: Record<string, string>;
  /** Optional ISO generation timestamp (defaults to now). */
  generatedAt?: string;
}

// ---------------------------------------------------------------------------
// WinAnsi text safety
// ---------------------------------------------------------------------------

/**
 * Common Unicode punctuation mapped to WinAnsi-safe ASCII equivalents before
 * the general filter runs, so a typed em dash or smart quote degrades to a
 * hyphen/quote instead of being silently dropped.
 */
const PUNCTUATION_REPLACEMENTS: Readonly<Record<string, string>> = {
  '×': 'x',
  '—': '-',
  '–': '-',
  '·': '|',
  '•': '|',
  '‘': "'",
  '’': "'",
  '“': '"',
  '”': '"',
  '…': '...',
};

/** Printable ASCII plus Latin-1 are exactly the characters WinAnsi can encode. */
const isPdfSafeCodePoint = (code: number): boolean =>
  (code >= 0x20 && code <= 0x7e) || (code >= 0xa0 && code <= 0xff);

/**
 * Normalize a string so `pdf-lib` StandardFonts can ALWAYS draw it.
 *
 * Known Unicode punctuation is folded to ASCII equivalents first (`×` -> `x`,
 * `—`/`–` -> `-`, `·`/`•` -> `|`, smart quotes -> `'`/`"`, `…` -> `...`), then
 * every remaining character outside printable Latin-1 (0x20..0x7E / 0xA0..0xFF)
 * is stripped, so emoji and non-Latin text can never trigger a WinAnsi
 * encoding error. A non-empty input that strips to nothing becomes `?`.
 */
export function toPdfSafeText(text: string): string {
  const normalized = Array.from(text)
    .map((ch) => PUNCTUATION_REPLACEMENTS[ch] ?? ch)
    .join('');
  const safe = Array.from(normalized)
    .filter((ch) => isPdfSafeCodePoint(ch.codePointAt(0) ?? 0))
    .join('');
  if (safe.length > 0 || normalized.length === 0) return safe;
  return '?';
}

// ---------------------------------------------------------------------------
// Pure layout planners
// ---------------------------------------------------------------------------

/** One payment-method checkbox column on the sales sheet. */
export interface PaymentColumn {
  id: string;
  label: string;
}

/** The backend built-in catch-all method id (see `BUILT_IN_UNIT_PAYMENT_METHODS`). */
const BUILT_IN_OTHER_PAYMENT_ID = 'BUILTIN#OTHER';

/** True for the built-in "Other" method or any method displaying that name. */
function isOtherColumn(column: PaymentColumn): boolean {
  return column.id === BUILT_IN_OTHER_PAYMENT_ID || column.label.trim().toLowerCase() === 'other';
}

/** Keep every active column but park "Other"-style catch-alls at the right edge. */
function moveOtherColumnsLast(columns: PaymentColumn[]): PaymentColumn[] {
  const others = columns.filter(isOtherColumn);
  const rest = columns.filter((column) => !isOtherColumn(column));
  return [...rest, ...others];
}

/**
 * Resolve the payment-method checkbox columns: one dedicated column per ACTIVE
 * method (never dropped, never merged into a synthesized "Other"), with the
 * built-in/display-name "Other" parked at the right edge. Defaults to Cash/Check
 * when nothing is active. Column widths adapt via {@link resolvePayWidth}.
 */
export function resolveActivePaymentColumns(methods: BoothSheetPaymentMethod[]): PaymentColumn[] {
  const active = methods
    .filter((method) => method.isActive)
    .map((method) => ({ id: method.paymentMethodId, label: method.displayName }));
  if (active.length === 0) {
    return [
      { id: 'cash', label: 'Cash' },
      { id: 'check', label: 'Check' },
    ];
  }
  return moveOtherColumnsLast(active);
}

/** One product entry in a resolved column plan. */
export interface ProductColumn {
  productId: string;
  name: string;
  priceLabel: string;
}

/**
 * Matrix mode (1-10 products AND >= 44pt per product column after the
 * payment/notes columns are accounted for): one dedicated quantity column per
 * product. Wide mode (0 or >10 products, or a matrix too narrow to read): a
 * compact price reference strip above a single wide "Items & Quantities"
 * column, so names and prices never overlap or truncate.
 */
export type ProductColumnPlan =
  | { mode: 'matrix'; columns: ProductColumn[] }
  | { mode: 'wide'; columns: ProductColumn[] };

const toProductColumn = (product: BoothSheetProduct): ProductColumn => ({
  productId: product.productId,
  name: product.productName,
  priceLabel: formatCents(product.priceCents),
});

function resolveNotesWidth(weOweEnabled: boolean): number {
  return weOweEnabled ? WE_OWE_NOTES_WIDTH : NOTES_WIDTH;
}

/**
 * Payment-column width for `payColumnCount` columns: 42pt up to 4, 38pt for
 * 5-6, 28pt for 7-10, then shrinking (never below 1pt) so even an absurd
 * method count keeps the product area positive instead of overlapping.
 */
function resolvePayWidth(payColumnCount: number, notesWidth: number): number {
  if (payColumnCount <= 4) return PAY_WIDTH_SMALL;
  if (payColumnCount <= 6) return PAY_WIDTH_MEDIUM;
  if (payColumnCount <= 10) return PAY_WIDTH_LARGE;
  return shrinkPayWidth(payColumnCount, notesWidth);
}

function shrinkPayWidth(payColumnCount: number, notesWidth: number): number {
  const budget =
    CONTENT_WIDTH - NUM_WIDTH - DONATION_WIDTH - TOTAL_WIDTH - notesWidth - PRODUCT_AREA_MIN_WIDTH;
  return Math.max(1, Math.min(PAY_WIDTH_LARGE, Math.floor(budget / payColumnCount)));
}

/** Width left for product columns after the number/donation/total/payment/notes columns. */
function resolveProductAreaWidth(payColumnCount: number, notesWidth: number): number {
  const payWidth = resolvePayWidth(payColumnCount, notesWidth);
  return (
    CONTENT_WIDTH - NUM_WIDTH - DONATION_WIDTH - TOTAL_WIDTH - payWidth * payColumnCount - notesWidth
  );
}

function supportsMatrixMode(count: number, payColumnCount: number, weOweEnabled: boolean): boolean {
  if (count < 1 || count > MATRIX_MAX_PRODUCTS) return false;
  const notesWidth = resolveNotesWidth(weOweEnabled);
  return resolveProductAreaWidth(payColumnCount, notesWidth) / count >= MIN_PRODUCT_COL_WIDTH;
}

/** Sort catalog products (sortOrder asc, then name asc) and pick the grid mode. */
export function resolveProductColumns(
  products: BoothSheetProduct[],
  payColumnCount: number,
  weOweEnabled: boolean,
): ProductColumnPlan {
  const sorted = [...products].sort(
    (a, b) => a.sortOrder - b.sortOrder || a.productName.localeCompare(b.productName),
  );
  const columns = sorted.map(toProductColumn);
  if (supportsMatrixMode(columns.length, payColumnCount, weOweEnabled)) {
    return { mode: 'matrix', columns };
  }
  return { mode: 'wide', columns };
}

// ---------------------------------------------------------------------------
// Filename + download
// ---------------------------------------------------------------------------

/** Slugified lowercase safe .pdf filename, e.g. show-and-sell-booth-sheet-library-on-main-2026-09-12.pdf */
export function buildBoothSheetFilename(locationName: string, startAt: string): string {
  const slug = locationName.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
  const date = /^(\d{4}-\d{2}-\d{2})/.exec(startAt)?.[1] ?? '';
  const stem = slug ? `show-and-sell-booth-sheet-${slug}` : 'show-and-sell-booth-sheet';
  return date ? `${stem}-${date}.pdf` : `${stem}.pdf`;
}

/** Build the booth sheet PDF and trigger a browser download (mirrors downloadSignupIcs). */
export async function downloadBoothSheetPdf(input: BoothSheetPdfInput): Promise<void> {
  const bytes = await buildBoothSheetPdf(input);
  const blob = new Blob([bytes as BlobPart], { type: 'application/pdf' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.setAttribute('href', url);
  link.setAttribute('download', buildBoothSheetFilename(input.locationName, input.startAt));
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}

// ---------------------------------------------------------------------------
// Page geometry constants (US Letter landscape, 28pt margins)
// ---------------------------------------------------------------------------

const PAGE_WIDTH = 792;
const PAGE_HEIGHT = 612;
const MARGIN = 28;
const CONTENT_LEFT = MARGIN;
const CONTENT_RIGHT = PAGE_WIDTH - MARGIN;
const CONTENT_WIDTH = CONTENT_RIGHT - CONTENT_LEFT; // 736
const CONTENT_TOP = PAGE_HEIGHT - MARGIN; // 584
const FOOTER_BASELINE = 36;
const TABLE_BOTTOM = 46;

const SALES_BAND_HEIGHT = 40;
const SALES_ROW_COUNT = 18;
const SALES_HEADER_HEIGHT = 26;
const SALES_ROW_MIN = 14;
const SALES_ROW_MAX = 22;
const NUM_WIDTH = 22;
const DONATION_WIDTH = 48;
const TOTAL_WIDTH = 50;
// Payment-column widths adapt to the active-method count so 7+ methods still
// get distinct dedicated columns without squishing the product area.
const PAY_WIDTH_SMALL = 42; // <= 4 payment columns
const PAY_WIDTH_MEDIUM = 38; // 5-6 payment columns
const PAY_WIDTH_LARGE = 28; // 7-10 payment columns; also the shrink cap above 10
const PRODUCT_AREA_MIN_WIDTH = 40; // the product area never collapses below this
const MIN_PRODUCT_COL_WIDTH = 44; // matrix mode requires >= 44pt per product column
const MATRIX_MAX_PRODUCTS = 10;
const NOTES_WIDTH = 76;
const WE_OWE_NOTES_WIDTH = 110;

const TALLY_BAND_HEIGHT = 40;
const TALLY_HEADER_HEIGHT = 20;
const TALLY_ROW_MIN = 14;
const TALLY_ROW_MAX = 26;
// Worst-case tally table top: the info strip never exceeds a 2-line height
// (2*11+8 pt) under the 40pt band, minus the 4pt gap to the table.
const INFO_STRIP_MAX_HEIGHT = 2 * 11 + 8;
const TALLY_TABLE_TOP = CONTENT_TOP - TALLY_BAND_HEIGHT - INFO_STRIP_MAX_HEIGHT - 4;
const TALLY_PRODUCT_WIDTH = 148;
const TALLY_PRICE_WIDTH = 48;
const TALLY_QTY_WIDTH = 46;
const TALLY_SOLD_WIDTH = 78;
const TALLY_TOTAL_WIDTH = 52;

const QR_BAND_HEIGHT = 76;
const QR_GAP = 20;
// At most 6 QR cards per sign page (slice(i, i + 6)) so cards stay large and
// scannable even when a unit has many active QR payment methods.
const QR_CARDS_PER_PAGE = 6;

const FIELD_BOX_HEIGHT = 11;
const FIELD_BOX_WIDTH = 210;
const FIELD_LABELS = [
  'Shift / Scouts: ______________________',
  'Start Cash: $_________',
  'End Cash: $_________',
];

const PRICE_STRIP_COLUMNS = 4;
const PRICE_STRIP_CELL_HEIGHT = 12;
const PRICE_STRIP_MAX_ROWS = 6; // 24 products max on Page 1; the rest go to a note

const SHIFT_ROW_COUNT = 4;
const SHIFT_ROW_HEIGHT = 14;
const SHIFT_TITLE_HEIGHT = 11;
const SHIFT_HEADER_HEIGHT = 14;
const SHIFT_BLOCK_BOTTOM = TABLE_BOTTOM;
const SHIFT_BLOCK_HEIGHT =
  SHIFT_TITLE_HEIGHT + SHIFT_HEADER_HEIGHT + SHIFT_ROW_COUNT * SHIFT_ROW_HEIGHT;
const SHIFT_TABLE_GAP = 6;
// The final tally page stops above the shift handoff block; earlier tally
// pages (no shift block) use the full height down to TABLE_BOTTOM.
const TALLY_FINAL_TABLE_BOTTOM = SHIFT_BLOCK_BOTTOM + SHIFT_BLOCK_HEIGHT + SHIFT_TABLE_GAP;
const TALLY_EARLIER_PAGE_CAPACITY = Math.floor(
  (TALLY_TABLE_TOP - TABLE_BOTTOM - TALLY_HEADER_HEIGHT) / TALLY_ROW_MIN,
);
// Last page also carries the Donations + TOTALS rows (-2 reserves them).
const TALLY_FINAL_PAGE_CAPACITY =
  Math.floor((TALLY_TABLE_TOP - TALLY_FINAL_TABLE_BOTTOM - TALLY_HEADER_HEIGHT) / TALLY_ROW_MIN) - 2;
const SHIFT_WIDTHS = [132, 168, 168, 104, 104, 60];
const SHIFT_HEADERS = [
  'Shift Time',
  'Scouts Working',
  'Adult Lead',
  'Start Cash ($)',
  'End Cash ($)',
  'Initials',
];

// ---------------------------------------------------------------------------
// Shared drawing primitives (all text goes through toPdfSafeText)
// ---------------------------------------------------------------------------

interface BoothSheetFonts {
  regular: PDFFont;
  bold: PDFFont;
}

interface BoothSheetPalette {
  navy: Color;
  border: Color;
  rowAlt: Color;
  headerFill: Color;
  white: Color;
  infoStrip: Color;
  text: Color;
  muted: Color;
}

type RgbFactory = (r: number, g: number, b: number) => Color;

const hexToRgb = (hex: number, rgb: RgbFactory): Color =>
  rgb(((hex >> 16) & 255) / 255, ((hex >> 8) & 255) / 255, (hex & 255) / 255);

function createPalette(rgb: RgbFactory): BoothSheetPalette {
  return {
    navy: hexToRgb(0x1b365d, rgb),
    border: hexToRgb(0xcbd5e1, rgb),
    rowAlt: hexToRgb(0xf7f9fc, rgb),
    headerFill: hexToRgb(0xe2e8f0, rgb),
    white: hexToRgb(0xffffff, rgb),
    infoStrip: hexToRgb(0xeef2f7, rgb),
    text: hexToRgb(0x1f2937, rgb),
    muted: hexToRgb(0x475569, rgb),
  };
}

interface TextOptions {
  x: number;
  y: number;
  size: number;
  font: PDFFont;
  color: Color;
}

/** Draw one sanitized string with its baseline at `y`. */
function drawSheetText(page: PDFPage, text: string, options: TextOptions): void {
  page.drawText(toPdfSafeText(text), {
    x: options.x,
    y: options.y,
    size: options.size,
    font: options.font,
    color: options.color,
  });
}

/** Draw one sanitized string horizontally centered on `centerX`. */
function drawTextCentered(
  page: PDFPage,
  text: string,
  centerX: number,
  baselineY: number,
  size: number,
  font: PDFFont,
  color: Color,
): void {
  const safe = toPdfSafeText(text);
  const width = font.widthOfTextAtSize(safe, size);
  drawSheetText(page, safe, { x: centerX - width / 2, y: baselineY, size, font, color });
}

/** Vertically center a font of `size` inside a band starting at `bandY`. */
const textBaseline = (bandY: number, bandHeight: number, size: number): number =>
  bandY + bandHeight / 2 - size * 0.36;

interface RectOptions {
  x: number;
  y: number;
  width: number;
  height: number;
  fill?: Color;
  border?: Color;
  borderWidth?: number;
}

function drawSheetRect(page: PDFPage, options: RectOptions): void {
  const withFill = options.fill === undefined ? {} : { color: options.fill };
  const withBorder =
    options.border === undefined
      ? {}
      : { borderColor: options.border, borderWidth: options.borderWidth ?? 0.5 };
  page.drawRectangle({
    x: options.x,
    y: options.y,
    width: options.width,
    height: options.height,
    ...withFill,
    ...withBorder,
  });
}

function drawGridLine(
  page: PDFPage,
  palette: BoothSheetPalette,
  start: { x: number; y: number },
  end: { x: number; y: number },
  thickness = 0.5,
): void {
  page.drawLine({ start, end, thickness, color: palette.border });
}

/** Shorten `text` (already WinAnsi-safe) so it fits `maxWidth`, adding `...` when cut. */
function truncateToWidth(text: string, font: PDFFont, size: number, maxWidth: number): string {
  if (font.widthOfTextAtSize(text, size) <= maxWidth) return text;
  const ellipsis = '...';
  const ellipsisWidth = font.widthOfTextAtSize(ellipsis, size);
  let kept = '';
  for (const ch of text) {
    if (font.widthOfTextAtSize(kept + ch, size) > maxWidth - ellipsisWidth) break;
    kept += ch;
  }
  return kept + ellipsis;
}

/** The crisp 10x10pt checkbox square drawn in every payment-method data cell. */
function drawCheckbox(page: PDFPage, palette: BoothSheetPalette, centerX: number, centerY: number): void {
  const size = 10;
  drawSheetRect(page, {
    x: centerX - size / 2,
    y: centerY - size / 2,
    width: size,
    height: size,
    fill: palette.white,
    border: palette.border,
    borderWidth: 0.75,
  });
}

// ---------------------------------------------------------------------------
// Event window formatting (shared by the header strips)
// ---------------------------------------------------------------------------

const WINDOW_OPTIONS: Intl.DateTimeFormatOptions = {
  weekday: 'short',
  month: 'short',
  day: 'numeric',
  year: 'numeric',
  hour: 'numeric',
  minute: '2-digit',
};

function formatWindowInZone(startIso: string, endIso: string, timeZone: string): string {
  const start = new Date(startIso);
  const end = new Date(endIso);
  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) return '';
  const formatter = new Intl.DateTimeFormat('en-US', { ...WINDOW_OPTIONS, timeZone });
  return `${formatter.format(start)} - ${formatter.format(end)}`;
}

/** Format the event window in `timeZone`, falling back to UTC on an invalid zone. */
function formatEventWindow(startIso: string, endIso: string, timeZone: string): string {
  try {
    return formatWindowInZone(startIso, endIso, timeZone);
  } catch {
    return formatWindowInZone(startIso, endIso, 'UTC');
  }
}

/** `Unit · Campaign · Location (Address)` + event window lines for the info strips. */
function buildInfoLines(input: BoothSheetPdfInput): string[] {
  const address = input.address?.trim() ?? '';
  const location = address ? `${input.locationName} (${address})` : input.locationName;
  const lines = [`${input.unitDisplayName} · ${input.campaignName} · ${location}`];
  const window = formatEventWindow(input.startAt, input.endAt, input.unitTimezone);
  if (window) lines.push(`Event window: ${window}`);
  return lines;
}

// ---------------------------------------------------------------------------
// Shared header pieces
// ---------------------------------------------------------------------------

/** Fill the navy banner strip; returns its bottom edge Y. */
function drawNavyBand(page: PDFPage, palette: BoothSheetPalette, height: number): number {
  const bottom = CONTENT_TOP - height;
  drawSheetRect(page, {
    x: CONTENT_LEFT,
    y: bottom,
    width: CONTENT_WIDTH,
    height,
    fill: palette.navy,
  });
  return bottom;
}

/** Draw the light info strip under a band; returns its bottom edge Y. */
function drawInfoStrip(
  page: PDFPage,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  lines: string[],
  topY: number,
): number {
  const height = lines.length * 11 + 8;
  const bottom = topY - height;
  drawSheetRect(page, {
    x: CONTENT_LEFT,
    y: bottom,
    width: CONTENT_WIDTH,
    height,
    fill: palette.infoStrip,
    border: palette.border,
  });
  lines.forEach((line, index) => {
    drawSheetText(page, truncateToWidth(toPdfSafeText(line), fonts.regular, 7.5, CONTENT_WIDTH - 16), {
      x: CONTENT_LEFT + 8,
      y: bottom + height - 7 - index * 11,
      size: 7.5,
      font: fonts.regular,
      color: palette.text,
    });
  });
  return bottom;
}

// ---------------------------------------------------------------------------
// Page 1 - Booth Sales Sheet
// ---------------------------------------------------------------------------

interface SalesGeometry {
  edges: number[];
  totalsEdges: number[];
  productAreaX: number;
  productAreaWidth: number;
  productColumnCount: number;
  productColWidth: number;
  donationX: number;
  totalX: number;
  payStartX: number;
  payCount: number;
  payWidth: number;
  notesX: number;
  notesWidth: number;
}

function computeColumnEdges(geometry: SalesGeometry, withProductColumns: boolean): number[] {
  const edges = [CONTENT_LEFT, geometry.productAreaX];
  if (withProductColumns) {
    for (let i = 1; i <= geometry.productColumnCount; i += 1) {
      edges.push(geometry.productAreaX + i * geometry.productColWidth);
    }
  }
  edges.push(geometry.donationX, geometry.totalX, geometry.payStartX);
  for (let i = 1; i <= geometry.payCount; i += 1) {
    edges.push(geometry.payStartX + i * geometry.payWidth);
  }
  edges.push(geometry.notesX + geometry.notesWidth);
  return edges;
}

function buildSalesGeometry(
  plan: ProductColumnPlan,
  payCount: number,
  weOweEnabled: boolean,
): SalesGeometry {
  const notesWidth = resolveNotesWidth(weOweEnabled);
  const payWidth = resolvePayWidth(payCount, notesWidth);
  const productAreaWidth = resolveProductAreaWidth(payCount, notesWidth);
  const productAreaX = CONTENT_LEFT + NUM_WIDTH;
  const donationX = productAreaX + productAreaWidth;
  const totalX = donationX + DONATION_WIDTH;
  const payStartX = totalX + TOTAL_WIDTH;
  const notesX = payStartX + payWidth * payCount;
  const productColumnCount = plan.mode === 'matrix' ? plan.columns.length : 0;
  const productColWidth =
    productColumnCount > 0 ? productAreaWidth / productColumnCount : productAreaWidth;
  const geometry: SalesGeometry = {
    edges: [],
    totalsEdges: [],
    productAreaX,
    productAreaWidth,
    productColumnCount,
    productColWidth,
    donationX,
    totalX,
    payStartX,
    payCount,
    payWidth,
    notesX,
    notesWidth,
  };
  geometry.edges = computeColumnEdges(geometry, productColumnCount > 0);
  geometry.totalsEdges = computeColumnEdges(geometry, false);
  return geometry;
}

/** The three white fill-in fields in the sales-sheet banner's right half. */
function drawFillFields(page: PDFPage, fonts: BoothSheetFonts, palette: BoothSheetPalette, bandBottom: number): void {
  const fieldX = CONTENT_RIGHT - FIELD_BOX_WIDTH;
  FIELD_LABELS.forEach((label, index) => {
    const fieldY = bandBottom + 1.5 + (2 - index) * 13;
    drawSheetRect(page, {
      x: fieldX,
      y: fieldY,
      width: FIELD_BOX_WIDTH,
      height: FIELD_BOX_HEIGHT,
      fill: palette.white,
      border: palette.border,
    });
    drawSheetText(page, label, {
      x: fieldX + 5,
      y: fieldY + 2.5,
      size: 6.5,
      font: fonts.regular,
      color: palette.navy,
    });
  });
}

function drawSalesBand(page: PDFPage, fonts: BoothSheetFonts, palette: BoothSheetPalette, bandBottom: number): void {
  drawSheetText(page, 'SHOW & SELL — BOOTH SALES SHEET', {
    x: CONTENT_LEFT + 10,
    y: bandBottom + 13,
    size: 13,
    font: fonts.bold,
    color: palette.white,
  });
  drawFillFields(page, fonts, palette, bandBottom);
}

function drawTwoLineHeaderCell(
  page: PDFPage,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  first: string,
  second: string,
  centerX: number,
  topY: number,
  maxWidth: number,
): void {
  drawTextCentered(
    page,
    truncateToWidth(toPdfSafeText(first), fonts.regular, 7, maxWidth),
    centerX,
    topY - 14,
    7,
    fonts.regular,
    palette.text,
  );
  drawTextCentered(
    page,
    truncateToWidth(toPdfSafeText(second), fonts.bold, 7.5, maxWidth),
    centerX,
    topY - 24,
    7.5,
    fonts.bold,
    palette.text,
  );
}

function drawSingleLineHeaderCell(
  page: PDFPage,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  label: string,
  centerX: number,
  topY: number,
  maxWidth: number,
): void {
  drawTextCentered(
    page,
    truncateToWidth(toPdfSafeText(label), fonts.bold, 7.5, maxWidth),
    centerX,
    topY - 17,
    7.5,
    fonts.bold,
    palette.text,
  );
}

/** Greedily grow line 1 with as many following words as fit; returns [line, wordsTaken]. */
function growFirstLine(
  words: string[],
  first: string,
  font: PDFFont,
  size: number,
  maxWidth: number,
): [string, number] {
  let line = first;
  let taken = 0;
  while (taken < words.length) {
    const candidate = `${line} ${words[taken]}`;
    if (font.widthOfTextAtSize(candidate, size) > maxWidth) break;
    line = candidate;
    taken += 1;
  }
  return [line, taken];
}

/**
 * Word-wrap a payment header label into at most 2 lines so long names stay
 * distinct ("Venmo Business" -> "Venmo" / "Business", never "Venmo ...").
 * Returns [line1, line2 | null]; line2 is null when the label fits on one line.
 */
function paymentLabelLines(
  label: string,
  font: PDFFont,
  size: number,
  maxWidth: number,
): [string, string | null] {
  const safeLabel = toPdfSafeText(label);
  if (font.widthOfTextAtSize(safeLabel, size) <= maxWidth) return [safeLabel, null];
  const words = safeLabel.split(' ').filter((word) => word.length > 0);
  const [first = '', ...rest] = words;
  const [line, taken] = growFirstLine(rest, first, font, size, maxWidth);
  const second = rest.slice(taken).join(' ');
  return [line, second.length > 0 ? second : null];
}

/** Payment header cell: one centered line, or the label wrapped across two lines. */
function drawPaymentHeaderCell(
  page: PDFPage,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  label: string,
  centerX: number,
  topY: number,
  maxWidth: number,
): void {
  const [first, second] = paymentLabelLines(label, fonts.bold, 7.5, maxWidth);
  if (second === null) {
    drawTextCentered(
      page,
      truncateToWidth(toPdfSafeText(first), fonts.bold, 7.5, maxWidth),
      centerX,
      topY - 17,
      7.5,
      fonts.bold,
      palette.text,
    );
    return;
  }
  drawTextCentered(
    page,
    truncateToWidth(toPdfSafeText(first), fonts.bold, 7, maxWidth),
    centerX,
    topY - 14,
    7,
    fonts.bold,
    palette.text,
  );
  drawTextCentered(
    page,
    truncateToWidth(toPdfSafeText(second), fonts.bold, 7.5, maxWidth),
    centerX,
    topY - 24,
    7.5,
    fonts.bold,
    palette.text,
  );
}

function drawMatrixProductHeader(
  page: PDFPage,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  column: ProductColumn,
  x: number,
  width: number,
  topY: number,
): void {
  drawTwoLineHeaderCell(
    page,
    fonts,
    palette,
    column.name,
    column.priceLabel,
    x + width / 2,
    topY,
    width - 4,
  );
}

function drawProductHeaders(
  page: PDFPage,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  plan: ProductColumnPlan,
  geometry: SalesGeometry,
  topY: number,
): void {
  if (plan.mode === 'wide') {
    drawSingleLineHeaderCell(
      page,
      fonts,
      palette,
      'Items & Quantities',
      geometry.productAreaX + geometry.productAreaWidth / 2,
      topY,
      geometry.productAreaWidth - 6,
    );
    return;
  }
  plan.columns.forEach((column, index) => {
    const x = geometry.productAreaX + index * geometry.productColWidth;
    drawMatrixProductHeader(page, fonts, palette, column, x, geometry.productColWidth, topY);
  });
}

function drawSalesGridHeader(
  page: PDFPage,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  plan: ProductColumnPlan,
  payColumns: PaymentColumn[],
  geometry: SalesGeometry,
  weOweEnabled: boolean,
  y: number,
): void {
  const topY = y + SALES_HEADER_HEIGHT;
  drawSheetRect(page, {
    x: CONTENT_LEFT,
    y,
    width: CONTENT_WIDTH,
    height: SALES_HEADER_HEIGHT,
    fill: palette.headerFill,
  });
  drawSingleLineHeaderCell(page, fonts, palette, '#', CONTENT_LEFT + NUM_WIDTH / 2, topY, NUM_WIDTH);
  drawProductHeaders(page, fonts, palette, plan, geometry, topY);
  drawTwoLineHeaderCell(
    page,
    fonts,
    palette,
    'Donation',
    '($)',
    geometry.donationX + DONATION_WIDTH / 2,
    topY,
    DONATION_WIDTH - 4,
  );
  drawTwoLineHeaderCell(
    page,
    fonts,
    palette,
    'Total',
    '($)',
    geometry.totalX + TOTAL_WIDTH / 2,
    topY,
    TOTAL_WIDTH - 4,
  );
  payColumns.forEach((column, index) => {
    const x = geometry.payStartX + index * geometry.payWidth;
    drawPaymentHeaderCell(
      page,
      fonts,
      palette,
      column.label,
      x + geometry.payWidth / 2,
      topY,
      geometry.payWidth - 4,
    );
  });
  const notesLabel = weOweEnabled ? 'Buyer / We Owe / Notes' : 'Notes';
  drawSingleLineHeaderCell(
    page,
    fonts,
    palette,
    notesLabel,
    geometry.notesX + geometry.notesWidth / 2,
    topY,
    geometry.notesWidth - 6,
  );
  strokeVerticalEdges(page, palette, geometry.edges, y, SALES_HEADER_HEIGHT);
}

function strokeVerticalEdges(
  page: PDFPage,
  palette: BoothSheetPalette,
  edges: number[],
  y: number,
  height: number,
): void {
  for (const x of edges) {
    drawGridLine(page, palette, { x, y }, { x, y: y + height });
  }
}

function strokeHorizontalEdge(
  page: PDFPage,
  palette: BoothSheetPalette,
  y: number,
  thickness = 0.5,
): void {
  drawGridLine(
    page,
    palette,
    { x: CONTENT_LEFT, y },
    { x: CONTENT_RIGHT, y },
    thickness,
  );
}

function drawSalesRowNumber(
  page: PDFPage,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  rowNumber: number,
  y: number,
  rowHeight: number,
): void {
  drawTextCentered(
    page,
    String(rowNumber),
    CONTENT_LEFT + NUM_WIDTH / 2,
    textBaseline(y, rowHeight, 7.5),
    7.5,
    fonts.regular,
    palette.text,
  );
}

function drawSalesRowCheckboxes(
  page: PDFPage,
  palette: BoothSheetPalette,
  geometry: SalesGeometry,
  payColumns: PaymentColumn[],
  y: number,
  rowHeight: number,
): void {
  const centerY = y + rowHeight / 2;
  payColumns.forEach((_column, index) => {
    const centerX = geometry.payStartX + (index + 0.5) * geometry.payWidth;
    drawCheckbox(page, palette, centerX, centerY);
  });
}

function drawSalesDataRows(
  page: PDFPage,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  geometry: SalesGeometry,
  payColumns: PaymentColumn[],
  headerBottom: number,
  rowHeight: number,
  rowCount: number,
): void {
  for (let row = 0; row < rowCount; row += 1) {
    const y = headerBottom - (row + 1) * rowHeight;
    if (row % 2 === 1) {
      drawSheetRect(page, {
        x: CONTENT_LEFT,
        y,
        width: CONTENT_WIDTH,
        height: rowHeight,
        fill: palette.rowAlt,
      });
    }
    drawSalesRowNumber(page, fonts, palette, row + 1, y, rowHeight);
    drawSalesRowCheckboxes(page, palette, geometry, payColumns, y, rowHeight);
    strokeVerticalEdges(page, palette, geometry.edges, y, rowHeight);
    strokeHorizontalEdge(page, palette, y + rowHeight);
  }
}

function drawSalesTotalsRow(
  page: PDFPage,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  geometry: SalesGeometry,
  y: number,
  rowHeight: number,
): void {
  drawSheetRect(page, {
    x: CONTENT_LEFT,
    y,
    width: CONTENT_WIDTH,
    height: rowHeight,
    fill: palette.headerFill,
  });
  drawSheetText(page, 'TOTALS', {
    x: geometry.productAreaX + 4,
    y: textBaseline(y, rowHeight, 8.5),
    size: 8.5,
    font: fonts.bold,
    color: palette.text,
  });
  strokeVerticalEdges(page, palette, geometry.totalsEdges, y, rowHeight);
  strokeHorizontalEdge(page, palette, y + rowHeight, 1.25);
  strokeHorizontalEdge(page, palette, y);
}

/**
 * Compact multi-column price reference strip (wide-catalog mode only), capped
 * at 6 rows (24 products) so a huge catalog can never push the sales ledger
 * into the footer; products beyond the cap are named in a continuation note
 * (their prices live on the Inventory Count tally page).
 */
function drawPriceStrip(
  page: PDFPage,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  columns: ProductColumn[],
  topY: number,
): number {
  const shownCount = Math.min(columns.length, PRICE_STRIP_MAX_ROWS * PRICE_STRIP_COLUMNS);
  const shownRows = Math.ceil(shownCount / PRICE_STRIP_COLUMNS);
  const hiddenCount = columns.length - shownCount;
  const rows = shownRows + (hiddenCount > 0 ? 1 : 0);
  const height = 11 + rows * PRICE_STRIP_CELL_HEIGHT + 3;
  const bottom = topY - height;
  drawSheetRect(page, {
    x: CONTENT_LEFT,
    y: bottom,
    width: CONTENT_WIDTH,
    height,
    fill: palette.white,
    border: palette.border,
  });
  drawSheetText(page, 'PRICE REFERENCE', {
    x: CONTENT_LEFT + 6,
    y: topY - 8.5,
    size: 6.5,
    font: fonts.bold,
    color: palette.muted,
  });
  const cellWidth = (CONTENT_WIDTH - 12) / PRICE_STRIP_COLUMNS;
  columns.slice(0, shownCount).forEach((column, index) => {
    const rowIndex = Math.floor(index / PRICE_STRIP_COLUMNS);
    const colIndex = index % PRICE_STRIP_COLUMNS;
    const label = truncateToWidth(
      toPdfSafeText(`${column.name} - ${column.priceLabel}`),
      fonts.regular,
      7,
      cellWidth - 8,
    );
    drawSheetText(page, label, {
      x: CONTENT_LEFT + 6 + colIndex * cellWidth,
      y: bottom + 3 + (rows - 1 - rowIndex) * PRICE_STRIP_CELL_HEIGHT,
      size: 7,
      font: fonts.regular,
      color: palette.text,
    });
  });
  if (hiddenCount > 0) {
    drawSheetText(page, `${hiddenCount} more products - full prices on the Inventory Count page`, {
      x: CONTENT_LEFT + 6,
      y: bottom + 3,
      size: 6.5,
      font: fonts.bold,
      color: palette.muted,
    });
  }
  return bottom;
}

/**
 * Ledger data-row count: as many as fit above the footer at SALES_ROW_MIN,
 * minus one row reserved for TOTALS, clamped to [8, 18].
 */
function resolveSalesRowCount(available: number): number {
  const fitted = Math.floor(available / SALES_ROW_MIN) - 1;
  return Math.max(8, Math.min(SALES_ROW_COUNT, fitted));
}

/** Row height so `rowCount` data rows PLUS the TOTALS row fit exactly in `available`. */
function resolveSalesRowHeight(available: number, rowCount: number): number {
  return Math.min(SALES_ROW_MAX, available / (rowCount + 1));
}

function drawSalesTable(
  page: PDFPage,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  input: BoothSheetPdfInput,
  areaTop: number,
): void {
  const payColumns = resolveActivePaymentColumns(input.paymentMethods);
  const plan = resolveProductColumns(input.catalogProducts, payColumns.length, input.weOweEnabled);
  const geometry = buildSalesGeometry(plan, payColumns.length, input.weOweEnabled);
  const tableTop =
    plan.mode === 'wide' && plan.columns.length > 0
      ? drawPriceStrip(page, fonts, palette, plan.columns, areaTop) - 4
      : areaTop;
  const available = tableTop - TABLE_BOTTOM - SALES_HEADER_HEIGHT;
  const rowCount = resolveSalesRowCount(available);
  const rowHeight = resolveSalesRowHeight(available, rowCount);
  const headerBottom = tableTop - SALES_HEADER_HEIGHT;
  drawSalesGridHeader(page, fonts, palette, plan, payColumns, geometry, input.weOweEnabled, headerBottom);
  drawSalesDataRows(page, fonts, palette, geometry, payColumns, headerBottom, rowHeight, rowCount);
  // The TOTALS row sits one row BELOW the last data row (never over it), at
  // headerBottom - (rowCount + 1) * rowHeight; rowHeight reserved that row
  // inside `available`, so it stays strictly above the footer.
  drawSalesTotalsRow(
    page,
    fonts,
    palette,
    geometry,
    headerBottom - (rowCount + 1) * rowHeight,
    rowHeight,
  );
}

function drawSalesFooter(page: PDFPage, fonts: BoothSheetFonts, palette: BoothSheetPalette, input: BoothSheetPdfInput): void {
  const generatedAt = input.generatedAt ?? new Date().toISOString();
  const timestamp = formatPrintTimestamp(generatedAt, input.unitTimezone);
  drawSheetText(
    page,
    `Mark [X] in one payment column per sale.   |   Cash Box Check: Start Cash + Cash Sales = Expected Cash   |   Generated ${timestamp}`,
    { x: CONTENT_LEFT, y: FOOTER_BASELINE, size: 7, font: fonts.regular, color: palette.muted },
  );
}

function drawSalesPage(
  doc: PDFDocument,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  input: BoothSheetPdfInput,
): void {
  const page = doc.addPage([PAGE_WIDTH, PAGE_HEIGHT]);
  const bandBottom = drawNavyBand(page, palette, SALES_BAND_HEIGHT);
  drawSalesBand(page, fonts, palette, bandBottom);
  const stripBottom = drawInfoStrip(page, fonts, palette, buildInfoLines(input), bandBottom);
  drawSalesTable(page, fonts, palette, input, stripBottom - 4);
  drawSalesFooter(page, fonts, palette, input);
}

// ---------------------------------------------------------------------------
// Page 2 - Inventory Count & Quick Tally
// ---------------------------------------------------------------------------

interface TallyGeometry {
  edges: number[];
  productX: number;
  priceX: number;
  startQtyX: number;
  endQtyX: number;
  soldX: number;
  tallyStartX: number;
  tallyColWidth: number;
  totalX: number;
}

function buildTallyGeometry(payCount: number): TallyGeometry {
  const productX = CONTENT_LEFT;
  const priceX = productX + TALLY_PRODUCT_WIDTH;
  const startQtyX = priceX + TALLY_PRICE_WIDTH;
  const endQtyX = startQtyX + TALLY_QTY_WIDTH;
  const soldX = endQtyX + TALLY_QTY_WIDTH;
  const tallyStartX = soldX + TALLY_SOLD_WIDTH;
  const tallyAreaWidth = CONTENT_WIDTH - (tallyStartX - CONTENT_LEFT) - TALLY_TOTAL_WIDTH;
  const tallyColWidth = tallyAreaWidth / payCount;
  const totalX = tallyStartX + tallyAreaWidth;
  const edges = [productX, priceX, startQtyX, endQtyX, soldX, tallyStartX];
  for (let i = 1; i <= payCount; i += 1) {
    edges.push(tallyStartX + i * tallyColWidth);
  }
  edges.push(totalX, CONTENT_RIGHT);
  return {
    edges,
    productX,
    priceX,
    startQtyX,
    endQtyX,
    soldX,
    tallyStartX,
    tallyColWidth,
    totalX,
  };
}

interface TallyRowData {
  label: string;
  price: string;
}

const DONATIONS_ROW: TallyRowData = { label: 'Donations', price: '' };

const toTallyRow = (column: ProductColumn): TallyRowData => ({
  label: column.name,
  price: column.priceLabel,
});

/** Evenly distribute `total` items across `pageCount` pages (first `remainder` pages take +1). */
function distributeEvenly(total: number, pageCount: number): number[] {
  const base = Math.floor(total / pageCount);
  const remainder = total % pageCount;
  return Array.from({ length: pageCount }, (_, index) => base + (index < remainder ? 1 : 0));
}

/**
 * Split product rows cleanly across tally pages without stranding 1-row
 * remainder pages: computes the minimum page count up front and balances rows
 * evenly while respecting `earlierCapacity` and `finalCapacity`.
 */
function planTallyProductChunks(
  productCount: number,
  earlierCapacity: number,
  finalCapacity: number,
): number[] {
  if (productCount <= finalCapacity) return [productCount];
  const earlierPages = Math.ceil((productCount - finalCapacity) / earlierCapacity);
  const totalPages = earlierPages + 1;
  const finalChunk = Math.min(finalCapacity, Math.floor(productCount / totalPages));
  return [...distributeEvenly(productCount - finalChunk, earlierPages), finalChunk];
}

function drawTallyGridHeader(
  page: PDFPage,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  payColumns: PaymentColumn[],
  geometry: TallyGeometry,
  y: number,
): void {
  const topY = y + TALLY_HEADER_HEIGHT;
  drawSheetRect(page, {
    x: CONTENT_LEFT,
    y,
    width: CONTENT_WIDTH,
    height: TALLY_HEADER_HEIGHT,
    fill: palette.headerFill,
  });
  const labels: Array<[string, number, number]> = [
    ['Product', geometry.productX, TALLY_PRODUCT_WIDTH],
    ['Price', geometry.priceX, TALLY_PRICE_WIDTH],
    ['Start Qty', geometry.startQtyX, TALLY_QTY_WIDTH],
    ['End Qty', geometry.endQtyX, TALLY_QTY_WIDTH],
    ['Sold (Start - End)', geometry.soldX, TALLY_SOLD_WIDTH],
    ['Total $', geometry.totalX, TALLY_TOTAL_WIDTH],
  ];
  labels.forEach(([label, x, width]) => {
    drawSheetText(page, truncateToWidth(toPdfSafeText(label), fonts.bold, 7.5, width - 6), {
      x: x + 4,
      y: textBaseline(y, TALLY_HEADER_HEIGHT, 7.5),
      size: 7.5,
      font: fonts.bold,
      color: palette.text,
    });
  });
  payColumns.forEach((column, index) => {
    const x = geometry.tallyStartX + index * geometry.tallyColWidth;
    drawSheetText(page, truncateToWidth(toPdfSafeText(column.label), fonts.bold, 7.5, geometry.tallyColWidth - 6), {
      x: x + 4,
      y: textBaseline(y, TALLY_HEADER_HEIGHT, 7.5),
      size: 7.5,
      font: fonts.bold,
      color: palette.text,
    });
  });
  strokeVerticalEdges(page, palette, geometry.edges, y, TALLY_HEADER_HEIGHT);
  strokeHorizontalEdge(page, palette, topY);
}

function drawTallyRow(
  page: PDFPage,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  row: TallyRowData,
  geometry: TallyGeometry,
  y: number,
  rowHeight: number,
  shaded: boolean,
): void {
  if (shaded) {
    drawSheetRect(page, {
      x: CONTENT_LEFT,
      y,
      width: CONTENT_WIDTH,
      height: rowHeight,
      fill: palette.rowAlt,
    });
  }
  drawSheetText(page, truncateToWidth(toPdfSafeText(row.label), fonts.regular, 7.5, TALLY_PRODUCT_WIDTH - 8), {
    x: geometry.productX + 4,
    y: textBaseline(y, rowHeight, 7.5),
    size: 7.5,
    font: fonts.regular,
    color: palette.text,
  });
  if (row.price) {
    drawSheetText(page, row.price, {
      x: geometry.priceX + 4,
      y: textBaseline(y, rowHeight, 7.5),
      size: 7.5,
      font: fonts.regular,
      color: palette.text,
    });
  }
}

function resolveTallyRowHeight(available: number, rowCount: number): number {
  return Math.max(TALLY_ROW_MIN, Math.min(TALLY_ROW_MAX, available / rowCount));
}

function drawTallyTotalsRow(
  page: PDFPage,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  geometry: TallyGeometry,
  totalsY: number,
  rowHeight: number,
): void {
  drawSheetRect(page, {
    x: CONTENT_LEFT,
    y: totalsY,
    width: CONTENT_WIDTH,
    height: rowHeight,
    fill: palette.headerFill,
  });
  drawSheetText(page, 'TOTALS', {
    x: geometry.productX + 4,
    y: textBaseline(totalsY, rowHeight, 8.5),
    size: 8.5,
    font: fonts.bold,
    color: palette.text,
  });
  strokeVerticalEdges(page, palette, geometry.edges, totalsY, rowHeight);
  strokeHorizontalEdge(page, palette, totalsY + rowHeight, 1.25);
  strokeHorizontalEdge(page, palette, totalsY);
}

function drawTallyTable(
  page: PDFPage,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  rows: TallyRowData[],
  payColumns: PaymentColumn[],
  geometry: TallyGeometry,
  tableTop: number,
  tableBottom: number,
  includeTotals: boolean,
): void {
  const totalRows = rows.length + (includeTotals ? 1 : 0);
  const available = tableTop - tableBottom - TALLY_HEADER_HEIGHT;
  const rowHeight = resolveTallyRowHeight(available, totalRows);
  drawTallyGridHeader(page, fonts, palette, payColumns, geometry, tableTop - TALLY_HEADER_HEIGHT);
  rows.forEach((row, index) => {
    const y = tableTop - TALLY_HEADER_HEIGHT - (index + 1) * rowHeight;
    drawTallyRow(page, fonts, palette, row, geometry, y, rowHeight, index % 2 === 1);
    strokeVerticalEdges(page, palette, geometry.edges, y, rowHeight);
    strokeHorizontalEdge(page, palette, y + rowHeight);
  });
  if (includeTotals) {
    // TOTALS sits one row BELOW the last data row (Donations), never over it.
    const totalsY = tableTop - TALLY_HEADER_HEIGHT - (rows.length + 1) * rowHeight;
    drawTallyTotalsRow(page, fonts, palette, geometry, totalsY, rowHeight);
  } else if (rows.length > 0) {
    strokeHorizontalEdge(page, palette, tableTop - TALLY_HEADER_HEIGHT - rows.length * rowHeight);
  }
}

function drawShiftHeaderRow(
  page: PDFPage,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  y: number,
): void {
  drawSheetRect(page, {
    x: CONTENT_LEFT,
    y,
    width: CONTENT_WIDTH,
    height: SHIFT_HEADER_HEIGHT,
    fill: palette.headerFill,
  });
  let x = CONTENT_LEFT;
  SHIFT_HEADERS.forEach((label, index) => {
    const width = SHIFT_WIDTHS[index];
    drawSheetText(page, truncateToWidth(toPdfSafeText(label), fonts.bold, 7.5, width - 8), {
      x: x + 4,
      y: textBaseline(y, SHIFT_HEADER_HEIGHT, 7.5),
      size: 7.5,
      font: fonts.bold,
      color: palette.text,
    });
    x += width;
  });
  strokeVerticalEdges(page, palette, shiftEdges(), y, SHIFT_HEADER_HEIGHT);
  strokeHorizontalEdge(page, palette, y + SHIFT_HEADER_HEIGHT);
}

function shiftEdges(): number[] {
  const edges = [CONTENT_LEFT];
  let x = CONTENT_LEFT;
  for (const width of SHIFT_WIDTHS) {
    x += width;
    edges.push(x);
  }
  return edges;
}

function drawShiftHandoffBlock(page: PDFPage, fonts: BoothSheetFonts, palette: BoothSheetPalette): void {
  const blockTop = SHIFT_BLOCK_BOTTOM + SHIFT_BLOCK_HEIGHT;
  drawSheetText(page, 'Shift Handoff & Cash Box Reconciliation', {
    x: CONTENT_LEFT,
    y: blockTop - SHIFT_TITLE_HEIGHT + 2,
    size: 8.5,
    font: fonts.bold,
    color: palette.text,
  });
  const headerY = blockTop - SHIFT_TITLE_HEIGHT - SHIFT_HEADER_HEIGHT;
  drawShiftHeaderRow(page, fonts, palette, headerY);
  for (let row = 0; row < SHIFT_ROW_COUNT; row += 1) {
    const y = headerY - (row + 1) * SHIFT_ROW_HEIGHT;
    if (row % 2 === 1) {
      drawSheetRect(page, {
        x: CONTENT_LEFT,
        y,
        width: CONTENT_WIDTH,
        height: SHIFT_ROW_HEIGHT,
        fill: palette.rowAlt,
      });
    }
    strokeVerticalEdges(page, palette, shiftEdges(), y, SHIFT_ROW_HEIGHT);
    strokeHorizontalEdge(page, palette, y + SHIFT_ROW_HEIGHT);
  }
  // Closing bottom edge so the last row's vertical dividers meet a clean border.
  strokeHorizontalEdge(page, palette, SHIFT_BLOCK_BOTTOM);
}

function drawTallyFooter(
  page: PDFPage,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  input: BoothSheetPdfInput,
): void {
  const generatedAt = input.generatedAt ?? new Date().toISOString();
  drawSheetText(
    page,
    `Generated ${formatPrintTimestamp(generatedAt, input.unitTimezone)}   |   KernelWorx`,
    { x: CONTENT_LEFT, y: FOOTER_BASELINE, size: 7, font: fonts.regular, color: palette.muted },
  );
}

function drawTallyPage(
  doc: PDFDocument,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  input: BoothSheetPdfInput,
  payColumns: PaymentColumn[],
  geometry: TallyGeometry,
  chunk: ProductColumn[],
  isFinal: boolean,
): void {
  const page = doc.addPage([PAGE_WIDTH, PAGE_HEIGHT]);
  const bandBottom = drawNavyBand(page, palette, TALLY_BAND_HEIGHT);
  drawTextCentered(
    page,
    'SHOW & SELL — INVENTORY COUNT & QUICK TALLY',
    (CONTENT_LEFT + CONTENT_RIGHT) / 2,
    bandBottom + 14,
    12,
    fonts.bold,
    palette.white,
  );
  const stripBottom = drawInfoStrip(page, fonts, palette, buildInfoLines(input), bandBottom);
  const rows = chunk.map(toTallyRow);
  if (isFinal) rows.push(DONATIONS_ROW);
  const tableBottom = isFinal ? TALLY_FINAL_TABLE_BOTTOM : TABLE_BOTTOM;
  drawTallyTable(page, fonts, palette, rows, payColumns, geometry, stripBottom - 4, tableBottom, isFinal);
  if (isFinal) drawShiftHandoffBlock(page, fonts, palette);
  drawTallyFooter(page, fonts, palette, input);
}

/**
 * The tally sheet paginates: a catalog too big for one page (with Donations,
 * TOTALS, and the shift handoff block) splits across multiple landscape pages;
 * only the final page carries the reconciliation rows and the shift block.
 */
function drawTallyPages(
  doc: PDFDocument,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  input: BoothSheetPdfInput,
): void {
  const payColumns = resolveActivePaymentColumns(input.paymentMethods);
  const plan = resolveProductColumns(input.catalogProducts, payColumns.length, input.weOweEnabled);
  const geometry = buildTallyGeometry(payColumns.length);
  const chunkSizes = planTallyProductChunks(
    plan.columns.length,
    TALLY_EARLIER_PAGE_CAPACITY,
    TALLY_FINAL_PAGE_CAPACITY,
  );
  let offset = 0;
  chunkSizes.forEach((chunkSize, index) => {
    const chunk = plan.columns.slice(offset, offset + chunkSize);
    offset += chunkSize;
    drawTallyPage(doc, fonts, palette, input, payColumns, geometry, chunk, index === chunkSizes.length - 1);
  });
}

// ---------------------------------------------------------------------------
// Page 3 - Printable Payment QR sign (only when QR images exist)
// ---------------------------------------------------------------------------

interface QrCard {
  label: string;
  image: PDFImage;
}

const NATIVE_QR_DATA_URL_PATTERN = /^data:image\/(png|jpe?g);base64,([A-Za-z0-9+/=\s]+)$/i;
const WEBP_QR_DATA_URL_PATTERN = /^data:image\/webp;base64,([A-Za-z0-9+/=\s]+)$/i;

function base64ToBytes(base64: string): Uint8Array<ArrayBuffer> | null {
  try {
    const binary = atob(base64.replace(/\s+/g, ''));
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) {
      bytes[i] = binary.charCodeAt(i);
    }
    return bytes;
  } catch {
    return null;
  }
}

async function embedDecodedImage(
  doc: PDFDocument,
  bytes: Uint8Array,
  mime: string,
): Promise<PDFImage> {
  return mime.toLowerCase() === 'png' ? doc.embedPng(bytes) : doc.embedJpg(bytes);
}

async function embedSafely(
  doc: PDFDocument,
  bytes: Uint8Array,
  mime: string,
): Promise<PDFImage | null> {
  try {
    return await embedDecodedImage(doc, bytes, mime);
  } catch {
    return null;
  }
}

async function embedNativeQr(
  doc: PDFDocument,
  mime: string,
  base64: string,
): Promise<PDFImage | null> {
  const bytes = base64ToBytes(base64);
  if (bytes === null) return null;
  return embedSafely(doc, bytes, mime);
}

/** Draw a decoded bitmap onto a fresh canvas and read back its PNG encoding. */
function canvasToPngDataUrl(bitmap: ImageBitmap): string | null {
  const canvas = document.createElement('canvas');
  canvas.width = bitmap.width;
  canvas.height = bitmap.height;
  const context = canvas.getContext('2d');
  if (context === null) return null;
  context.drawImage(bitmap, 0, 0);
  return canvas.toDataURL('image/png');
}

/**
 * Transcode WebP bytes to PNG: pdf-lib embeds PNG/JPEG natively but not WebP
 * (which the backend accepts for unit QR uploads). Browsers decode via
 * createImageBitmap + canvas; anywhere that encoder is missing (headless/jsdom)
 * or any step fails, this yields null so the QR sign degrades instead of throwing.
 */
async function transcodeWebPToPng(base64: string): Promise<Uint8Array | null> {
  const bytes = base64ToBytes(base64);
  if (bytes === null || typeof createImageBitmap !== 'function') return null;
  try {
    const bitmap = await createImageBitmap(new Blob([bytes], { type: 'image/webp' }));
    const pngDataUrl = canvasToPngDataUrl(bitmap);
    bitmap.close();
    if (pngDataUrl === null) return null;
    return base64ToBytes(pngDataUrl.slice(pngDataUrl.indexOf(',') + 1));
  } catch {
    return null;
  }
}

async function embedWebPQr(doc: PDFDocument, base64: string): Promise<PDFImage | null> {
  const pngBytes = await transcodeWebPToPng(base64);
  if (pngBytes === null) return null;
  return embedSafely(doc, pngBytes, 'png');
}

/** Decode + embed one data URL; ANY failure (bad base64, corrupt image, wrong type) yields null. */
async function embedQrImage(doc: PDFDocument, dataUrl: string | undefined): Promise<PDFImage | null> {
  if (dataUrl === undefined) return null;
  const trimmed = dataUrl.trim();
  const native = NATIVE_QR_DATA_URL_PATTERN.exec(trimmed);
  if (native !== null) return embedNativeQr(doc, native[1], native[2]);
  const webp = WEBP_QR_DATA_URL_PATTERN.exec(trimmed);
  if (webp === null) return null;
  return embedWebPQr(doc, webp[1]);
}

/**
 * One scannable card per ACTIVE payment method that carries a valid QR image —
 * every active method, not a capped subset, so methods beyond the sixth still
 * make the QR sign (drawQrSignPages paginates them 6 per page).
 */
async function resolveQrCards(doc: PDFDocument, input: BoothSheetPdfInput): Promise<QrCard[]> {
  const cards: QrCard[] = [];
  const active = input.paymentMethods.filter((method) => method.isActive);
  for (const method of active) {
    const image = await embedQrImage(doc, input.qrDataUrls?.[method.paymentMethodId]);
    if (image !== null) cards.push({ label: method.displayName, image });
  }
  return cards;
}

interface QrCardLayout {
  perRow: number;
  rows: number;
  gap: number;
  cardWidth: number;
  cardHeight: number;
  qrSize: number;
}

function qrCardSizeCaps(single: boolean): { width: number; qr: number } {
  return single ? { width: 230, qr: 190 } : { width: 200, qr: 145 };
}

function resolveQrCardLayout(count: number): QrCardLayout {
  const single = count <= 3;
  const caps = qrCardSizeCaps(single);
  const perRow = single ? count : Math.ceil(count / 2);
  const cardWidth = Math.min(caps.width, (CONTENT_WIDTH - QR_GAP * (perRow - 1)) / perRow);
  const qrSize = Math.min(caps.qr, cardWidth - 26);
  return {
    perRow,
    rows: single ? 1 : 2,
    gap: QR_GAP,
    cardWidth,
    cardHeight: qrSize + 32,
    qrSize,
  };
}

interface QrDrawBox {
  x: number;
  y: number;
  width: number;
  height: number;
}

/**
 * Fit the QR image inside its square slot WITHOUT stretching: scale by the
 * smaller ratio and letterbox/center, so portrait phone screenshots stay
 * scannable (stretching distorts QR modules and breaks scanning).
 */
function qrImageDrawBox(image: PDFImage, layout: QrCardLayout, x: number, qrY: number): QrDrawBox {
  const scale = Math.min(layout.qrSize / image.width, layout.qrSize / image.height);
  const width = image.width * scale;
  const height = image.height * scale;
  return {
    x: x + (layout.cardWidth - width) / 2,
    y: qrY + (layout.qrSize - height) / 2,
    width,
    height,
  };
}

function drawQrCard(
  page: PDFPage,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  card: QrCard,
  layout: QrCardLayout,
  x: number,
  y: number,
): void {
  drawSheetRect(page, {
    x,
    y,
    width: layout.cardWidth,
    height: layout.cardHeight,
    fill: palette.white,
    border: palette.border,
    borderWidth: 1,
  });
  const qrY = y + layout.cardHeight - 10 - layout.qrSize;
  page.drawImage(card.image, qrImageDrawBox(card.image, layout, x, qrY));
  const label = truncateToWidth(toPdfSafeText(card.label), fonts.bold, 10, layout.cardWidth - 12);
  drawTextCentered(page, label, x + layout.cardWidth / 2, y + 8, 10, fonts.bold, palette.text);
}

function drawQrCardRow(
  page: PDFPage,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  rowCards: QrCard[],
  layout: QrCardLayout,
  rowTopY: number,
): void {
  const totalWidth = rowCards.length * layout.cardWidth + (rowCards.length - 1) * layout.gap;
  const startX = CONTENT_LEFT + (CONTENT_WIDTH - totalWidth) / 2;
  rowCards.forEach((card, index) => {
    const x = startX + index * (layout.cardWidth + layout.gap);
    drawQrCard(page, fonts, palette, card, layout, x, rowTopY - layout.cardHeight);
  });
}

function drawQrCards(
  page: PDFPage,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  cards: QrCard[],
  topY: number,
): void {
  const layout = resolveQrCardLayout(cards.length);
  let index = 0;
  for (let row = 0; row < layout.rows; row += 1) {
    const rowCards = cards.slice(index, index + layout.perRow);
    drawQrCardRow(page, fonts, palette, rowCards, layout, topY - row * (layout.cardHeight + layout.gap));
    index += rowCards.length;
  }
}

function drawQrSignHeader(
  page: PDFPage,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  input: BoothSheetPdfInput,
  bandBottom: number,
): void {
  const centerX = (CONTENT_LEFT + CONTENT_RIGHT) / 2;
  drawTextCentered(page, 'SCAN TO PAY', centerX, CONTENT_TOP - 32, 26, fonts.bold, palette.white);
  drawTextCentered(page, input.unitDisplayName, centerX, bandBottom + 24, 11, fonts.bold, palette.white);
  drawTextCentered(
    page,
    'Thank you for supporting Scouting!',
    centerX,
    bandBottom + 10,
    9,
    fonts.regular,
    palette.white,
  );
}

function drawQrSignPage(
  doc: PDFDocument,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  input: BoothSheetPdfInput,
  cards: QrCard[],
): void {
  const page = doc.addPage([PAGE_WIDTH, PAGE_HEIGHT]);
  const bandBottom = drawNavyBand(page, palette, QR_BAND_HEIGHT);
  drawQrSignHeader(page, fonts, palette, input, bandBottom);
  drawQrCards(page, fonts, palette, cards, bandBottom - 16);
}

/** One landscape sign page per QR_CARDS_PER_PAGE chunk of cards. */
function drawQrSignPages(
  doc: PDFDocument,
  fonts: BoothSheetFonts,
  palette: BoothSheetPalette,
  input: BoothSheetPdfInput,
  cards: QrCard[],
): void {
  for (let index = 0; index < cards.length; index += QR_CARDS_PER_PAGE) {
    drawQrSignPage(doc, fonts, palette, input, cards.slice(index, index + QR_CARDS_PER_PAGE));
  }
}

// ---------------------------------------------------------------------------
// Entry point
// ---------------------------------------------------------------------------

/**
 * Build the booth sheet PDF: 2 pages, plus extra tally pages for large
 * catalogs and QR sign pages (6 cards each) when active payment methods carry
 * decodable PNG/JPEG/WebP QR images. `pdf-lib` is imported dynamically so the
 * app bundle never loads it unless a sheet is actually generated.
 */
export async function buildBoothSheetPdf(input: BoothSheetPdfInput): Promise<Uint8Array> {
  const { PDFDocument, StandardFonts, rgb } = await import('pdf-lib');
  const doc = await PDFDocument.create();
  const fonts: BoothSheetFonts = {
    regular: await doc.embedFont(StandardFonts.Helvetica),
    bold: await doc.embedFont(StandardFonts.HelveticaBold),
  };
  const palette = createPalette(rgb);
  drawSalesPage(doc, fonts, palette, input);
  drawTallyPages(doc, fonts, palette, input);
  const cards = await resolveQrCards(doc, input);
  drawQrSignPages(doc, fonts, palette, input, cards);
  return doc.save();
}