import { ApolloClient, InMemoryCache, createHttpLink } from '@apollo/client';
import { parse } from 'graphql';
import { describe, it, expect, vi } from 'vitest';
import {
  REPORT_DEFAULT_PAGE_SIZE,
  REPORT_MAX_PAGE_SIZE,
  REPORT_RETRY_BASE_DELAY_MS,
  ReportLoadError,
  isRetryableReportError,
  loadReportDataset,
  mapBounded,
  reportPageFetcher,
  REPORT_FOLLOWUP_CONCURRENCY,
  type ReportConnection,
  type ReportPageFetcher,
} from './reportLoader';

interface Row {
  orderId: string;
  lineItemId: string;
  scope: string | null;
}

function row(order: number, line: number, scope: string | null = 'uc-1'): Row {
  return { orderId: `order-${order}`, lineItemId: `line-${order}-${line}`, scope };
}

function scripted<T>(pages: T[][]): { fetch: ReportPageFetcher<T>; asked: (string | null)[] } {
  const asked: (string | null)[] = [];
  const fetch: ReportPageFetcher<T> = async (cursor) => {
    asked.push(cursor);
    const parsed = Number.parseInt(String(cursor ?? '').replace('cursor-', ''), 10);
    const index = Number.isNaN(parsed) ? 0 : parsed;
    return {
      items: pages[index] ?? [],
      pageInfo: { endCursor: `cursor-${index + 1}`, hasNextPage: index + 1 < pages.length },
    };
  };
  return { fetch, asked };
}

function shaped<T>(pages: { items: T[]; pageInfo: ReportConnection<T>['pageInfo'] }[]): {
  fetch: ReportPageFetcher<T>;
  asked: (string | null)[];
} {
  const asked: (string | null)[] = [];
  const fetch: ReportPageFetcher<T> = async (cursor) => {
    asked.push(cursor);
    const page = pages[asked.length - 1];
    return { items: page.items, pageInfo: page.pageInfo };
  };
  return { fetch, asked };
}

const identity = (r: Row) => `${r.orderId}|${r.lineItemId}`;
const scopeRule = { expected: 'uc-1', actual: (r: Row) => r.scope };

async function failureOf<T = unknown>(run: () => Promise<unknown>): Promise<ReportLoadError<T>> {
  try {
    await run();
  } catch (error) {
    if (error instanceof ReportLoadError) return error as ReportLoadError<T>;
    throw error;
  }
  throw new Error('the load was expected to stop, and it did not');
}

