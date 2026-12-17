/**
 * Inventory and Council Needs assembly (checklist §7.2.2; spec §5.2, §13.2,
 * §13.3 RPT-04–RPT-09).
 *
 * The position row answers with the server's current quantities, but a report
 * that trusted only those fields could not show the per-Scout custody behind the
 * aggregate, the open allocations behind the assignment, or the obligations
 * behind the We Owe figures — and a dataset read across a write can hold one
 * version of a balance beside another version's allocations. So this assembler
 * builds every derived figure from the raw rows together: open event allocations
 * for the assignment, custody rows for With Scout, obligations for covered and
 * uncovered We Owe, and raw Order lines plus uncovered We Owe for Council
 * demand.
 *
 * Council on-order supply and With Scout custody stand beside the two Council
 * Needs figures and never reduce either one (RPT-08, RPT-09).
 */

import {
  assertSameOrigin,
  columnLabel,
  compareText,
  coverageOf,
  isQuantityRowOpen,
  qtyTotal,
  remainingQuantity,
  stableSortRows,
  sumQty,
  type ReportColumn,
  type ReportEnvelope,
  type ReportRowData,
  type ReportTableOf,
  type ReportTotal,
} from './reportModel';
import type { ReportHeader } from './reportModel';

/** The Unit's preference for which Council Needs figure is the primary summary (RPT-07). */
export type CouncilNeedBasis = 'PHYSICAL_STOCK' | 'AFTER_ASSIGNMENTS';

/** Raw Order line demand: what was ordered and what has already been fulfilled. */
export interface OrderLineDemandFact {
  unitCampaignId: string;
  productId: string;
  quantity: number;
  fulfilledQuantity: number;
}

/** Open event allocation as the report reads it. */
export interface EventAllocationFact {
  unitCampaignId: string;
  productId: string;
  showAndSellId: string;
  status: string;
  allocatedQty: number;
  soldQty: number;
  releasedQty: number;
  remainingQty: number;
}

/** We Owe obligation as the report reads it. */
export interface WeOweQuantityFact {
  unitCampaignId: string;
  productId: string;
  status: string;
  originalQty: number;
  fulfilledQty: number;
  cancelledQty: number;
  reservedQty: number;
  remainingQty: number;
}

/** One product's central balance and its separate Council on-order figure. */
export interface InventoryBalanceFact {
  unitCampaignId: string;
  productId: string;
  kernelPhysicalQty: number;
  councilOnOrderQty: number;
}

/** One Scout's custody of one product in one Unit Campaign. */
export interface CustodyFact {
  unitCampaignId: string;
  productId: string;
  profileId: string;
  withScoutQty: number;
}

/** Everything the inventory and Council Needs assembler reads. */
export interface InventoryReportInput {
  unitCampaignId: string;
  balances: readonly InventoryBalanceFact[];
  custody: readonly CustodyFact[];
  allocations: readonly EventAllocationFact[];
  obligations: readonly WeOweQuantityFact[];
  orderLines: readonly OrderLineDemandFact[];
  /** Which calculation is the Unit's primary summary; both are always present. */
  primaryBasis?: CouncilNeedBasis;
  /** Display names, keyed by productId. */
  productNames?: Readonly<Record<string, string>>;
  /** Display names, keyed by profileId. */
  scoutNames?: Readonly<Record<string, string>>;
}

/** One product's inventory position with its two Council Needs figures (RPT-04–RPT-08). */
export interface InventoryProductRow extends ReportRowData {
  productId: string;
  productName: string;
  kernelPhysicalQty: number;
  soldInPossessionQty: number;
  sellableKernelQty: number;
  assignedOpenQty: number;
  unassignedKernelQty: number;
  assignmentOverageQty: number;
  withScoutQty: number;
  totalUnitOwnedUndeliveredQty: number;
  coveredWeOweQty: number;
  uncoveredWeOweQty: number;
  councilOnOrderQty: number;
  orderDemandQty: number;
  actualDemandQty: number;
  physicalStockNeed: number;
  afterAssignmentsNeed: number;
}

/** One Scout's custody line for a product (RPT-04 "With Scout in aggregate and per Scout"). */
export interface CustodyRow extends ReportRowData {
  productId: string;
  productName: string;
  profileId: string;
  scoutName: string;
  withScoutQty: number;
}

