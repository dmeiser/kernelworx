/**
 * Scout report assembly (checklist §7.2.6; spec RPT-02, DATA-Q-04, DATA-Q-04A, AUTH-P).
 *
 * This is the Scout's own side of the seller report, built only from the
 * participant projections — `scoutCampaignOrderLines`,
 * `scoutCampaignCreditAllocations`, `scoutCampaignPendingAllocations`,
 * `myScoutCustody` — whose field sets carry no customer contact, payment detail,
 * actor, cash, return, or finalization identity. That privacy is not a rendering
 * choice here: the input types cannot carry those fields, and
 * `assertParticipantPrivacy` refuses a printed table that names one, so a Scout
 * report cannot grow a column the read was never willing to answer.
 *
 * **Scopes are grants, not arguments.** A Profile Owner/WRITE or READ grant for a
 * Scout answers every Unit Campaign of the Scout Campaign it names, which is why
 * an all-scope Scout report is legitimate; a Unit Admin grant is valid only for
 * the one Unit Campaign it names, because the read itself demands it. A grant
 * revoked before the report instant authorizes nothing at all — the report refuses
 * rather than printing the copy it happens to be holding, since that is exactly
 * the moment a revoked collaborator keeps reading somebody's sales.
 *
 * **Unit Campaigns are never merged.** Every identity key carries the row's own
 * origin, so the same Order line answered by an all-scope read and by a scoped
 * read folds to one row, while two rows of the same identity under two Unit
 * Campaigns stay two rows in two groups. A line whose origin was never captured —
 * a row written before the capture — keeps its own group and is counted in the
 * notes: folding it into a Unit Campaign's total would attribute a sale to a Unit
 * that may never have had it.
 *
 * **Pending is a picture, and versions retire it.** `scoutCampaignPendingAllocations`
 * recomputes on every call, so a page read beside a finalization that was approved
 * in between is a stale picture, not money owed. A pending row for an event this
 * Scout already has approved credit for is retired and counted; a reopened event's
 * SUSPENDED credit retires nothing, because reopening is precisely what brings the
 * pending share back (DATA-Q-04A).
 */

import {
  centsTotal,
  columnLabel,
  compareNumber,
  compareText,
  dedupeByKey,
  qtyTotal,
  stableSortRows,
  type ReportCellValue,
  type ReportColumn,
  type ReportHeader,
  type ReportRowData,
  type ReportTable,
  type ReportTotal,
} from './reportModel';
import { currentMembership, rosterStateOf, type RosterFact } from './sellerReport';

/** Who asked, in the terms the reads themselves authorize under. */
export type ScoutAccess = 'OWNER' | 'READ' | 'WRITE' | 'UNIT_ADMIN';

/** One authorization the caller holds for this Scout, as the read would state it. */
export interface ScoutScopeGrant {
  campaignId: string;
  profileId: string;
  /** Left unnamed by a profile grant, which answers every Unit Campaign of the Scout Campaign. A Unit Admin grant must name one. */
  unitCampaignId?: string | null;
  access: ScoutAccess;
  /** The moment the grant was revoked; while it stands there is none. */
  revokedAt?: string | null;
}

/** One scope the caller asked the report to cover. */
export interface ScoutScopeRequest {
  campaignId: string;
  unitCampaignId?: string | null;
}

/** One raw line from `scoutCampaignOrderLines`. */
export interface ScoutOrderLineFact {
  orderId: string;
  /** A line written before stable line ids carries none, so it names no identity of its own. */
  lineItemId?: string | null;
  campaignId: string;
  profileId: string;
  /** The Unit Campaign the sale was taken under, captured immutably; null on a row written before that capture. */
  unitCampaignId?: string | null;
  productId: string;
  productName: string;
  quantity: number;
  fulfilledQuantity: number;
  pricePerUnitCents: number;
  subtotalCents: number;
  orderDate: string;
}

/** One row from `scoutCampaignCreditAllocations`: approved, or suspended by a reopen. */
export interface ScoutCreditFact {
  showAndSellId: string;
  campaignId: string;
  profileId: string;
  unitCampaignId: string;
  amountCents: number;
  actualMinutes: number;
  creditState: string;
  /** The event version the credit was approved against — the projection names no finalization identity. */
  eventVersion: number;
  updatedAt: string;
}

/** One row from `scoutCampaignPendingAllocations`: computed on the call, approved by nothing. */
export interface ScoutPendingFact {
  showAndSellId: string;
  campaignId: string;
  profileId: string;
  unitCampaignId: string;
  pendingAmountCents: number;
  eventVersion: number;
  computedAt: string;
}

/** One balance from `myScoutCustody`. */
export interface ScoutCustodyFact {
  productId: string;
  /** The participant read carries no product name; the caller joins it from the catalog. */
  productName?: string | null;
  campaignId: string;
  profileId: string;
  unitCampaignId: string;
  withScoutQty: number;
  version: number;
}

