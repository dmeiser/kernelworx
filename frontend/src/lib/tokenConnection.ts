import type { ApolloClient } from '@apollo/client';
import type { DocumentNode } from 'graphql';
import { claimNextCursor } from './paginationCursor';
import { abortContext, ReportLoadError, type ReportConnection, type ReportPageFetcher } from './reportLoader';

export interface TokenConnectionAnswer {
  rows: unknown[];
  nextToken: string | null;
}

export interface TokenConnectionRead {
  client: ApolloClient;
  query: DocumentNode;
  rootField: string;
  rowsField: string;
  variables?: Record<string, unknown>;
  signal?: AbortSignal;
}

export function tokenAnswerOf(
  data: Record<string, unknown> | undefined,
  read: Pick<TokenConnectionRead, 'rootField' | 'rowsField'>,
): TokenConnectionAnswer {
  const connection = data?.[read.rootField] as Record<string, unknown> | undefined;
  return { rows: rowsOf(connection, read), nextToken: tokenOf(connection as Record<string, unknown>, read.rootField) };
}

function rowsOf(
  connection: Record<string, unknown> | undefined,
  read: Pick<TokenConnectionRead, 'rootField' | 'rowsField'>,
): unknown[] {
  const rows = connection?.[read.rowsField];
  if (!Array.isArray(rows)) {
    throw new Error(`The ${read.rootField} read answered no ${read.rowsField} list.`);
  }
  return rows;
}

function tokenOf(connection: Record<string, unknown>, rootField: string): string | null {
  if (!('nextToken' in connection)) {
    throw new Error(`The ${rootField} read answered a page with no nextToken field.`);
  }
  const token = connection.nextToken;
  if (token === null) return null;
  if (typeof token !== 'string') {
    throw new Error(`The ${rootField} read answered nextToken as ${typeof token}.`);
  }
  return token;
}

function toConnection(answer: TokenConnectionAnswer): ReportConnection<unknown> {
  return {
    items: answer.rows,
    pageInfo: { endCursor: answer.nextToken, hasNextPage: answer.nextToken !== null },
  };
}

export class TokenPageLimitError extends Error {
  constructor(rootField: string) {
    super(`The ${rootField} read did not finish within the page limit.`);
    this.name = 'TokenPageLimitError';
  }
}

export interface TokenDrainOptions<T> {
  limit: number;
  initialPage?: TokenConnectionAnswer;
  maxPages?: number;
  includeInitialNullToken?: boolean;
  onPage?: (rows: readonly T[]) => void;
}

function tokenVariables(
  variables: Record<string, unknown> | undefined,
  cursor: string | null,
  limit: number,
  includeInitialNullToken: boolean,
): Record<string, unknown> {
  const tokenVariable = cursor === null && !includeInitialNullToken ? {} : { nextToken: cursor };
  return { ...(variables ?? {}), limit, ...tokenVariable };
}

async function askRaw(
  read: TokenConnectionRead,
  cursor: string | null,
  limit: number,
  includeInitialNullToken = false,
): Promise<Record<string, unknown> | undefined> {
  const { data, error } = await read.client.query<Record<string, unknown>>({
    query: read.query,
    variables: tokenVariables(read.variables, cursor, limit, includeInitialNullToken),
    fetchPolicy: 'no-cache',
    context: abortContext(read.signal),
  });
  if (error) throw error;
  return data;
}

async function ask(read: TokenConnectionRead, cursor: string | null, limit: number): Promise<TokenConnectionAnswer> {
  return tokenAnswerOf(await askRaw(read, cursor, limit), read);
}

function parseTokenAnswer<T>(
  data: Record<string, unknown> | undefined,
  read: TokenConnectionRead,
  pages: number,
  rows: T[],
  cursor: string | null,
): TokenConnectionAnswer {
  try {
    return tokenAnswerOf(data, read);
  } catch (error) {
    throw new ReportLoadError('malformed-page', error instanceof Error ? error.message : String(error), {
      pages,
      rows,
      cursor,
    });
  }
}

