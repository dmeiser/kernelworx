import type { ApolloClient, DocumentNode } from '@apollo/client';
import {
  loadReportDataset,
  mapBounded,
  reportPageFetcher,
  type ReportProgress,
  type ReportScopeRule,
} from './reportLoader';
import {
  assertVersionPictureUnchanged,
  mergeVersionPictures,
  validateReportDataset,
  type ReportScope,
  type RowScope,
  type VersionSource,
} from './reportValidation';

export interface ReportReadSpec<T, K extends string = string> {
  kind?: K;
  label: string;
  query: DocumentNode;
  field: string;
  variables?: Record<string, unknown>;
  identity?: (row: T, position: number) => string;
  createIdentity?: () => (row: T, position: number) => string;
  versions?: VersionSource<T>;
  scope?: ReportScopeRule<T>;
}

export interface LoadedRead<T, K extends string = string> {
  kind?: K;
  label: string;
  rows: T[];
  pages: number;
}

export function reportRead<T, K extends string = string>(spec: ReportReadSpec<T, K>): ReportRead<K> {
  return spec as unknown as ReportRead<K>;
}

export function orderLineIdentity<
  T extends { orderId: string; lineItemId?: string | null; productId: string; orderDate: string },
>(prefix: string): (row: T, position: number) => string {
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

export interface ReportRead<K extends string = string> {
  readonly kind?: K;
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
  scope: ReportScope;
  signal?: AbortSignal;
  onProgress?: (label: string, progress: ReportProgress) => void;
  startedWith?: Record<string, number>;
  limit?: number;
  verifyConsistency?: boolean;
}

export interface ReportWalkResult<K extends string = string> {
  reads: LoadedRead<unknown, K>[];
  versions: Record<string, number>;
}

async function walkOne<T extends RowScope, K extends string = string>(
  client: ApolloClient,
  read: ReportReadSpec<T, K>,
  options: ReportWalkOptions,
): Promise<LoadedRead<T, K> & { versions: Record<string, number> }> {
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
  return {
    ...(read.kind === undefined ? {} : { kind: read.kind }),
    label: read.label,
    rows: validated.rows,
    pages: validated.pages,
    versions: validated.versions,
  };
}

export async function verifyVersionPicture(
  client: ApolloClient,
  reads: readonly ReportRead[],
  expectedVersions: Readonly<Record<string, number>>,
  options: Pick<ReportWalkOptions, 'scope' | 'signal' | 'limit' | 'onProgress'>,
): Promise<void> {
  // Missing versions are a wiring/programming invariant, not drift: fail as a plain load error rather than
  // offering a reload that can never fix absent version sources.
  const unversioned = reads.filter((read) => read.versions === undefined);
  if (unversioned.length > 0) {
    throw new Error(
      `Consistency verification requires versions on every read, missing on: ${unversioned.map((r) => r.label).join(', ')}.`,
    );
  }
  if (reads.length === 0) {
    throw new Error('Consistency verification was requested, but no read exposes versions to verify.');
  }
  const pictures = await mapBounded(
    reads,
    async (read) => {
      const done = await walkOne(client, read as unknown as ReportReadSpec<RowScope>, {
        scope: options.scope,
        signal: options.signal,
        limit: options.limit,
        onProgress: options.onProgress
          ? (_label, progress) => options.onProgress?.(`Verifying ${read.label}`, progress)
          : undefined,
      });
      return [done.versions];
    },
    { signal: options.signal },
  );
  const actualVersions = mergeVersionPictures(pictures);
  assertVersionPictureUnchanged(expectedVersions, actualVersions);
}

export async function walkReportReads<K extends string = string>(
  client: ApolloClient,
  reads: readonly ReportRead<K>[],
  options: ReportWalkOptions,
): Promise<ReportWalkResult<K>> {
  const loaded: LoadedRead<unknown, K>[] = [];
  const pictures: Record<string, number>[] = [];
  for (const read of reads) {
    const done = await walkOne(client, read as unknown as ReportReadSpec<RowScope, K>, options);
    loaded.push({
      ...(done.kind === undefined ? {} : { kind: done.kind }),
      label: done.label,
      rows: done.rows,
      pages: done.pages,
    });
    pictures.push(done.versions);
  }
  const versions = mergeVersionPictures(pictures);
  if (options.verifyConsistency === true) {
    await verifyVersionPicture(client, reads, versions, {
      scope: options.scope,
      signal: options.signal,
      limit: options.limit,
      onProgress: options.onProgress,
    });
  }
  return { reads: loaded, versions };
}
