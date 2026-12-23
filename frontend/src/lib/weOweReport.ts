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
import { closeReasonLabel, weOweStatusLabel } from './saleDesk';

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
  valueCentsSnapshot: number;
  closeReason?: string | null;
}

export interface WeOweFulfillmentFact {
  fulfillmentId: string;
  weOweId: string;
  quantity: number;
  source: string;
}

export interface WeOweReportInput {
  unitCampaignId: string;
  obligations: readonly WeOweObligationFact[];
  fulfillments: readonly WeOweFulfillmentFact[];
  filter?: {
    showAndSellId?: string;
    productId?: string;
    buyerName?: string;
    status?: 'OPEN' | 'CLOSED';
  };
}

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

export interface WeOweReportResult extends ReportEnvelope {
  table: ReportTableOf<WeOweRow>;
  productTotals: ReportTableOf<WeOweProductRow>;
}

export interface WeOweProductRow extends ReportRowData {
  productId: string;
  productName: string;
  openLineCount: number;
  remainingQty: number;
  coveredQty: number;
  uncoveredQty: number;
  valueCents: number;
}

export const WE_OWE_PRODUCT_COLUMNS: readonly ReportColumn[] = [
  { key: 'productId', label: 'Product', kind: 'id' },
  { key: 'productName', label: 'Product name', kind: 'text' },
  { key: 'openLineCount', label: 'Open lines', kind: 'qty' },
  { key: 'remainingQty', label: 'Still owed', kind: 'qty' },
  { key: 'coveredQty', label: 'Covered', kind: 'qty' },
  { key: 'uncoveredQty', label: 'Uncovered', kind: 'qty' },
  { key: 'valueCents', label: 'Value of what is owed', kind: 'cents' },
];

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
  {
    key: 'status',
    label: 'State',
    kind: 'text',
    format: (value) => (value === 'OPEN' || value === 'CLOSED' ? weOweStatusLabel(value) : String(value ?? '')),
  },
  {
    key: 'closeReason',
    label: 'Closed by',
    kind: 'text',
    format: (value) => (value === 'FULFILLED' || value === 'CANCELLED' ? closeReasonLabel(value) : String(value ?? '')),
  },
  { key: 'valueCents', label: 'Value', kind: 'cents' },
];

const TOTALLED_QTY_COLUMNS: readonly string[] = WE_OWE_COLUMNS.filter((column) => column.kind === 'qty').map(
  (column) => column.key,
);

export function weOweState(remainingQty: number, reservedQty: number): 'OPEN' | 'CLOSED' {
  return isQuantityRowOpen(remainingQty, reservedQty) ? 'OPEN' : 'CLOSED';
}

export function weOweCoverage(remainingQty: number, reservedQty: number): { coveredQty: number; uncoveredQty: number } {
  return coverageOf(remainingQty, reservedQty);
}

export function weOweRemaining(
  fact: Pick<WeOweObligationFact, 'originalQty' | 'fulfilledQty' | 'cancelledQty'>,
): number {
  return remainingQuantity(fact);
}

export function weOweOutstandingValueCents(fact: WeOweObligationFact, remainingQty: number): number {
  const unitPriceCentsSnapshot = assertWholeCents(
    fact.valueCentsSnapshot / fact.originalQty,
    `We Owe line ${fact.weOweId} snapshot value per unit`,
  );
  return unitPriceCentsSnapshot * remainingQty;
}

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
