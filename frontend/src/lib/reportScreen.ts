import type { ApolloClient, DocumentNode } from '@apollo/client';
import {
  loadReportDataset,
  mapBounded,
  REPORT_MAX_PAGE_SIZE,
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

export function countNotesText(entries: readonly (readonly [number, string])[]): string | null {
  const parts = entries.filter(([count]) => count > 0).map(([, text]) => text);
  return parts.length === 0 ? null : parts.join(' ');
}

export interface ReportReadSpec<T extends RowScope, K extends string = string> {
  kind?: K;
  label: string;
  query: DocumentNode;
  watermarkQuery?: DocumentNode;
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

export function reportRead<T extends RowScope, K extends string = string>(
  spec: ReportReadSpec<T, K>,
): ReportRead<K> {
  return {
    ...(spec.kind === undefined ? {} : { kind: spec.kind }),
    label: spec.label,
    hasVersions: spec.versions !== undefined,
    walk: (client, options) => walkOne(client, spec, options),
    verifyVersions: (client, options) => walkVersions(client, spec, options),
  };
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
  readonly label: string;
  readonly hasVersions: boolean;
  readonly walk: (
    client: ApolloClient,
    options: ReportWalkOptions,
  ) => Promise<LoadedRead<unknown, K> & { versions: Record<string, number> }>;
  readonly verifyVersions: (
    client: ApolloClient,
    options: Pick<ReportWalkOptions, 'scope' | 'signal' | 'limit' | 'onProgress'>,
  ) => Promise<Record<string, number>>;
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

async function walkVersions<T extends RowScope>(
  client: ApolloClient,
  read: ReportReadSpec<T>,
  options: Pick<ReportWalkOptions, 'scope' | 'signal' | 'limit' | 'onProgress'>,
): Promise<Record<string, number>> {
  const dataset = await loadReportDataset<T>(
    reportPageFetcher<T>({
      client,
      query: read.watermarkQuery ?? read.query,
      field: read.field,
      variables: read.variables,
      signal: options.signal,
    }),
    {
      limit: options.limit ?? REPORT_MAX_PAGE_SIZE,
      signal: options.signal,
      scope: read.scope,
      onProgress: options.onProgress ? (progress) => options.onProgress?.(`Verifying ${read.label}`, progress) : undefined,
    },
  );
  return validateReportDataset<T>(dataset, {
    scope: options.scope,
    versions: read.versions,
  }).versions;
}

function createLinkedAbort(signal: AbortSignal | undefined): { controller: AbortController; detach: () => void } {
  const controller = new AbortController();
  const forward = () => controller.abort();
  if (signal?.aborted) controller.abort();
  else signal?.addEventListener('abort', forward, { once: true });
  return { controller, detach: () => signal?.removeEventListener('abort', forward) };
}

function guardProgress(
  onProgress: ReportWalkOptions['onProgress'],
  isStopped: () => boolean,
): ReportWalkOptions['onProgress'] {
  if (!onProgress) return undefined;
  return (label, progress) => {
    if (!isStopped()) onProgress(label, progress);
  };
}

async function withScopedAbort<T>(
  signal: AbortSignal | undefined,
  onProgress: ReportWalkOptions['onProgress'],
  run: (scopedSignal: AbortSignal, scopedProgress: ReportWalkOptions['onProgress']) => Promise<T>,
): Promise<T> {
  const { controller, detach } = createLinkedAbort(signal);
  let failed = false;
  const scopedProgress = guardProgress(onProgress, () => failed || controller.signal.aborted);
  try {
    return await run(controller.signal, scopedProgress);
  } catch (error) {
    failed = true;
    controller.abort();
    throw error;
  } finally {
    detach();
  }
}

export async function verifyVersionPicture(
  client: ApolloClient,
  reads: readonly ReportRead[],
  expectedVersions: Readonly<Record<string, number>>,
  options: Pick<ReportWalkOptions, 'scope' | 'signal' | 'limit' | 'onProgress'>,
): Promise<void> {
  // Missing versions are a wiring/programming invariant, not drift: fail as a plain load error rather than
  // offering a reload that can never fix absent version sources.
  const unversioned = reads.filter((read) => !read.hasVersions);
  if (unversioned.length > 0) {
    throw new Error(
      `Consistency verification requires versions on every read, missing on: ${unversioned.map((r) => r.label).join(', ')}.`,
    );
  }
  if (reads.length === 0) {
    throw new Error('Consistency verification was requested, but no read exposes versions to verify.');
  }
  const actualVersions = await withScopedAbort(options.signal, options.onProgress, async (signal, onProgress) => {
    const pictures = await mapBounded(
      reads,
      async (read) => [
        await read.verifyVersions(client, { ...options, signal, onProgress }),
      ],
      { signal },
    );
    return mergeVersionPictures(pictures);
  });
  assertVersionPictureUnchanged(expectedVersions, actualVersions);
}

export async function walkReportReads<K extends string = string>(
  client: ApolloClient,
  reads: readonly ReportRead<K>[],
  options: ReportWalkOptions,
): Promise<ReportWalkResult<K>> {
  const completed = await withScopedAbort(options.signal, options.onProgress, (signal, onProgress) =>
    mapBounded(
      reads,
      async (read) => [
        await read.walk(client, { ...options, signal, onProgress }),
      ],
      { signal },
    ),
  );
  const loaded: LoadedRead<unknown, K>[] = completed.map((done) => ({
    ...(done.kind === undefined ? {} : { kind: done.kind }),
    label: done.label,
    rows: done.rows,
    pages: done.pages,
  }));
  const versions = mergeVersionPictures(completed.map((done) => done.versions));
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
