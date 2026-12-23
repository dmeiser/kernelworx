import type { ReportDataset } from './reportLoader';

export type ReportValidationFailure =
  | 'cross-scope'
  | 'version-conflict'
  | 'version-mismatch'
  | 'missing-finalization'
  | 'wrong-finalization'
  | 'broken-chain'
  | 'missing-child';

export class ReportValidationError extends Error {
  readonly failure: ReportValidationFailure;
  readonly subject: string;

  constructor(failure: ReportValidationFailure, subject: string, message: string) {
    super(message);
    this.name = 'ReportValidationError';
    this.failure = failure;
    this.subject = subject;
  }
}

export interface ReportScope {
  unitId?: string;
  unitCampaignId?: string;
  campaignId?: string;
  profileId?: string;
  showAndSellId?: string;
}

const SCOPE_KEYS: readonly (keyof ReportScope)[] = [
  'unitId',
  'unitCampaignId',
  'campaignId',
  'profileId',
  'showAndSellId',
];

export type RowScope = Partial<Record<keyof ReportScope, string | null | undefined>>;

function assertScope(rows: readonly RowScope[], scope: ReportScope): void {
  for (const key of SCOPE_KEYS) {
    const wanted = scope[key];
    if (wanted !== undefined) assertScopeKey(rows, key, wanted);
  }
}

function assertScopeKey(rows: readonly RowScope[], key: keyof ReportScope, wanted: string): void {
  for (const row of rows) {
    const actual = row[key];
    if (actual == null) {
      throw new ReportValidationError(
        'cross-scope',
        `${String(key)}=missing`,
        `A row names no ${String(key)}, so it cannot be shown to belong to the ${wanted} this report was asked for.`,
      );
    }
    if (actual !== wanted) {
      throw new ReportValidationError(
        'cross-scope',
        `${String(key)}=${actual}`,
        `A row belongs to ${String(key)} ${actual}, not the ${wanted} this report was asked for.`,
      );
    }
  }
}

export interface VersionSource<T> {
  sourceId: (row: T) => string;
  version: (row: T) => number;
  include?: (row: T) => boolean;
}

export function collectVersions<T>(
  rows: readonly T[],
  source: VersionSource<T>,
  startedWith?: Record<string, number>,
): Record<string, number> {
  const seen: Record<string, number> = {};
  for (const row of rows) {
    if (source.include !== undefined && !source.include(row)) continue;
    const id = source.sourceId(row);
    const version = source.version(row);
    assertNoRace(seen, id, version);
    assertNotStale(startedWith, id, version);
    seen[id] = version;
  }
  return seen;
}

function assertNoRace(seen: Record<string, number>, id: string, version: number): void {
  const previous = seen[id];
  if (previous !== undefined && previous !== version) {
    throw new ReportValidationError(
      'version-conflict',
      id,
      `${id} was read at version ${previous} and again at version ${version}; this dataset mixes two pictures.`,
    );
  }
}

function assertNotStale(startedWith: Record<string, number> | undefined, id: string, version: number): void {
  const expected = startedWith?.[id];
  if (expected !== undefined && expected !== version) {
    throw new ReportValidationError(
      'version-mismatch',
      id,
      `${id} moved from version ${expected} to ${version} while this report was being read. Reload the report.`,
    );
  }
}

export interface BalanceKeyRow {
  unitCampaignId: string;
  productId: string;
  version: number;
}

export interface AllocationKeyRow extends BalanceKeyRow {
  showAndSellId: string;
}

export interface CustodyKeyRow extends BalanceKeyRow {
  profileId: string;
}

export interface ObligationKeyRow {
  weOweId: string;
  version: number;
}

export const inventoryBalanceSource: VersionSource<BalanceKeyRow> = {
  sourceId: (row) => `balance:${row.unitCampaignId}:${row.productId}`,
  version: (row) => row.version,
};

export const inventoryAllocationSource: VersionSource<AllocationKeyRow> = {
  sourceId: (row) => `allocation:${row.unitCampaignId}:${row.productId}:${row.showAndSellId}`,
  version: (row) => row.version,
};

export const custodyBalanceSource: VersionSource<CustodyKeyRow> = {
  sourceId: (row) => `custody:${row.unitCampaignId}:${row.productId}:${row.profileId}`,
  version: (row) => row.version,
};

export const obligationSource: VersionSource<ObligationKeyRow> = {
  sourceId: (row) => `obligation:${row.weOweId}`,
  version: (row) => row.version,
};

