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
import { finalizationStateLabel } from './finalization';
import { currentMembership, rosterStateLabel, rosterStateOf, type RosterFact } from './sellerReport';
import type { ScoutScope } from './scoutScopes';

export type ScoutAccess = 'OWNER' | 'READ' | 'WRITE' | 'UNIT_ADMIN';

export const SCOUT_ACCESS_LABELS: Record<ScoutAccess, string> = {
  OWNER: 'Owner',
  READ: 'Read-only',
  WRITE: 'Can edit',
  UNIT_ADMIN: 'Unit Admin',
};

export function scoutAccessLabel(access: ScoutAccess): string {
  return SCOUT_ACCESS_LABELS[access] ?? access;
}

export interface ScoutScopeGrant {
  campaignId: string;
  profileId: string;
  unitCampaignId?: string | null;
  access: ScoutAccess;
  revokedAt?: string | null;
}

export interface ScoutScopeRequest {
  campaignId: string;
  unitCampaignId?: string | null;
}

export interface ScoutOrderLineFact {
  orderId: string;
  lineItemId?: string | null;
  campaignId: string;
  profileId: string;
  unitCampaignId?: string | null;
  productId: string;
  productName: string;
  quantity: number;
  fulfilledQuantity: number;
  pricePerUnitCents: number;
  subtotalCents: number;
  orderDate: string;
}

export interface ScoutCreditFact {
  showAndSellId: string;
  campaignId: string;
  profileId: string;
  unitCampaignId: string;
  amountCents: number;
  actualMinutes: number;
  creditState: string;
  eventVersion: number;
  updatedAt: string;
}

export interface ScoutPendingFact {
  showAndSellId: string;
  campaignId: string;
  profileId: string;
  unitCampaignId: string;
  pendingAmountCents: number;
  eventVersion: number;
  computedAt: string;
}

export interface ScoutCustodyFact {
  productId: string;
  productName?: string | null;
  campaignId: string;
  profileId: string;
  unitCampaignId: string;
  withScoutQty: number;
  version: number;
}

export interface ScoutReportInput {
  profileId: string;
  grants: readonly ScoutScopeGrant[];
  scopes?: readonly ScoutScopeRequest[];
  allScopes?: boolean;
  orderLines: readonly ScoutOrderLineFact[];
  creditRows: readonly ScoutCreditFact[];
  pendingAllocations: readonly ScoutPendingFact[];
  custody: readonly ScoutCustodyFact[];
  roster: readonly RosterFact[];
}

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

export interface ScoutAssemblyNotes {
  duplicateOrderLines: number;
  duplicateCreditRows: number;
  duplicatePendingRows: number;
  unidentifiedOrderLines: number;
  retiredPendingRows: number;
  unattributedOrderLines: number;
}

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

export class ScoutAccessError extends Error {
  readonly subject: string;
  constructor(subject: string, message: string) {
    super(message);
    this.name = 'ScoutAccessError';
    this.subject = subject;
  }
}

export class ScoutDatasetError extends Error {
  readonly subject: string;
  constructor(subject: string, message: string) {
    super(message);
    this.name = 'ScoutDatasetError';
    this.subject = subject;
  }
}

const PRIVATE_KEYS: ReadonlySet<string> = new Set([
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
]);

