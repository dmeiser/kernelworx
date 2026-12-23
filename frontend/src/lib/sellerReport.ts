import {
  centsTotal,
  columnLabel,
  compareText,
  dedupeByKey,
  qtyTotal,
  scopeMismatchMessage,
  stableSortRows,
  type ReportColumn,
  type ReportHeader,
  type ReportRowData,
  type ReportTable,
  type ReportTotal,
} from './reportModel';

export interface SellerOrderLineFact {
  orderId: string;
  lineItemId?: string | null;
  campaignId: string;
  profileId: string;
  unitCampaignId?: string | null;
  productId: string;
  productName: string;
  quantity: number;
  fulfilledQuantity: number;
  subtotalCents: number;
  orderDate: string;
}

export interface SellerCreditFact {
  allocationId: string;
  finalizationId: string;
  versionNumber: number;
  showAndSellId: string;
  unitCampaignId: string;
  campaignId: string;
  profileId: string;
  actualMinutes: number;
  baseAmountCents: number;
  roundingCreditCents: number;
  amountCents: number;
  status: string;
}

export interface SellerPendingFact {
  showAndSellId: string;
  unitCampaignId: string;
  campaignId: string;
  profileId: string;
  pendingAmountCents: number;
}

export interface RosterFact {
  unitCampaignId: string;
  campaignId: string;
  profileId: string;
  scoutName: string;
  campaignName: string;
  status: string;
  joinedAt: string;
  removedAt?: string | null;
}

export interface SellerReportInput {
  unitCampaignId: string;
  orderLines: readonly SellerOrderLineFact[];
  creditRows: readonly SellerCreditFact[];
  pendingAllocations: readonly SellerPendingFact[];
  roster: readonly RosterFact[];
}

export interface SellerRow extends ReportRowData {
  profileId: string;
  campaignId: string;
  scoutName: string;
  campaignName: string;
  membershipState: string;
  individualSalesCents: number;
  orderLineCount: number;
  approvedAllocationCents: number;
  approvedEventCount: number;
  suspendedAllocationCents: number;
  supersededAllocationCents: number;
  pendingAllocationCents: number;
  pendingEventCount: number;
  totalApprovedSalesCents: number;
}

export interface SellerLineRow extends ReportRowData {
  lineKey: string;
  orderId: string;
  profileId: string;
  scoutName: string;
  campaignId: string;
  productName: string;
  quantity: number;
  fulfilledQuantity: number;
  subtotalCents: number;
  orderDate: string;
}

export interface DeduplicationReport {
  duplicateOrderLines: number;
  duplicateCreditRows: number;
  duplicatePendingRows: number;
  unidentifiedOrderLines: number;
}

export interface SellerReportResult {
  header: ReportHeader;
  sellers: ReportTable;
  orderLines: ReportTable;
  deduplication: DeduplicationReport;
}

export class SellerScopeError extends Error {
  readonly subject: string;
  constructor(subject: string, message: string) {
    super(message);
    this.name = 'SellerScopeError';
    this.subject = subject;
  }
}

export class SellerDatasetError extends Error {
  readonly subject: string;
  constructor(subject: string, message: string) {
    super(message);
    this.name = 'SellerDatasetError';
    this.subject = subject;
  }
}

export const ROSTER_STATE_LABELS: Record<string, string> = {
  ACTIVE: 'Active',
  REMOVED: 'Removed',
  UNKNOWN: 'Unknown',
};

export function rosterStateLabel(status: string): string {
  return ROSTER_STATE_LABELS[status] ?? status;
}

