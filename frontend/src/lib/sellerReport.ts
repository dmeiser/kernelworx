/**
 * Unit seller report assembly (checklist §7.2.5; spec RPT-02, SPLIT-07, SPLIT-08).
 *
 * A seller row is the roster identity it belongs to — one Unit Campaign, one
 * Scout Campaign, one Scout — because that triple is the key the roster itself
 * uses and the key the money rows carry. Two Scout Campaigns for one Scout are
 * therefore two rows, and the same Scout in two Unit Campaigns never merges:
 * each row's sales come from the Order line's own immutable origin
 * (`unitCampaignOrderLines` answers the origin captured at sale time), and a line
 * naming no origin, or an origin other than the campaign being reported on, is
 * refused rather than attributed — inflating a seller with another Unit's sale is
 * the one error a seller report cannot survive.
 *
 * The combined figure is exactly SPLIT-08: individual Campaign sales plus the
 * approved allocations of finalized events. A suspended allocation (its event was
 * reopened) and a superseded one (a re-finalization replaced it) are reported and
 * audited but never counted in the total, and a pending share — which comes from
 * the finalization preview, never from the approved history — is always its own
 * column.
 *
 * Rows are deduplicated by their own stable identity, not by their seller, so the
 * same Order line answered twice counts once, while two rows for one Scout under
 * different origins stay two rows.
 */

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

/** One raw Order line from `unitCampaignOrderLines`, with the origin it was taken under. */
export interface SellerOrderLineFact {
  orderId: string;
  /** A line written before stable line ids carries none, so it names no identity of its own. */
  lineItemId?: string | null;
  campaignId: string;
  profileId: string;
  /** The Unit Campaign this sale's origin was captured at — the row's own, never the caller's. */
  unitCampaignId?: string | null;
  productId: string;
  productName: string;
  quantity: number;
  fulfilledQuantity: number;
  subtotalCents: number;
  orderDate: string;
}

/** One approved, suspended, or superseded Show & Sell credit row. */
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

/** One pending share, as the finalization preview computes it (SPLIT-06). */
export interface SellerPendingFact {
  showAndSellId: string;
  unitCampaignId: string;
  campaignId: string;
  profileId: string;
  pendingAmountCents: number;
}

/**
 * One roster membership as it stands now.
 *
 * A membership is one record per (Unit Campaign, Scout), and a rejoin **reactivates
 * that same record**: it keeps the original `joinedAt` and removes `removedAt`
 * outright (`reactivate_membership_action`). The interval a Scout spent out of the
 * troop is therefore not retained, and no report can say which roster state a past
 * sale was taken under, or which name they went by then. This carries the state and
 * the names the roster holds now, and the report says no more than that.
 */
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

/** What the Unit seller assembler reads. */
export interface SellerReportInput {
  unitCampaignId: string;
  orderLines: readonly SellerOrderLineFact[];
  creditRows: readonly SellerCreditFact[];
  pendingAllocations: readonly SellerPendingFact[];
  roster: readonly RosterFact[];
}

/** One seller: the roster identity, its money by state, and the SPLIT-08 total. */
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

/** One Order line as the report prints it, with the name the roster holds for its Scout. */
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

/** How many rows the identity check removed, and how many it could not judge. */
export interface DeduplicationReport {
  duplicateOrderLines: number;
  duplicateCreditRows: number;
  duplicatePendingRows: number;
  /** Lines carrying no stable identity: counted, never folded. */
  unidentifiedOrderLines: number;
}

/** The assembled Unit seller report. */
export interface SellerReportResult {
  header: ReportHeader;
  sellers: ReportTable;
  orderLines: ReportTable;
  deduplication: DeduplicationReport;
}

/** A row whose origin cannot be established, or belongs to another Unit Campaign. */
export class SellerScopeError extends Error {
  readonly subject: string;
  constructor(subject: string, message: string) {
    super(message);
    this.name = 'SellerScopeError';
    this.subject = subject;
  }
}

/** A row the seller report cannot state an answer for: one identity, two answers. */
export class SellerDatasetError extends Error {
  readonly subject: string;
  constructor(subject: string, message: string) {
    super(message);
    this.name = 'SellerDatasetError';
    this.subject = subject;
  }
}