describe('loadReportDataset follows the whole connection', () => {
  it('walks every cursor and keeps the rows in the server order', async () => {
    const pages = [[row(1, 1), row(1, 2)], [row(2, 1)], [row(3, 1), row(3, 2)]];
    const { fetch, asked } = scripted(pages);

    const dataset = await loadReportDataset(fetch, { identity, scope: scopeRule });

    expect(dataset.rows.map((r) => r.lineItemId)).toEqual(pages.flat().map((r) => r.lineItemId));
    expect(dataset.pages).toBe(3);
    expect(asked).toEqual([null, 'cursor-1', 'cursor-2']);
  });

  it('asks for the maximum page of 100 by default when the caller does not choose', async () => {
    const limits: number[] = [];
    const fetch: ReportPageFetcher<Row> = async (_cursor, limit) => {
      limits.push(limit);
      return { items: [], pageInfo: { endCursor: null, hasNextPage: false } };
    };

    const dataset = await loadReportDataset(fetch);

    expect(dataset.limit).toBe(REPORT_DEFAULT_PAGE_SIZE);
    expect(limits).toEqual([100]);
  });

  it('honours any page size up to the API maximum', async () => {
    const limits: number[] = [];
    const fetch: ReportPageFetcher<Row> = async (_cursor, limit) => {
      limits.push(limit);
      return { items: [], pageInfo: { endCursor: null, hasNextPage: false } };
    };

    await loadReportDataset(fetch, { limit: REPORT_MAX_PAGE_SIZE });

    expect(limits).toEqual([REPORT_MAX_PAGE_SIZE]);
  });

  it('refuses a page size the API will not answer', async () => {
    for (const limit of [0, -1, REPORT_MAX_PAGE_SIZE + 1, 2.5, Number.NaN]) {
      const failure = await failureOf(() => loadReportDataset(scripted([[row(1, 1)]]).fetch, { limit }));
      expect(failure.failure).toBe('invalid-limit');
    }
  });

  it('reports progress after every accepted page, naming the cursor it will ask for next', async () => {
    const { fetch } = scripted([[row(1, 1), row(1, 2)], [row(2, 1)]]);
    const seen: { pages: number; rows: number; nextCursor: string | null }[] = [];

    await loadReportDataset(fetch, { onProgress: (p) => seen.push(p) });

    expect(seen).toEqual([
      { pages: 1, rows: 2, nextCursor: 'cursor-1' },
      { pages: 2, rows: 3, nextCursor: null },
    ]);
  });

  it('accepts a connection that answers one empty page as an empty dataset', async () => {
    const dataset = await loadReportDataset(scripted<Row>([[]]).fetch);

    expect(dataset).toEqual({ rows: [], pages: 1, limit: REPORT_DEFAULT_PAGE_SIZE, complete: true });
  });

  it('refuses a page that answers no row list, rather than reading it as none', async () => {
    const failure = await failureOf(() =>
      loadReportDataset(async () => ({ pageInfo: { endCursor: null, hasNextPage: false } }) as never),
    );

    expect(failure.failure).toBe('malformed-page');
  });

  it('reports plain reload errors without cursor-walk jargon for every walk failure', async () => {
    const firstPage = { items: [row(1, 1)], pageInfo: { endCursor: 'cursor-1', hasNextPage: true } };
    const failures = await Promise.all([
      failureOf(() => loadReportDataset(async () => ({ pageInfo: { endCursor: null, hasNextPage: false } }) as never)),
      failureOf(() => loadReportDataset(async () => ({ items: [row(1, 1)], pageInfo: { endCursor: null } }) as never)),
      failureOf(() => loadReportDataset(async () => ({ items: [], pageInfo: { endCursor: 'c1', hasNextPage: true } }))),
      failureOf(() =>
        loadReportDataset(async () => ({ items: [row(1, 1)], pageInfo: { endCursor: null, hasNextPage: true } })),
      ),
      failureOf(() =>
        loadReportDataset(async (cursor) =>
          cursor === null ? firstPage : { items: [row(2, 1)], pageInfo: { endCursor: 'cursor-1', hasNextPage: true } },
        ),
      ),
      failureOf(() => loadReportDataset(async () => undefined, { retry: { attempts: 1 } })),
    ]);

    expect(failures.map((failure) => failure.failure)).toEqual([
      'malformed-page',
      'malformed-page',
      'empty-page',
      'no-cursor',
      'stalled-cursor',
      'failed-page',
    ]);
    for (const failure of failures) {
      expect(failure.message).toMatch(/reload/i);
      expect(failure.message).not.toMatch(/walk|answered|pointed|more rows follow|where they start|connection page/i);
    }
  });

  it('refuses a page that cannot say whether more rows follow', async () => {
    const terminal = { items: [row(1, 1)], pageInfo: { endCursor: null } } as never;
    const failure = await failureOf(() => loadReportDataset<Row>(async () => terminal));

    expect(failure.failure).toBe('malformed-page');
  });

  it('refuses a malformed second page that repeats the first page, instead of publishing it as whole', async () => {
    const first: ReportConnection<Row> = {
      items: [row(1, 1)],
      pageInfo: { endCursor: 'cursor-1', hasNextPage: true },
    };
    const broken = { items: first.items, pageInfo: { endCursor: null } } as never;
    const pages: ReportConnection<Row>[] = [first, broken];
    let asked = 0;

    const failure = await failureOf(() =>
      loadReportDataset<Row>(
        async () => {
          const page = pages[asked];
          asked += 1;
          return page;
        },
        { identity },
      ),
    );

    expect(failure.failure).toBe('malformed-page');
    expect(failure.rows).toHaveLength(1);
    expect(failure.pages).toBe(1);
  });

  it('refuses a cursor that points the walk back at a page it already read', async () => {
    const pages: ReportConnection<Row>[] = [
      { items: [row(1, 1)], pageInfo: { endCursor: 'cursor-1', hasNextPage: true } },
      { items: [row(2, 1)], pageInfo: { endCursor: 'cursor-1', hasNextPage: true } },
    ];
    let asked = 0;

    const failure = await failureOf(() =>
      loadReportDataset<Row>(async (cursor) => {
        const page = pages[cursor === null ? 0 : asked];
        asked += 1;
        return page;
      }),
    );

    expect(failure.failure).toBe('stalled-cursor');
  });

  it('resumes from the last accepted page when a rejected page named bad metadata', async () => {
    const good: ReportConnection<Row> = { items: [row(1, 1)], pageInfo: { endCursor: 'cursor-1', hasNextPage: true } };
    const bad = { items: [row(2, 1)], pageInfo: { endCursor: 'cursor-2' } } as never;
    const stopped = await failureOf<Row>(() =>
      loadReportDataset<Row>(async (cursor) => (cursor === null ? good : bad), { identity, retry: { attempts: 1 } }),
    );

    expect(stopped.failure).toBe('malformed-page');
    expect(stopped.cursor).toBe('cursor-1');

    const second = scripted([[row(1, 1)], [row(2, 1)]]);
    const dataset = await loadReportDataset(second.fetch, { identity, resume: stopped.retryPoint() });

    expect(dataset.rows.map((r) => r.lineItemId)).toEqual(['line-1-1', 'line-2-1']);
    expect(second.asked).toEqual(['cursor-1']);
  });
});