/** What the Scout assembler reads. */
export interface ScoutReportInput {
  /** The Scout the report is about; a row for anyone else is refused. */
  profileId: string;
  grants: readonly ScoutScopeGrant[];
  /** The scopes asked for. Ignored when `allScopes` is set; one of the two is required. */
  scopes?: readonly ScoutScopeRequest[];
  allScopes?: boolean;
  orderLines: readonly ScoutOrderLineFact[];
  creditRows: readonly ScoutCreditFact[];
  pendingAllocations: readonly ScoutPendingFact[];
  custody: readonly ScoutCustodyFact[];
  roster: readonly RosterFact[];
}

/** One Scout, in one scope: individual sales, approved credit, and pending kept apart (RPT-02). */
export interface ScoutRow extends ReportRowData {
  profileId: string;
  scoutName: string;
  campaignId: string;
  campaignName: string;
  unitCampaignId: string | null;
  membershipState: string;
  individualSalesCents: number;
  orderLineCount: number;
  approvedAllocationCents: number;
  approvedEventCount: number;
  suspendedAllocationCents: number;
  pendingAllocationCents: number;
  pendingEventCount: number;
  totalApprovedSalesCents: number;
}

/** What the identity and version checks removed, so the report can say it did. */
export interface ScoutAssemblyNotes {
  duplicateOrderLines: number;
  duplicateCreditRows: number;
  duplicatePendingRows: number;
  /** Lines carrying no stable identity: counted, never folded. */
  unidentifiedOrderLines: number;
  /** Pending pictures an approved version already retired. */
  retiredPendingRows: number;
  /** Lines whose originating Unit Campaign was never captured: their own group, never a merge. */
  unattributedOrderLines: number;
}

/** The assembled Scout report. */
export interface ScoutReportResult {
  header: ReportHeader;
  scouts: ReportTable;
  orderLines: ReportTable;
  credit: ReportTable;
  pending: ReportTable;
  custody: ReportTable;
  scopes: ReportTable;
  notes: ScoutAssemblyNotes;
}

/** A row the caller is not authorized to report, or a report asked for beyond its grants. */
export class ScoutAccessError extends Error {
  readonly subject: string;
  constructor(subject: string, message: string) {
    super(message);
    this.name = 'ScoutAccessError';
    this.subject = subject;
  }
}

/** A dataset that names two different pictures of one pending share. */
export class ScoutDatasetError extends Error {
  readonly subject: string;
  constructor(subject: string, message: string) {
    super(message);
    this.name = 'ScoutDatasetError';
    this.subject = subject;
  }
}

/**
 * Fields no Scout report may print.
 *
 * The participant projections do not return these, so a report that names one is
 * holding data it did not get from its own reads — a finalization identity, a
 * buyer, a payment method, cash, or an actor. The list is checked against the
 * columns and the rows of every table the assembler hands back, and against the
 * header it hands back too: an administrative finalization identity in a Scout
 * header would leave the report through a door the tables were guarded at.
 */
const PRIVATE_KEYS: readonly string[] = [
  'finalizationId',
  'allocationId',
  'versionNumber',
  'buyerName',
  'buyerPhone',
  'buyerAddress',
  'customerName',
  'paymentMethod',
  'paymentMethodCode',
  'paymentMethodLabel',
  'cashCents',
  'returnQty',
  'actorId',
  'actorAccountId',
  'reason',
];

export const SCOUT_COLUMNS: readonly ReportColumn[] = [
  { key: 'profileId', label: 'Scout', kind: 'id' },
  { key: 'scoutName', label: 'Scout name', kind: 'text' },
  { key: 'campaignId', label: 'Scout Campaign', kind: 'id' },
  { key: 'campaignName', label: 'Scout Campaign name', kind: 'text' },
  { key: 'unitCampaignId', label: 'Unit Campaign', kind: 'id' },
  { key: 'membershipState', label: 'Roster state', kind: 'text' },
  { key: 'individualSalesCents', label: 'Individual sales', kind: 'cents' },
  { key: 'orderLineCount', label: 'Order lines', kind: 'qty' },
  { key: 'approvedAllocationCents', label: 'Approved Show & Sell credit', kind: 'cents' },
  { key: 'suspendedAllocationCents', label: 'Suspended credit', kind: 'cents' },
  { key: 'pendingAllocationCents', label: 'Pending credit', kind: 'cents' },
  { key: 'totalApprovedSalesCents', label: 'Total approved sales', kind: 'cents' },
];

export const SCOUT_LINE_COLUMNS: readonly ReportColumn[] = [
  { key: 'orderDate', label: 'Ordered', kind: 'instant' },
  { key: 'orderId', label: 'Order', kind: 'id' },
  { key: 'productName', label: 'Product', kind: 'text' },
  { key: 'quantity', label: 'Quantity', kind: 'qty' },
  { key: 'fulfilledQuantity', label: 'Fulfilled', kind: 'qty' },
  { key: 'pricePerUnitCents', label: 'Unit price', kind: 'cents' },
  { key: 'subtotalCents', label: 'Line total', kind: 'cents' },
  { key: 'campaignId', label: 'Scout Campaign', kind: 'id' },
  { key: 'unitCampaignId', label: 'Unit Campaign', kind: 'id' },
];

