
import type { ReportPageFetcher } from '../../src/lib/reportLoader';

export interface ScriptedConnection<T> {
  fetch: ReportPageFetcher<T>;
  asked: (string | null)[];
}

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

function requireIssued(cursor: string | null, issued: ReadonlySet<string>): void {
  if (cursor !== null && !issued.has(cursor)) {
    throw new Error(`scripted pages: ${cursor} was never handed out to this walk`);
  }
}

export function failingConnection<T>(code: string): ScriptedConnection<T> {
  const asked: (string | null)[] = [];
  const fetch: ReportPageFetcher<T> = async (cursor) => {
    asked.push(cursor);
    throw Object.assign(new Error(`${code}: this read is refused`), { extensions: { code } });
  };
  return { fetch, asked };
}

export function pagesOf<T>(rows: readonly T[], pageSize: number): T[][] {
  if (!Number.isInteger(pageSize) || pageSize < 1) {
    throw new RangeError(`pagesOf: pageSize must be a positive integer, got ${String(pageSize)}`);
  }
  const pages: T[][] = [];
  for (let start = 0; start < rows.length; start += pageSize) pages.push([...rows.slice(start, start + pageSize)]);
  return pages.length > 0 ? pages : [[]];
}