function cursorFailureError<T>(
  reason: 'no-cursor' | 'stalled-cursor',
  rootField: string,
  nextToken: string,
  walk: { pages: number; rows: T[]; cursor: string | null },
): ReportLoadError<T> {
  const message =
    reason === 'no-cursor'
      ? `The ${rootField} read answered an empty nextToken.`
      : `The ${rootField} read answered token ${nextToken} twice.`;
  return new ReportLoadError(reason, message, walk);
}

function advanceTokenCursor<T>(
  nextToken: string | null,
  currentCursor: string | null,
  seen: Set<string>,
  pages: number,
  read: TokenConnectionRead,
  rows: T[],
  maxPages: number | undefined,
): string | null {
  if (nextToken === null) return null;
  const result = claimNextCursor(nextToken, currentCursor, seen);
  if (!result.ok) {
    throw cursorFailureError(result.reason, read.rootField, nextToken, { pages, rows, cursor: currentCursor });
  }
  if (maxPages !== undefined && pages >= maxPages) {
    throw new TokenPageLimitError(read.rootField);
  }
  return result.cursor;
}

function checkNotAborted<T>(read: TokenConnectionRead, pages: number, rows: T[], cursor: string | null): void {
  if (read.signal?.aborted) {
    throw new ReportLoadError('aborted', `The ${read.rootField} read was cancelled.`, { pages, rows, cursor });
  }
}

function commitTokenRows<T>(
  pageRows: readonly T[],
  rows: T[],
  onPage: ((rows: readonly T[]) => void) | undefined,
): void {
  onPage?.(pageRows);
  rows.push(...pageRows);
}

async function fetchTokenStep<T>(
  read: TokenConnectionRead,
  options: TokenDrainOptions<T>,
  cursor: string | null,
  pages: number,
  rows: T[],
): Promise<TokenConnectionAnswer> {
  checkNotAborted(read, pages, rows, cursor);
  const data = await askRaw(read, cursor, options.limit, options.includeInitialNullToken);
  checkNotAborted(read, pages, rows, cursor);
  return parseTokenAnswer(data, read, pages, rows, cursor);
}

export async function drainTokenConnection<T>(
  read: TokenConnectionRead,
  options: TokenDrainOptions<T>,
): Promise<T[]> {
  const rows: T[] = [];
  const seen = new Set<string>();
  let pages = 0;
  let cursor: string | null = null;
  if (options.initialPage) {
    commitTokenRows(options.initialPage.rows as T[], rows, options.onPage);
    pages = 1;
    cursor = advanceTokenCursor(options.initialPage.nextToken, null, seen, pages, read, rows, options.maxPages);
    if (cursor === null) return rows;
  }
  for (;;) {
    const answer = await fetchTokenStep(read, options, cursor, pages, rows);
    commitTokenRows(answer.rows as T[], rows, options.onPage);
    pages += 1;
    cursor = advanceTokenCursor(answer.nextToken, cursor, seen, pages, read, rows, options.maxPages);
    if (cursor === null) return rows;
  }
}

function nextSkipCursor(
  rootField: string,
  current: string | null,
  nextToken: string,
  skipped: Set<string>,
): string {
  const next = claimNextCursor(nextToken, current, skipped);
  if (next.ok) return next.cursor;
  throw new Error(
    next.reason === 'no-cursor'
      ? `The ${rootField} read answered an empty nextToken.`
      : `The ${rootField} read answered token ${nextToken} twice.`,
  );
}

export function tokenConnectionFetcher<T>(read: TokenConnectionRead): ReportPageFetcher<T> {
  return async (cursor, limit) => {
    const skipped = new Set<string>(cursor === null ? [] : [cursor]);
    let current = cursor;
    let answer = await ask(read, current, limit);
    while (answer.rows.length === 0 && answer.nextToken !== null) {
      current = nextSkipCursor(read.rootField, current, answer.nextToken, skipped);
      answer = await ask(read, current, limit);
    }
    return toConnection(answer) as ReportConnection<T>;
  };
}