export function assertVersionPictureUnchanged(
  expected: Readonly<Record<string, number>>,
  actual: Readonly<Record<string, number>>,
): void {
  for (const [id, expectedVersion] of Object.entries(expected)) {
    assertVersionMatch(id, expectedVersion, actual[id]);
  }
  assertNoAddedVersions(expected, actual);
}

function assertNoAddedVersions(
  expected: Readonly<Record<string, number>>,
  actual: Readonly<Record<string, number>>,
): void {
  for (const [id, actualVersion] of Object.entries(actual)) {
    if (!(id in expected)) {
      throw new ReportValidationError(
        'version-mismatch',
        id,
        `${id} appeared at version ${actualVersion} while this report was being read. Reload the report.`,
      );
    }
  }
}

export function assertVersionMatch(id: string, expected: number, actual: number | undefined): void {
  if (actual === undefined) {
    throw new ReportValidationError(
      'version-mismatch',
      id,
      `${id} disappeared while this report was being read. Reload the report.`,
    );
  }
  if (actual !== expected) {
    throw new ReportValidationError(
      'version-mismatch',
      id,
      `${id} moved from version ${expected} to ${actual} while this report was being read. Reload the report.`,
    );
  }
}

export interface OrderLineVersionRow {
  orderId: string;
  lineItemId?: string | null;
  productId: string;
  orderDate: string;
  fulfillmentVersion: number;
}

export interface SellerCreditVersionRow {
  allocationId: string;
  versionNumber: number;
  status: string;
}

export interface ParticipantCreditVersionRow {
  showAndSellId: string;
  campaignId: string;
  profileId: string;
  unitCampaignId: string;
  eventVersion: number;
  creditState: string;
}

export interface ParticipantEventVersionRow {
  showAndSellId: string;
  campaignId: string;
  profileId: string;
  unitCampaignId: string;
  eventVersion: number;
}

// Legacy lines without lineItemId collapse to product+orderDate; fulfillmentVersion is order-level.
export const orderLineSource: VersionSource<OrderLineVersionRow> = {
  sourceId: (row) => `orderLine:${row.orderId}:${row.lineItemId ?? `${row.productId}:${row.orderDate}`}`,
  version: (row) => row.fulfillmentVersion,
};

// Status is part of sourceId: a reopen suspends a credit in place (same
// allocationId and versionNumber), so only status distinguishes the pictures.
export const sellerCreditSource: VersionSource<SellerCreditVersionRow> = {
  sourceId: (row) => `credit:${row.allocationId}:${row.status}`,
  version: (row) => row.versionNumber,
};

// creditState is part of sourceId: a reopen leaves sourceEventVersion unchanged,
// so only creditState distinguishes pre-reopen approved from suspended credit.
export const participantCreditSource: VersionSource<ParticipantCreditVersionRow> = {
  sourceId: (row) =>
    `participant-credit:${row.showAndSellId}:${row.campaignId}:${row.profileId}:${row.unitCampaignId}:${row.creditState}`,
  version: (row) => row.eventVersion,
};

export const participantPendingSource: VersionSource<ParticipantEventVersionRow> = {
  sourceId: (row) =>
    `participant-pending:${row.showAndSellId}:${row.campaignId}:${row.profileId}:${row.unitCampaignId}`,
  version: (row) => row.eventVersion,
};

export function mergeVersionPictures(pictures: readonly Record<string, number>[]): Record<string, number> {
  const merged: Record<string, number> = {};
  for (const picture of pictures) {
    for (const [id, version] of Object.entries(picture)) {
      assertNoRace(merged, id, version);
      merged[id] = version;
    }
  }
  return merged;
}

export interface FinalizationRecord {
  finalizationId: string;
  versionNumber: number;
  showAndSellId?: string;
  previousFinalizationId?: string | null;
}

export type SnapshotCollection = ReportDataset<{ finalizationId: string }>;

export interface FinalizationChildren {
  sales?: SnapshotCollection;
  work?: SnapshotCollection;
  returns?: SnapshotCollection;
  credits?: SnapshotCollection;
}

export interface FinalizationExpectation {
  finalizationId: string;
  showAndSellId?: string;
  finalization: FinalizationRecord;
  chain?: readonly FinalizationRecord[];
  children: FinalizationChildren;
}

const CHILD_NAMES: readonly (keyof FinalizationChildren)[] = ['sales', 'work', 'returns', 'credits'];

