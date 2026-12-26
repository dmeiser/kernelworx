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

export type CouncilNeedBasis = 'PHYSICAL_STOCK' | 'AFTER_ASSIGNMENTS';

export interface OrderLineDemandFact {
  unitCampaignId: string;
  productId: string;
  quantity: number;
  fulfilledQuantity: number;
}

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

export interface InventoryBalanceFact {
  unitCampaignId: string;
  productId: string;
  kernelPhysicalQty: number;
  councilOnOrderQty: number;
}

export interface CustodyFact {
  unitCampaignId: string;
  productId: string;
  profileId: string;
  withScoutQty: number;
}

export interface InventoryReportInput {
  unitCampaignId: string;
  balances: readonly InventoryBalanceFact[];
  custody: readonly CustodyFact[];
  allocations: readonly EventAllocationFact[];
  obligations: readonly WeOweQuantityFact[];
  orderLines: readonly OrderLineDemandFact[];
  primaryBasis?: CouncilNeedBasis;
  productNames?: Readonly<Record<string, string>>;
  scoutNames?: Readonly<Record<string, string>>;
}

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

export interface CustodyRow extends ReportRowData {
  productId: string;
  productName: string;
  profileId: string;
  scoutName: string;
  withScoutQty: number;
}

export interface InventoryReportResult extends ReportEnvelope {
  table: ReportTableOf<InventoryProductRow>;
  custody: ReportTableOf<CustodyRow>;
  councilNeedBasis: CouncilNeedBasis;
}

export const CUSTODY_COLUMNS: readonly ReportColumn[] = [
  { key: 'productId', label: 'Product', kind: 'id' },
  { key: 'productName', label: 'Product name', kind: 'text' },
  { key: 'profileId', label: 'Scout', kind: 'id' },
  { key: 'scoutName', label: 'Scout name', kind: 'text' },
  { key: 'withScoutQty', label: 'Stock with Scouts', kind: 'qty' },
];

export const INVENTORY_COLUMNS: readonly ReportColumn[] = [
  { key: 'productId', label: 'Product', kind: 'id' },
  { key: 'productName', label: 'Product name', kind: 'text' },
  { key: 'kernelPhysicalQty', label: 'Unit stock physical on hand', kind: 'qty' },
  { key: 'soldInPossessionQty', label: 'Sold product in our possession', kind: 'qty' },
  { key: 'sellableKernelQty', label: 'Sellable Unit stock', kind: 'qty' },
  { key: 'assignedOpenQty', label: 'Assigned to open Show & Sells', kind: 'qty' },
  { key: 'unassignedKernelQty', label: 'Unassigned Unit stock', kind: 'qty' },
  { key: 'assignmentOverageQty', label: 'Assignment overage', kind: 'qty' },
  { key: 'withScoutQty', label: 'Stock with Scouts', kind: 'qty' },
  { key: 'totalUnitOwnedUndeliveredQty', label: 'Total unit-owned undelivered', kind: 'qty' },
  { key: 'coveredWeOweQty', label: 'Covered We Owe', kind: 'qty' },
  { key: 'uncoveredWeOweQty', label: 'Uncovered We Owe', kind: 'qty' },
  { key: 'councilOnOrderQty', label: 'Council on order', kind: 'qty' },
  { key: 'orderDemandQty', label: 'Unfulfilled individual demand', kind: 'qty' },
  { key: 'actualDemandQty', label: 'Actual demand', kind: 'qty' },
  { key: 'physicalStockNeed', label: 'Physical-stock Council need', kind: 'qty' },
  { key: 'afterAssignmentsNeed', label: 'After-assignments Council need', kind: 'qty' },
];

const TOTALLED_COLUMNS: readonly string[] = INVENTORY_COLUMNS.filter((column) => column.kind === 'qty').map(
  (column) => column.key,
);

export function councilNeeds(input: { demandQty: number; sellableKernelQty: number; unassignedKernelQty: number }): {
  physicalStockNeed: number;
  afterAssignmentsNeed: number;
} {
  return {
    physicalStockNeed: Math.max(0, input.demandQty - input.sellableKernelQty),
    afterAssignmentsNeed: Math.max(0, input.demandQty - input.unassignedKernelQty),
  };
}

export function openAllocationQuantity(row: EventAllocationFact): number {
  if (row.status !== 'OPEN') return 0;
  return Math.max(0, row.remainingQty);
}

export function orderLineDemand(line: OrderLineDemandFact): number {
  return Math.max(0, line.quantity - line.fulfilledQuantity);
}

function isOpenObligation(row: WeOweQuantityFact): boolean {
  return isQuantityRowOpen(obligationRemaining(row), Math.max(0, row.reservedQty));
}

export function obligationRemaining(row: WeOweQuantityFact): number {
  return remainingQuantity(row);
}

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

interface ProductFacts {
  balances: readonly InventoryBalanceFact[];
  custody: readonly CustodyFact[];
  allocations: readonly EventAllocationFact[];
  obligations: readonly WeOweQuantityFact[];
  orderLines: readonly OrderLineDemandFact[];
}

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

function factsFor(groups: ProductGroups, productId: string): ProductFacts {
  return {
    balances: listOf(groups.balances, productId),
    custody: listOf(groups.custody, productId),
    allocations: listOf(groups.allocations, productId),
    obligations: listOf(groups.obligations, productId),
    orderLines: listOf(groups.orderLines, productId),
  };
}

function productIdsOf(input: InventoryReportInput): string[] {
  const ids = new Set<string>();
  for (const rows of [input.balances, input.custody, input.allocations, input.obligations, input.orderLines]) {
    for (const row of rows) ids.add(row.productId);
  }
  return [...ids];
}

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

function assertRowsInScope(input: InventoryReportInput): void {
  for (const group of scopeCheckedRows(input)) {
    for (const row of group.rows) {
      assertSameOrigin(row.unitCampaignId, input.unitCampaignId, `${group.subject} ${row.productId}`);
    }
  }
}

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
