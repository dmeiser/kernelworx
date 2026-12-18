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
 *
 * A cursor this fake never handed out is refused rather than answered. An
 * unissued cursor parsed as `NaN` would answer an empty terminal page, and the
 * walker would certify that as a complete dataset — so a load that asked for the
 * wrong page, or the same page twice, would pass. Refusing it is what makes the
 * `asked` list worth reading.
 */
export function scriptedPages<T>(pages: readonly (readonly T[])[]): ScriptedConnection<T> {
  const asked: (string | null)[] = [];
  const issued = new Set<string>();
  const fetch: ReportPageFetcher<T> = async (cursor) => {
    asked.push(cursor);
    requireIssued(cursor, issued);
    const index = cursor === null ? 0 : Number.parseInt(cursor.replace('token-', ''), 10);
    const endCursor = `token-${index + 1}`;
    const hasNextPage = index + 1 < pages.length;
    if (hasNextPage) issued.add(endCursor);
    return { items: pages[index] ?? [], pageInfo: { endCursor, hasNextPage } };
  };
  return { fetch, asked };
}

/** A cursor this fake never handed out is a wrong page, and answering it is a false pass. */
function requireIssued(cursor: string | null, issued: ReadonlySet<string>): void {
  if (cursor !== null && !issued.has(cursor)) {
    throw new Error(`scripted pages: ${cursor} was never handed out to this walk`);
  }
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
  if (!Number.isInteger(pageSize) || pageSize < 1) {
    throw new RangeError(`pagesOf: pageSize must be a positive integer, got ${String(pageSize)}`);
  }
  const pages: T[][] = [];
  for (let start = 0; start < rows.length; start += pageSize) pages.push([...rows.slice(start, start + pageSize)]);
  return pages.length > 0 ? pages : [[]];
}