export const SELLER_COLUMNS: readonly ReportColumn[] = [
  { key: 'profileId', label: 'Scout', kind: 'id' },
  { key: 'scoutName', label: 'Scout name', kind: 'text' },
  { key: 'campaignId', label: 'Scout Campaign', kind: 'id' },
  { key: 'campaignName', label: 'Scout Campaign name', kind: 'text' },
  {
    key: 'membershipState',
    label: 'Roster state',
    kind: 'text',
    format: (value) => rosterStateLabel(String(value ?? '')),
  },
  { key: 'individualSalesCents', label: 'Individual sales', kind: 'cents' },
  { key: 'orderLineCount', label: 'Order lines', kind: 'qty' },
  { key: 'approvedAllocationCents', label: 'Approved Show & Sell credit', kind: 'cents' },
  { key: 'suspendedAllocationCents', label: 'Suspended credit', kind: 'cents' },
  { key: 'supersededAllocationCents', label: 'Superseded credit', kind: 'cents' },
  { key: 'pendingAllocationCents', label: 'Pending credit', kind: 'cents' },
  { key: 'totalApprovedSalesCents', label: 'Total approved sales', kind: 'cents' },
];

export const SELLER_LINE_COLUMNS: readonly ReportColumn[] = [
  { key: 'orderId', label: 'Order', kind: 'id' },
  { key: 'profileId', label: 'Scout', kind: 'id' },
  { key: 'scoutName', label: 'Scout name', kind: 'text' },
  { key: 'productName', label: 'Product', kind: 'text' },
  { key: 'quantity', label: 'Quantity', kind: 'qty' },
  { key: 'fulfilledQuantity', label: 'Fulfilled', kind: 'qty' },
  { key: 'subtotalCents', label: 'Line total', kind: 'cents' },
  { key: 'orderDate', label: 'Ordered', kind: 'instant' },
];

export function orderLineKey(line: SellerOrderLineFact, occurrence: number): string {
  if (line.lineItemId) return `line:${line.orderId}:${line.lineItemId}`;
  return `legacy:${line.orderId}:${line.productId}:${String(occurrence)}`;
}

function hasStableIdentity(line: SellerOrderLineFact): boolean {
  return line.lineItemId !== null && line.lineItemId !== undefined && line.lineItemId !== '';
}

function assertOrigin(unitCampaignId: string | null | undefined, expected: string, subject: string): void {
  const message = scopeMismatchMessage(unitCampaignId, expected, subject);
  if (message !== null) throw new SellerScopeError(subject, message);
}

function identityOf(profileId: string, campaignId: string): string {
  return `${profileId}:${campaignId}`;
}

export function currentMembership(rows: readonly RosterFact[]): RosterFact | undefined {
  if (rows.length === 0) return undefined;
  return rows.reduce((latest, row) => (row.joinedAt >= latest.joinedAt ? row : latest));
}

export function rosterStateOf(rows: readonly RosterFact[]): string {
  const row = currentMembership(rows);
  return row === undefined ? 'UNKNOWN' : row.status;
}

function rosterMap(roster: readonly RosterFact[], unitCampaignId: string): Map<string, RosterFact[]> {
  const grouped = new Map<string, RosterFact[]>();
  for (const row of roster) {
    if (row.unitCampaignId !== unitCampaignId) continue;
    const key = identityOf(row.profileId, row.campaignId);
    const list = grouped.get(key) ?? [];
    list.push(row);
    grouped.set(key, list);
  }
  return grouped;
}

function rosterRows(grouped: ReadonlyMap<string, RosterFact[]>, profileId: string, campaignId: string): RosterFact[] {
  return grouped.get(identityOf(profileId, campaignId)) ?? [];
}

function nameAt(rows: readonly RosterFact[], fallback: string, pick: (row: RosterFact) => string): string {
  const current = currentMembership(rows);
  return current === undefined ? fallback : pick(current);
}

function keyOrderLines(lines: readonly SellerOrderLineFact[]): { row: SellerOrderLineFact; key: string }[] {
  const occurrences = new Map<string, number>();
  return lines.map((line) => {
    const legacyKey = `${line.orderId}:${line.productId}`;
    const seen = (occurrences.get(legacyKey) ?? 0) + 1;
    occurrences.set(legacyKey, seen);
    return { row: line, key: orderLineKey(line, seen) };
  });
}