/** The inventory and Council Needs report, with its per-Scout custody lines alongside. */
export interface InventoryReportResult extends ReportEnvelope {
  table: ReportTableOf<InventoryProductRow>;
  /** The per-Scout custody lines the With Scout aggregate is made of (RPT-04). */
  custody: ReportTableOf<CustodyRow>;
  /**
   * Which of the two Council Needs figures this Unit asked to lead with (RPT-07).
   *
   * Both figures are always in the table; this names the one the screen prints
   * first, so a Unit's stated preference reaches every renderer instead of being
   * re-decided by each one.
   */
  councilNeedBasis: CouncilNeedBasis;
}

/** The per-Scout custody table's columns, so custody prints with the same kinds everywhere. */
export const CUSTODY_COLUMNS: readonly ReportColumn[] = [
  { key: 'productId', label: 'Product', kind: 'id' },
  { key: 'productName', label: 'Product name', kind: 'text' },
  { key: 'profileId', label: 'Scout', kind: 'id' },
  { key: 'scoutName', label: 'Scout name', kind: 'text' },
  { key: 'withScoutQty', label: 'With Scout', kind: 'qty' },
];

/** The inventory table's columns, shared by the screen and every writer. */
export const INVENTORY_COLUMNS: readonly ReportColumn[] = [
  { key: 'productId', label: 'Product', kind: 'id' },
  { key: 'productName', label: 'Product name', kind: 'text' },
  { key: 'kernelPhysicalQty', label: 'Kernel physical on hand', kind: 'qty' },
  { key: 'soldInPossessionQty', label: 'Sold product in our possession', kind: 'qty' },
  { key: 'sellableKernelQty', label: 'Sellable Kernel stock', kind: 'qty' },
  { key: 'assignedOpenQty', label: 'Assigned to open Show & Sells', kind: 'qty' },
  { key: 'unassignedKernelQty', label: 'Unassigned Kernel stock', kind: 'qty' },
  { key: 'assignmentOverageQty', label: 'Assignment overage', kind: 'qty' },
  { key: 'withScoutQty', label: 'With Scout', kind: 'qty' },
  { key: 'totalUnitOwnedUndeliveredQty', label: 'Total unit-owned undelivered', kind: 'qty' },
  { key: 'coveredWeOweQty', label: 'Covered We Owe', kind: 'qty' },
  { key: 'uncoveredWeOweQty', label: 'Uncovered We Owe', kind: 'qty' },
  { key: 'councilOnOrderQty', label: 'Council on order', kind: 'qty' },
  { key: 'orderDemandQty', label: 'Unfulfilled individual demand', kind: 'qty' },
  { key: 'actualDemandQty', label: 'Actual demand', kind: 'qty' },
  { key: 'physicalStockNeed', label: 'Physical-stock Council need', kind: 'qty' },
  { key: 'afterAssignmentsNeed', label: 'After-assignments Council need', kind: 'qty' },
];

/** Every quantity column carries a total, so a filtered report totals what it printed. */
const TOTALLED_COLUMNS: readonly string[] = INVENTORY_COLUMNS.filter((column) => column.kind === 'qty').map(
  (column) => column.key,
);

/** The two Council Needs calculations (RPT-06). Neither reads custody or on-order supply. */
export function councilNeeds(input: { demandQty: number; sellableKernelQty: number; unassignedKernelQty: number }): {
  physicalStockNeed: number;
  afterAssignmentsNeed: number;
} {
  return {
    physicalStockNeed: Math.max(0, input.demandQty - input.sellableKernelQty),
    afterAssignmentsNeed: Math.max(0, input.demandQty - input.unassignedKernelQty),
  };
}

/**
 * Unsold, unreleased quantity an open allocation still owes the event.
 *
 * A released or cancelled allocation owes nothing; an open row's `remainingQty`
 * is what the event holds, floored at zero so a stale read never turns a negative
 * quantity into a bigger assignment.
 */
export function openAllocationQuantity(row: EventAllocationFact): number {
  if (row.status !== 'OPEN') return 0;
  return Math.max(0, row.remainingQty);
}

/** Individual demand from one Order line: ordered minus already fulfilled (RPT-05). */
export function orderLineDemand(line: OrderLineDemandFact): number {
  return Math.max(0, line.quantity - line.fulfilledQuantity);
}

/**
 * Whether an obligation still owes anything — read from its quantities.
 *
 * The row also carries a stored status, which a write can leave behind its numbers.
 * `weOweReport` derives openness from the quantities, so a row stored closed while
 * it still carries quantity would otherwise count as demand in one report and not
 * in the other, and the two screens would state different needs for one line.
 */
function isOpenObligation(row: WeOweQuantityFact): boolean {
  return isQuantityRowOpen(obligationRemaining(row), Math.max(0, row.reservedQty));
}

/**
 * What an obligation still owes, from what was ordered, fulfilled, and taken back.
 *
 * One copy of this arithmetic with `weOweReport`, so the two reports cannot print
 * two different remainders for one line.
 */