export const SCOUT_CREDIT_COLUMNS: readonly ReportColumn[] = [
  { key: 'showAndSellId', label: 'Event', kind: 'id' },
  { key: 'eventVersion', label: 'Event version', kind: 'qty' },
  { key: 'creditState', label: 'Credit state', kind: 'text' },
  { key: 'actualMinutes', label: 'Confirmed minutes', kind: 'qty' },
  { key: 'amountCents', label: 'Credit', kind: 'cents' },
  { key: 'updatedAt', label: 'Last moved', kind: 'instant' },
  { key: 'campaignId', label: 'Scout Campaign', kind: 'id' },
  { key: 'unitCampaignId', label: 'Unit Campaign', kind: 'id' },
];

export const SCOUT_PENDING_COLUMNS: readonly ReportColumn[] = [
  { key: 'showAndSellId', label: 'Event', kind: 'id' },
  { key: 'eventVersion', label: 'Picture taken against', kind: 'qty' },
  { key: 'pendingAmountCents', label: 'Pending credit', kind: 'cents' },
  { key: 'computedAt', label: 'Computed', kind: 'instant' },
  { key: 'campaignId', label: 'Scout Campaign', kind: 'id' },
  { key: 'unitCampaignId', label: 'Unit Campaign', kind: 'id' },
];

export const SCOUT_CUSTODY_COLUMNS: readonly ReportColumn[] = [
  { key: 'productId', label: 'Product', kind: 'id' },
  { key: 'productName', label: 'Product name', kind: 'text' },
  { key: 'withScoutQty', label: 'With Scout', kind: 'qty' },
  { key: 'version', label: 'Custody version', kind: 'qty' },
  { key: 'campaignId', label: 'Scout Campaign', kind: 'id' },
  { key: 'unitCampaignId', label: 'Unit Campaign', kind: 'id' },
];

export const SCOUT_SCOPE_COLUMNS: readonly ReportColumn[] = [
  { key: 'campaignId', label: 'Scout Campaign', kind: 'id' },
  { key: 'unitCampaignId', label: 'Unit Campaign', kind: 'id' },
  { key: 'orderLineCount', label: 'Order lines', kind: 'qty' },
  { key: 'individualSalesCents', label: 'Individual sales', kind: 'cents' },
  { key: 'approvedAllocationCents', label: 'Approved credit', kind: 'cents' },
  { key: 'suspendedAllocationCents', label: 'Suspended credit', kind: 'cents' },
  { key: 'pendingAllocationCents', label: 'Pending credit', kind: 'cents' },
  { key: 'totalApprovedSalesCents', label: 'Total approved sales', kind: 'cents' },
];

/** Above every id this codebase issues, so an unattributed group sorts after the named ones. */
const UNATTRIBUTED_LAST = '~unattributed';

/** A scope as one key: the Scout Campaign plus the origin the row was taken under. */
export function scopeKey(campaignId: string, unitCampaignId?: string | null): string {
  return `${campaignId}:${unitCampaignId ?? 'unattributed'}`;
}

/**
 * The identity of one Scout-side Order line.
 *
 * The scope comes first on purpose. Two rows with the same Order identity under
 * two Unit Campaigns are two facts, and folding them would move money between
 * Units; the same line answered twice under one scope — once by an all-scope read,
 * once by a scoped read — is one fact and folds. A line written before stable line
 * ids names no identity of its own, so it is counted and reported instead of
 * guessed at.
 */
export function scoutLineKey(line: ScoutOrderLineFact, occurrence: number): string {
  const scope = scopeKey(line.campaignId, line.unitCampaignId);
  if (line.lineItemId) return `line:${scope}:${line.orderId}:${line.lineItemId}`;
  return `legacy:${scope}:${line.orderId}:${line.productId}:${String(occurrence)}`;
}

/**
 * The identity of one credit row: the event, the Scout, the scope, and the event
 * version the credit moved with.
 *
 * The participant projection carries no finalization identity, so the version is
 * what tells a reopened event's suspended row from the version that replaced it —
 * they are two answers about one event, and a report that folds them loses the
 * reopen. A re-read of the same version is the same answer and folds.
 */
export function scoutCreditKey(credit: ScoutCreditFact): string {
  return `credit:${scopeKey(credit.campaignId, credit.unitCampaignId)}:${credit.showAndSellId}:${credit.profileId}:${String(credit.eventVersion)}`;
}

/**
 * The identity of one pending picture.
 *
 * One event in one scope owes this Scout one pending share, so the event and the
 * scope are the whole identity: `computedAt` names the call that computed it, and
 * the version names which picture of the event it was, neither of which is a second
 * obligation. Two calls that read the event at the same version are one picture;
 * two different versions are one dataset that crossed a write, which
 * `assertOnePendingVersion` refuses rather than adding together.
 */
export function scoutPendingKey(pending: ScoutPendingFact): string {
  return `pending:${scopeKey(pending.campaignId, pending.unitCampaignId)}:${pending.showAndSellId}:${pending.profileId}`;
}

function hasStableIdentity(line: ScoutOrderLineFact): boolean {
  return line.lineItemId !== null && line.lineItemId !== undefined && line.lineItemId !== '';
}

