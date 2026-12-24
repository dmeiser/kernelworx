import type { DocumentNode } from '@apollo/client';
import type { ApolloClient } from '@apollo/client';
import { getErrorCode } from './api-utils';
import { claimNextCursor } from './paginationCursor';

export const REPORT_DEFAULT_PAGE_SIZE = 100;

export const REPORT_MAX_PAGE_SIZE = 100;

export const REPORT_PAGE_ATTEMPTS = 3;

export const REPORT_RETRY_BASE_DELAY_MS = 250;

export type ReportLoadFailure =
  | 'invalid-limit'
  | 'no-cursor'
  | 'stalled-cursor'
  | 'empty-page'
  | 'malformed-page'
  | 'out-of-scope'
  | 'duplicate-row'
  | 'aborted'
  | 'failed-page';

export interface ReportConnection<T> {
  items?: readonly T[] | null;
  pageInfo?: { endCursor?: string | null; hasNextPage?: boolean } | null;
}

type ReadablePage<T> = { items: readonly T[]; info: NonNullable<ReportConnection<T>['pageInfo']> };

interface StagedPage<T> {
  rows: T[];
  keys: Set<string>;
}

export type ReportPageFetcher<T> = (cursor: string | null, limit: number) => Promise<ReportConnection<T> | undefined>;

export interface ReportProgress {
  pages: number;
  rows: number;
  nextCursor: string | null;
}

export interface ReportScopeRule<T> {
  expected: string;
  actual: (row: T) => string | null;
}

export interface ReportRetryPolicy {
  attempts?: number;
  baseDelayMs?: number;
  isRetryable?: (error: unknown) => boolean;
}

export interface ReportResume<T> {
  cursor: string;
  pages: number;
  rows: T[];
}

export interface ReportLoaderOptions<T> {
  limit?: number;
  signal?: AbortSignal;
  scope?: ReportScopeRule<T>;
  identity?: (row: T, position: number) => string;
  onProgress?: (progress: ReportProgress) => void;
  retry?: ReportRetryPolicy;
  sleep?: (ms: number, signal?: AbortSignal) => Promise<void>;
  resume?: ReportResume<T>;
}

export interface ReportDataset<T> {
  rows: T[];
  pages: number;
  limit: number;
  complete: true;
}

export class ReportLoadError<T = unknown> extends Error {
  readonly failure: ReportLoadFailure;
  readonly pages: number;
  readonly rows: T[];
  readonly cursor: string | null;

  constructor(
    failure: ReportLoadFailure,
    message: string,
    walk: { pages: number; rows: T[]; cursor: string | null },
    options?: ErrorOptions,
  ) {
    super(message, options);
    this.name = 'ReportLoadError';
    this.failure = failure;
    this.pages = walk.pages;
    this.rows = walk.rows;
    this.cursor = walk.cursor;
  }

  retryPoint(): ReportResume<T> {
    return { cursor: this.cursor ?? '', pages: this.pages, rows: this.rows };
  }
}

const NOT_RETRYABLE_CODES = new Set(['FORBIDDEN', 'UNAUTHORIZED', 'NOT_FOUND', 'INVALID_INPUT', 'VALIDATION_ERROR']);

export function isRetryableReportError(error: unknown): boolean {
  const code = getErrorCode(error);
  return code === undefined || !NOT_RETRYABLE_CODES.has(code);
}

function resolveLimit(limit: number | undefined): number {
  if (limit === undefined) return REPORT_DEFAULT_PAGE_SIZE;
  if (!Number.isInteger(limit) || limit < 1 || limit > REPORT_MAX_PAGE_SIZE) {
    throw new ReportLoadError('invalid-limit', `A report page asks for 1 to ${REPORT_MAX_PAGE_SIZE} rows.`, {
      pages: 0,
      rows: [],
      cursor: null,
    });
  }
  return limit;
}

class Walk<T> {
  readonly limit: number;
  readonly options: ReportLoaderOptions<T>;
  rows: T[];
  pages: number;
  cursor: string | null;
  private readonly seen = new Set<string>();
  private readonly askedCursors = new Set<string>();

  constructor(options: ReportLoaderOptions<T>, limit: number) {
    this.options = options;
    this.limit = limit;
    this.rows = [];
    this.pages = 0;
    this.cursor = null;
  }

  adoptResumed(): void {
    const resumed = this.options.resume;
    if (!resumed) return;
    this.rows = [...resumed.rows];
    this.pages = resumed.pages;
    this.cursor = resumed.cursor || null;
    if (this.cursor) this.askedCursors.add(this.cursor);
    this.adoptIdentities(this.rows);
  }