export function validateFinalizationDataset(expectation: FinalizationExpectation): Record<string, number> {
  const { finalization, finalizationId, showAndSellId } = expectation;
  assertFinalizationIdentity(finalization, finalizationId);
  assertFinalizationEvent(finalization, showAndSellId);
  const chain = assertChain(expectation.chain ?? [finalization], finalizationId, showAndSellId);
  assertChainHeadAgreesDetail(chain[0], finalization);
  assertChainEvent(chain, showAndSellId);
  assertChildren(expectation.children, finalizationId);
  return Object.fromEntries(chain.map((record) => [`finalization:${record.finalizationId}`, record.versionNumber]));
}

function assertFinalizationIdentity(finalization: FinalizationRecord, finalizationId: string): void {
  if (finalization.finalizationId !== finalizationId) {
    throw new ReportValidationError(
      'wrong-finalization',
      finalization.finalizationId,
      `The report names version ${finalizationId} but was assembled from ${finalization.finalizationId}.`,
    );
  }
}

function assertFinalizationEvent(finalization: FinalizationRecord, showAndSellId: string | undefined): void {
  if (showAndSellId === undefined || finalization.showAndSellId === undefined) return;
  if (finalization.showAndSellId !== showAndSellId) {
    throw new ReportValidationError(
      'cross-scope',
      `showAndSellId=${finalization.showAndSellId}`,
      `Version ${finalization.finalizationId} belongs to event ${finalization.showAndSellId}, not ${showAndSellId}.`,
    );
  }
}

function assertChainHeadAgreesDetail(head: FinalizationRecord | undefined, detail: FinalizationRecord): void {
  if (head === undefined) return;
  assertChainHeadVersion(head, detail.versionNumber);
  assertChainHeadPredecessor(head, detail.previousFinalizationId ?? null);
}

function assertChainHeadVersion(head: FinalizationRecord, detailVersion: number): void {
  if (head.versionNumber === detailVersion) return;
  throw new ReportValidationError(
    'wrong-finalization',
    head.finalizationId,
    `Version ${head.finalizationId} is version ${head.versionNumber} in the chain, but the detail read answers version ${detailVersion}.`,
  );
}

function assertChainHeadPredecessor(head: FinalizationRecord, detailPrevious: string | null): void {
  const headPrevious = head.previousFinalizationId ?? null;
  if (headPrevious === detailPrevious) return;
  throw new ReportValidationError(
    'wrong-finalization',
    head.finalizationId,
    `Version ${head.finalizationId} replaced ${headPrevious ?? 'nothing'}, but the detail read answers it replaced ${detailPrevious ?? 'nothing'}.`,
  );
}

function assertChainEvent(chain: readonly FinalizationRecord[], showAndSellId: string | undefined): void {
  if (showAndSellId === undefined) return;
  for (const record of chain) {
    if (record.showAndSellId !== undefined && record.showAndSellId !== showAndSellId) {
      throw new ReportValidationError(
        'cross-scope',
        `showAndSellId=${record.showAndSellId}`,
        `Version ${record.finalizationId} belongs to event ${record.showAndSellId}, not ${showAndSellId}.`,
      );
    }
  }
}

function assertChain(
  chain: readonly FinalizationRecord[],
  finalizationId: string,
  showAndSellId: string | undefined,
): FinalizationRecord[] {
  if (chain.length === 0) {
    throw new ReportValidationError(
      'missing-finalization',
      finalizationId,
      'The report names a version chain with no versions in it.',
    );
  }
  const byId = indexChain(chain, showAndSellId);
  const head = byId.get(finalizationId);
  if (!head) {
    throw new ReportValidationError(
      'broken-chain',
      finalizationId,
      `The report names version ${finalizationId}, but the chain it was assembled from does not contain it.`,
    );
  }
  const walked = new Set<string>();
  const traversed: FinalizationRecord[] = [];
  let cursor: FinalizationRecord | undefined = head;
  while (cursor) cursor = walkChainLink(cursor, byId, walked, traversed);
  return traversed;
}

function indexChain(
  chain: readonly FinalizationRecord[],
  showAndSellId: string | undefined,
): Map<string, FinalizationRecord> {
  const byId = new Map<string, FinalizationRecord>();
  const statedEvents = new Map<string, string>();
  for (const record of chain) {
    assertRecordEvent(record, showAndSellId);
    assertOneEventPerVersion(statedEvents, record);
    const known = byId.get(record.finalizationId);
    if (known === undefined) byId.set(record.finalizationId, record);
    else assertSameVersion(known, record);
  }
  return byId;
}

