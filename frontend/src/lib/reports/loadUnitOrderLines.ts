/**
 * Paginates a unit campaign's order-line query to completion.
 *
 * The unit's order query (`unitScoutCampaignOrders`-style) returns one page
 * of order lines plus a `nextToken`; this loader walks every page until the
 * token is null/empty and returns the full flat list. It fails loudly —
 * abort, cyclic token, malformed page, exceeded `maxPages`, or a rejected
 * fetch — instead of ever silently truncating the list, because a truncated
 * order-line set would understate every seller report built from it.
 *
 * Money on the lines is integer cents; this module only moves rows around.
 */

import type { UnitCampaignOrderLineInput } from './types';

/** One page of the order-line query: its lines plus the token for the next page. */
export interface UnitOrderPageInput {
  items: UnitCampaignOrderLineInput[];
  nextToken?: string | null;
}

/**
 * Fetches one page of order lines. The loader passes the unit campaign id
 * and the token to continue from (`null` for the first page).
 */
export type UnitOrderPageFetcher = (unitCampaignId: string, nextToken: string | null) => Promise<UnitOrderPageInput>;

/** Tuning knobs for {@link loadAllUnitOrderLines}. */
export interface LoadUnitOrderLinesOptions {
  /** Cancels the walk between pages; an aborted walk throws an `AbortError`. */
  signal?: AbortSignal;
  /** Called after each page with the cumulative pages/lines loaded so far. */
  onProgress?: (progress: { pagesLoaded: number; linesLoaded: number }) => void;
  /** Hard cap on pages loaded; exceeding it throws instead of truncating. */
  maxPages?: number;
}

/** The walk's mutable bookkeeping: loaded lines, page count, and seen tokens. */
interface LoadState {
  lines: UnitCampaignOrderLineInput[];
  pagesLoaded: number;
  seenTokens: Set<string>;
}

function abortError(): Error {
  const error = new Error('Unit order-line pagination was aborted');
  error.name = 'AbortError';
  return error;
}

function malformedError(detail: string): Error {
  return new Error(`Malformed unit order page response: ${detail}`);
}

/** A page (or one of its lines) must be a plain object, not null/primitive/array. */
function requireObject(value: unknown, what: string): void {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) {
    throw malformedError(`${what} must be an object`);
  }
}

/** The page's `items` must be an array. */
function requireArray(value: unknown, what: string): void {
  if (!Array.isArray(value)) {
    throw malformedError(`${what} must be an array`);
  }
}

/** `nextToken`, when present, must be a string (null/undefined mean "no more pages"). */
function assertTokenShape(page: UnitOrderPageInput): void {
  if (page.nextToken !== undefined && page.nextToken !== null && typeof page.nextToken !== 'string') {
    throw malformedError('nextToken must be a string');
  }
}

/** Validates one page response end to end; throws a loud error on any defect. */
function assertWellFormedPage(page: UnitOrderPageInput): void {
  requireObject(page, 'page');
  requireArray(page.items, 'items');
  for (const item of page.items) {
    requireObject(item, 'order line');
  }
  assertTokenShape(page);
}

/** Reports cumulative progress after a page, when the caller asked for it. */
function reportProgress(options: LoadUnitOrderLinesOptions, state: LoadState): void {
  if (options.onProgress !== undefined) {
    options.onProgress({ pagesLoaded: state.pagesLoaded, linesLoaded: state.lines.length });
  }
}

/** Refuses to load past `maxPages`; a capped walk must throw, not truncate. */
function assertPageBudget(options: LoadUnitOrderLinesOptions, pagesLoaded: number): void {
  if (options.maxPages !== undefined && pagesLoaded >= options.maxPages) {
    throw new Error(`Unit order-line pagination exceeded maxPages (${options.maxPages})`);
  }
}

/** A token already seen means the walk is looping; throw instead of spinning. */
function assertNoCycle(seenTokens: Set<string>, token: string): void {
  if (seenTokens.has(token)) {
    throw new Error(`Cyclic unit order pagination: nextToken "${token}" was already seen`);
  }
}

/** An aborted signal stops the walk around each fetch; throw an AbortError. */
function assertNotAborted(options: LoadUnitOrderLinesOptions): void {
  if (options.signal?.aborted === true) {
    throw abortError();
  }
}

/**
 * Loads one page and, when it carries a continuation token, recurses into
 * the next page. Aborts, budget, cycles, and malformed pages all throw.
 */
async function walkPage(
  fetchPage: UnitOrderPageFetcher,
  unitCampaignId: string,
  token: string | null,
  state: LoadState,
  options: LoadUnitOrderLinesOptions,
): Promise<void> {
  assertNotAborted(options);
  assertPageBudget(options, state.pagesLoaded);
  const page = await fetchPage(unitCampaignId, token);
  assertNotAborted(options);
  assertWellFormedPage(page);
  state.lines.push(...page.items);
  state.pagesLoaded += 1;
  reportProgress(options, state);
  const nextToken = page.nextToken ?? null;
  if (nextToken === null || nextToken === '') {
    return;
  }
  assertNoCycle(state.seenTokens, nextToken);
  state.seenTokens.add(nextToken);
  await walkPage(fetchPage, unitCampaignId, nextToken, state, options);
}

/**
 * Walks every page of the unit campaign's order lines and returns the full
 * flat list. Throws loudly on abort, a cyclic/duplicate `nextToken`, a
 * malformed page, an exceeded `maxPages`, or any failed fetch — never
 * silently truncates.
 */
export async function loadAllUnitOrderLines(
  fetchPage: UnitOrderPageFetcher,
  unitCampaignId: string,
  options: LoadUnitOrderLinesOptions = {},
): Promise<UnitCampaignOrderLineInput[]> {
  const state: LoadState = { lines: [], pagesLoaded: 0, seenTokens: new Set() };
  await walkPage(fetchPage, unitCampaignId, null, state, options);
  return state.lines;
}
