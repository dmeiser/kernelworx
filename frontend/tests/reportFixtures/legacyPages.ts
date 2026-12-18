/**
 * Scripted legacy pages for the §8.1 tests.
 *
 * A legacy connection answers rows plus an opaque `nextToken`, so the fake is a
 * list of pages plus tokens that walk them in order. `asked` records every cursor
 * the code under test requested, which is how a test proves the last page was
 * actually asked for instead of trusting that it was.
 */

import type { ReportPageFetcher } from '../../src/lib/reportLoader';

/** One scripted connection: the fetcher, and what it was asked for. */
export interface ScriptedConnection<T> {
  fetch: ReportPageFetcher<T>;
  asked: (string | null)[];
}

/**
 * Pages answered in order: page *n* for cursor `token-n`, the first page for no
 * cursor, and no token on the last page.
 */
export function scriptedPages<T>(pages: readonly (readonly T[])[]): ScriptedConnection<T> {
  const asked: (string | null)[] = [];
  const fetch: ReportPageFetcher<T> = async (cursor) => {
    asked.push(cursor);
    const index = cursor === null ? 0 : Number.parseInt(cursor.replace('token-', ''), 10);
    const page = pages[index] ?? [];
    return {
      items: page,
      pageInfo: { endCursor: `token-${index + 1}`, hasNextPage: index + 1 < pages.length },
    };
  };
  return { fetch, asked };
}

/** A connection that fails when asked, with an error carrying a GraphQL-like code. */
export function failingConnection<T>(code: string): ScriptedConnection<T> {
  const asked: (string | null)[] = [];
  const fetch: ReportPageFetcher<T> = async (cursor) => {
    asked.push(cursor);
    throw Object.assign(new Error(`${code}: this read is refused`), { extensions: { code } });
  };
  return { fetch, asked };
}

/** Chunk a list into pages of a fixed size, which is how the fixture stores its rows. */
export function pagesOf<T>(rows: readonly T[], pageSize: number): T[][] {
  const pages: T[][] = [];
  for (let start = 0; start < rows.length; start += pageSize) pages.push([...rows.slice(start, start + pageSize)]);
  return pages.length > 0 ? pages : [[]];
}