describe('loadReportDataset refuses a truncated walk', () => {
  it('stops when a page claims more rows but names no cursor', async () => {
    const { fetch } = shaped<Row>([{ items: [row(1, 1)], pageInfo: { endCursor: null, hasNextPage: true } }]);

    const failure = await failureOf(() => loadReportDataset(fetch));

    expect(failure.failure).toBe('no-cursor');
    expect(failure.pages).toBe(0);
    expect(failure.rows).toHaveLength(0);
    expect(failure.cursor).toBeNull();
    expect(failure.retryPoint().cursor).toBe('');
  });

  it('stops when a page claims more rows with an empty continuation cursor', async () => {
    const { fetch } = shaped<Row>([{ items: [row(1, 1)], pageInfo: { endCursor: '', hasNextPage: true } }]);

    const failure = await failureOf(() => loadReportDataset(fetch));

    expect(failure.failure).toBe('no-cursor');
    expect(failure.pages).toBe(0);
  });

  it('stops when a multi-step cursor cycle points back at an earlier page', async () => {
    const { fetch } = shaped<Row>([
      { items: [row(1, 1)], pageInfo: { endCursor: 'cursor-1', hasNextPage: true } },
      { items: [row(2, 1)], pageInfo: { endCursor: 'cursor-2', hasNextPage: true } },
      { items: [row(3, 1)], pageInfo: { endCursor: 'cursor-1', hasNextPage: true } },
    ]);

    const failure = await failureOf(() => loadReportDataset(fetch));

    expect(failure.failure).toBe('stalled-cursor');
    expect(failure.cursor).toBe('cursor-2');
  });

  it('stops when the cursor does not move, so one page cannot repeat forever', async () => {
    const { fetch } = shaped<Row>([
      { items: [row(1, 1)], pageInfo: { endCursor: 'same', hasNextPage: true } },
      { items: [row(2, 1)], pageInfo: { endCursor: 'same', hasNextPage: true } },
    ]);

    const failure = await failureOf(() => loadReportDataset(fetch, { resume: undefined }));

    expect(failure.failure).toBe('stalled-cursor');
    expect(failure.cursor).toBe('same');
  });

  it('stops when a page is empty while the connection still has rows', async () => {
    const { fetch } = shaped<Row>([
      { items: [], pageInfo: { endCursor: 'c2', hasNextPage: true } },
      { items: [row(1, 1)], pageInfo: { endCursor: null, hasNextPage: false } },
    ]);

    const failure = await failureOf(() => loadReportDataset(fetch));

    expect(failure.failure).toBe('empty-page');
  });

  it('stops when a page names no pagination state at all', async () => {
    const { fetch } = shaped<Row>([{ items: [row(1, 1)], pageInfo: null }]);

    const failure = await failureOf(() => loadReportDataset(fetch));

    expect(failure.failure).toBe('malformed-page');
  });

  it('stops when a page comes back as nothing', async () => {
    const failure = await failureOf(() => loadReportDataset(async () => undefined));

    expect(failure.failure).toBe('failed-page');
  });
});

