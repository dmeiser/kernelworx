/**
 * What a report screen does before it shows anything (checklist §7.4.1,
 * BROWSER_REPORTING_ARCHITECTURE §3 and §5).
 *
 * A screen is allowed one dataset, and it is allowed to be wrong about it in only
 * one direction: too small. So the walk of every connection a report reads, the
 * scope check of every row, the version picture the figures were assembled from,
 * and the refusal to assemble anything over a partial or two-version dataset all
 * live here, once. A screen names its reads and its assembler; it does not get to
 * decide what "complete" means.
 *
 * The reads run one after another rather than in parallel on purpose. A Council
 * Needs report is four connections deep, and a walk that overlaps them is the
 * version race this module exists to refuse: the balance row and the custody row
 * of the same Scout's stock have to answer with the same version, which is only a
 * fact worth checking when the reads are sequential and the picture is one moment.
 */

import type { ApolloClient, DocumentNode } from '@apollo/client';
import { loadReportDataset, reportPageFetcher, type ReportProgress, type ReportScopeRule } from './reportLoader';
import {
  mergeVersionPictures,
  validateReportDataset,
  type ReportScope,
  type RowScope,
  type VersionSource,
} from './reportValidation';

/** One connection a report walks, in the words a screen can build it from. */
export interface ReportReadSpec<T> {
  /** Named in the progress line, so "Reading Stock balances — 150 rows" means something. */
  label: string;
  query: DocumentNode;
  /** The root field that answers the connection. */
  field: string;
  variables?: Record<string, unknown>;
  /** Row identity for the loader's duplicate check — the fact row's natural key and its walk position. */
  identity?: (row: T, position: number) => string;
  /** Builds a fresh identity for one walk, for an identity that remembers rows across pages. */
  createIdentity?: () => (row: T, position: number) => string;
  /** How a row names its source record and version; omit for a read with no current-state record. */
  versions?: VersionSource<T>;
  /** The scope every row must answer for; a row outside it ends the walk. */
  scope?: ReportScopeRule<T>;
}

/** A read the walk finished, with every page it holds. */
export interface LoadedRead<T> {
  label: string;
  rows: T[];
  pages: number;
}

/**
 * One read as the walk holds it.
 *
 * The walk keeps a heterogeneous list, so the row type is erased at the boundary
 * and restored by the page's own assembler. Keeping the cast inside this helper is
 * what leaves the specs themselves typed — a spec whose identity function does not
 * take its own row type fails at the call site rather than at the cast.
 */
export function reportRead<T>(spec: ReportReadSpec<T>): ReportRead {
  return spec as unknown as ReportRead;
}

/**
 * The identity of one Order-line row: its stable `lineItemId` where it has one, and
 * its walk position for a pre-Wave-3 line that carries none.
 *
 * A date-only edit between pages can move an already-read legacy Order behind the
 * keyset cursor, so the walk answers that Order again. With only a walk position to
 * tell its lines apart, the duplicate check would count it twice; remembering each
 * legacy Order's sort date refuses the moved walk instead.
 */
export function orderLineIdentity<T extends { orderId: string; lineItemId?: string | null; productId: string; orderDate: string }>(
  prefix: string,
): (row: T, position: number) => string {
  const legacyOrderDates = new Map<string, string>();
  return (row, position) => {
    if (!row.lineItemId) {
      const readDate = legacyOrderDates.get(row.orderId);
      if (readDate !== undefined && readDate !== row.orderDate) {
        throw new Error(`Order ${row.orderId} changed its date while the report was loading. Load the report again.`);
      }
      legacyOrderDates.set(row.orderId, row.orderDate);
      return `${prefix}${row.orderId}:${row.productId}:${String(position)}`;
    }
    return `${prefix}${row.orderId}:${row.lineItemId}`;
  };
}

/** A read, with its row type erased for the walk's list. */
export interface ReportRead {
  label: string;
  query: DocumentNode;
  field: string;
  variables?: Record<string, unknown>;
  identity?: (row: never, position: number) => string;
  createIdentity?: () => (row: never, position: number) => string;
  versions?: VersionSource<never>;
  scope?: ReportScopeRule<never>;
}

export interface ReportWalkOptions {
  /** The scope the report was asked under; every read's rows are proven inside it. */
  scope: ReportScope;
  signal?: AbortSignal;
  /** Reported after each accepted page of each read. */
  onProgress?: (label: string, progress: ReportProgress) => void;
  /** The version picture the screen was showing when the walk began; a moved record is stale. */
  startedWith?: Record<string, number>;
  /** Page size for every read; the loader caps it at what the API answers. */
  limit?: number;
}

/** One walk's answer: the rows of each read, and the one version picture across them. */
export interface ReportWalkResult {
  reads: LoadedRead<unknown>[];
  versions: Record<string, number>;
}

/** Walk one read to its end, then refuse the dataset if it is not fit to report on. */
async function walkOne<T extends RowScope>(
  client: ApolloClient,
  read: ReportReadSpec<T>,
  options: ReportWalkOptions,
): Promise<LoadedRead<T> & { versions: Record<string, number> }> {
  const dataset = await loadReportDataset<T>(
    reportPageFetcher<T>({
      client,
      query: read.query,
      field: read.field,
      variables: read.variables,
      signal: options.signal,
    }),
    {
      limit: options.limit,
      signal: options.signal,
      scope: read.scope,
      identity: read.createIdentity?.() ?? read.identity,
      onProgress: (progress) => options.onProgress?.(read.label, progress),
    },
  );
  const validated = validateReportDataset<T>(dataset, {
    scope: options.scope,
    versions: read.versions,
    startedWith: options.startedWith,
  });
  return { label: read.label, rows: validated.rows, pages: validated.pages, versions: validated.versions };
}

/**
 * Walk every read of one report and return it only if the whole set can be trusted.
 *
 * Returns rows plus the merged version picture — every source record the figures
 * came from, at the one version each answered with. A record that answered at two
 * versions across two reads throws (`version-conflict`), which is the current-version
 * race, and a record that moved off the picture the screen was showing throws
 * (`version-mismatch`): both are the screen's cue to offer a refresh, never to print
 * a merged number.
 */
export async function walkReportReads(
  client: ApolloClient,
  reads: readonly ReportRead[],
  options: ReportWalkOptions,
): Promise<ReportWalkResult> {
  const loaded: LoadedRead<unknown>[] = [];
  const pictures: Record<string, number>[] = [];
  for (const read of reads) {
    const done = await walkOne(client, read as unknown as ReportReadSpec<RowScope>, options);
    loaded.push({ label: done.label, rows: done.rows, pages: done.pages });
    pictures.push(done.versions);
  }
  return { reads: loaded, versions: mergeVersionPictures(pictures) };
}
