/**
 * Dataset validation for the browser reporting engine (checklist §7.1.2,
 * BROWSER_REPORTING_ARCHITECTURE §3 "Dataset validator", SHOW_AND_SELL_GRAPHQL_API §"Versions").
 *
 * The loader (§7.1.1) proves a walk finished. That is not the same as the dataset
 * being the one the report claims to describe, and three things can be wrong even
 * through a complete walk:
 *
 * - the rows came from a wider scope than the report was asked under, because a
 *   filter was dropped between the screen and the read;
 * - the current records moved while the pages were being read, so one dataset
 *   holds two versions of one balance and the totals are neither the old picture
 *   nor the new one;
 * - a historical report was assembled from a finalization whose snapshot
 *   collections do not all belong to that version, or from three of its four.
 *
 * So the validator runs after the loader and before any assembler, writer, or
 * printed total: scope, versions, and the finalization chain. Its answer is a
 * yes with the version picture attached, or a named refusal — never a warning
 * the report prints anyway.
 */

import type { ReportDataset } from './reportLoader';

/** Why a dataset is not fit to report on. */
export type ReportValidationFailure =
  | 'cross-scope'
  | 'version-conflict'
  | 'version-mismatch'
  | 'missing-finalization'
  | 'wrong-finalization'
  | 'broken-chain'
  | 'missing-child';

/** A dataset refused, with the reason a screen can show. */
export class ReportValidationError extends Error {
  readonly failure: ReportValidationFailure;
  /** Which record or collection the refusal is about, for the message and for a test. */
  readonly subject: string;

  constructor(failure: ReportValidationFailure, subject: string, message: string) {
    super(message);
    this.name = 'ReportValidationError';
    this.failure = failure;
    this.subject = subject;
  }
}

/** The scope a report was asked under; every key the caller names is binding. */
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

/** The scope a row names; a row may name fewer keys than the scope binds, never a different value. */
export type RowScope = Partial<Record<keyof ReportScope, string | null | undefined>>;

/** True when no row names a scope value other than the one the report was asked for. */
function assertScope(
  rows: readonly RowScope[],
  scope: ReportScope,
  mayBeUnset: readonly (keyof ReportScope)[] = [],
): void {
  for (const key of SCOPE_KEYS) {
    const wanted = scope[key];
    if (wanted !== undefined) assertScopeKey(rows, key, wanted, mayBeUnset.includes(key));
  }
}