/** True for a scope key the caller left unnamed. */
function unnamed(value?: string | null): boolean {
  return value === null || value === undefined;
}

/**
 * True while a grant stands: a revocation at or before the report instant ended it.
 *
 * The two instants are compared as instants, never as strings. An AWSDateTime may
 * arrive with a non-`Z` offset or a different fractional-second precision, and a
 * string compare then puts a revocation after an instant that came later — which
 * would let a revoked grant keep authorizing reads. An instant neither side can
 * read is refused, because "still in force" is not the safe default for access.
 */
function inForce(grant: ScoutScopeGrant, asOf: number): boolean {
  if (grant.revokedAt === null || grant.revokedAt === undefined) return true;
  const revokedAt = instantOf(grant.revokedAt, `A revocation at ${String(grant.revokedAt)}`);
  return revokedAt > asOf;
}

/** One report instant as milliseconds, or a refusal naming it. */
function instantOf(value: string, label: string): number {
  const parsed = Date.parse(value);
  if (Number.isNaN(parsed))
    throw new ScoutDatasetError(
      label,
      `${label} is not an instant this report can read, so no grant can be judged from it.`,
    );
  return parsed;
}

function assertGrantShape(grant: ScoutScopeGrant): void {
  if (grant.access !== 'UNIT_ADMIN') return;
  if (!unnamed(grant.unitCampaignId)) return;
  throw new ScoutAccessError(
    scopeKey(grant.campaignId, null),
    `A Unit Admin grant for Scout Campaign ${grant.campaignId} names no Unit Campaign, which would be a window onto every Unit at once.`,
  );
}

function liveGrants(grants: readonly ScoutScopeGrant[], asOf: number): ScoutScopeGrant[] {
  for (const grant of grants) assertGrantShape(grant);
  return grants.filter((grant) => inForce(grant, asOf));
}

/** True when a grant answers the origin a row names: a profile grant answers every Unit Campaign. */
function grantAnswers(grant: ScoutScopeGrant, unitCampaignId?: string | null): boolean {
  if (unnamed(grant.unitCampaignId)) return true;
  return grant.unitCampaignId === unitCampaignId;
}

function grantFor(
  row: { campaignId: string; profileId: string; unitCampaignId?: string | null },
  grants: readonly ScoutScopeGrant[],
): boolean {
  return grants.some(
    (grant) =>
      grant.campaignId === row.campaignId &&
      grant.profileId === row.profileId &&
      grantAnswers(grant, row.unitCampaignId),
  );
}

function assertSubject(row: { profileId: string }, subject: string, label: string, id: string): void {
  if (row.profileId === subject) return;
  throw new ScoutAccessError(
    id,
    `${label} ${id} belongs to Scout ${row.profileId}, not ${subject}: a Scout report never carries another Scout's rows.`,
  );
}

function assertRequested(
  scope: ScoutScopeRequest,
  scopes: readonly ScoutScopeRequest[] | null,
  label: string,
  id: string,
): void {
  if (scopes === null) return;
  const named = scopes.some(
    (asked) =>
      asked.campaignId === scope.campaignId &&
      (unnamed(asked.unitCampaignId) || asked.unitCampaignId === scope.unitCampaignId),
  );
  if (named) return;
  throw new ScoutAccessError(id, `${label} ${id} is outside every scope this report was asked under.`);
}

function assertAuthorized(
  row: { campaignId: string; profileId: string; unitCampaignId?: string | null },
  input: ScoutReportInput,
  grants: readonly ScoutScopeGrant[],
  scopes: readonly ScoutScopeRequest[] | null,
  label: string,
  id: string,
): void {
  assertSubject(row, input.profileId, label, id);
  assertRequested(row, scopes, label, id);
  if (grantFor(row, grants)) return;
  throw new ScoutAccessError(
    id,
    `${label} ${id} is not covered by a live grant for Scout ${input.profileId} at ${scopeKey(row.campaignId, row.unitCampaignId)}.`,
  );
}

function grantCoversAsk(grant: ScoutScopeGrant, scope: ScoutScopeRequest, subject: string): boolean {
  if (grant.campaignId !== scope.campaignId || grant.profileId !== subject) return false;
  if (unnamed(scope.unitCampaignId)) return unnamed(grant.unitCampaignId);
  return grantAnswers(grant, scope.unitCampaignId);
}

function scopeAsked(scope: ScoutScopeRequest, grants: readonly ScoutScopeGrant[], subject: string): boolean {
  return grants.some((grant) => grantCoversAsk(grant, scope, subject));
}

function assertScopeGranted(scope: ScoutScopeRequest, grants: readonly ScoutScopeGrant[], subject: string): void {
  if (scopeAsked(scope, grants, subject)) return;
  throw new ScoutAccessError(
    scopeKey(scope.campaignId, scope.unitCampaignId),
    `Scout ${subject} holds no live grant covering ${scopeKey(scope.campaignId, scope.unitCampaignId)}.`,
  );
}