describe('loadReportDataset keeps one scope and one copy of each row', () => {
  it('stops on a row outside the scope the report was asked for', async () => {
    const { fetch } = scripted([[row(1, 1), row(2, 1, 'uc-2')]]);

    const failure = await failureOf(() => loadReportDataset(fetch, { scope: scopeRule, identity }));

    expect(failure.failure).toBe('out-of-scope');
  });

  it('stops on a row that names no scope, which is the same exposure', async () => {
    const { fetch } = scripted([[row(1, 1, null)]]);

    const failure = await failureOf(() => loadReportDataset(fetch, { scope: scopeRule }));

    expect(failure.failure).toBe('out-of-scope');
  });

  it('stops when the same row answers twice, after a rejoin or a replayed cursor', async () => {
    const { fetch } = scripted([[row(1, 1)], [row(1, 1)]]);

    const failure = await failureOf(() => loadReportDataset(fetch, { identity }));

    expect(failure.failure).toBe('duplicate-row');
  });

  it('stops when the same row answers twice within a single page', async () => {
    const { fetch } = scripted([[row(1, 1), row(1, 2), row(1, 1)]]);

    const failure = await failureOf(() => loadReportDataset(fetch, { identity }));

    expect(failure.failure).toBe('duplicate-row');
    expect(failure.rows).toHaveLength(0);
    expect(failure.pages).toBe(0);
  });

  it('computes each row identity once per page instead of scanning staged rows again', async () => {
    const pageSize = REPORT_MAX_PAGE_SIZE;
    const items = Array.from({ length: pageSize }, (_unused, index) => row(1, index + 1));
    const { fetch } = scripted([items]);
    const countedIdentity = vi.fn(identity);

    const dataset = await loadReportDataset(fetch, { identity: countedIdentity, limit: pageSize });

    expect(dataset.rows).toHaveLength(pageSize);
    expect(countedIdentity).toHaveBeenCalledTimes(pageSize);
  });

  it('does not retain staged keys from a page rejected after staging', async () => {
    const firstPage: ReportConnection<Row> = {
      items: [row(1, 1)],
      pageInfo: { endCursor: 'cursor-1', hasNextPage: true },
    };
    const rejectedPage: ReportConnection<Row> = {
      items: [row(2, 1)],
      pageInfo: { endCursor: null, hasNextPage: true },
    };
    const stopped = await failureOf<Row>(() =>
      loadReportDataset<Row>(async (cursor) => (cursor === null ? firstPage : rejectedPage), {
        identity,
        retry: { attempts: 1 },
      }),
    );

    expect(stopped.failure).toBe('no-cursor');
    expect(stopped.rows.map((r) => r.lineItemId)).toEqual(['line-1-1']);

    const retry = scripted([[row(1, 1)], [row(2, 1)]]);
    const dataset = await loadReportDataset(retry.fetch, { identity, resume: stopped.retryPoint() });

    expect(dataset.rows.map((r) => r.lineItemId)).toEqual(['line-1-1', 'line-2-1']);
  });

  it('keeps two lines of one Order as two rows', async () => {
    const { fetch } = scripted([[row(1, 1), row(1, 2)]]);

    const dataset = await loadReportDataset(fetch, { identity });

    expect(dataset.rows).toHaveLength(2);
  });

  it('uses the walk position to tell two identity-less lines of one product apart, across pages and resume', async () => {
    const legacy = [
      { orderId: 'order-1', lineItemId: '', scope: 'uc-1' },
      { orderId: 'order-1', lineItemId: '', scope: 'uc-1' },
      { orderId: 'order-1', lineItemId: '', scope: 'uc-1' },
    ];
    const positionIdentity = (r: Row, position: number) =>
      r.lineItemId ? `${r.orderId}|${r.lineItemId}` : `${r.orderId}|legacy:${position}`;
    const { fetch, asked } = scripted([[legacy[0], legacy[1]], [legacy[2]]]);

    const dataset = await loadReportDataset(fetch, { identity: positionIdentity });
    expect(dataset.rows).toHaveLength(3);
    expect(asked).toEqual([null, 'cursor-1']);

    const second = scripted([[legacy[0], legacy[1]], [legacy[2]]]);
    const resumed = await loadReportDataset(second.fetch, {
      identity: positionIdentity,
      resume: { cursor: 'cursor-1', pages: 1, rows: legacy.slice(0, 2) },
    });
    expect(resumed.rows).toHaveLength(3);
    expect(second.asked).toEqual(['cursor-1']);
  });
});