  private adoptIdentities(rows: readonly T[]): void {
    const identity = this.options.identity;
    if (!identity) return;
    rows.forEach((row, position) => this.seen.add(identity(row, position)));
  }

  fail(failure: ReportLoadFailure, message: string, cause?: unknown): never {
    throw new ReportLoadError<T>(
      failure,
      message,
      { pages: this.pages, rows: this.rows, cursor: this.cursor },
      cause === undefined ? undefined : { cause },
    );
  }

  checkAbort(): void {
    if (this.options.signal?.aborted) this.fail('aborted', 'The report was cancelled.');
  }

  commit(page: ReportConnection<T>): boolean {
    const { items, info } = this.readablePage(page);
    const staged = this.stageRows(items);
    const next = this.nextCursor(items, info);
    this.keepRows(staged);
    this.pages += 1;
    this.cursor = next;
    this.report();
    return next === null;
  }

  private keepRows(staged: StagedPage<T>): void {
    for (const key of staged.keys) this.seen.add(key);
    this.rows.push(...staged.rows);
  }

  private stageRows(items: readonly T[]): StagedPage<T> {
    const rows: T[] = [];
    const keys = new Set<string>();
    const offset = this.rows.length;
    items.forEach((row, index) => {
      this.checkScope(row);
      this.checkDuplicate(row, keys, offset + index);
      rows.push(row);
    });
    return { rows, keys };
  }

  private checkScope(row: T): void {
    const scope = this.options.scope;
    if (!scope) return;
    const actual = scope.actual(row);
    if (actual !== scope.expected)
      this.fail('out-of-scope', `A row answered for ${actual ?? 'no scope'}, not ${scope.expected}.`);
  }

  private checkDuplicate(row: T, stagedKeys: Set<string>, position: number): void {
    const identity = this.options.identity;
    if (!identity) return;
    const key = identity(row, position);
    if (this.seen.has(key) || stagedKeys.has(key)) this.fail('duplicate-row', 'A row appeared twice in this report.');
    stagedKeys.add(key);
  }

  private readablePage(page: ReportConnection<T>): ReadablePage<T> {
    const items = page?.items;
    if (!Array.isArray(items)) {
      return this.fail(
        'malformed-page',
        'The report data could not be read: the server returned an incomplete page. Please reload the report.',
      );
    }
    const info = page.pageInfo;
    if (!info || typeof info.hasNextPage !== 'boolean') {
      return this.fail(
        'malformed-page',
        'The report data could not be read: page details from the server were incomplete. Please reload the report.',
      );
    }
    return { items, info };
  }

  private nextCursor(items: readonly T[], info: NonNullable<ReportConnection<T>['pageInfo']>): string | null {
    if (!info.hasNextPage) return null;
    if (items.length === 0) {
      this.fail(
        'empty-page',
        'The report could not be loaded in full because a page came back empty. Please reload the report.',
      );
    }
    return this.usableCursor(info.endCursor);
  }

  private usableCursor(endCursor: string | null | undefined): string {
    const result = claimNextCursor(endCursor, this.cursor, this.askedCursors);
    if (!result.ok) {
      if (result.reason === 'no-cursor') {
        this.fail(
          'no-cursor',
          'The report could not be loaded in full because the next page was missing. Please reload the report.',
        );
      }
      this.fail(
        'stalled-cursor',
        'The report could not be loaded in full because it did not make progress. Please reload the report.',
      );
    }
    return result.cursor;
  }

  report(): void {
    this.options.onProgress?.({ pages: this.pages, rows: this.rows.length, nextCursor: this.cursor });
  }

  dataset(): ReportDataset<T> {
    return { rows: this.rows, pages: this.pages, limit: this.limit, complete: true };
  }
}

async function defaultSleep(ms: number, signal?: AbortSignal): Promise<void> {
  await new Promise<void>((resolve) => {
    if (signal?.aborted) return resolve();
    const timer = setTimeout(resolve, ms);
    signal?.addEventListener('abort', () => {
      clearTimeout(timer);
      resolve();
    });
  });
}

type PageAttempt<T> = { ok: true; page: ReportConnection<T> } | { ok: false; error: unknown };

interface RetryPolicy {
  attempts: number;
  baseDelayMs: number;
  sleep: (ms: number, signal?: AbortSignal) => Promise<void>;
  isRetryable: (error: unknown) => boolean;
}