function requestedScopes(
  input: ScoutReportInput,
  grants: readonly ScoutScopeGrant[],
): readonly ScoutScopeRequest[] | null {
  if (input.allScopes === true) return null;
  const named = input.scopes ?? [];
  if (named.length === 0) {
    throw new ScoutAccessError(
      input.profileId,
      `A Scout report for ${input.profileId} is asked under named scopes or under all scopes; neither was given.`,
    );
  }
  for (const scope of named) assertScopeGranted(scope, grants, input.profileId);
  return named;
}

function keyLines(lines: readonly ScoutOrderLineFact[]): { row: ScoutOrderLineFact; key: string }[] {
  const occurrences = new Map<string, number>();
  return lines.map((line) => {
    const legacyKey = `${scopeKey(line.campaignId, line.unitCampaignId)}:${line.orderId}:${line.productId}`;
    const seen = (occurrences.get(legacyKey) ?? 0) + 1;
    occurrences.set(legacyKey, seen);
    return { row: line, key: scoutLineKey(line, seen) };
  });
}

/** The scope one row's money belongs to: the event, the Scout, and the origin. */
function eventKeyOf(row: {
  campaignId: string;
  unitCampaignId?: string | null;
  showAndSellId: string;
  profileId: string;
}): string {
  return `${scopeKey(row.campaignId, row.unitCampaignId)}:${row.showAndSellId}:${row.profileId}`;
}

/**
 * Refuse a dataset that holds two versions of one pending share.
 *
 * The pending read computes one current share per event and scope from the current
 * preview. Two versions of it in one input are alternative pictures taken across a
 * write, and adding them would owe the Scout the same share twice.
 */
function assertOnePendingVersion(pending: readonly ScoutPendingFact[]): void {
  const versions = new Map<string, number>();
  for (const row of pending) {
    const key = eventKeyOf(row);
    const seen = versions.get(key);
    if (seen === undefined) versions.set(key, row.eventVersion);
    else if (seen !== row.eventVersion)
      throw new ScoutDatasetError(
        key,
        `Event ${row.showAndSellId} answered its pending share at versions ${String(seen)} and ${String(row.eventVersion)} for one Scout; one event owes one picture, not their sum.`,
      );
  }
}

/**
 * The highest version an approval stands at, per event and Scout in its own scope.
 *
 * One number per event, not a yes/no: a pending row is a picture of one event
 * version, so the question is which side of the approval that picture sits on, and
 * an event key alone cannot say.
 */
function approvedVersions(credits: readonly ScoutCreditFact[]): Map<string, number> {
  const approvedAt = new Map<string, number>();
  for (const credit of credits) {
    if (credit.creditState !== 'APPROVED') continue;
    const key = eventKeyOf(credit);
    approvedAt.set(key, Math.max(approvedAt.get(key) ?? 0, credit.eventVersion));
  }
  return approvedAt;
}

/**
 * Drop the pending pictures an approval already retired.
 *
 * An approval at version V retired the picture of the event as it stood at V. A
 * pending row at a version **above** V is a picture of a later state — the share a
 * reopened event owes again — and stands, however stale the credit read beside it
 * is. A pending row at V or below is the half of a read that crossed the approval,
 * and counting it would owe the Scout a share the event already paid as credit.
 * Filtering on the event key alone mis-decides both cases in opposite directions.
 */
function retireStalePending(
  credits: readonly ScoutCreditFact[],
  pending: readonly { row: ScoutPendingFact; key: string }[],
): { live: { row: ScoutPendingFact; key: string }[]; retired: number } {
  const approvedAt = approvedVersions(credits);
  const live = pending.filter((entry) => stillPending(approvedAt.get(eventKeyOf(entry.row)), entry.row.eventVersion));
  return { live, retired: pending.length - live.length };
}

/** Does this pending picture sit above the approval that could have retired it? */
function stillPending(approvedVersion: number | undefined, pendingVersion: number): boolean {
  return approvedVersion === undefined || pendingVersion > approvedVersion;
}

interface GroupKey {
  profileId: string;
  campaignId: string;
  unitCampaignId: string | null;
}

function groupOf(row: { profileId: string; campaignId: string; unitCampaignId?: string | null }): GroupKey {
  return { profileId: row.profileId, campaignId: row.campaignId, unitCampaignId: row.unitCampaignId ?? null };
}

function groupLabel(group: GroupKey): string {
  return `${group.profileId}@${scopeKey(group.campaignId, group.unitCampaignId)}`;
}

/**
 * The roster rows that speak for this group.
 *
 * An unattributed group names no Unit Campaign, and rows are kept in that group
 * precisely so no Unit is guessed for them. Matching on Scout and Campaign alone
 * would borrow a name, a state, and a membership from whichever Unit happened to
 * join last, so an unattributed group gets no roster row and prints `UNKNOWN`.
 */
function rosterFor(roster: readonly RosterFact[], group: GroupKey): RosterFact[] {
  if (group.unitCampaignId === null) return [];
  return roster.filter(
    (row) =>
      row.profileId === group.profileId &&
      row.campaignId === group.campaignId &&
      row.unitCampaignId === group.unitCampaignId,
  );
}

function nameAt(
  roster: readonly RosterFact[],
  group: GroupKey,
  fallback: string,
  pick: (row: RosterFact) => string,
): string {
  const current = currentMembership(rosterFor(roster, group));
  return current === undefined ? fallback : pick(current);
}