describe('loadReportDataset survives a transient page and stops on a refusal', () => {
  it('retries one failed page and finishes, waiting between attempts', async () => {
    let calls = 0;
    const sleeps: number[] = [];
    const fetch: ReportPageFetcher<Row> = async (cursor) => {
      calls += 1;
      if (calls === 2) throw new Error('network reset');
      return {
        items: [row(calls, 1)],
        pageInfo: { endCursor: cursor === null ? 'c1' : null, hasNextPage: cursor === null },
      };
    };

    const dataset = await loadReportDataset(fetch, { sleep: async (ms) => void sleeps.push(ms) });

    expect(dataset.rows).toHaveLength(2);
    expect(sleeps).toEqual([REPORT_RETRY_BASE_DELAY_MS]);
  });

  it('gives up on a page after its attempts and says which page failed', async () => {
    let calls = 0;
    const fetch: ReportPageFetcher<Row> = async (cursor) => {
      if (cursor === null) return { items: [row(1, 1)], pageInfo: { endCursor: 'c1', hasNextPage: true } };
      calls += 1;
      throw new Error('gateway timeout');
    };

    const failure = await failureOf(() => loadReportDataset(fetch, { sleep: async () => undefined }));

    expect(failure.failure).toBe('failed-page');
    expect(calls).toBe(3);
    expect(failure.cursor).toBe('c1');
    expect(failure.rows).toHaveLength(1);
  });

  it('does not spend retries on a page the server refused', async () => {
    const forbidden = Object.assign(new Error('not allowed'), {
      graphQLErrors: [{ message: 'not allowed', extensions: { code: 'FORBIDDEN' } }],
    });
    expect(isRetryableReportError(forbidden)).toBe(false);
    expect(isRetryableReportError(new Error('network reset'))).toBe(true);

    let calls = 0;
    const fetch: ReportPageFetcher<Row> = async () => {
      calls += 1;
      throw forbidden;
    };

    const failure = await failureOf(() => loadReportDataset(fetch));

    expect(failure.failure).toBe('failed-page');
    expect(calls).toBe(1);
  });

  it('says what failed even when the failure carries no message', async () => {
    const failure = await failureOf(() =>
      loadReportDataset(
        async () => {
          throw 'connection closed';
        },
        { retry: { attempts: 1 } },
      ),
    );

    expect(failure.failure).toBe('failed-page');
    expect(failure.message).toBe('Could not load the report. Please reload and try again.');
    expect(failure.message).not.toContain('connection closed');
    expect(failure.cause).toBe('connection closed');
  });

  it('extracts the nested Apollo v4 GraphQL message instead of the wrapper or object tag', async () => {
    const withoutTopLevel = await failureOf(() =>
      loadReportDataset(
        async () => {
          throw {
            errors: [{ message: 'Catalog read rejected', extensions: { code: 'FORBIDDEN' } }],
          };
        },
        { retry: { attempts: 1 } },
      ),
    );

    expect(withoutTopLevel.failure).toBe('failed-page');
    expect(withoutTopLevel.message).toBe('Could not load the report. Please reload and try again.');
    expect(withoutTopLevel.message).not.toContain('Catalog read rejected');
    expect(withoutTopLevel.cause).toEqual({
      errors: [{ message: 'Catalog read rejected', extensions: { code: 'FORBIDDEN' } }],
    });

    const withDifferentWrapper = await failureOf(() =>
      loadReportDataset(
        async () => {
          throw {
            message: 'Response not successful',
            errors: [{ message: 'Rate limited upstream', extensions: { code: 'INTERNAL_ERROR' } }],
          };
        },
        { retry: { attempts: 1 } },
      ),
    );

    expect(withDifferentWrapper.failure).toBe('failed-page');
    expect(withDifferentWrapper.message).toBe('Could not load the report. Please reload and try again.');
    expect(withDifferentWrapper.message).not.toContain('Rate limited upstream');
    expect(withDifferentWrapper.cause).toEqual({
      message: 'Response not successful',
      errors: [{ message: 'Rate limited upstream', extensions: { code: 'INTERNAL_ERROR' } }],
    });
  });

  it('honours a retry policy that allows more attempts', async () => {
    let calls = 0;
    const fetch: ReportPageFetcher<Row> = async () => {
      calls += 1;
      if (calls < 5) throw new Error('still down');
      return { items: [row(1, 1)], pageInfo: { endCursor: null, hasNextPage: false } };
    };

    const dataset = await loadReportDataset(fetch, { retry: { attempts: 5 }, sleep: async () => undefined });

    expect(dataset.rows).toHaveLength(1);
    expect(calls).toBe(5);
  });
});

