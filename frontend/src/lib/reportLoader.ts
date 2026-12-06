/**
 * The browser reporting engine's data loader (checklist §7.1.1,
 * BROWSER_REPORTING_ARCHITECTURE §3 and §5).
 *
 * A report is only as good as the dataset behind it, and a paginated read can go
 * wrong in three ways that all end in a number that looks right: it stops early,
 * it reads across a scope boundary, or a page arrives twice. So one loader owns
 * the walk for every reporting read — it follows every cursor, checks each row
 * against the scope the report was asked for, refuses a duplicate row, and tells
 * the caller how far it got so a retry can resume instead of starting over.
 *
 * What it never does is hand back a partial dataset. A page that fails, a cursor
 * that claims more without naming it, or a row that belongs to someone else ends
 * the load with a failure; the screen shows the failure, and no aggregate over a
 * prefix is ever presented as the whole.
 */

import type { DocumentNode } from '@apollo/client';
import type { ApolloClient } from '@apollo/client';
import { graphQLErrorCode } from './units';

/** How many rows one page asks for when the caller does not choose (BROWSER §5). */
export const REPORT_DEFAULT_PAGE_SIZE = 50;

/** The largest page the API will answer; a bigger request is refused here, not at the edge. */
export const REPORT_MAX_PAGE_SIZE = 100;

/** Attempts one page gets before the load gives up on it. */
export const REPORT_PAGE_ATTEMPTS = 3;

/** First backoff between attempts; each later wait doubles. */
export const REPORT_RETRY_BASE_DELAY_MS = 250;

/** Why a load stopped short of a complete dataset. */
export type ReportLoadFailure =
  | 'invalid-limit'
  | 'no-cursor'
  | 'stalled-cursor'
  | 'empty-page'
  | 'out-of-scope'
  | 'duplicate-row'
  | 'aborted'
  | 'failed-page';

/** One page in the shape every Show & Sell connection answers. */
export interface ReportConnection<T> {
  items?: readonly T[] | null;
  pageInfo?: { endCursor?: string | null; hasNextPage?: boolean } | null;
}

/** Asks for one page of one connection; `cursor` is null for the first page. */
export type ReportPageFetcher<T> = (cursor: string | null, limit: number) => Promise<ReportConnection<T> | undefined>;

/** How far the walk has come, reported after each accepted page. */
export interface ReportProgress {
  pages: number;
  rows: number;
  /** The cursor the loader will ask for next, or null when the walk is over. */
  nextCursor: string | null;
}

/** The scope every row must answer for: the label the report was asked under. */
export interface ReportScopeRule<T> {
  expected: string;
  /** The scope a row names, or null when it names none — which is also a refusal. */
  actual: (row: T) => string | null;
}

export interface ReportRetryPolicy {
  attempts?: number;
  baseDelayMs?: number;
  isRetryable?: (error: unknown) => boolean;
}

/** Where a stopped load left off; feeding it back resumes instead of re-walking. */
export interface ReportResume<T> {
  cursor: string;
  pages: number;
  rows: T[];
}

export interface ReportLoaderOptions<T> {
  limit?: number;
  signal?: AbortSignal;
  scope?: ReportScopeRule<T>;
  /** Row identity for the duplicate check — the natural key of the fact row. */
  identity?: (row: T) => string;
  onProgress?: (progress: ReportProgress) => void;
  retry?: ReportRetryPolicy;
  /** Injectable so a test does not wait on wall-clock backoff. */
  sleep?: (ms: number, signal?: AbortSignal) => Promise<void>;
  resume?: ReportResume<T>;
}

/** A dataset the loader is willing to call complete. */
export interface ReportDataset<T> {
  rows: T[];
  pages: number;
  limit: number;
}

/** The load stopped, and says where it stopped. */
export class ReportLoadError<T = unknown> extends Error {
  readonly failure: ReportLoadFailure;
  readonly pages: number;
  readonly rows: T[];
  /** The page to ask for again — the cursor this walk was standing on. */
  readonly cursor: string | null;