function newScout(roster: readonly RosterFact[], group: GroupKey): ScoutRow {
  return {
    profileId: group.profileId,
    scoutName: nameAt(roster, group, group.profileId, (row) => row.scoutName),
    campaignId: group.campaignId,
    campaignName: nameAt(roster, group, group.campaignId, (row) => row.campaignName),
    unitCampaignId: group.unitCampaignId,
    membershipState: rosterStateOf(rosterFor(roster, group)),
    individualSalesCents: 0,
    orderLineCount: 0,
    approvedAllocationCents: 0,
    approvedEventCount: 0,
    suspendedAllocationCents: 0,
    pendingAllocationCents: 0,
    pendingEventCount: 0,
    totalApprovedSalesCents: 0,
  };
}

function scoutRows(
  lines: readonly ScoutOrderLineFact[],
  credits: readonly ScoutCreditFact[],
  pending: readonly ScoutPendingFact[],
  custody: readonly ScoutCustodyFact[],
  roster: readonly RosterFact[],
): ScoutRow[] {
  const byGroup = new Map<string, ScoutRow>();
  const touch = (row: { profileId: string; campaignId: string; unitCampaignId?: string | null }): ScoutRow => {
    const group = groupOf(row);
    const key = groupLabel(group);
    const existing = byGroup.get(key);
    if (existing !== undefined) return existing;
    const created = newScout(roster, group);
    byGroup.set(key, created);
    return created;
  };
  for (const line of lines) addLine(touch(line), line);
  for (const credit of credits) addCredit(touch(credit), credit);
  for (const share of pending) addPending(touch(share), share);
  for (const balance of custody) touch(balance);
  return [...byGroup.values()].map((row) => ({
    ...row,
    totalApprovedSalesCents: row.individualSalesCents + row.approvedAllocationCents,
  }));
}

function addLine(row: ScoutRow, line: ScoutOrderLineFact): void {
  row.individualSalesCents += line.subtotalCents;
  row.orderLineCount += 1;
}

function addCredit(row: ScoutRow, credit: ScoutCreditFact): void {
  if (credit.creditState === 'APPROVED') {
    row.approvedAllocationCents += credit.amountCents;
    row.approvedEventCount += 1;
    return;
  }
  row.suspendedAllocationCents += credit.amountCents;
}

function addPending(row: ScoutRow, share: ScoutPendingFact): void {
  row.pendingAllocationCents += share.pendingAmountCents;
  row.pendingEventCount += 1;
}

function lineRows(lines: readonly { row: ScoutOrderLineFact; key: string }[]): ReportRowData[] {
  return lines.map(({ row }) => ({
    orderDate: row.orderDate,
    orderId: row.orderId,
    productName: row.productName,
    quantity: row.quantity,
    fulfilledQuantity: row.fulfilledQuantity,
    pricePerUnitCents: row.pricePerUnitCents,
    subtotalCents: row.subtotalCents,
    campaignId: row.campaignId,
    unitCampaignId: row.unitCampaignId ?? null,
  }));
}

function creditRows(credits: readonly ScoutCreditFact[]): ReportRowData[] {
  return credits.map((row) => ({
    showAndSellId: row.showAndSellId,
    eventVersion: row.eventVersion,
    creditState: row.creditState,
    actualMinutes: row.actualMinutes,
    amountCents: row.amountCents,
    updatedAt: row.updatedAt,
    campaignId: row.campaignId,
    unitCampaignId: row.unitCampaignId,
  }));
}

function pendingRows(pending: readonly { row: ScoutPendingFact; key: string }[]): ReportRowData[] {
  return pending.map(({ row }) => ({
    showAndSellId: row.showAndSellId,
    eventVersion: row.eventVersion,
    pendingAmountCents: row.pendingAmountCents,
    computedAt: row.computedAt,
    campaignId: row.campaignId,
    unitCampaignId: row.unitCampaignId,
  }));
}

function custodyRows(custody: readonly ScoutCustodyFact[]): ReportRowData[] {
  return custody.map((row) => ({
    productId: row.productId,
    productName: row.productName ?? null,
    withScoutQty: row.withScoutQty,
    version: row.version,
    campaignId: row.campaignId,
    unitCampaignId: row.unitCampaignId,
  }));
}

function scopeRows(scouts: readonly ScoutRow[]): ReportRowData[] {
  return scouts.map((row) => ({
    campaignId: row.campaignId,
    unitCampaignId: row.unitCampaignId,
    orderLineCount: row.orderLineCount,
    individualSalesCents: row.individualSalesCents,
    approvedAllocationCents: row.approvedAllocationCents,
    suspendedAllocationCents: row.suspendedAllocationCents,
    pendingAllocationCents: row.pendingAllocationCents,
    totalApprovedSalesCents: row.totalApprovedSalesCents,
  }));
}

const SCOUT_CENTS_KEYS: readonly string[] = [
  'individualSalesCents',
  'approvedAllocationCents',
  'suspendedAllocationCents',
  'pendingAllocationCents',
  'totalApprovedSalesCents',
];