function assertOneEventPerVersion(statedEvents: Map<string, string>, record: FinalizationRecord): void {
  const event = record.showAndSellId;
  if (event === undefined) return;
  const stated = statedEvents.get(record.finalizationId);
  if (stated === undefined) statedEvents.set(record.finalizationId, event);
  if (stated !== undefined && stated !== event) {
    throw new ReportValidationError(
      'cross-scope',
      `showAndSellId=${event}`,
      `${record.finalizationId} is one version described as belonging to ${stated} and to ${event}; one version belongs to one event.`,
    );
  }
}

function assertRecordEvent(record: FinalizationRecord, showAndSellId: string | undefined): void {
  if (showAndSellId === undefined || record.showAndSellId === undefined || record.showAndSellId === showAndSellId)
    return;
  throw new ReportValidationError(
    'cross-scope',
    `showAndSellId=${record.showAndSellId}`,
    `Version ${record.finalizationId} belongs to event ${record.showAndSellId}, not ${showAndSellId}.`,
  );
}

function assertSameVersion(known: FinalizationRecord, duplicate: FinalizationRecord): void {
  if (known.versionNumber === duplicate.versionNumber && samePredecessor(known, duplicate)) return;
  throw new ReportValidationError(
    'broken-chain',
    duplicate.finalizationId,
    `The report names ${duplicate.finalizationId} twice, at version ${known.versionNumber} and version ${duplicate.versionNumber}; one version cannot be two versions.`,
  );
}

function samePredecessor(known: FinalizationRecord, duplicate: FinalizationRecord): boolean {
  return (known.previousFinalizationId ?? null) === (duplicate.previousFinalizationId ?? null);
}

function walkChainLink(
  cursor: FinalizationRecord,
  byId: Map<string, FinalizationRecord>,
  walked: Set<string>,
  traversed: FinalizationRecord[],
): FinalizationRecord | undefined {
  if (walked.has(cursor.finalizationId)) {
    throw new ReportValidationError(
      'broken-chain',
      cursor.finalizationId,
      `The version chain repeats ${cursor.finalizationId}, so it cannot be walked to an end.`,
    );
  }
  walked.add(cursor.finalizationId);
  traversed.push(cursor);
  const previous = cursor.previousFinalizationId;
  if (!previous) return assertChainEnd(cursor);
  const next = byId.get(previous);
  if (!next) {
    throw new ReportValidationError(
      'broken-chain',
      previous,
      `Version ${cursor.finalizationId} replaced ${previous}, which this report never read.`,
    );
  }
  if (next.versionNumber !== cursor.versionNumber - 1) {
    throw new ReportValidationError(
      'broken-chain',
      next.finalizationId,
      `Version ${cursor.versionNumber} is followed by ${next.versionNumber}; the chain skips a version.`,
    );
  }
  return next;
}

function assertChainEnd(oldest: FinalizationRecord): undefined {
  if (oldest.versionNumber !== 1) {
    throw new ReportValidationError(
      'broken-chain',
      oldest.finalizationId,
      `The chain ends at version ${oldest.versionNumber}, so the versions before it were never read.`,
    );
  }
  return undefined;
}

function assertChildren(children: FinalizationChildren, finalizationId: string): void {
  for (const name of CHILD_NAMES) {
    const child = children[name];
    if (!child || child.complete !== true || child.pages === 0) {
      throw new ReportValidationError(
        'missing-child',
        String(name),
        `This report needs version ${finalizationId}'s ${String(name)} snapshots, and that collection was never read to the end.`,
      );
    }
    assertChildRows(child.rows, String(name), finalizationId);
  }
}

function assertChildRows(rows: readonly { finalizationId: string }[], name: string, finalizationId: string): void {
  for (const row of rows) {
    if (row.finalizationId !== finalizationId) {
      throw new ReportValidationError(
        'wrong-finalization',
        row.finalizationId,
        `A ${name} row belongs to version ${row.finalizationId}, not ${finalizationId}.`,
      );
    }
  }
}

export interface ValidatedReport<T> {
  rows: T[];
  pages: number;
  scope: ReportScope;
  versions: Record<string, number>;
}

export interface ReportValidation<T> {
  scope?: ReportScope;
  versions?: VersionSource<T>;
  startedWith?: Record<string, number>;
}

export function validateReportDataset<T extends RowScope>(
  dataset: { rows: T[]; pages: number },
  validation: ReportValidation<T> = {},
): ValidatedReport<T> {
  const scope = validation.scope ?? {};
  assertScope(dataset.rows, scope);
  const versions = validation.versions
    ? collectVersions(dataset.rows, validation.versions, validation.startedWith)
    : {};
  return { rows: dataset.rows, pages: dataset.pages, scope, versions };
}