  constructor(failure: ReportLoadFailure, message: string, walk: { pages: number; rows: T[]; cursor: string | null }) {
    super(message);
    this.name = 'ReportLoadError';
    this.failure = failure;
    this.pages = walk.pages;
    this.rows = walk.rows;
    this.cursor = walk.cursor;
  }

  /** The point a retry starts from, rows and all. */
  retryPoint(): ReportResume<T> {
    return { cursor: this.cursor ?? '', pages: this.pages, rows: this.rows };
  }
}

/** A GraphQL refusal the loader will not spend retries on. */
const NOT_RETRYABLE_CODES = new Set(['FORBIDDEN', 'UNAUTHORIZED', 'NOT_FOUND', 'INVALID_INPUT', 'VALIDATION_ERROR']);

/** True when another attempt at the same page could plausibly succeed. */
export function isRetryableReportError(error: unknown): boolean {
  const code = graphQLErrorCode(error);
  return code === undefined || !NOT_RETRYABLE_CODES.has(code);
}

/** The page size a load will use, or the fault that says it cannot. */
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

/** The walking state of one load: where it is, and what it has accepted so far. */
class Walk<T> {
  readonly limit: number;
  readonly options: ReportLoaderOptions<T>;
  rows: T[];
  pages: number;
  cursor: string | null;
  private readonly seen = new Set<string>();

  constructor(options: ReportLoaderOptions<T>, limit: number) {
    this.options = options;
    this.limit = limit;
    this.rows = [];
    this.pages = 0;
    this.cursor = null;
  }

  /**
   * Start from where a stopped load stopped, row identities included, so a
   * resume continues the walk instead of re-walking it and counting twice.
   */
  adoptResumed(): void {
    const resumed = this.options.resume;
    if (!resumed) return;
    this.rows = [...resumed.rows];
    this.pages = resumed.pages;
    this.cursor = resumed.cursor || null;
    const identity = this.options.identity;
    if (!identity) return;
    for (const row of this.rows) this.seen.add(identity(row));
  }

  fail(failure: ReportLoadFailure, message: string): never {
    throw new ReportLoadError<T>(failure, message, { pages: this.pages, rows: this.rows, cursor: this.cursor });
  }

  checkAbort(): void {
    if (this.options.signal?.aborted) this.fail('aborted', 'The report was cancelled.');
  }

  /** Every row of an accepted page, scope-checked and duplicate-checked on the way in. */
  accept(page: ReportConnection<T>): void {
    for (const row of page.items ?? []) this.acceptRow(row);
    this.pages += 1;
  }

  private acceptRow(row: T): void {
    this.checkScope(row);
    this.checkDuplicate(row);
    this.rows.push(row);
  }

  private checkScope(row: T): void {
    const scope = this.options.scope;
    if (!scope) return;
    const actual = scope.actual(row);
    if (actual !== scope.expected) this.fail('out-of-scope', `A row answered for ${actual ?? 'no scope'}, not ${scope.expected}.`);
  }

  private checkDuplicate(row: T): void {
    const identity = this.options.identity;
    if (!identity) return;
    const key = identity(row);
    if (this.seen.has(key)) this.fail('duplicate-row', 'A row appeared twice in this report.');
    this.seen.add(key);
  }

  /** True when this page closes the connection. */
  isEnd(page: ReportConnection<T>): boolean {
    const info = page.pageInfo;
    if (!info) this.fail('no-cursor', 'A page of this report named no pagination state.');
    if (!info.hasNextPage) {
      this.cursor = null;
      return true;
    }
    this.advance(info, page);
    return false;
  }

  private advance(info: NonNullable<ReportConnection<T>['pageInfo']>, page: ReportConnection<T>): void {
    const next = info.endCursor;
    if (!next) this.fail('no-cursor', 'This report says more rows exist but cannot say where they start.');
    if (next === this.cursor) this.fail('stalled-cursor', 'This report kept answering the same page.');
    if ((page.items ?? []).length === 0) this.fail('empty-page', 'A page of this report was empty while more rows remained.');
    this.cursor = next;
  }