export const SCOUT_COLUMNS: readonly ReportColumn[] = [
  { key: 'profileId', label: 'Scout', kind: 'id' },
  { key: 'scoutName', label: 'Scout name', kind: 'text' },
  { key: 'campaignId', label: 'Scout Campaign', kind: 'id' },
  { key: 'campaignName', label: 'Scout Campaign name', kind: 'text' },
  { key: 'unitCampaignId', label: 'Unit Campaign', kind: 'id' },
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
  {
    key: 'creditState',
    label: 'Credit state',
    kind: 'text',
    format: (value) => (value === null || value === '' ? '' : finalizationStateLabel(String(value))),
  },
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
  { key: 'withScoutQty', label: 'Stock with Scouts', kind: 'qty' },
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

const UNATTRIBUTED_LAST = '~unattributed';

export function scopeKey(campaignId: string, unitCampaignId?: string | null): string {
  return `${campaignId}:${unitCampaignId ?? 'unattributed'}`;
}

export function scoutLineKey(line: ScoutOrderLineFact, occurrence: number): string {
  const scope = scopeKey(line.campaignId, line.unitCampaignId);
  if (line.lineItemId) return `line:${scope}:${line.orderId}:${line.lineItemId}`;
  return `legacy:${scope}:${line.orderId}:${line.productId}:${String(occurrence)}`;
}

export function scoutCreditKey(credit: ScoutCreditFact): string {
  return `credit:${scopeKey(credit.campaignId, credit.unitCampaignId)}:${credit.showAndSellId}:${credit.profileId}:${String(credit.eventVersion)}`;
}

export function scoutPendingKey(pending: ScoutPendingFact): string {
  return `pending:${scopeKey(pending.campaignId, pending.unitCampaignId)}:${pending.showAndSellId}:${pending.profileId}`;
}

function hasStableIdentity(line: ScoutOrderLineFact): boolean {
  return line.lineItemId !== null && line.lineItemId !== undefined && line.lineItemId !== '';
}

function unnamed(value?: string | null): value is null | undefined {
  return value === null || value === undefined;
}

function inForce(grant: ScoutScopeGrant, asOf: number): boolean {
  if (grant.revokedAt === null || grant.revokedAt === undefined) return true;
  const revokedAt = instantOf(grant.revokedAt, `A revocation at ${String(grant.revokedAt)}`);
  return revokedAt > asOf;
}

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

interface ScopeEntry {
  wildcard: boolean;
  unitCampaignIds: Set<string>;
}

type GrantIndex = Map<string, Map<string, ScopeEntry>>;
type ScopeIndex = Map<string, ScopeEntry>;
type RosterIndex = Map<string, Map<string, Map<string, RosterFact[]>>>;

function getOrCreate<K, V>(map: Map<K, V>, key: K, create: () => V): V {
  let value = map.get(key);
  if (value === undefined) {
    value = create();
    map.set(key, value);
  }
  return value;
}

function recordScopeEntry(index: Map<string, ScopeEntry>, campaignId: string, unitCampaignId?: string | null): void {
  const entry = getOrCreate(index, campaignId, () => ({ wildcard: false, unitCampaignIds: new Set() }));
  if (unnamed(unitCampaignId)) entry.wildcard = true;
  else entry.unitCampaignIds.add(unitCampaignId);
}

function indexGrants(grants: readonly ScoutScopeGrant[]): GrantIndex {
  const index: GrantIndex = new Map();
  for (const grant of grants) {
    const byCampaign = getOrCreate(index, grant.profileId, () => new Map<string, ScopeEntry>());
    recordScopeEntry(byCampaign, grant.campaignId, grant.unitCampaignId);
  }
  return index;
}

function indexScopes(scopes: readonly ScoutScopeRequest[]): ScopeIndex {
  const index: ScopeIndex = new Map();
  for (const scope of scopes) recordScopeEntry(index, scope.campaignId, scope.unitCampaignId);
  return index;
}

function entryMatches(entry: ScopeEntry | undefined, unitCampaignId?: string | null): boolean {
  if (entry === undefined) return false;
  if (entry.wildcard) return true;
  return !unnamed(unitCampaignId) && entry.unitCampaignIds.has(unitCampaignId);
}

function grantFor(
  row: { campaignId: string; profileId: string; unitCampaignId?: string | null },
  grantIndex: GrantIndex,
): boolean {
  return entryMatches(grantIndex.get(row.profileId)?.get(row.campaignId), row.unitCampaignId);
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
  scopeIndex: ScopeIndex | null,
  label: string,
  id: string,
): void {
  if (scopeIndex === null) return;
  if (entryMatches(scopeIndex.get(scope.campaignId), scope.unitCampaignId)) return;
  throw new ScoutAccessError(id, `${label} ${id} is outside every scope this report was asked under.`);
}

function assertAuthorized(
  row: { campaignId: string; profileId: string; unitCampaignId?: string | null },
  input: ScoutReportInput,
  grantIndex: GrantIndex,
  scopeIndex: ScopeIndex | null,
  label: string,
  id: string,
): void {
  assertSubject(row, input.profileId, label, id);
  assertRequested(row, scopeIndex, label, id);
  if (grantFor(row, grantIndex)) return;
  throw new ScoutAccessError(
    id,
    `${label} ${id} is not covered by a live grant for Scout ${input.profileId} at ${scopeKey(row.campaignId, row.unitCampaignId)}.`,
  );
}

function scopeAsked(scope: ScoutScopeRequest, grantIndex: GrantIndex, subject: string): boolean {
  const entry = grantIndex.get(subject)?.get(scope.campaignId);
  if (entry === undefined) return false;
  if (unnamed(scope.unitCampaignId)) return entry.wildcard;
  return entryMatches(entry, scope.unitCampaignId);
}

function assertScopeGranted(scope: ScoutScopeRequest, grantIndex: GrantIndex, subject: string): void {
  if (scopeAsked(scope, grantIndex, subject)) return;
  throw new ScoutAccessError(
    scopeKey(scope.campaignId, scope.unitCampaignId),
    `Scout ${subject} holds no live grant covering ${scopeKey(scope.campaignId, scope.unitCampaignId)}.`,
  );
}

function requestedScopes(
  input: ScoutReportInput,
  grantIndex: GrantIndex,
): readonly ScoutScopeRequest[] | null {
  if (input.allScopes === true) return null;
  const named = input.scopes ?? [];
  if (named.length === 0) {
    throw new ScoutAccessError(
      input.profileId,
      `A Scout report for ${input.profileId} is asked under named scopes or under all scopes; neither was given.`,
    );
  }
  for (const scope of named) assertScopeGranted(scope, grantIndex, input.profileId);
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

function eventKeyOf(row: {
  campaignId: string;
  unitCampaignId?: string | null;
  showAndSellId: string;
  profileId: string;
}): string {
  return `${scopeKey(row.campaignId, row.unitCampaignId)}:${row.showAndSellId}:${row.profileId}`;
}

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

function approvedVersions(credits: readonly ScoutCreditFact[]): Map<string, number> {
  const approvedAt = new Map<string, number>();
  for (const credit of credits) {
    if (credit.creditState !== 'APPROVED') continue;
    const key = eventKeyOf(credit);
    approvedAt.set(key, Math.max(approvedAt.get(key) ?? 0, credit.eventVersion));
  }
  return approvedAt;
}

function retireStalePending(
  credits: readonly ScoutCreditFact[],
  pending: readonly { row: ScoutPendingFact; key: string }[],
): { live: { row: ScoutPendingFact; key: string }[]; retired: number } {
  const approvedAt = approvedVersions(credits);
  const live = pending.filter((entry) => stillPending(approvedAt.get(eventKeyOf(entry.row)), entry.row.eventVersion));
  return { live, retired: pending.length - live.length };
}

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

function indexRoster(roster: readonly RosterFact[]): RosterIndex {
  const index: RosterIndex = new Map();
  for (const row of roster) {
    const byCampaign = getOrCreate(index, row.profileId, () => new Map<string, Map<string, RosterFact[]>>());
    const byUnit = getOrCreate(byCampaign, row.campaignId, () => new Map<string, RosterFact[]>());
    getOrCreate(byUnit, row.unitCampaignId, () => []).push(row);
  }
  return index;
}

function rosterFor(rosterIndex: RosterIndex, group: GroupKey): readonly RosterFact[] {
  if (group.unitCampaignId === null) return [];
  return rosterIndex.get(group.profileId)?.get(group.campaignId)?.get(group.unitCampaignId) ?? [];
}

function newScout(rosterIndex: RosterIndex, group: GroupKey): ScoutRow {
  const matching = rosterFor(rosterIndex, group);
  const current = currentMembership(matching);
  return {
    profileId: group.profileId,
    scoutName: current === undefined ? group.profileId : current.scoutName,
    campaignId: group.campaignId,
    campaignName: current === undefined ? group.campaignId : current.campaignName,
    unitCampaignId: group.unitCampaignId,
    membershipState: rosterStateOf(matching),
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
  const rosterIndex = indexRoster(roster);
  const byGroup = new Map<string, ScoutRow>();
  const touch = (row: { profileId: string; campaignId: string; unitCampaignId?: string | null }): ScoutRow => {
    const group = groupOf(row);
    const key = groupLabel(group);
    const existing = byGroup.get(key);
    if (existing !== undefined) return existing;
    const created = newScout(rosterIndex, group);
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
  if (!PRIVATE_KEYS.has(key)) return;
  throw new ScoutAccessError(
    table,
    `The ${table} table names ${key}, which no participant projection answers and no Scout report may print.`,
  );
}

export function assertParticipantPrivacy(tables: readonly [string, ReportTable][]): void {
  for (const [name, table] of tables) {
    for (const column of table.columns) assertPrivate(column.key, name);
    for (const row of table.rows) {
      for (const key of Object.keys(row)) assertPrivate(key, name);
    }
  }
}

function assertHeaderPrivacy(header: ReportHeader): void {
  for (const key of Object.keys(header)) assertPrivate(key, 'header');
}

function oneCampaignScope(scopes: readonly ScoutScopeRequest[]): string | undefined {
  return scopes.every((asked) => asked.campaignId === scopes[0]?.campaignId) ? scopes[0]?.campaignId : undefined;
}

function oneUnitScope(scopes: readonly ScoutScopeRequest[]): string | undefined {
  if (scopes.some((asked) => unnamed(asked.unitCampaignId))) return undefined;
  return scopes.every((asked) => asked.unitCampaignId === scopes[0]?.unitCampaignId)
    ? (scopes[0]?.unitCampaignId ?? undefined)
    : undefined;
}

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
  grantIndex: GrantIndex,
  scopeIndex: ScopeIndex | null,
): void {
  for (const line of input.orderLines)
    assertAuthorized(line, input, grantIndex, scopeIndex, 'Order line', lineIdentityOf(line));
  for (const credit of input.creditRows)
    assertAuthorized(credit, input, grantIndex, scopeIndex, 'Credit row', credit.showAndSellId);
  for (const share of input.pendingAllocations)
    assertAuthorized(share, input, grantIndex, scopeIndex, 'Pending share', share.showAndSellId);
  for (const balance of input.custody)
    assertAuthorized(balance, input, grantIndex, scopeIndex, 'Custody balance', balance.productId);
}

export function assembleScoutReport(
  input: ScoutReportInput,
  header: Omit<ReportHeader, 'report' | 'scope' | 'finalizationId'>,
): ScoutReportResult {
  const asOf = instantOf(header.generatedAt, `The report instant ${header.generatedAt}`);
  const grantIndex = indexGrants(liveGrants(input.grants, asOf));
  const scopes = requestedScopes(input, grantIndex);
  const scopeIndex = scopes === null ? null : indexScopes(scopes);

  authorizeAll(input, grantIndex, scopeIndex);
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
      unattributedOrderLines: keyed.unique.filter((entry) => unnamed(entry.row.unitCampaignId)).length,
    },
  };
}

export function scoutScopeLabelOf(scopes: readonly ScoutScope[], profileId: string): string {
  const scoutName = scopes.find((scope) => scope.profileId === profileId)?.scoutName.trim() ?? '';
  return scoutName !== '' ? scoutName : 'Unknown Scout';
}

export function scopeLabelOf(unitCampaignName: string | null, unitCampaignId: string | null): string {
  if (unitCampaignId === null) return 'every Scout Campaign this account can report on';
  const name = unitCampaignName?.trim() ?? '';
  return name !== '' ? `Unit Campaign ${name}` : 'this Unit Campaign';
}

export function filterLabels(
  scopes: readonly ScoutScope[],
  unitCampaignId: string | null,
  profileId: string,
  unitCampaignName: string | null = null,
): string[] {
  const scout = scoutScopeLabelOf(scopes, profileId);
  return unitCampaignId === null
    ? [`Scout ${scout}`, 'all Scout campaigns for this Scout']
    : [`Scout ${scout}`, scopeLabelOf(unitCampaignName, unitCampaignId)];
}
