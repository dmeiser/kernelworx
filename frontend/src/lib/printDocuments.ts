/**
 * The browser's printable Show & Sell sheets (checklist §7.3.3; PRINT-01,
 * PRINT-02, PRINT-03; BROWSER_REPORTING_ARCHITECTURE §6.2).
 *
 * A Kernel at a grocery-store table may have no signal. The fallback the
 * specification chose is paper: a sales sheet they can fill in by hand and enter
 * later (PRINT-01, SALE-01, PRINT-04), and a payment/help sheet a buyer can read
 * (PRINT-02). Both are generated here, from data that has already loaded, and
 * neither is a document the server ever produced or stored (RPT-00) — the whole
 * point is that the sheet is there when the network is not.
 *
 * Three rules the rest of this file exists to keep:
 *
 * - **The sheet identifies itself.** Unit, Unit Campaign, event, event time, and
 *   the generation instant are printed on the page (PRINT-03), because a sheet
 *   printed last week carries last week's prices, payment methods, and QR codes.
 *   Those are the three things a stale sheet gets wrong quietly.
 * - **Everything on the page is text the browser escaped.** A product name, a
 *   payment method display name, and a location name are Unit-typed free text.
 *   A printable document is a document like any other, so every value goes
 *   through one escaping function.
 * - **A built sheet is a snapshot.** The returned string cannot change under
 *   whoever is holding it; a later edit to the catalog or the payment methods
 *   shows up only in a sheet printed after it. That is what makes the printed
 *   timestamp meaningful rather than decorative.
 *
 * Printing is the browser's own print flow — an off-screen frame, `print()`,
 * then the frame goes away. No PDF, no server payload, no upload.
 */

import { centsLabel } from './finalization';
import { assertWholeCents } from './reportModel';
import { formatInstant, intervalLabel, splitMethodLabel } from './showSell';
import { SPLIT_PAYMENT_TOOLTIP } from './saleDesk';
import type { GqlSplitMethod } from '../types/graphql-generated';

/** How many blank sale lines a sheet prints when the caller does not say. */
const DEFAULT_BLANK_ROWS = 12;

/** A sheet of blank rows longer than this is a pile of paper, not a form. */
const MAX_BLANK_ROWS = 200;

/** Ruled lines printed under "Other" so a Kernel can write each payment out. */
const OTHER_DETAIL_LINES = 3;

/** The event a sheet is printed for, as the authorized read answered it. */
export interface PrintEventIdentity {
  unitId: string;
  unitDisplayName?: string | null;
  unitCampaignId: string;
  unitCampaignName: string;
  showAndSellId: string;
  locationName: string;
  address?: string | null;
  startAt: string;
  endAt: string;
  timezone: string;
  splitMethod: GqlSplitMethod;
  weOweEnabled: boolean;
}

/** One catalog row at the price it carries now, in whole cents. */
export interface PrintCatalogProduct {
  productId: string;
  productName: string;
  priceCents: number;
}

/**
 * A method's QR image, already carried into the document as bytes.
 *
 * This module never fetches one and never prints a URL: the QR work order fetches
 * the short-lived image and hands the embedding over as a data URL, so the sheet
 * stays readable after the link behind it expires and offline once printed.
 */
export interface PrintQrImage {
  dataUrl: string;
  altText: string;
}

/** One Unit payment method the sheet may name. */
export interface PrintPaymentMethod {
  paymentMethodId: string;
  displayName: string;
  qr?: PrintQrImage | null;
}

/** When the sheet was printed and how many blank lines it should carry. */
export interface PrintSheetOptions {
  generatedAt?: Date;
  blankRows?: number;
}