function assertScopeKey(rows: readonly RowScope[], key: keyof ReportScope, wanted: string, mayBeUnset: boolean): void {
  for (const row of rows) {
    const actual = row[key];
    if (actual == null) {
      if (mayBeUnset) continue;
      // A row that names nothing for a bound key is not proven inside it. Letting the
      // hole through is how a dataset assembled from a read that dropped the scope
      // filter still looks scoped, and the report cannot say which rows it is guessing about.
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

/** How a row names the record its version was read from. */
export interface VersionSource<T> {
  /** The stable identity of the record the row was derived from — a balance, allocation, custody, or obligation row. */
  sourceId: (row: T) => string;
  /** The version the read answered for that record. */
  version: (row: T) => number;
}

/**
 * The versions a dataset was assembled from, one per source record.
 *
 * Two rows naming one record at two versions is the current-version race: the
 * pages were read across a write. `startedWith` is the version picture the screen
 * was showing when the walk began; a row that moved off it is stale, and the
 * answer is a refresh, not a merged report.
 */
export function collectVersions<T>(
  rows: readonly T[],
  source: VersionSource<T>,
  startedWith?: Record<string, number>,
): Record<string, number> {
  const seen: Record<string, number> = {};
  for (const row of rows) {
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

/**
 * The four current-state records a report's stock and We Owe figures come from.
 *
 * Each names the record by the key the write path uses, so a balance read and a
 * custody read that hold one Scout's stock at different versions show up as the
 * race they are instead of as two unrelated numbers. A full SDL row satisfies
 * each of these by carrying the fields the key is made of.
 */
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

/**
 * One Scout's stock of one product in one Unit Campaign — the custody row's own key
 * (`inventory_models.custody_key`: Unit Campaign, product, Profile).
 *
 * The Scout Campaign the stock was issued under is carried on the row for display, and
 * it is not part of the identity: two rows naming the same custody key under different
 * campaigns are one record read twice, and keying them apart would let one row's version
 * vouch for the other's quantity.
 */
export const custodyBalanceSource: VersionSource<CustodyKeyRow> = {
  sourceId: (row) => `custody:${row.unitCampaignId}:${row.productId}:${row.profileId}`,
  version: (row) => row.version,
};

export const obligationSource: VersionSource<ObligationKeyRow> = {
  sourceId: (row) => `obligation:${row.weOweId}`,
  version: (row) => row.version,
};

/**
 * One version picture across several reads.
 *
 * A Council Needs report is assembled from the balance, allocation, custody, and
 * obligation reads together; the picture is only trustworthy if the same record
 * answers with the same version in each of them (BROWSER §5: the browser offers
 * a refresh rather than mixing them silently).
 */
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

/** A finalization version as the discovery read or the detail read answered it. */
export interface FinalizationRecord {
  finalizationId: string;
  /** Which approval of the event produced it: 1, 2, 3 ... */
  versionNumber: number;
  showAndSellId?: string;
  previousFinalizationId?: string | null;
}

/**
 * One of a finalization's four frozen collections, as the loader returned it.
 *
 * `complete` is the loader's marker, and it is not decoration: an aborted walk leaves a
 * caller with the prefix it accepted, and a prefix of one collection reported beside the
 * whole of three others is a historical total nobody can reconcile.
 */
export type SnapshotCollection = ReportDataset<{ finalizationId: string }>;

/** The four collections a historical report is built from. All four are required. */
export interface FinalizationChildren {
  sales?: SnapshotCollection;
  work?: SnapshotCollection;
  returns?: SnapshotCollection;
  credits?: SnapshotCollection;
}

export interface FinalizationExpectation {
  /** The one version this report describes. */
  finalizationId: string;
  /** The event the version belongs to, when the caller scoped it. */
  showAndSellId?: string;
  /** The version record itself, and its chain, as the detail read answered them. */
  finalization: FinalizationRecord;
  /** Older versions the report names, when it spans them; the chain below is checked against these. */
  chain?: readonly FinalizationRecord[];
  children: FinalizationChildren;
}

const CHILD_NAMES: readonly (keyof FinalizationChildren)[] = ['sales', 'work', 'returns', 'credits'];

/**
 * Validate a historical dataset against one finalization version.
 *
 * A historical report is a claim about what one approval froze, so four things
 * have to hold: the version is the one named; each of the four frozen collections
 * was read to the end; every row in them names that version; and the chain of
 * versions the report names is unbroken and does not loop.
 */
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

/**
 * The detail read's own event scope, checked on the detail itself.
 *
 * The detail type carries ``showAndSellId`` where the discovery summary does not, so the
 * chain walk below can walk a summary chain that never states an event against a detail
 * read from a different one. The detail is checked in its own right, before the chain's
 * records are asked anything.
 */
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

/**
 * The chain's head and the detail read agree about which version this report describes.
 *
 * A discovery summary and a detail read can disagree while naming the same
 * ``finalizationId`` -- the summary walked a version number the detail has since
 * replaced. Walking the chain then proves the chain's history, not this report's, so
 * a head that disagrees on its version number or predecessor is a wrong-version report
 * whatever the rest of the chain does.
 */
function assertChainHeadAgreesDetail(head: FinalizationRecord | undefined, detail: FinalizationRecord): void {
  if (head === undefined) return;
  assertChainHeadVersion(head, detail.versionNumber);
  assertChainHeadPredecessor(head, detail.previousFinalizationId ?? null);
}

/** The chain's head carries the version number the detail read answers for it. */
function assertChainHeadVersion(head: FinalizationRecord, detailVersion: number): void {
  if (head.versionNumber === detailVersion) return;
  throw new ReportValidationError(
    'wrong-finalization',
    head.finalizationId,
    `Version ${head.finalizationId} is version ${head.versionNumber} in the chain, but the detail read answers version ${detailVersion}.`,
  );
}

/** The chain's head replaced what the detail read answers it replaced. */
function assertChainHeadPredecessor(head: FinalizationRecord, detailPrevious: string | null): void {
  const headPrevious = head.previousFinalizationId ?? null;
  if (headPrevious === detailPrevious) return;
  throw new ReportValidationError(
    'wrong-finalization',
    head.finalizationId,
    `Version ${head.finalizationId} replaced ${headPrevious ?? 'nothing'}, but the detail read answers it replaced ${detailPrevious ?? 'nothing'}.`,
  );
}

/** Every version the report names belongs to the event the report was asked under. */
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

/** The version chain the report names: it ends where it says, links exist, and none repeats. */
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

/**
 * Index the chain by version id, refusing a version the chain describes twice.
 *
 * The discovery read is a list and the detail read is an object, so a report assembled
 * from both can name one ``finalizationId`` at two version numbers. A map would silently
 * keep whichever copy was read last, the walk would follow one copy while every check
 * above it inspected the other, and the version picture handed back would be the one the
 * walk happened to land on. Two copies that disagree on version number or predecessor are
 * therefore a refusal, not a merge.
 */
function indexChain(
  chain: readonly FinalizationRecord[],
  showAndSellId: string | undefined,
): Map<string, FinalizationRecord> {
  const byId = new Map<string, FinalizationRecord>();
  const statedEvents = new Map<string, string>();
  for (const record of chain) {
    // Every copy states its event before any copy is thrown away. The discovery summary
    // carries no ``showAndSellId`` and the detail read does, so a version can arrive twice
    // with an event on only one of them -- and the check that matters may be on the copy
    // that is about to be dropped.
    assertRecordEvent(record, showAndSellId);
    assertOneEventPerVersion(statedEvents, record);
    const known = byId.get(record.finalizationId);
    if (known === undefined) byId.set(record.finalizationId, record);
    else assertSameVersion(known, record);
  }
  return byId;
}

/**
 * One version states one event, across every copy the report was assembled from.
 *
 * The copies cannot be compared only to the record that survives the index: when a bare
 * discovery summary is indexed first, the survivor states no event, so two detail-shaped
 * copies naming different events each pass their comparison with it and are never compared
 * with each other. The first event a version states explicitly is therefore held by
 * ``finalizationId`` on its own terms, and every later explicit statement is measured
 * against that rather than against whichever copy happened to be kept.
 */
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

/** One chain copy names the event the report is about. */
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

/** Two chain entries that disagree about which version they replaced. */
function samePredecessor(known: FinalizationRecord, duplicate: FinalizationRecord): boolean {
  return (known.previousFinalizationId ?? null) === (duplicate.previousFinalizationId ?? null);
}

/** The next older version, or the fault that says the chain cannot be walked. */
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

/** The oldest link has to be the first approval — otherwise the walk stopped short. */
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

/** A dataset that passed validation, with the version picture it was assembled from. */
export interface ValidatedReport<T> {
  rows: T[];
  pages: number;
  /** The scope the rows were proven to answer for. */
  scope: ReportScope;
  /** Source record identity to version, as the dataset answered them. */
  versions: Record<string, number>;
}

export interface ReportValidation<T> {
  /** The scope every row must answer for. */
  scope?: ReportScope;
  /**
   * Keys a row is allowed to name nothing for.
   *
   * For a read the server already addressed by that key, a row naming none is a row from
   * before the origin was captured (API-FIX-05 left Order lines like that), not a row from
   * another scope: the read cannot have answered outside the variables it was given. A row
   * naming a *different* value is still refused, which is what the guard exists for.
   */
  scopeMayBeUnset?: readonly (keyof ReportScope)[];
  /** How a row names its source record and version; omit for a dataset with no current-state records. */
  versions?: VersionSource<T>;
  /** The versions the screen held when the walk began; a row that moved is refused. */
  startedWith?: Record<string, number>;
}

/**
 * Gate a loaded dataset before anything assembles or prints from it.
 *
 * Returns the rows plus the version picture the report was built on, which is
 * what a report's "assembled from these records at these versions" line needs.
 */
export function validateReportDataset<T extends RowScope>(
  dataset: { rows: T[]; pages: number },
  validation: ReportValidation<T> = {},
): ValidatedReport<T> {
  const scope = validation.scope ?? {};
  assertScope(dataset.rows, scope, validation.scopeMayBeUnset ?? []);
  const versions = validation.versions
    ? collectVersions(dataset.rows, validation.versions, validation.startedWith)
    : {};
  return { rows: dataset.rows, pages: dataset.pages, scope, versions };
}
