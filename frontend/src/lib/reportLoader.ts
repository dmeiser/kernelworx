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
  | 'malformed-page'
  | 'out-of-scope'
  | 'duplicate-row'
  | 'aborted'
  | 'failed-page';

/** One page in the shape every Show & Sell connection answers. */
export interface ReportConnection<T> {
  items?: readonly T[] | null;
  pageInfo?: { endCursor?: string | null; hasNextPage?: boolean } | null;
}

/** One page the loader can read: a row list, and pagination that says something. */
type ReadablePage<T> = { items: readonly T[]; info: NonNullable<ReportConnection<T>['pageInfo']> };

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
  /**
   * Row identity for the duplicate check — the natural key of the fact row, and its
   * 0-based position in the walk. The position lets an identity distinguish two
   * pre-feature lines that share a product on one Order and carry no stable line id.
   */
  identity?: (row: T, position: number) => string;
  onProgress?: (progress: ReportProgress) => void;
  retry?: ReportRetryPolicy;
  /** Injectable so a test does not wait on wall-clock backoff. */
  sleep?: (ms: number, signal?: AbortSignal) => Promise<void>;
  resume?: ReportResume<T>;
}

/** A dataset the loader is willing to call complete — a walk that reached its end. */
export interface ReportDataset<T> {
  rows: T[];
  pages: number;
  limit: number;
  /** Only a finished walk can be handed back, so a dataset always claims completion; `true` is the marker a caller checks before reporting on it. */
  complete: true;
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
  /** Every cursor this walk has asked for, so a page that points back at one is refused. */
  private readonly askedCursors = new Set<string>();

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
    if (this.cursor) this.askedCursors.add(this.cursor);
    this.adoptIdentities(this.rows);
  }

  /** The identities the walk already served, so a resume cannot count one twice. */
  private adoptIdentities(rows: readonly T[]): void {
    const identity = this.options.identity;
    if (!identity) return;
    rows.forEach((row, position) => this.seen.add(identity(row, position)));
  }

  fail(failure: ReportLoadFailure, message: string): never {
    throw new ReportLoadError<T>(failure, message, { pages: this.pages, rows: this.rows, cursor: this.cursor });
  }

  checkAbort(): void {
    if (this.options.signal?.aborted) this.fail('aborted', 'The report was cancelled.');
  }

  /**
   * Validate one page in full, then keep it — rows, checkpoint, and cursor together,
   * or nothing from it at all.
   *
   * A malformed page that carries rows this walk already holds must not be allowed to
   * publish those rows as a completed dataset, and a page whose own cursor is rejected
   * must not be retried from that rejected cursor; staging every check before any of
   * them takes effect is what keeps both true. Returns whether the page closed the
   * connection.
   */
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

  private keepRows(staged: T[]): void {
    const identity = this.options.identity;
    if (identity) {
      staged.forEach((row, index) => this.seen.add(identity(row, this.rows.length + index)));
    }
    this.rows.push(...staged);
  }

  /** The rows of one page, every one checked, none of them kept yet. */
  private stageRows(items: readonly T[]): T[] {
    const staged: T[] = [];
    const offset = this.rows.length;
    items.forEach((row, index) => {
      this.checkScope(row);
      this.checkDuplicate(row, staged, offset + index);
      staged.push(row);
    });
    return staged;
  }

  private checkScope(row: T): void {
    const scope = this.options.scope;
    if (!scope) return;
    const actual = scope.actual(row);
    if (actual !== scope.expected)
      this.fail('out-of-scope', `A row answered for ${actual ?? 'no scope'}, not ${scope.expected}.`);
  }

  private checkDuplicate(row: T, staged: readonly T[], position: number): void {
    const identity = this.options.identity;
    if (!identity) return;
    const key = identity(row, position);
    const alreadyKept = this.seen.has(key);
    const alreadyStaged = staged.some((candidate, index) => identity(candidate, this.rows.length + index) === key);
    if (alreadyKept || alreadyStaged) this.fail('duplicate-row', 'A row appeared twice in this report.');
  }

  /**
   * The page's pagination state, when the page is a page at all.
   *
   * The SDL answers `items: [T!]!` and a `pageInfo` whose `hasNextPage` is a Boolean, so
   * a page with no row list, or a page that cannot say whether anything follows, is a
   * page the loader cannot publish from — an absent `hasNextPage` is not a false one.
   */
  private readablePage(page: ReportConnection<T>): ReadablePage<T> {
    const items = page?.items;
    if (!Array.isArray(items)) return this.fail('malformed-page', 'A page of this report answered no list of rows.');
    const info = page.pageInfo;
    if (!info || typeof info.hasNextPage !== 'boolean') {
      return this.fail('malformed-page', 'A page of this report did not say whether more rows follow.');
    }
    return { items, info };
  }

  /**
   * The cursor the next page must be asked for, or null when this page is the end.
   *
   * A cursor the walk has already asked for — the one it stands on, or any earlier one
   * it looped back to — is refused rather than followed: following it would re-answer
   * a page the caller already holds, and a prefix would be published twice.
   */
  private nextCursor(items: readonly T[], info: NonNullable<ReportConnection<T>['pageInfo']>): string | null {
    if (!info.hasNextPage) return null;
    if (items.length === 0) this.fail('empty-page', 'A page of this report was empty while more rows remained.');
    const next = this.usableCursor(info.endCursor);
    this.askedCursors.add(next);
    return next;
  }

  /** The cursor this page offers for the next one, or the fault that says it cannot. */
  private usableCursor(endCursor: string | null | undefined): string {
    if (!endCursor || typeof endCursor !== 'string') {
      this.fail('no-cursor', 'This report says more rows exist but cannot say where they start.');
    }
    if (endCursor === this.cursor || this.askedCursors.has(endCursor)) {
      this.fail('stalled-cursor', 'This report pointed a page back at one the walk already read.');
    }
    return endCursor;
  }

  report(): void {
    this.options.onProgress?.({ pages: this.pages, rows: this.rows.length, nextCursor: this.cursor });
  }

  dataset(): ReportDataset<T> {
    return { rows: this.rows, pages: this.pages, limit: this.limit, complete: true };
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
    walk.checkAbort();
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
    // Settling is not acceptance: a cancellation that landed while the request was in
    // flight still stops the walk, so the page that arrived after it is never kept.
    walk.checkAbort();
    if (walk.commit(page)) return walk.dataset();
  }
}