  report(): void {
    this.options.onProgress?.({ pages: this.pages, rows: this.rows.length, nextCursor: this.cursor });
  }

  dataset(): ReportDataset<T> {
    return { rows: this.rows, pages: this.pages, limit: this.limit };
  }
}

/** Waits out a retry backoff, ending early when the walk is cancelled. */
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

function messageOf(error: unknown): string {
  return String((error as { message?: string } | undefined)?.message ?? error);
}

/** What one attempt at one page answered. */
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

function retryJudgement(options: ReportLoaderOptions<unknown>): { sleep: RetryPolicy['sleep']; isRetryable: RetryPolicy['isRetryable'] } {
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
    if (!page) return { ok: false, error: new Error('the read answered no connection page') };
    return { ok: true, page };
  } catch (error) {
    return { ok: false, error };
  }
}

/**
 * One page, retried while the failure looks transient.
 *
 * Replaying a cursor is safe: it is the same read of the same records, and the
 * rows already accepted are not asked for again. A refusal the server meant —
 * a scope it will not answer, input it rejected — is not retried at all.
 */
async function fetchPageWithRetry<T>(walk: Walk<T>, fetchPage: ReportPageFetcher<T>): Promise<ReportConnection<T>> {
  const policy = retryPolicyOf(walk.options as ReportLoaderOptions<unknown>);
  let lastError: unknown = 'no attempt was made';
  for (let round = 0; round < policy.attempts; round += 1) {
    walk.checkAbort();
    const attempt = await attemptPage(walk, fetchPage);
    if (attempt.ok) return attempt.page;
    lastError = attempt.error;
    if (!policy.isRetryable(lastError) || round + 1 >= policy.attempts) break;
    await policy.sleep(policy.baseDelayMs * 2 ** round, walk.options.signal);
  }
  return walk.fail('failed-page', `Loading this report failed: ${messageOf(lastError)}`);
}

/**
 * Walk one connection to its end and return the rows, or explain why it cannot.
 *
 * `fetchPage` is the only thing the loader knows about the read: it asks for a
 * cursor and a page size and gets one connection page back. Everything a report
 * needs to be trusted — every cursor followed, the page size capped, each row
 * checked against the scope the report was asked for, no row counted twice, and
 * progress named as it goes — is enforced here, once, for every read.
 */
export async function loadReportDataset<T>(
  fetchPage: ReportPageFetcher<T>,
  options: ReportLoaderOptions<T> = {},
): Promise<ReportDataset<T>> {
  const walk = new Walk<T>(options, resolveLimit(options.limit));
  walk.adoptResumed();
  for (;;) {
    walk.checkAbort();
    const page = await fetchPageWithRetry(walk, fetchPage);
    walk.accept(page);
    const done = walk.isEnd(page);
    walk.report();
    if (done) return walk.dataset();
  }
}

/** One connection read, in the shape `reportPageFetcher` needs. */
export interface ReportConnectionRead {
  client: ApolloClient;
  query: DocumentNode;
  /** The root field that answers the connection. */
  field: string;
  variables?: Record<string, unknown>;
}

/**
 * The page fetcher for one GraphQL connection.
 *
 * Every read is `network-only`: a report is a claim about the current records,
 * and a cached page from before someone else's change would make the totals
 * disagree with the audit trail that produced them.
 */
export function reportPageFetcher<T>(read: ReportConnectionRead): ReportPageFetcher<T> {
  return async (cursor, limit) => {
    const page = { limit, ...(cursor ? { cursor } : {}) };
    const { data, error } = await read.client.query<Record<string, ReportConnection<T> | undefined>>({
      query: read.query,
      variables: { ...(read.variables ?? {}), page },
      fetchPolicy: 'network-only',
    });
    if (error) throw error;
    return data ? data[read.field] : undefined;
  };
}
