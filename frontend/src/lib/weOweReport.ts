/**
 * We Owe assembly (checklist §7.2.3; spec §10 OWE-06, OWE-07, OWE-09).
 *
 * One obligation is one event/product/buyer line, and every figure on it comes
 * from the raw quantities the obligation row carries plus its fulfillment rows:
 *
 * - `remainingQty` is what the sale still owes the buyer (original, less
 *   fulfilled, less what a correction took back);
 * - `coveredQty` is the quantity stock is currently held against — sold product
 *   in our possession — and `uncoveredQty` is the part nothing is promised to
 *   yet (OWE-04, OWE-05);
 * - the two fulfillment sources are kept apart, because a Kernel fulfillment
 *   consumed Unit stock and an external/Council fulfillment consumed none
 *   (OWE-07), and one total would hide which one a Unit still has to buy for;
 * - `OPEN`/`CLOSED` is derived from the quantities, not copied: the line closes
 *   only when nothing remains and no reservation is still unresolved (OWE-09).
 *
 * The money figure is the sale's snapshot unit price times the quantity that is
 * still owed, and this assembler takes no live catalog price at all, which is
 * what makes a historical We Owe line survive a later price change or a
 * re-finalization unchanged.
 */

import {
  assertSameOrigin,
  assertWholeCents,
  centsTotal,
  columnLabel,
  compareText,
  coverageOf,
  isQuantityRowOpen,
  qtyTotal,
  remainingQuantity,
  stableSortRows,
  sumCents,
  sumQty,
  type ReportColumn,
  type ReportEnvelope,
  type ReportRowData,
  type ReportTableOf,
  type ReportTotal,
} from './reportModel';
import type { ReportHeader } from './reportModel';

/** One We Owe obligation as the report reads it; the quantities are the SDL's own. */
export interface WeOweObligationFact {
  weOweId: string;
  unitCampaignId: string;
  showAndSellId: string;
  saleId: string;
  lineItemId: string;
  buyerName: string;
  productId: string;
  productNameSnapshot: string;
  originalQty: number;
  fulfilledQty: number;
  cancelledQty: number;
  reservedQty: number;
  /** The owed quantity priced at the sale's snapshot price, in whole cents. */
  valueCentsSnapshot: number;
  /** Set only when the obligation closed: FULFILLED or CANCELLED. */
  closeReason?: string | null;
}

/** One fulfillment of an obligation, with the stock source it drew on. */
export interface WeOweFulfillmentFact {
  fulfillmentId: string;
  weOweId: string;
  quantity: number;
  /** KERNEL_STOCK consumed Unit stock; EXTERNAL_COUNCIL consumed none (OWE-07). */
  source: string;
}

/** What the We Owe assembler reads. */
export interface WeOweReportInput {
  unitCampaignId: string;
  obligations: readonly WeOweObligationFact[];
  fulfillments: readonly WeOweFulfillmentFact[];
  /** Restrict the report to one event, one product, one buyer, or one state. */
  filter?: {
    showAndSellId?: string;
    productId?: string;
    buyerName?: string;
    status?: 'OPEN' | 'CLOSED';
  };
}

/** One event/product/buyer We Owe line. */
export interface WeOweRow extends ReportRowData {
  weOweId: string;
  showAndSellId: string;
  productId: string;
  productName: string;
  buyerName: string;
  originalQty: number;
  fulfilledQty: number;
  cancelledQty: number;
  remainingQty: number;
  reservedQty: number;
  coveredQty: number;
  uncoveredQty: number;
  kernelFulfilledQty: number;
  externalFulfilledQty: number;
  status: 'OPEN' | 'CLOSED';
  closeReason: string;
  valueCents: number;
}

/** The We Owe report: its lines plus the per-product roll-up the inventory screen cites. */
export interface WeOweReportResult extends ReportEnvelope {
  table: ReportTableOf<WeOweRow>;
  /** What open lines still need, per product, as its own columned table. */
  productTotals: ReportTableOf<WeOweProductRow>;
}

/** One product's roll-up of what its open lines still owe. */
export interface WeOweProductRow extends ReportRowData {
  productId: string;
  productName: string;
  openLineCount: number;
  remainingQty: number;
  coveredQty: number;
  uncoveredQty: number;
  valueCents: number;
}

/** The per-product roll-up's columns, so the roll-up prints through the same contract as the lines. */
export const WE_OWE_PRODUCT_COLUMNS: readonly ReportColumn[] = [
  { key: 'productId', label: 'Product', kind: 'id' },
  { key: 'productName', label: 'Product name', kind: 'text' },
  { key: 'openLineCount', label: 'Open lines', kind: 'qty' },
  { key: 'remainingQty', label: 'Still owed', kind: 'qty' },
  { key: 'coveredQty', label: 'Covered', kind: 'qty' },
  { key: 'uncoveredQty', label: 'Uncovered', kind: 'qty' },
  { key: 'valueCents', label: 'Value of what is owed', kind: 'cents' },
];