describe('loadReportDataset cancels and resumes', () => {
  it('stops between pages when the walk is cancelled, and says where it stopped', async () => {
    const controller = new AbortController();
    const { fetch } = scripted([[row(1, 1)], [row(2, 1)], [row(3, 1)]]);

    const failure = await failureOf<Row>(() =>
      loadReportDataset<Row>(fetch, {
        signal: controller.signal,
        identity,
        onProgress: () => controller.abort(),
      }),
    );

    expect(failure.failure).toBe('aborted');
    expect(failure.cursor).toBe('cursor-1');
    expect(failure.rows.map((r) => r.lineItemId)).toEqual(['line-1-1']);
  });

  it('finishes from the retry point without re-reading or duplicating the accepted rows', async () => {
    const pages = [[row(1, 1)], [row(2, 1)], [row(3, 1)]];
    const first = scripted(pages);
    const stopOnSecondPage: ReportPageFetcher<Row> = async (cursor, limit) => {
      if (cursor === 'cursor-1') throw new Error('connection reset');
      return first.fetch(cursor, limit);
    };
    const stopped = await failureOf<Row>(() =>
      loadReportDataset<Row>(stopOnSecondPage, { identity, retry: { attempts: 1 } }),
    );

    const second = scripted(pages);
    const dataset = await loadReportDataset(second.fetch, { identity, resume: stopped.retryPoint() });

    expect(dataset.rows.map((r) => r.lineItemId)).toEqual(['line-1-1', 'line-2-1', 'line-3-1']);
    expect(dataset.pages).toBe(3);
    expect(second.asked).toEqual(['cursor-1', 'cursor-2']);
  });

  it('drops a page that arrived after the cancel instead of keeping it', async () => {
    const controller = new AbortController();
    const terminal: ReportConnection<Row> = { items: [row(1, 1)], pageInfo: { endCursor: null, hasNextPage: false } };
    const fetch: ReportPageFetcher<Row> = async () => {
      controller.abort();
      return terminal;
    };

    const failure = await failureOf(() => loadReportDataset(fetch, { signal: controller.signal, identity }));

    expect(failure.failure).toBe('aborted');
    expect(failure.rows).toHaveLength(0);
  });

  it('cancels a retry that is waiting, instead of resuming after the operator stopped it', async () => {
    const controller = new AbortController();
    const fetch: ReportPageFetcher<Row> = async () => {
      controller.abort();
      throw new Error('network reset');
    };

    const failure = await failureOf(() => loadReportDataset(fetch, { signal: controller.signal }));

    expect(failure.failure).toBe('aborted');
  });

  it('starts over from the first page when the first page never arrived', async () => {
    const stopped = await failureOf(() => loadReportDataset(async () => undefined, { retry: { attempts: 1 } }));

    expect(stopped.cursor).toBeNull();
    expect(stopped.retryPoint()).toEqual({ cursor: '', pages: 0, rows: [] });

    const { fetch, asked } = scripted([[row(1, 1)]]);
    const dataset = await loadReportDataset(fetch, { resume: stopped.retryPoint() });

    expect(dataset.rows).toHaveLength(1);
    expect(asked).toEqual([null]);
  });

  it('ends the backoff wait the moment the walk is cancelled', async () => {
    const controller = new AbortController();
    const started = Date.now();
    const fetch: ReportPageFetcher<Row> = async () => {
      setTimeout(() => controller.abort(), 20);
      throw new Error('network reset');
    };

    const failure = await failureOf(() =>
      loadReportDataset(fetch, { signal: controller.signal, retry: { attempts: 3, baseDelayMs: 5_000 } }),
    );

    expect(failure.failure).toBe('aborted');
    expect(Date.now() - started).toBeLessThan(4_000);
  });
});