/** One connection read, in the shape `reportPageFetcher` needs. */
export interface ReportConnectionRead {
  client: ApolloClient;
  query: DocumentNode;
  /** The root field that answers the connection. */
  field: string;
  variables?: Record<string, unknown>;
  /** Carried as `context.fetchOptions.signal`, where Apollo's HttpLink reads it, so a cancel stops the HTTP request too. */
  signal?: AbortSignal;
}

/**
 * The page fetcher for one GraphQL connection.
 *
 * Every read is `no-cache`: a report is a claim about the current records, and a
 * cached page from before someone else's change would make the totals disagree with
 * the audit trail that produced them. It is `no-cache` rather than `network-only` for
 * the other half of the same rule — a `network-only` result is still written into the
 * shared store, so the rows one Scout's report walked would sit in the browser after
 * it, readable by whoever opens the next screen (§7.5.6).
 */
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

/**
 * The walk's cancellation, where HttpLink reads it.
 *
 * Apollo's `createHttpLink` passes `context.fetchOptions` into the fetch call; a
 * `context.signal` of its own is quietly ignored and the request runs to completion
 * after the operator cancelled it, finishing the walk the cancel meant to stop.
 */
export function abortContext(signal: AbortSignal | undefined): { fetchOptions: { signal: AbortSignal } } | undefined {
  return signal ? { fetchOptions: { signal } } : undefined;
}

/** How many of a report's independent follow-up reads run at once. */
export const REPORT_FOLLOWUP_CONCURRENCY = 4;

/**
 * The independent follow-up reads a report needs, a few at a time.
 *
 * A page's follow-ups — a pending picture per Scout Campaign, a fulfillment history per
 * obligation — do not depend on each other, and running them one after another makes the
 * report wait O(n) round trips and leaves a cancel queued behind all of them. Running
 * them all at once is its own problem: a Unit with hundreds of obligations would open
 * hundreds of requests. So the fan-out is bounded, and the results come back in the
 * order the items went in, because the assembler's row order is what the screen and the
 * file both print.
 */
/**
 * One follow-up read, with the failure notice.
 *
 * A refused follow-up ends the report, so the lanes still running stop taking work: the
 * reader is not waiting on, and did not ask for, reads whose answer cannot be used.
 */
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
  // A bound under one would silently answer with nothing: zero lanes means no worker
  // ever runs, and an empty result set looks exactly like a report with no rows.
  const concurrency = options.concurrency ?? REPORT_FOLLOWUP_CONCURRENCY;
  const lanes = items.length === 0 ? 0 : Math.max(1, Math.min(concurrency, items.length));
  await Promise.all(Array.from({ length: lanes }, () => runner()));
  return results.flat();
}