function centsColumns(
  columns: readonly ReportColumn[],
  rows: readonly ReportRowData[],
  keys: readonly string[],
): ReportTotal[] {
  return keys.map((key) => centsTotal(rows, key, columnLabel(columns, key)));
}

/**
 * Unit Campaign order, with the group that has no captured origin reading last.
 *
 * A sentinel sorts it there without a comparison arm that no group pair can reach:
 * two groups in one Scout Campaign always differ in their origin, so a
 * null-and-null comparison never happens, and a comparator with an arm for it is a
 * branch no input can prove.
 */
function compareUnits(a: ReportCellValue, b: ReportCellValue): number {
  return compareText(a ?? UNATTRIBUTED_LAST, b ?? UNATTRIBUTED_LAST);
}

function compareGroups(
  a: { campaignId: string; unitCampaignId: string | null },
  b: { campaignId: string; unitCampaignId: string | null },
): number {
  return compareText(a.campaignId, b.campaignId) || compareUnits(a.unitCampaignId, b.unitCampaignId);
}

function assertPrivate(key: string, table: string): void {
  if (!PRIVATE_KEYS.includes(key)) return;
  throw new ScoutAccessError(
    table,
    `The ${table} table names ${key}, which no participant projection answers and no Scout report may print.`,
  );
}

/**
 * Refuse a table that carries a field the participant projections never return.
 *
 * Exported because the rule belongs to any table a Scout screen prints, not only
 * to the ones this assembler builds: a later writer or a page that adds a column
 * is expected to pass the result through here before it renders.
 */
export function assertParticipantPrivacy(tables: readonly [string, ReportTable][]): void {
  for (const [name, table] of tables) {
    for (const column of table.columns) assertPrivate(column.key, name);
    for (const row of table.rows) {
      for (const key of Object.keys(row)) assertPrivate(key, name);
    }
  }
}

/** Refuse a header that names a field the participant projections never answer. */
function assertHeaderPrivacy(header: ReportHeader): void {
  for (const key of Object.keys(header)) assertPrivate(key, 'header');
}

function oneCampaignScope(scopes: readonly ScoutScopeRequest[]): string | undefined {
  return scopes.every((asked) => asked.campaignId === scopes[0]?.campaignId) ? scopes[0]?.campaignId : undefined;
}

/** A Unit Campaign is named only when every asked scope names that same one. */
function oneUnitScope(scopes: readonly ScoutScopeRequest[]): string | undefined {
  if (scopes.some((asked) => unnamed(asked.unitCampaignId))) return undefined;
  return scopes.every((asked) => asked.unitCampaignId === scopes[0]?.unitCampaignId)
    ? (scopes[0]?.unitCampaignId ?? undefined)
    : undefined;
}

/**
 * The scope a Scout report answers for, taken from what was **asked**.
 *
 * The results never decide this. A report asked for one scope says that scope even
 * when the scope holds no rows, and one asked under all scopes says the Scout and
 * nothing narrower, because "every scope these grants answer" is the widest thing a
 * Scout report can honestly name — a run that happened to return one group is not a
 * report about one scope.
 */
function reportScope(input: ScoutReportInput, scopes: readonly ScoutScopeRequest[] | null): ReportHeader['scope'] {
  if (scopes === null) return { profileId: input.profileId };
  const scope: ReportHeader['scope'] = { profileId: input.profileId };
  const campaign = oneCampaignScope(scopes);
  if (campaign !== undefined) scope.campaignId = campaign;
  const unit = oneUnitScope(scopes);
  if (unit !== undefined) scope.unitCampaignId = unit;
  return scope;
}

function lineIdentityOf(line: ScoutOrderLineFact): string {
  return `${line.orderId}/${line.lineItemId ?? 'no-line-id'}`;
}

function authorizeAll(
  input: ScoutReportInput,
  grants: readonly ScoutScopeGrant[],
  scopes: readonly ScoutScopeRequest[] | null,
): void {
  for (const line of input.orderLines)
    assertAuthorized(line, input, grants, scopes, 'Order line', lineIdentityOf(line));
  for (const credit of input.creditRows)
    assertAuthorized(credit, input, grants, scopes, 'Credit row', credit.showAndSellId);
  for (const share of input.pendingAllocations)
    assertAuthorized(share, input, grants, scopes, 'Pending share', share.showAndSellId);
  for (const balance of input.custody)
    assertAuthorized(balance, input, grants, scopes, 'Custody balance', balance.productId);
}

/**
 * Assemble the Scout report.
 *
 * Every row is authorized before it is counted: its Scout, the scope it was asked
 * under, and the grant that answers that scope. The report then prints one row per
 * (Scout, Scout Campaign, Unit Campaign), which is the shape that keeps two Scout
 * Campaigns two answers and two Unit Campaigns two answers without asking the
 * reader to work it out.
 */