describe('reportPageFetcher reads one GraphQL connection', () => {
  const query = { kind: 'Document', definitions: [] } as never;

  it('asks for the page by cursor over the network only', async () => {
    const client = {
      query: vi.fn(async () => ({
        data: { unitCampaignOrderLines: { items: [row(1, 1)], pageInfo: { endCursor: null, hasNextPage: false } } },
      })),
    };
    const fetch = reportPageFetcher<Row>({
      client: client as never,
      query,
      field: 'unitCampaignOrderLines',
      variables: { unitCampaignId: 'uc-1' },
    });

    const page = await fetch('c1', 50);

    expect(client.query).toHaveBeenCalledWith({
      query,
      variables: { unitCampaignId: 'uc-1', page: { limit: 50, cursor: 'c1' } },
      fetchPolicy: 'no-cache',
    });
    expect(page?.items).toHaveLength(1);
  });

  it('carries the walk cancellation into the request', async () => {
    const controller = new AbortController();
    const client = {
      query: vi.fn(async () => ({
        data: { unitCampaignOrderLines: { items: [], pageInfo: { endCursor: null, hasNextPage: false } } },
      })),
    };
    const fetch = reportPageFetcher<Row>({
      client: client as never,
      query,
      field: 'unitCampaignOrderLines',
      variables: { unitCampaignId: 'uc-1' },
      signal: controller.signal,
    });

    await fetch(null, 50);

    expect(client.query).toHaveBeenCalledWith(
      expect.objectContaining({ context: { fetchOptions: { signal: controller.signal } } }),
    );
  });

  it('cancels the HTTP request through a real HttpLink, not just the mocked client', async () => {
    let observedSignal: AbortSignal | null | undefined;
    let abortObserved = false;
    const fetch = (_url: RequestInfo | URL, init?: RequestInit): Promise<Response> =>
      new Promise<Response>((_resolve, reject) => {
        observedSignal = init?.signal;
        init?.signal?.addEventListener('abort', () => {
          abortObserved = true;
          reject(new DOMException('The operation was aborted', 'AbortError'));
        });
      });
    const client = new ApolloClient({
      cache: new InMemoryCache(),
      link: createHttpLink({ uri: 'https://example.test/graphql', fetch: fetch as never }),
    });
    const controller = new AbortController();
    const fetcher = reportPageFetcher<Row>({
      client,
      query: parse(
        `query Lines($unitCampaignId: ID!, $page: PageInput) {
          unitCampaignOrderLines(unitCampaignId: $unitCampaignId, page: $page) {
            items { orderId lineItemId }
            pageInfo { endCursor hasNextPage }
          }
        }`,
      ),
      field: 'unitCampaignOrderLines',
      signal: controller.signal,
    });

    const failure = failureOf(() => loadReportDataset(fetcher, { signal: controller.signal, retry: { attempts: 1 } }));
    await new Promise((resolve) => setTimeout(resolve, 0));
    controller.abort();

    expect((await failure).failure).toBe('aborted');
    expect(observedSignal).toBeInstanceOf(AbortSignal);
    expect(abortObserved).toBe(true);
  });

  it('omits the cursor on the first page', async () => {
    const client = {
      query: vi.fn(async () => ({
        data: { scoutCampaignOrderLines: { items: [], pageInfo: { endCursor: null, hasNextPage: false } } },
      })),
    };
    const fetch = reportPageFetcher<Row>({ client: client as never, query, field: 'scoutCampaignOrderLines' });

    await fetch(null, 25);

    expect(client.query).toHaveBeenCalledWith(expect.objectContaining({ variables: { page: { limit: 25 } } }));
  });

  it('throws the GraphQL error so the loader reports the page as failed', async () => {
    const client = { query: vi.fn(async () => ({ error: new Error('UNAUTHORIZED') })) };
    const fetch = reportPageFetcher<Row>({ client: client as never, query, field: 'unitCampaignOrderLines' });

    const failure = await failureOf(() => loadReportDataset(fetch, { retry: { attempts: 1 } }));

    expect(failure.failure).toBe('failed-page');
  });

  it('treats a response with no field as a page that did not arrive', async () => {
    const client = { query: vi.fn(async () => ({ data: undefined })) };
    const fetch = reportPageFetcher<Row>({ client: client as never, query, field: 'unitCampaignOrderLines' });

    const failure = await failureOf(() => loadReportDataset(fetch));

    expect(failure.failure).toBe('failed-page');
  });

  it('walks a real two-page connection end to end', async () => {
    let calls = 0;
    const client = {
      query: vi.fn(async ({ variables }: { variables: { page: { cursor?: string } } }) => {
        calls += 1;
        const last = variables.page.cursor === 'c1';
        return {
          data: {
            unitCampaignOrderLines: {
              items: [row(calls, 1)],
              pageInfo: { endCursor: last ? null : 'c1', hasNextPage: !last },
            },
          },
        };
      }),
    };
    const fetch = reportPageFetcher<Row>({ client: client as never, query, field: 'unitCampaignOrderLines' });

    const dataset = await loadReportDataset(fetch, { identity, scope: scopeRule });

    expect(dataset.rows).toHaveLength(2);
    expect(dataset.pages).toBe(2);
  });
});