function assertOneCreditAnswer(credits: readonly SellerCreditFact[]): void {
  const answers = new Map<string, SellerCreditFact>();
  for (const credit of credits) {
    const seen = answers.get(credit.allocationId);
    if (seen === undefined) answers.set(credit.allocationId, credit);
    else if (!sameAnswer(seen, credit)) {
      throw new SellerDatasetError(
        credit.allocationId,
        `Allocation ${credit.allocationId} answered twice, disagreeing on ${differingFields(seen, credit).join(', ')}; one allocation owes one answer, and a seller's total cannot depend on which read arrived first.`,
      );
    }
  }
}

const CREDIT_ANSWER_FIELDS: readonly (keyof SellerCreditFact)[] = [
  'status',
  'finalizationId',
  'versionNumber',
  'amountCents',
];

function sameAnswer(a: SellerCreditFact, b: SellerCreditFact): boolean {
  return CREDIT_ANSWER_FIELDS.every((field) => a[field] === b[field]);
}

function differingFields(a: SellerCreditFact, b: SellerCreditFact): string[] {
  return CREDIT_ANSWER_FIELDS.filter((field) => a[field] !== b[field]).map(
    (field) => `${String(field)} (${String(a[field])} against ${String(b[field])})`,
  );
}

function sellerRows(
  lines: readonly { row: SellerOrderLineFact; key: string }[],
  credits: readonly SellerCreditFact[],
  pending: readonly SellerPendingFact[],
  roster: ReadonlyMap<string, RosterFact[]>,
): SellerRow[] {
  const byIdentity = new Map<string, SellerRow>();
  const touch = (profileId: string, campaignId: string): SellerRow => {
    const key = identityOf(profileId, campaignId);
    const existing = byIdentity.get(key);
    if (existing) return existing;
    const rows = rosterRows(roster, profileId, campaignId);
    const row: SellerRow = {
      profileId,
      campaignId,
      scoutName: nameAt(rows, profileId, (r) => r.scoutName),
      campaignName: nameAt(rows, campaignId, (r) => r.campaignName),
      membershipState: rosterStateOf(rows),
      individualSalesCents: 0,
      orderLineCount: 0,
      approvedAllocationCents: 0,
      approvedEventCount: 0,
      suspendedAllocationCents: 0,
      supersededAllocationCents: 0,
      pendingAllocationCents: 0,
      pendingEventCount: 0,
      totalApprovedSalesCents: 0,
    };
    byIdentity.set(key, row);
    return row;
  };
  for (const entry of lines) addLine(touch(entry.row.profileId, entry.row.campaignId), entry.row);
  for (const credit of credits) addCredit(touch(credit.profileId, credit.campaignId), credit);
  for (const share of pending) addPending(touch(share.profileId, share.campaignId), share);
  return [...byIdentity.values()].map((row) => ({
    ...row,
    totalApprovedSalesCents: row.individualSalesCents + row.approvedAllocationCents,
  }));
}

function addLine(row: SellerRow, line: SellerOrderLineFact): void {
  row.individualSalesCents += line.subtotalCents;
  row.orderLineCount += 1;
}

function addCredit(row: SellerRow, credit: SellerCreditFact): void {
  if (credit.status === 'APPROVED') {
    row.approvedAllocationCents += credit.amountCents;
    row.approvedEventCount += 1;
    return;
  }
  if (credit.status === 'SUSPENDED') {
    row.suspendedAllocationCents += credit.amountCents;
    return;
  }
  row.supersededAllocationCents += credit.amountCents;
}

function addPending(row: SellerRow, share: SellerPendingFact): void {
  row.pendingAllocationCents += share.pendingAmountCents;
  row.pendingEventCount += 1;
}

function lineRows(
  lines: readonly { row: SellerOrderLineFact; key: string }[],
  roster: ReadonlyMap<string, RosterFact[]>,
): SellerLineRow[] {
  return lines.map(({ key, row }) => {
    const membership = rosterRows(roster, row.profileId, row.campaignId);
    return {
      lineKey: key,
      orderId: row.orderId,
      profileId: row.profileId,
      scoutName: nameAt(membership, row.profileId, (r) => r.scoutName),
      campaignId: row.campaignId,
      productName: row.productName,
      quantity: row.quantity,
      fulfilledQuantity: row.fulfilledQuantity,
      subtotalCents: row.subtotalCents,
      orderDate: row.orderDate,
    };
  });
}