export function assembleScoutReport(
  input: ScoutReportInput,
  header: Omit<ReportHeader, 'report' | 'scope' | 'finalizationId'>,
): ScoutReportResult {
  const asOf = instantOf(header.generatedAt, `The report instant ${header.generatedAt}`);
  const grants = liveGrants(input.grants, asOf);
  const scopes = requestedScopes(input, grants);

  authorizeAll(input, grants, scopes);
  assertOnePendingVersion(input.pendingAllocations);

  const keyed = dedupeByKey(keyLines(input.orderLines), hasStableIdentity);
  const credits = dedupeByKey(
    input.creditRows.map((row) => ({ row, key: scoutCreditKey(row) })),
    () => true,
  );
  const pending = dedupeByKey(
    input.pendingAllocations.map((row) => ({ row, key: scoutPendingKey(row) })),
    () => true,
  );
  const retained = retireStalePending(
    credits.unique.map((entry) => entry.row),
    pending.unique,
  );

  const scouts = stableSortRows(
    scoutRows(
      keyed.unique.map((entry) => entry.row),
      credits.unique.map((entry) => entry.row),
      retained.live.map((entry) => entry.row),
      input.custody,
      input.roster,
    ),
    compareGroups,
  );
  const lines = stableSortRows(
    lineRows(keyed.unique),
    (a, b) =>
      compareText(String(a.orderDate), String(b.orderDate)) ||
      compareText(String(a.orderId), String(b.orderId)) ||
      compareText(String(a.productName), String(b.productName)),
  );
  const credit = stableSortRows(
    creditRows(credits.unique.map((entry) => entry.row)),
    (a, b) =>
      compareText(String(a.showAndSellId), String(b.showAndSellId)) ||
      compareNumber(Number(a.eventVersion), Number(b.eventVersion)),
  );
  const pendingSorted = stableSortRows(
    pendingRows(retained.live),
    (a, b) =>
      compareText(String(a.showAndSellId), String(b.showAndSellId)) ||
      compareText(String(a.campaignId), String(b.campaignId)) ||
      compareUnits(a.unitCampaignId, b.unitCampaignId),
  );
  const custody = stableSortRows(
    custodyRows(input.custody),
    (a, b) =>
      compareText(String(a.campaignId), String(b.campaignId)) ||
      compareUnits(a.unitCampaignId, b.unitCampaignId) ||
      compareText(String(a.productId), String(b.productId)),
  );

  const scoutTable: ReportTable = {
    columns: SCOUT_COLUMNS,
    rows: scouts,
    totals: [
      ...centsColumns(SCOUT_COLUMNS, scouts, SCOUT_CENTS_KEYS),
      qtyTotal(scouts, 'orderLineCount', columnLabel(SCOUT_COLUMNS, 'orderLineCount')),
    ],
  };
  const lineTable: ReportTable = {
    columns: SCOUT_LINE_COLUMNS,
    rows: lines,
    totals: [
      centsTotal(lines, 'subtotalCents', columnLabel(SCOUT_LINE_COLUMNS, 'subtotalCents')),
      qtyTotal(lines, 'quantity', columnLabel(SCOUT_LINE_COLUMNS, 'quantity')),
    ],
  };
  const creditTable: ReportTable = {
    columns: SCOUT_CREDIT_COLUMNS,
    rows: credit,
    totals: [centsTotal(credit, 'amountCents', columnLabel(SCOUT_CREDIT_COLUMNS, 'amountCents'))],
  };
  const pendingTable: ReportTable = {
    columns: SCOUT_PENDING_COLUMNS,
    rows: pendingSorted,
    totals: [centsTotal(pendingSorted, 'pendingAmountCents', columnLabel(SCOUT_PENDING_COLUMNS, 'pendingAmountCents'))],
  };
  const custodyTable: ReportTable = {
    columns: SCOUT_CUSTODY_COLUMNS,
    rows: custody,
    totals: [qtyTotal(custody, 'withScoutQty', columnLabel(SCOUT_CUSTODY_COLUMNS, 'withScoutQty'))],
  };
  const scopeSummary = scopeRows(scouts);
  const scopeTable: ReportTable = {
    columns: SCOUT_SCOPE_COLUMNS,
    rows: scopeSummary,
    totals: centsColumns(SCOUT_SCOPE_COLUMNS, scopeSummary, SCOUT_CENTS_KEYS),
  };

  const assembled: ReportHeader = { ...header, report: 'scout', scope: reportScope(input, scopes) };

  assertParticipantPrivacy([
    ['scouts', scoutTable],
    ['orderLines', lineTable],
    ['credit', creditTable],
    ['pending', pendingTable],
    ['custody', custodyTable],
    ['scopes', scopeTable],
  ]);
  assertHeaderPrivacy(assembled);

  return {
    header: assembled,
    scouts: scoutTable,
    orderLines: lineTable,
    credit: creditTable,
    pending: pendingTable,
    custody: custodyTable,
    scopes: scopeTable,
    notes: {
      duplicateOrderLines: keyed.duplicates,
      duplicateCreditRows: credits.duplicates,
      duplicatePendingRows: pending.duplicates,
      unidentifiedOrderLines: keyed.unidentified,
      retiredPendingRows: retained.retired,
      // Counted from the rows the report printed, like every other note: a
      // duplicate read of an unattributed line is one line on the page.
      unattributedOrderLines: keyed.unique.filter((entry) => unnamed(entry.row.unitCampaignId)).length,
    },
  };
}