describe('mapBounded fans a report out without losing its order', () => {
  it('keeps the results in the order the items went in, however they finish', async () => {
    const finished: number[] = [];
    const results = await mapBounded(
      [30, 10, 20],
      async (delay) => {
        await new Promise((resolve) => setTimeout(resolve, delay));
        finished.push(delay);
        return [delay];
      },
      { concurrency: 3 },
    );

    expect(results).toEqual([30, 10, 20]);
    expect(finished).toEqual([10, 20, 30]);
  });

  it('keeps at most the bounded number of reads open at once', async () => {
    let open = 0;
    let highWater = 0;
    await mapBounded(
      Array.from({ length: 12 }, (_unused, index) => index),
      async (index) => {
        open += 1;
        highWater = Math.max(highWater, open);
        await new Promise((resolve) => setTimeout(resolve, 5 - (index % 5)));
        open -= 1;
        return [index];
      },
    );

    expect(highWater).toBeLessThanOrEqual(REPORT_FOLLOWUP_CONCURRENCY);
    expect(highWater).toBeGreaterThan(1);
  });

  it('stops taking work once the walk was cancelled', async () => {
    const controller = new AbortController();
    let started = 0;

    const failure = await mapBounded(
      Array.from({ length: 8 }, (_unused, index) => index),
      async (index) => {
        started += 1;
        if (started === 2) controller.abort();
        await Promise.resolve();
        return [index];
      },
      { concurrency: 1, signal: controller.signal },
    ).then(
      () => null,
      (error: unknown) => error as Error,
    );

    expect(failure?.message).toBe('The report was cancelled.');
    expect(started).toBeLessThan(8);
  });

  it('still runs when the bound is smaller than one', async () => {
    const results = await mapBounded([1, 2, 3], async (index) => [index], { concurrency: 0 });

    expect(results).toEqual([1, 2, 3]);
  });

  it('stops the other lanes the moment one follow-up was refused', async () => {
    let started = 0;
    const failure = await mapBounded(
      Array.from({ length: 12 }, (_unused, index) => index),
      async (index) => {
        started += 1;
        if (index === 0) throw new Error('the history read was refused');
        await new Promise((resolve) => setTimeout(resolve, 20));
        return [index];
      },
      { concurrency: 4 },
    ).then(
      () => null,
      (error: unknown) => error as Error,
    );

    expect(failure?.message).toBe('the history read was refused');
    expect(started).toBeLessThanOrEqual(4);
  });

  it('lets a failed follow-up end the report rather than answer with a hole in it', async () => {
    const failure = await mapBounded([1, 2], async (index) => {
      if (index === 1) throw new Error('the history read was refused');
      return [index];
    }).then(
      () => null,
      (error: unknown) => error as Error,
    );

    expect(failure?.message).toBe('the history read was refused');
  });
});