export function obligationRemaining(row: WeOweQuantityFact): number {
  return remainingQuantity(row);
}

/**
 * Covered and uncovered We Owe over the open obligations of one product.
 *
 * Coverage is capped at the remainder exactly as the We Owe lines cap it, so
 * `covered + uncovered` equals the remainder, and a stale row whose reservation
 * exceeds it cannot report more covered stock than exists or drive
 * `sellableKernelQty = kernelPhysical - covered` negative.
 */
export function weOweCoverageOf(openObligations: readonly WeOweQuantityFact[]): {
  coveredWeOweQty: number;
  uncoveredWeOweQty: number;
} {
  let covered = 0;
  let uncovered = 0;
  for (const row of openObligations) {
    const coverage = coverageOf(obligationRemaining(row), row.reservedQty);
    covered += coverage.coveredQty;
    uncovered += coverage.uncoveredQty;
  }
  return { coveredWeOweQty: covered, uncoveredWeOweQty: uncovered };
}

/** One product's raw rows, gathered from every read the report consumes. */
interface ProductFacts {
  balances: readonly InventoryBalanceFact[];
  custody: readonly CustodyFact[];
  allocations: readonly EventAllocationFact[];
  obligations: readonly WeOweQuantityFact[];
  orderLines: readonly OrderLineDemandFact[];
}

/** Each read grouped by product, so one product's row gathers every read's rows for it. */
interface ProductGroups {
  balances: Map<string, InventoryBalanceFact[]>;
  custody: Map<string, CustodyFact[]>;
  allocations: Map<string, EventAllocationFact[]>;
  obligations: Map<string, WeOweQuantityFact[]>;
  orderLines: Map<string, OrderLineDemandFact[]>;
}

function groupByProduct<T extends { productId: string }>(rows: readonly T[]): Map<string, T[]> {
  const grouped = new Map<string, T[]>();
  for (const row of rows) {
    const list = grouped.get(row.productId) ?? [];
    list.push(row);
    grouped.set(row.productId, list);
  }
  return grouped;
}

function groupFacts(input: InventoryReportInput): ProductGroups {
  return {
    balances: groupByProduct(input.balances),
    custody: groupByProduct(input.custody),
    allocations: groupByProduct(input.allocations),
    obligations: groupByProduct(input.obligations),
    orderLines: groupByProduct(input.orderLines),
  };
}

function listOf<T>(grouped: Map<string, T[]>, productId: string): T[] {
  return grouped.get(productId) ?? [];
}

/** One product's rows from every read, or empty where a read names nothing for it. */
function factsFor(groups: ProductGroups, productId: string): ProductFacts {
  return {
    balances: listOf(groups.balances, productId),
    custody: listOf(groups.custody, productId),
    allocations: listOf(groups.allocations, productId),
    obligations: listOf(groups.obligations, productId),
    orderLines: listOf(groups.orderLines, productId),
  };
}

/**
 * Every product the report covers.
 *
 * A product can appear in any one read — stock with no demand, demand with no
 * balance row yet, custody of a product nothing has received — and the report
 * answers for all of them, because a missing row is a zero, not an omission.
 */
function productIdsOf(input: InventoryReportInput): string[] {
  const ids = new Set<string>();
  for (const rows of [input.balances, input.custody, input.allocations, input.obligations, input.orderLines]) {
    for (const row of rows) ids.add(row.productId);
  }
  return [...ids];
}

/**
 * The §5.2 quantities for one product, all of them from its raw rows.
 *
 * `soldInPossessionQty` is the We Owe reservation on open obligations, and the
 * sellable/assigned/unassigned/overage figures follow §5.2's definitions exactly.
 */
function productQuantities(facts: ProductFacts) {
  const openObligations = facts.obligations.filter(isOpenObligation);
  const kernelPhysicalQty = sumQty(facts.balances.map((row) => row.kernelPhysicalQty));
  const coverage = weOweCoverageOf(openObligations);
  const sellableKernelQty = kernelPhysicalQty - coverage.coveredWeOweQty;
  const assignedOpenQty = sumQty(facts.allocations.map(openAllocationQuantity));
  const withScoutQty = sumQty(facts.custody.map((row) => row.withScoutQty));
  const orderDemandQty = sumQty(facts.orderLines.map(orderLineDemand));
  return {
    kernelPhysicalQty,
    soldInPossessionQty: coverage.coveredWeOweQty,
    sellableKernelQty,
    assignedOpenQty,
    unassignedKernelQty: Math.max(0, sellableKernelQty - assignedOpenQty),
    assignmentOverageQty: Math.max(0, assignedOpenQty - sellableKernelQty),
    withScoutQty,
    totalUnitOwnedUndeliveredQty: kernelPhysicalQty + withScoutQty,
    coveredWeOweQty: coverage.coveredWeOweQty,
    uncoveredWeOweQty: coverage.uncoveredWeOweQty,
    councilOnOrderQty: sumQty(facts.balances.map((row) => row.councilOnOrderQty)),
    orderDemandQty,
    actualDemandQty: orderDemandQty + coverage.uncoveredWeOweQty,
  };
}