function sellerTotals(rows: readonly SellerRow[]): ReportTotal[] {
  const centsKeys = [
    'individualSalesCents',
    'approvedAllocationCents',
    'suspendedAllocationCents',
    'supersededAllocationCents',
    'pendingAllocationCents',
    'totalApprovedSalesCents',
  ];
  return [
    ...centsKeys.map((key) => centsTotal(rows, key, columnLabel(SELLER_COLUMNS, key))),
    qtyTotal(rows, 'orderLineCount', columnLabel(SELLER_COLUMNS, 'orderLineCount')),
  ];
}

function compareSellers(a: SellerRow, b: SellerRow): number {
  return (
    compareText(a.scoutName, b.scoutName) ||
    compareText(a.profileId, b.profileId) ||
    compareText(a.campaignId, b.campaignId)
  );
}

function compareLines(a: SellerLineRow, b: SellerLineRow): number {
  return (
    compareText(a.orderDate, b.orderDate) || compareText(a.orderId, b.orderId) || compareText(a.lineKey, b.lineKey)
  );
}

export function assembleSellerReport(
  input: SellerReportInput,
  header: Omit<ReportHeader, 'report' | 'scope'>,
): SellerReportResult {
  for (const line of input.orderLines)
    assertOrigin(line.unitCampaignId, input.unitCampaignId, `Order line ${line.orderId}`);
  for (const credit of input.creditRows)
    assertOrigin(credit.unitCampaignId, input.unitCampaignId, `Credit ${credit.allocationId}`);
  for (const share of input.pendingAllocations)
    assertOrigin(share.unitCampaignId, input.unitCampaignId, `Pending share ${share.showAndSellId}`);

  const keyed = keyOrderLines(input.orderLines);
  assertOneCreditAnswer(input.creditRows);
  const lines = dedupeByKey(keyed, hasStableIdentity);
  const credits = dedupeByKey(
    input.creditRows.map((row) => ({ row, key: `credit:${row.allocationId}` })),
    () => true,
  );
  const pending = dedupeByKey(
    input.pendingAllocations.map((row) => ({
      row,
      key: `pending:${row.showAndSellId}:${row.profileId}:${row.campaignId}`,
    })),
    () => true,
  );
  const roster = rosterMap(input.roster, input.unitCampaignId);

  const sellers = stableSortRows(
    sellerRows(
      lines.unique,
      credits.unique.map((entry) => entry.row),
      pending.unique.map((entry) => entry.row),
      roster,
    ),
    compareSellers,
  );
  const orderLineRows = stableSortRows(lineRows(lines.unique, roster), compareLines);

  return {
    header: { ...header, report: 'unit-seller', scope: { unitCampaignId: input.unitCampaignId } },
    sellers: { columns: SELLER_COLUMNS, rows: sellers, totals: sellerTotals(sellers) },
    orderLines: {
      columns: SELLER_LINE_COLUMNS,
      rows: orderLineRows,
      totals: [
        centsTotal(orderLineRows, 'subtotalCents', columnLabel(SELLER_LINE_COLUMNS, 'subtotalCents')),
        qtyTotal(orderLineRows, 'quantity', columnLabel(SELLER_LINE_COLUMNS, 'quantity')),
        qtyTotal(orderLineRows, 'fulfilledQuantity', columnLabel(SELLER_LINE_COLUMNS, 'fulfilledQuantity')),
      ],
    },
    deduplication: {
      duplicateOrderLines: lines.duplicates,
      duplicateCreditRows: credits.duplicates,
      duplicatePendingRows: pending.duplicates,
      unidentifiedOrderLines: lines.unidentified,
    },
  };
}
