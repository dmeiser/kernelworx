import { centsLabel } from './finalization';
import { assertWholeCents } from './reportModel';
import { formatInstant, intervalLabel, splitMethodLabel } from './showSell';
import { SPLIT_PAYMENT_TOOLTIP } from './saleDesk';
import type { GqlSplitMethod } from '../types/graphql-generated';

const DEFAULT_BLANK_ROWS = 12;

const MAX_BLANK_ROWS = 200;

const OTHER_DETAIL_LINES = 3;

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

export interface PrintCatalogProduct {
  productId: string;
  productName: string;
  priceCents: number;
}

export interface PrintQrImage {
  dataUrl: string;
  altText: string;
}

export interface PrintPaymentMethod {
  paymentMethodId: string;
  displayName: string;
  qr?: PrintQrImage | null;
}

export interface PrintSheetOptions {
  generatedAt?: Date;
  blankRows?: number;
}

function escapeText(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function escapeMaybe(value: string | null | undefined): string {
  return value === null || value === undefined ? '' : escapeText(value);
}

function generatedInstant(options: PrintSheetOptions): Date {
  const stamp = options.generatedAt ?? new Date();
  return Number.isNaN(stamp.getTime()) ? new Date(0) : stamp;
}

function blankRowCount(options: PrintSheetOptions): number {
  const requested = options.blankRows ?? DEFAULT_BLANK_ROWS;
  if (!Number.isInteger(requested) || requested < 1) return DEFAULT_BLANK_ROWS;
  return Math.min(requested, MAX_BLANK_ROWS);
}

function documentHead(title: string): string {
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'">
<title>${escapeText(title)}</title>
<style>${sheetStyles()}</style>
</head>`;
}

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

function headerCell(label: string): string {
  return `<th scope="col">${escapeText(label)}</th>`;
}

function blankRow(index: number, cells: number): string {
  const empties = '<td class="fill"></td>'.repeat(cells);
  return `<tr><th scope="row">${String(index)}</th>${empties}</tr>`;
}

function blankRows(count: number, cells: number): string {
  return Array.from({ length: count }, (_unused, index) => blankRow(index + 1, cells)).join('');
}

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

function weOweIndicator(event: PrintEventIdentity): string {
  if (!event.weOweEnabled) {
    return '<p class="note">We Owe is <strong>not offered</strong> at this event. Leave the We Owe column blank.</p>';
  }
  return '<p class="note">We Owe <strong>is offered</strong> at this event. Mark the We Owe box on a sale line for the quantity the Unit will deliver to the buyer later.</p>';
}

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

function salesTable(blankRowsCount: number, weOweEnabled: boolean): string {
  const headers = ['#', 'Scout', 'Buyer name', 'Buyer phone', 'Product', 'Qty', 'Price each', 'Line total'];
  if (weOweEnabled) headers.push('We Owe?');
  const headerRow = `<tr>${headers.map(headerCell).join('')}</tr>`;
  return `<table><caption>Sales (print one row per sale)</caption>
<thead>${headerRow}</thead>
<tbody>${blankRows(blankRowsCount, headers.length - 1)}</tbody></table>`;
}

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

function entryFooter(): string {
  return `<h2>Entered by a Kernel</h2>
<p class="note">Kernel who took this sheet: <span class="box" aria-hidden="true"></span></p>
<div class="rules"></div>
<p class="note">Date entered:</p>
<div class="rules"></div>
<p class="note">Every sale on this sheet has to be entered in the app before the event is finalized. The paper sheet is not a sale by itself.</p>`;
}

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

function qrFigure(method: PrintPaymentMethod): string {
  const qr = method.qr;
  if (qr === null || qr === undefined || !/^data:image\/(?:png|jpeg|webp);base64,/i.test(qr.dataUrl)) {
    return '<p class="note">No QR code for this method.</p>';
  }
  return `<figure><img src="${escapeText(qr.dataUrl)}" alt="${escapeText(qr.altText)}" width="120" height="120"><figcaption>Scan this code to pay by ${escapeText(method.displayName)}.</figcaption></figure>`;
}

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

export class PrintDocumentError extends Error {
  readonly stage: 'frame' | 'print';
  constructor(stage: 'frame' | 'print', message: string) {
    super(message);
    this.name = 'PrintDocumentError';
    this.stage = stage;
  }
}

function printFrame(): HTMLIFrameElement {
  const frame = document.createElement('iframe');
  frame.setAttribute('sandbox', 'allow-same-origin allow-modals');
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

const PRINT_LOAD_TIMEOUT_MS = 2000;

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

function throwIfPrintCancelled(signal: AbortSignal | undefined): void {
  if (signal?.aborted === true) {
    throw new PrintDocumentError('print', 'The print was cancelled before the dialog opened.');
  }
}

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
    const loaded = frameLoaded(innerWindow);
    inner.write(html);
    inner.close();
    await loaded;

    throwIfPrintCancelled(options.signal);
    printLoadedFrame(innerWindow);
  } finally {
    frame.remove();
  }
}