/** One product's report row: its quantities, its names, and both Council Needs figures. */
function productRow(productId: string, facts: ProductFacts, input: InventoryReportInput): InventoryProductRow {
  const quantities = productQuantities(facts);
  const needs = councilNeeds({
    demandQty: quantities.actualDemandQty,
    sellableKernelQty: quantities.sellableKernelQty,
    unassignedKernelQty: quantities.unassignedKernelQty,
  });
  return {
    productId,
    productName: nameOf(input.productNames, productId),
    ...quantities,
    physicalStockNeed: needs.physicalStockNeed,
    afterAssignmentsNeed: needs.afterAssignmentsNeed,
  };
}

/** The per-Scout custody lines the aggregate is made of, named where a roster name exists. */
function custodyRowsOf(input: InventoryReportInput): CustodyRow[] {
  return input.custody.map((row) => ({
    productId: row.productId,
    productName: nameOf(input.productNames, row.productId),
    profileId: row.profileId,
    scoutName: nameOf(input.scoutNames, row.profileId),
    withScoutQty: row.withScoutQty,
  }));
}

function inventoryTotals(rows: readonly InventoryProductRow[]): ReportTotal[] {
  return TOTALLED_COLUMNS.map((key) => qtyTotal(rows, key, columnLabel(INVENTORY_COLUMNS, key)));
}

function nameOf(labels: Readonly<Record<string, string>> | undefined, id: string): string {
  return labels?.[id] ?? id;
}

function compareProducts(a: InventoryProductRow, b: InventoryProductRow): number {
  return compareText(a.productName, b.productName) || compareText(a.productId, b.productId);
}

function compareCustody(a: CustodyRow, b: CustodyRow): number {
  return (
    compareText(a.productName, b.productName) ||
    compareText(a.scoutName, b.scoutName) ||
    compareText(a.profileId, b.profileId)
  );
}

/** Every read the report consumes, so one scope check can walk each of them. */
function scopeCheckedRows(
  input: InventoryReportInput,
): { subject: string; rows: readonly { unitCampaignId: string; productId: string }[] }[] {
  return [
    { subject: 'Inventory balance', rows: input.balances },
    { subject: 'Custody balance', rows: input.custody },
    { subject: 'Event allocation', rows: input.allocations },
    { subject: 'We Owe obligation', rows: input.obligations },
    { subject: 'Order line', rows: input.orderLines },
  ];
}

/**
 * Refuse a row naming another Unit Campaign.
 *
 * The header stamps one Unit Campaign and every figure in the table is a sum over
 * the rows it counted, so a row from another Unit is silently summed into this
 * Unit's product row. That is the one error an inventory report cannot show.
 */
function assertRowsInScope(input: InventoryReportInput): void {
  for (const group of scopeCheckedRows(input)) {
    for (const row of group.rows) {
      assertSameOrigin(row.unitCampaignId, input.unitCampaignId, `${group.subject} ${row.productId}`);
    }
  }
}

/** Assemble the product-level inventory report and the per-Scout custody rows. */
export function assembleInventoryReport(
  input: InventoryReportInput,
  header: Omit<ReportHeader, 'report' | 'scope'>,
): InventoryReportResult {
  assertRowsInScope(input);
  const groups = groupFacts(input);
  const rows = productIdsOf(input).map((productId) => productRow(productId, factsFor(groups, productId), input));
  const sortedRows = stableSortRows(rows, compareProducts);
  const custody = stableSortRows(custodyRowsOf(input), compareCustody);
  return {
    header: { ...header, report: 'inventory', scope: { unitCampaignId: input.unitCampaignId } },
    table: { columns: INVENTORY_COLUMNS, rows: sortedRows, totals: inventoryTotals(sortedRows) },
    custody: {
      columns: CUSTODY_COLUMNS,
      rows: custody,
      totals: [qtyTotal(custody, 'withScoutQty', columnLabel(CUSTODY_COLUMNS, 'withScoutQty'))],
    },
    councilNeedBasis: input.primaryBasis ?? 'PHYSICAL_STOCK',
  };
}