export const SELLER_COLUMNS: readonly ReportColumn[] = [
  { key: 'profileId', label: 'Scout', kind: 'id' },
  { key: 'scoutName', label: 'Scout name', kind: 'text' },
  { key: 'campaignId', label: 'Scout Campaign', kind: 'id' },
  { key: 'campaignName', label: 'Scout Campaign name', kind: 'text' },
  { key: 'membershipState', label: 'Roster state', kind: 'text' },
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

/**
 * The identity of one Order line.
 *
 * A line with a `lineItemId` is named by it — the same identity a fulfillment
 * already uses — and can be recognized when a second read answers it again. A line
 * written before stable line ids carries no identity at all, so it gets a display
 * key only, and is deliberately never folded: without a stable key there is no way
 * to tell a replayed row from two real lines of the same product on the same
 * Order, and guessing either way would move a seller's money. The report says how
 * many lines that covers.
 */
export function orderLineKey(line: SellerOrderLineFact, occurrence: number): string {
  if (line.lineItemId) return `line:${line.orderId}:${line.lineItemId}`;
  return `legacy:${line.orderId}:${line.productId}:${String(occurrence)}`;
}

/** True when a line names an identity of its own, which is the only kind that may be folded. */
function hasStableIdentity(line: SellerOrderLineFact): boolean {
  return line.lineItemId !== null && line.lineItemId !== undefined && line.lineItemId !== '';
}

/** True when a row's own origin is the Unit Campaign this report answers for. */
function assertOrigin(unitCampaignId: string | null | undefined, expected: string, subject: string): void {
  const message = scopeMismatchMessage(unitCampaignId, expected, subject);
  if (message !== null) throw new SellerScopeError(subject, message);
}

/** The roster identity a fact belongs to. */
function identityOf(profileId: string, campaignId: string): string {
  return `${profileId}:${campaignId}`;
}

/**
 * The membership that speaks for this identity now.
 *
 * The roster keeps one row per (Unit Campaign, Scout), so a removed-and-rejoined
 * Scout is still one row — which is what keeps one seller from splitting into two.
 * A read that answered more than one row for one identity is asked for the newest
 * join, the only row that can still be in force.
 */
export function currentMembership(rows: readonly RosterFact[]): RosterFact | undefined {
  if (rows.length === 0) return undefined;
  return rows.reduce((latest, row) => (row.joinedAt >= latest.joinedAt ? row : latest));
}

/**
 * The roster state the report may print.
 *
 * It is the state the roster row holds now, because the roster retains no interval
 * to read a past instant from. A Scout with no roster row at all is unknown, which
 * a report states rather than guesses at.
 */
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

/** Assign each Order line its identity, counting repeats of a legacy line within one Order. */
function keyOrderLines(lines: readonly SellerOrderLineFact[]): { row: SellerOrderLineFact; key: string }[] {
  const occurrences = new Map<string, number>();
  return lines.map((line) => {
    const legacyKey = `${line.orderId}:${line.productId}`;
    const seen = (occurrences.get(legacyKey) ?? 0) + 1;
    occurrences.set(legacyKey, seen);
    return { row: line, key: orderLineKey(line, seen) };
  });
}

/**
 * Refuse a credit read that crossed a write.
 *
 * One `allocationId` is one allocation, so a second read of it is the same answer
 * and folds. The same id answered twice with two states — `APPROVED` from before
 * a reopen, `SUSPENDED` from after it — is not a duplicate: it is two pictures of
 * one allocation, and folding them keeps whichever row arrived first and moves the
 * seller's total with the read order. The report refuses and says so.
 */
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

/** The fields that state what one allocation is worth and in what state it stands. */
const CREDIT_ANSWER_FIELDS: readonly (keyof SellerCreditFact)[] = [
  'status',
  'finalizationId',
  'versionNumber',
  'amountCents',
];

/** Two rows for one allocation id agree when every field that answers it agrees. */
function sameAnswer(a: SellerCreditFact, b: SellerCreditFact): boolean {
  return CREDIT_ANSWER_FIELDS.every((field) => a[field] === b[field]);
}

/** The fields that disagree, each named with both answers, so the refusal is diagnosable. */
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

/** Assemble the Unit seller report: one row per roster identity, and its Order lines. */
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