/** The We Owe table's columns, shared by the screen and every writer. */
export const WE_OWE_COLUMNS: readonly ReportColumn[] = [
  { key: 'showAndSellId', label: 'Show & Sell', kind: 'id' },
  { key: 'productId', label: 'Product', kind: 'id' },
  { key: 'productName', label: 'Product name', kind: 'text' },
  { key: 'buyerName', label: 'Buyer', kind: 'text' },
  { key: 'originalQty', label: 'Original quantity', kind: 'qty' },
  { key: 'fulfilledQty', label: 'Fulfilled', kind: 'qty' },
  { key: 'cancelledQty', label: 'Cancelled', kind: 'qty' },
  { key: 'remainingQty', label: 'Remaining', kind: 'qty' },
  { key: 'reservedQty', label: 'Reserved', kind: 'qty' },
  { key: 'coveredQty', label: 'Covered', kind: 'qty' },
  { key: 'uncoveredQty', label: 'Uncovered', kind: 'qty' },
  { key: 'kernelFulfilledQty', label: 'Fulfilled from Kernel stock', kind: 'qty' },
  { key: 'externalFulfilledQty', label: 'Fulfilled externally', kind: 'qty' },
  { key: 'status', label: 'State', kind: 'text' },
  { key: 'closeReason', label: 'Closed by', kind: 'text' },
  { key: 'valueCents', label: 'Value', kind: 'cents' },
];

const TOTALLED_QTY_COLUMNS: readonly string[] = WE_OWE_COLUMNS.filter((column) => column.kind === 'qty').map(
  (column) => column.key,
);

/**
 * The state an obligation's own quantities state (OWE-09).
 *
 * Nothing remaining is not enough on its own: a quantity still held against the
 * line is a reservation the Kernel has to fulfil or release first, so the line
 * stays open while it stands.
 */
export function weOweState(remainingQty: number, reservedQty: number): 'OPEN' | 'CLOSED' {
  return isQuantityRowOpen(remainingQty, reservedQty) ? 'OPEN' : 'CLOSED';
}

/**
 * One line's coverage of its remaining quantity (OWE-04, OWE-05).
 *
 * Covered is the stock held against the line and uncovered is the rest, which is
 * the quantity Council demand counts (RPT-05). Held stock cannot cover more than
 * the line still owes, so coverage is capped at the remaining quantity and
 * `coveredQty + uncoveredQty` always equals `remainingQty`; a negative figure
 * from a stale read floors to zero.
 */
export function weOweCoverage(remainingQty: number, reservedQty: number): { coveredQty: number; uncoveredQty: number } {
  return coverageOf(remainingQty, reservedQty);
}

/** What was ordered, fulfilled, and taken back: the line's remaining quantity. */
export function weOweRemaining(
  fact: Pick<WeOweObligationFact, 'originalQty' | 'fulfilledQty' | 'cancelledQty'>,
): number {
  return remainingQuantity(fact);
}

/**
 * The money one line still owes: the snapshot unit price at the remaining quantity.
 *
 * The obligation row stores one money figure, and the server writes it as the
 * original owed quantity priced at the sale's snapshot unit price (§5.15), so
 * that unit price is recovered exactly by dividing the stored value back across
 * the original quantity — no live catalog price is read, and the snapshot still
 * survives a later price change. Scaling it to the remaining quantity is what
 * makes a partially fulfilled line report what it still owes instead of the
 * whole sale line; a stored value that does not divide evenly into whole cents
 * per unit is malformed upstream, and the money rule refuses it there instead
 * of printing a rounded figure.
 */
export function weOweOutstandingValueCents(fact: WeOweObligationFact, remainingQty: number): number {
  const unitPriceCentsSnapshot = assertWholeCents(
    fact.valueCentsSnapshot / fact.originalQty,
    `We Owe line ${fact.weOweId} snapshot value per unit`,
  );
  return unitPriceCentsSnapshot * remainingQty;
}

/**
 * The fulfillments grouped by the line and the source that fulfilled it.
 *
 * Grouping once keeps the assembly linear in the rows it read. Scanning the whole
 * fulfillment collection per obligation per source is quadratic on a Unit's We Owe
 * history, which is exactly the table a report is asked to print.
 */
function fulfillmentsBySource(fulfillments: readonly WeOweFulfillmentFact[]): Map<string, number> {
  const totals = new Map<string, number>();
  for (const row of fulfillments) {
    const key = `${row.weOweId}:${row.source}`;
    totals.set(key, (totals.get(key) ?? 0) + row.quantity);
  }
  return totals;
}

function fulfilledBy(bySource: ReadonlyMap<string, number>, weOweId: string, source: string): number {
  return bySource.get(`${weOweId}:${source}`) ?? 0;
}