function retryTiming(options: ReportLoaderOptions<unknown>): { attempts: number; baseDelayMs: number } {
  const retry = options.retry;
  return {
    attempts: retry?.attempts ?? REPORT_PAGE_ATTEMPTS,
    baseDelayMs: retry?.baseDelayMs ?? REPORT_RETRY_BASE_DELAY_MS,
  };
}

function retryJudgement(options: ReportLoaderOptions<unknown>): {
  sleep: RetryPolicy['sleep'];
  isRetryable: RetryPolicy['isRetryable'];
} {
  return {
    sleep: options.sleep ?? defaultSleep,
    isRetryable: options.retry?.isRetryable ?? isRetryableReportError,
  };
}

function retryPolicyOf(options: ReportLoaderOptions<unknown>): RetryPolicy {
  return { ...retryTiming(options), ...retryJudgement(options) };
}

async function attemptPage<T>(walk: Walk<T>, fetchPage: ReportPageFetcher<T>): Promise<PageAttempt<T>> {
  try {
    const page = await fetchPage(walk.cursor, walk.limit);
    if (!page) return { ok: false, error: new Error('the server returned no response') };
    return { ok: true, page };
  } catch (error) {
    return { ok: false, error };
  }
}

async function fetchPageWithRetry<T>(walk: Walk<T>, fetchPage: ReportPageFetcher<T>): Promise<ReportConnection<T>> {
  const policy = retryPolicyOf(walk.options as ReportLoaderOptions<unknown>);
  let lastError: unknown = 'no attempt was made';
  for (let round = 0; round < policy.attempts; round += 1) {
    walk.checkAbort();
    const attempt = await attemptPage(walk, fetchPage);
    walk.checkAbort();
    if (attempt.ok) return attempt.page;
    lastError = attempt.error;
    if (!policy.isRetryable(lastError) || round + 1 >= policy.attempts) break;
    await policy.sleep(policy.baseDelayMs * 2 ** round, walk.options.signal);
  }
  return walk.fail('failed-page', 'Could not load the report. Please reload and try again.', lastError);
}

export async function loadReportDataset<T>(
  fetchPage: ReportPageFetcher<T>,
  options: ReportLoaderOptions<T> = {},
): Promise<ReportDataset<T>> {
  const walk = new Walk<T>(options, resolveLimit(options.limit));
  walk.adoptResumed();
  for (;;) {
    walk.checkAbort();
    const page = await fetchPageWithRetry(walk, fetchPage);
    walk.checkAbort();
    if (walk.commit(page)) return walk.dataset();
  }
}

export interface ReportConnectionRead {
  client: ApolloClient;
  query: DocumentNode;
  field: string;
  variables?: Record<string, unknown>;
  signal?: AbortSignal;
}

export function reportPageFetcher<T>(read: ReportConnectionRead): ReportPageFetcher<T> {
  return async (cursor, limit) => {
    const { data, error } = await read.client.query<Record<string, ReportConnection<T> | undefined>>({
      query: read.query,
      variables: { ...(read.variables ?? {}), page: { limit, ...(cursor ? { cursor } : {}) } },
      fetchPolicy: 'no-cache',
      context: abortContext(read.signal),
    });
    if (error) throw error;
    return data ? data[read.field] : undefined;
  };
}

export function abortContext(signal: AbortSignal | undefined): { fetchOptions: { signal: AbortSignal } } | undefined {
  return signal ? { fetchOptions: { signal } } : undefined;
}

export const REPORT_FOLLOWUP_CONCURRENCY = 4;

async function runItem<T, R>(
  worker: (item: T) => Promise<readonly R[]>,
  item: T,
  stop: { failed: boolean },
): Promise<R[]> {
  try {
    return [...(await worker(item))];
  } catch (error) {
    stop.failed = true;
    throw error;
  }
}

export async function mapBounded<T, R>(
  items: readonly T[],
  worker: (item: T) => Promise<readonly R[]>,
  options: { concurrency?: number; signal?: AbortSignal } = {},
): Promise<R[]> {
  const results: R[][] = items.map(() => []);
  const stop = { failed: false };
  let next = 0;
  const runner = async (): Promise<void> => {
    while (next < items.length && !stop.failed) {
      if (options.signal?.aborted === true) throw new Error('The report was cancelled.');
      const index = next;
      next += 1;
      results[index] = await runItem(worker, items[index], stop);
    }
  };
  const concurrency = options.concurrency ?? REPORT_FOLLOWUP_CONCURRENCY;
  const lanes = items.length === 0 ? 0 : Math.max(1, Math.min(concurrency, items.length));
  await Promise.all(Array.from({ length: lanes }, () => runner()));
  return results.flat();
}