/** Escape one value into HTML text. Everything rendered here passes through it. */
function escapeText(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/** A value that may be absent: nothing rather than the word `null`. */
function escapeMaybe(value: string | null | undefined): string {
  return value === null || value === undefined ? '' : escapeText(value);
}

/** The generation instant, falling back to the clock when the caller has none. */
function generatedInstant(options: PrintSheetOptions): Date {
  const stamp = options.generatedAt ?? new Date();
  return Number.isNaN(stamp.getTime()) ? new Date(0) : stamp;
}

/** How many blank sale lines to print, refusing a nonsense count. */
function blankRowCount(options: PrintSheetOptions): number {
  const requested = options.blankRows ?? DEFAULT_BLANK_ROWS;
  if (!Number.isInteger(requested) || requested < 1) return DEFAULT_BLANK_ROWS;
  return Math.min(requested, MAX_BLANK_ROWS);
}

/** `<html>` head plus the print stylesheet — one document, no external assets. */
function documentHead(title: string): string {
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>${escapeText(title)}</title>
<style>${sheetStyles()}</style>
</head>`;
}

/**
 * The sheet's own styles.
 *
 * Kept to black on white with rules, because a sheet is filled in with a pen and
 * a photocopier, and because a rule that says "the red column means We Owe" stops
 * meaning anything the moment the page leaves the screen.
 */
function sheetStyles(): string {
  return `
:root { color-scheme: light; }
body { font: 14px/1.4 system-ui, sans-serif; color: #000; margin: 12mm; }
h1 { font-size: 20px; margin: 0 0 4px; }
h2 { font-size: 16px; margin: 16px 0 4px; }
.identification { display: grid; grid-template-columns: max-content 1fr; gap: 2px 8px; margin: 0 0 8px; }
.identification dt { font-weight: 600; }
.identification dd { margin: 0; }
table { border-collapse: collapse; width: 100%; margin: 4px 0 8px; }
caption { text-align: left; font-weight: 600; padding: 2px 0; }
th, td { border: 1px solid #000; padding: 6px 4px; text-align: left; vertical-align: top; }
td.fill { height: 26px; }
td.blank { height: 26px; }
ul.methods { list-style: none; padding: 0; margin: 4px 0; }
ul.methods li { margin: 4px 0; }
.box { display: inline-block; width: 14px; height: 14px; border: 1px solid #000; margin-right: 6px; vertical-align: -2px; }
.note { margin: 4px 0; }
.rules { border-top: 1px solid #000; height: 26px; }
figure { margin: 4px 0; }
figure img { max-width: 120px; }
.ids { font-size: 11px; color: #333; }
@media print { body { margin: 8mm; } tr { break-inside: avoid; } }
`;
}

/** The header both sheets print: who, what, when, and when this page was made. */
function identification(event: PrintEventIdentity, generatedAt: Date): string {
  const unit = escapeMaybe(event.unitDisplayName) || escapeText(event.unitId);
  const rows: [string, string][] = [
    ['Unit', unit],
    ['Unit Campaign', `${escapeText(event.unitCampaignName)} (${escapeText(event.unitCampaignId)})`],
    ['Show & Sell', escapeText(event.locationName)],
    ['Where', escapeMaybe(event.address)],
    [
      'When',
      `${escapeText(intervalLabel(event.startAt, event.endAt, event.timezone))} · ${escapeText(event.timezone)}`,
    ],
    [
      'Printed at',
      `${escapeText(formatInstant(generatedAt.toISOString(), event.timezone))} (${escapeText(generatedAt.toISOString())})`,
    ],
    ['Split', escapeText(splitMethodLabel(event.splitMethod))],
  ];
  const definition = rows
    .filter(([, value]) => value !== '')
    .map(([label, value]) => `<dt>${label}</dt><dd>${value}</dd>`)
    .join('');
  return `<dl class="identification">${definition}</dl>
<p class="ids">Unit ${escapeText(event.unitId)} · Unit Campaign ${escapeText(event.unitCampaignId)} · Show &amp; Sell ${escapeText(event.showAndSellId)}</p>`;
}

/** A `<th>` for a table header cell, scoped so a screen reader says which axis it labels. */
function headerCell(label: string): string {
  return `<th scope="col">${escapeText(label)}</th>`;
}

/** One blank table row of `cells` fillable cells, numbered by its row header. */
function blankRow(index: number, cells: number): string {
  const empties = '<td class="fill"></td>'.repeat(cells);
  return `<tr><th scope="row">${String(index)}</th>${empties}</tr>`;
}

/** Repeated `blankRow`s, numbered from 1. */
function blankRows(count: number, cells: number): string {
  return Array.from({ length: count }, (_unused, index) => blankRow(index + 1, cells)).join('');
}

/** The current catalog: what a Kernel may sell at the price it carries now. */
function catalogTable(products: readonly PrintCatalogProduct[]): string {
  if (products.length === 0) {
    return '<p class="note">This campaign&#39;s catalog has no products, so there is nothing to sell on paper. Enter no sales on this sheet.</p>';
  }
  const rows = products
    .map(
      (product) =>
        `<tr><th scope="row">${escapeText(product.productName)}</th><td>${escapeText(centsLabel(assertWholeCents(product.priceCents, 'A catalog price')))}</td></tr>`,
    )
    .join('');
  return `<table><caption>Current catalog prices</caption>
<thead><tr><th scope="col">Product</th>${headerCell('Price each')}</tr></thead>
<tbody>${rows}</tbody></table>
<p class="note">These are the prices as of the printed time above. A price changed after that time is not on this sheet.</p>`;
}

/** The We Owe column's meaning, printed whether or not the event offers We Owe. */
function weOweIndicator(event: PrintEventIdentity): string {
  if (!event.weOweEnabled) {
    return '<p class="note">We Owe is <strong>not offered</strong> at this event. Leave the We Owe column blank.</p>';
  }
  return '<p class="note">We Owe <strong>is offered</strong> at this event. Mark the We Owe box on a sale line for the quantity the Unit will deliver to the buyer later.</p>';
}

/** The payment-method block: names to tick, and the Other area to write in. */
function paymentBlock(methods: readonly PrintPaymentMethod[]): string {
  const items = methods
    .map((method) => `<li><span class="box" aria-hidden="true"></span>${escapeText(method.displayName)}</li>`)
    .join('');
  const names =
    methods.length === 0
      ? '<p class="note">This Unit has no payment methods listed. Record every sale under Other.</p>'
      : `<ul class="methods">${items}</ul>`;
  const rules = '<div class="rules"></div>'.repeat(OTHER_DETAIL_LINES);
  return `<h2>Payment</h2>
${names}
<h3>Other</h3>
<p class="note">Write the payment method and the amount for every payment here, including part payments.</p>
${rules}
<p class="note">${escapeText(SPLIT_PAYMENT_TOOLTIP)}</p>`;
}

/** The sale grid: one row per sale, filled in by hand. */
function salesTable(blankRowsCount: number, weOweEnabled: boolean): string {
  const headers = ['#', 'Scout', 'Buyer name', 'Buyer phone', 'Product', 'Qty', 'Price each', 'Line total'];
  if (weOweEnabled) headers.push('We Owe?');
  const headerRow = `<tr>${headers.map(headerCell).join('')}</tr>`;
  return `<table><caption>Sales (print one row per sale)</caption>
<thead>${headerRow}</thead>
<tbody>${blankRows(blankRowsCount, headers.length - 1)}</tbody></table>`;
}

/** The totals block: per-product quantity and value, then the grand total. */
function totalsTable(products: readonly PrintCatalogProduct[]): string {
  const rows = products
    .map(
      (product) =>
        `<tr><th scope="row">${escapeText(product.productName)}</th><td class="blank"></td><td class="blank"></td></tr>`,
    )
    .join('');
  const empty =
    products.length === 0
      ? '<tr><th scope="row">No products</th><td class="blank"></td><td class="blank"></td></tr>'
      : rows;
  return `<table><caption>Totals (add up after the event)</caption>
<thead><tr><th scope="col">Product</th>${headerCell('Quantity sold')}${headerCell('Value')}</tr></thead>
<tbody>${empty}<tr><th scope="row">Grand total</th><td class="blank"></td><td class="blank"></td></tr></tbody></table>`;
}

/** The sheet's footer: who filled it in, and when, so late entry has a source. */
function entryFooter(): string {
  return `<h2>Entered by a Kernel</h2>
<p class="note">Kernel who took this sheet: <span class="box" aria-hidden="true"></span></p>
<div class="rules"></div>
<p class="note">Date entered:</p>
<div class="rules"></div>
<p class="note">Every sale on this sheet has to be entered in the app before the event is finalized. The paper sheet is not a sale by itself.</p>`;
}

/**
 * The printable sales sheet (PRINT-01).
 *
 * The catalog is the one printed on the page: a Kernel with no signal is taking
 * orders by eye, and a sheet without prices is a sheet they cannot total. Sales
 * themselves are never assumed — the rows are blank, and a sheet printed for an
 * event that has sold nothing is still the right sheet to hand a Scout.
 */
export function buildSalesSheetHtml(
  event: PrintEventIdentity,
  products: readonly PrintCatalogProduct[],
  methods: readonly PrintPaymentMethod[],
  options: PrintSheetOptions = {},
): string {
  const generatedAt = generatedInstant(options);
  return `${documentHead(`Show & Sell sales sheet — ${event.locationName}`)}
<body>
<h1>Show &amp; Sell sales sheet</h1>
${identification(event, generatedAt)}
${catalogTable(products)}
${salesTable(blankRowCount(options), event.weOweEnabled)}
${weOweIndicator(event)}
${totalsTable(products)}
${paymentBlock(methods)}
${entryFooter()}
</body>
</html>`;
}

/**
 * One method's QR image, or the sentence that says it has none (PRINT-02).
 *
 * Only a `data:` URL becomes an `<img>`. Escaping keeps a value inside its attribute,
 * but a remote `src` in a printed page is a network request the sheet was written not
 * to make: this document is printed where there may be no signal, and it is printed
 * from bytes that were fetched while there was one. Anything else falls back to the
 * sentence, which is also what a missing or blank image gets.
 */
function qrFigure(method: PrintPaymentMethod): string {
  const qr = method.qr;
  if (qr === null || qr === undefined || !qr.dataUrl.startsWith('data:')) {
    return '<p class="note">No QR code for this method.</p>';
  }
  return `<figure><img src="${escapeText(qr.dataUrl)}" alt="${escapeText(qr.altText)}" width="120" height="120"><figcaption>Scan this code to pay by ${escapeText(method.displayName)}.</figcaption></figure>`;
}

/**
 * The printable payment/help sheet (PRINT-02).
 *
 * Buyer-facing, so it carries no sale data: the methods this Unit shares, the QR
 * image that applies where one exists, and the explanation of how Other and a
 * split payment work — the two shapes a buyer most often gets wrong.
 */
export function buildPaymentHelpHtml(
  event: PrintEventIdentity,
  methods: readonly PrintPaymentMethod[],
  options: PrintSheetOptions = {},
): string {
  const generatedAt = generatedInstant(options);
  const items = methods
    .map((method) => `<li><h3>${escapeText(method.displayName)}</h3>${qrFigure(method)}</li>`)
    .join('');
  const list =
    methods.length === 0
      ? '<p class="note">This Unit has no payment methods listed. Pay by cash or check and ask a Kernel.</p>'
      : `<ul class="methods">${items}</ul>`;
  return `${documentHead(`Payment help — ${event.locationName}`)}
<body>
<h1>Payment help</h1>
${identification(event, generatedAt)}
<h2>Ways to pay at this event</h2>
${list}
<h2>Other and split payments</h2>
<p class="note">If a payment is not one of the names above, a Kernel records it under Other and writes in what it was.</p>
<p class="note">${escapeText(SPLIT_PAYMENT_TOOLTIP)}</p>
<p class="note">The QR codes on this page are the ones this Unit had when the page was printed. A code that no longer scans means the Unit changed it afterwards.</p>
</body>
</html>`;
}

/** Why a print could not happen, in the caller's words. */
export class PrintDocumentError extends Error {
  readonly stage: 'frame' | 'print';
  constructor(stage: 'frame' | 'print', message: string) {
    super(message);
    this.name = 'PrintDocumentError';
    this.stage = stage;
  }
}

/** The off-screen frame the document is printed from. */
function printFrame(): HTMLIFrameElement {
  const frame = document.createElement('iframe');
  frame.setAttribute('aria-hidden', 'true');
  frame.setAttribute('title', 'Print document');
  frame.style.position = 'fixed';
  frame.style.right = '0';
  frame.style.bottom = '0';
  frame.style.width = '0';
  frame.style.height = '0';
  frame.style.border = '0';
  return frame;
}

/**
 * How long the frame is given to finish loading before the sheet prints anyway.
 *
 * A bound, not a hope: a browser that never fires `load` for a written document would
 * otherwise hold the print forever, and a sheet printed a beat late is a sheet while a
 * sheet never printed is nothing.
 */
const PRINT_LOAD_TIMEOUT_MS = 2000;

/** Resolves when the frame's document has loaded, or when the bound above expires. */
function frameLoaded(innerWindow: Window): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, PRINT_LOAD_TIMEOUT_MS);
    innerWindow.addEventListener(
      'load',
      () => {
        clearTimeout(timer);
        resolve();
      },
      { once: true },
    );
  });
}

function printLoadedFrame(innerWindow: Window): void {
  try {
    innerWindow.print();
  } catch (error) {
    throw new PrintDocumentError('print', error instanceof Error ? error.message : String(error));
  }
}

/** A cancel that lands before the dialog opened still prevents the dialog. */
function throwIfPrintCancelled(signal: AbortSignal | undefined): void {
  if (signal?.aborted === true) {
    throw new PrintDocumentError('print', 'The print was cancelled before the dialog opened.');
  }
}

/**
 * Sends the sheet to the browser's native print flow (BROWSER §6.2).
 *
 * The document goes into a frame that is never part of the page, and the frame's own
 * `load` is awaited before `print()` is called: a payment/help sheet carries its QR
 * codes as embedded images, and images decode asynchronously, so printing on the
 * write's own tick can put a page in front of a buyer with the code missing — the one
 * thing on the sheet a buyer acts on.
 *
 * The listener is attached after `inner.open()`, not before it: `open()` discards the
 * listeners on the document's window, which would leave only the two-second bound
 * between the sheet and the print.
 *
 * The frame is removed in `finally`. `print()` is blocking in every browser whose
 * print flow this application targets, so returning from it means the preview has the
 * document; a frame left behind for a print that never happened would attach a whole
 * printable page to the app, which is the leak this path is written against. A print
 * the user cancelled, a browser that refused the dialog, and a failure that is not an
 * `Error` object all leave nothing attached.
 *
 * There is no server call in this path: a printable sheet exists precisely because the
 * network may not. A caller holding a cancel passes it as `options.signal`; the print
 * checks it once the frame has loaded, which is the last moment a dialog can still be
 * prevented.
 */
export async function printDocument(html: string, options: { signal?: AbortSignal } = {}): Promise<void> {
  const frame = printFrame();
  document.body.append(frame);
  const inner = frame.contentDocument;
  const innerWindow = frame.contentWindow;
  if (inner === null || innerWindow === null) {
    frame.remove();
    throw new PrintDocumentError('frame', 'The browser would not open a frame to print from.');
  }
  try {
    inner.open();
    // Registered after `open()` and before the write. `Document.open()` discards the
    // listeners its window already carries, so a listener attached before `open()` is
    // gone before the document that would fire it exists, and the print would fall to
    // the bound below instead of following the load. A written document's `load` can
    // arrive on `close()`, so it has to be listening before that call.
    const loaded = frameLoaded(innerWindow);
    inner.write(html);
    inner.close();
    await loaded;
    // The caller's cancel is honored here, before the print, and not only beside it: a
    // check after `print()` can only reclassify a dialog the reader already saw, while a
    // reader who pressed Stop asked not to see one. The frame is detached in `finally`
    // either way.

    throwIfPrintCancelled(options.signal);
    printLoadedFrame(innerWindow);
  } finally {
    frame.remove();
  }
}