function weOweRow(fact: WeOweObligationFact, bySource: ReadonlyMap<string, number>): WeOweRow {
  const remainingQty = weOweRemaining(fact);
  const reservedQty = Math.max(0, fact.reservedQty);
  const coverage = weOweCoverage(remainingQty, reservedQty);
  // The state reads the reservation itself, not the capped coverage: a line with
  // nothing left to deliver is still open while stock stands held against it.
  const status = weOweState(remainingQty, reservedQty);
  return {
    weOweId: fact.weOweId,
    showAndSellId: fact.showAndSellId,
    productId: fact.productId,
    productName: fact.productNameSnapshot,
    buyerName: fact.buyerName,
    originalQty: fact.originalQty,
    fulfilledQty: fact.fulfilledQty,
    cancelledQty: fact.cancelledQty,
    remainingQty,
    reservedQty,
    coveredQty: coverage.coveredQty,
    uncoveredQty: coverage.uncoveredQty,
    kernelFulfilledQty: fulfilledBy(bySource, fact.weOweId, 'KERNEL_STOCK'),
    externalFulfilledQty: fulfilledBy(bySource, fact.weOweId, 'EXTERNAL_COUNCIL'),
    status,
    closeReason: status === 'CLOSED' ? (fact.closeReason ?? '') : '',
    valueCents: weOweOutstandingValueCents(fact, remainingQty),
  };
}

/** The filters the We Owe screen offers; each is an exact match on a row's own field. */
const FILTER_FIELDS = ['showAndSellId', 'productId', 'buyerName', 'status'] as const;

function matchesFilter(row: WeOweRow, filter: WeOweReportInput['filter']): boolean {
  if (!filter) return true;
  return FILTER_FIELDS.every((field) => filter[field] === undefined || row[field] === filter[field]);
}

function compareRows(a: WeOweRow, b: WeOweRow): number {
  return (
    compareText(a.showAndSellId, b.showAndSellId) ||
    compareText(a.productName, b.productName) ||
    compareText(a.buyerName, b.buyerName) ||
    compareText(a.weOweId, b.weOweId)
  );
}

/**
 * Per product: what the open lines still need.
 *
 * The roll-up says "still owed", so it counts open lines only: their counts are
 * what the inventory screen cites. A line's money figure is already its snapshot
 * unit price at the quantity still owed, so a closed line settles to nothing on
 * its own, but open lines remain the only rows counted.
 */
function productTotalsTable(rows: readonly WeOweRow[]): ReportTableOf<WeOweProductRow> {
  const byProduct = new Map<string, WeOweRow[]>();
  for (const row of rows) {
    const list = byProduct.get(row.productId) ?? [];
    list.push(row);
    byProduct.set(row.productId, list);
  }
  const tableRows = [...byProduct.entries()].map(([productId, productRows]) => {
    const open = productRows.filter((row) => row.status === 'OPEN');
    return {
      productId,
      productName: productRows[0].productName,
      openLineCount: open.length,
      remainingQty: sumQty(open.map((row) => row.remainingQty)),
      coveredQty: sumQty(open.map((row) => row.coveredQty)),
      uncoveredQty: sumQty(open.map((row) => row.uncoveredQty)),
      // A money column is summed under the money rule, so a fraction introduced
      // upstream fails here instead of reaching a printed dollar figure.
      valueCents: sumCents(
        open.map((row) => row.valueCents),
        'A We Owe value',
      ),
    };
  });
  const sorted = stableSortRows(
    tableRows,
    (a, b) => compareText(a.productName, b.productName) || compareText(a.productId, b.productId),
  );
  return {
    columns: WE_OWE_PRODUCT_COLUMNS,
    rows: sorted,
    totals: [
      ...['openLineCount', 'remainingQty', 'coveredQty', 'uncoveredQty'].map((key) =>
        qtyTotal(sorted, key, columnLabel(WE_OWE_PRODUCT_COLUMNS, key)),
      ),
      centsTotal(sorted, 'valueCents', columnLabel(WE_OWE_PRODUCT_COLUMNS, 'valueCents')),
    ],
  };
}

function weOweTotals(rows: readonly WeOweRow[]): ReportTotal[] {
  const qtyTotals = TOTALLED_QTY_COLUMNS.map((key) => qtyTotal(rows, key, columnLabel(WE_OWE_COLUMNS, key)));
  return [...qtyTotals, centsTotal(rows, 'valueCents', columnLabel(WE_OWE_COLUMNS, 'valueCents'))];
}

/**
 * Assemble the We Owe report: one line per obligation, filtered and sorted, with
 * the per-product roll-up of what is still owed.
 */
export function assembleWeOweReport(
  input: WeOweReportInput,
  header: Omit<ReportHeader, 'report' | 'scope'>,
): WeOweReportResult {
  for (const fact of input.obligations) {
    assertSameOrigin(fact.unitCampaignId, input.unitCampaignId, `We Owe line ${fact.weOweId}`);
  }
  const bySource = fulfillmentsBySource(input.fulfillments);
  const rows = stableSortRows(
    input.obligations.map((fact) => weOweRow(fact, bySource)).filter((row) => matchesFilter(row, input.filter)),
    compareRows,
  );
  return {
    header: { ...header, report: 'we-owe', scope: { unitCampaignId: input.unitCampaignId } },
    table: { columns: WE_OWE_COLUMNS, rows, totals: weOweTotals(rows) },
    productTotals: productTotalsTable(rows),
  };
}
