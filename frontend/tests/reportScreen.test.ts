
import { describe, expect, it } from 'vitest';
import { gql } from '@apollo/client';
import type { ApolloClient, DocumentNode } from '@apollo/client';
import { ReportLoadError, REPORT_FOLLOWUP_CONCURRENCY, REPORT_MAX_PAGE_SIZE } from '../src/lib/reportLoader';
import { orderLineIdentity, reportRead, verifyVersionPicture, walkReportReads } from '../src/lib/reportScreen';
import { ReportValidationError, custodyBalanceSource, inventoryBalanceSource } from '../src/lib/reportValidation';

const CAMPAIGN = 'UNITCAMP#pack-3149-fall';

const BALANCES = gql`
  query Balances($unitCampaignId: ID!, $page: PageInput) {
    conn {
      items {
        unitCampaignId
        productId
        version
      }
      pageInfo {
        endCursor
        hasNextPage
      }
    }
  }
`;

const CUSTODY = gql`
  query Custody($unitCampaignId: ID!, $page: PageInput) {
    conn {
      items {
        unitCampaignId
        productId
        profileId
        version
      }
      pageInfo {
        endCursor
        hasNextPage
      }
    }
  }
`;

function page<T>(items: readonly T[], nextCursor: string | null = null) {
  return { items, pageInfo: { endCursor: nextCursor, hasNextPage: nextCursor !== null } };
}

function clientOf(pages: ReadonlyMap<DocumentNode, Readonly<Record<string, unknown>>>, failOn?: string) {
  return {
    query: async ({ variables }: { variables: Record<string, unknown> }) => {
      const query = pages.get(READ_OF.get(String(variables.read)) as DocumentNode) as Record<string, unknown>;
      const cursor = String((variables.page as { cursor?: string } | undefined)?.cursor ?? 'first');
      if (failOn === cursor) throw new Error('network down');
      return { data: { conn: query[cursor] } };
    },
  } as unknown as ApolloClient;
}

const READ_OF = new Map<string, DocumentNode>([
  ['balances', BALANCES],
  ['custody', CUSTODY],
]);

function readOf(label: string, versions?: unknown) {
  const query = READ_OF.get(label) as DocumentNode;
  return reportRead<Record<string, string | number>>({
    label,
    query,
    field: 'conn',
    variables: { unitCampaignId: CAMPAIGN, read: label },
    identity: (row) => `${label}:${String(row.productId)}`,
    versions: versions as never,
  });
}

describe('walkReportReads', () => {
  it('walks a connection to its end, taking every page it offers', async () => {
    const pages = new Map<DocumentNode, Readonly<Record<string, unknown>>>([
      [
        BALANCES,
        {
          first: page([{ unitCampaignId: CAMPAIGN, productId: 'PROD#cheese', version: 3 }], 'bal-2'),
          'bal-2': page([{ unitCampaignId: CAMPAIGN, productId: 'PROD#caramel', version: 1 }]),
        },
      ],
    ]);

    const walk = await walkReportReads(clientOf(pages), [readOf('balances', inventoryBalanceSource)], { scope: { unitCampaignId: CAMPAIGN } });

    expect(walk.reads[0].rows).toHaveLength(2);
    expect(walk.reads[0].pages).toBe(2);
    expect(walk.versions).toEqual({
      'balance:UNITCAMP#pack-3149-fall:PROD#cheese': 3,
      'balance:UNITCAMP#pack-3149-fall:PROD#caramel': 1,
    });
  });

  it('reports progress after every accepted page, so a screen can say how far it came', async () => {
    const pages = new Map<DocumentNode, Readonly<Record<string, unknown>>>([
      [
        BALANCES,
        {
          first: page([{ unitCampaignId: CAMPAIGN, productId: 'PROD#cheese', version: 3 }], 'bal-2'),
          'bal-2': page([{ unitCampaignId: CAMPAIGN, productId: 'PROD#caramel', version: 1 }]),
        },
      ],
    ]);
    const seen: string[] = [];

    await walkReportReads(clientOf(pages), [readOf('balances')], {
      scope: { unitCampaignId: CAMPAIGN },
      onProgress: (label, progress) => seen.push(`${label} ${String(progress.pages)} ${String(progress.rows)}`),
    });

    expect(seen).toEqual(['balances 1 1', 'balances 2 2']);
  });

  it('refuses a row that names a campaign other than the one the report was asked under', async () => {
    const pages = new Map<DocumentNode, Readonly<Record<string, unknown>>>([
      [BALANCES, { first: page([{ unitCampaignId: 'UNITCAMP#other', productId: 'PROD#cheese', version: 3 }]) }],
    ]);

    await expect(walkReportReads(clientOf(pages), [readOf('balances', inventoryBalanceSource)], { scope: { unitCampaignId: CAMPAIGN } })).rejects.toMatchObject({
      failure: 'cross-scope',
    });
  });

  it('refuses one record that answered at two versions across two reads', async () => {
    const pages = new Map<DocumentNode, Readonly<Record<string, unknown>>>([
      [BALANCES, { first: page([{ unitCampaignId: CAMPAIGN, productId: 'PROD#cheese', profileId: 'PROFILE#devon', version: 3 }]) }],
      [CUSTODY, { first: page([{ unitCampaignId: CAMPAIGN, productId: 'PROD#cheese', profileId: 'PROFILE#devon', version: 9 }]) }],
    ]);

    await expect(
      walkReportReads(clientOf(pages), [readOf('balances', custodyBalanceSource), readOf('custody', custodyBalanceSource)], {
        scope: { unitCampaignId: CAMPAIGN },
      }),
    ).rejects.toMatchObject({ failure: 'version-conflict' });
  });

  it('refuses a record that moved since the screen last looked', async () => {
    const pages = new Map<DocumentNode, Readonly<Record<string, unknown>>>([
      [BALANCES, { first: page([{ unitCampaignId: CAMPAIGN, productId: 'PROD#cheese', version: 4 }]) }],
    ]);

    await expect(
      walkReportReads(clientOf(pages), [readOf('balances', inventoryBalanceSource)], {
        scope: { unitCampaignId: CAMPAIGN },
        startedWith: { 'balance:UNITCAMP#pack-3149-fall:PROD#cheese': 3 },
      }),
    ).rejects.toBeInstanceOf(ReportValidationError);
  });

  it('keeps two legacy lines of one Order distinct, and refuses a legacy Order whose sort date changed across pages', () => {
    const identity = orderLineIdentity('line:');
    const first = identity({ orderId: 'ORD-A', lineItemId: null, productId: 'PROD#cheese', orderDate: '2026-03-05T18:30:00Z' }, 0);
    const second = identity({ orderId: 'ORD-A', lineItemId: null, productId: 'PROD#cheese', orderDate: '2026-03-05T18:30:00Z' }, 1);
    expect(first).not.toBe(second);

    expect(() => identity({ orderId: 'ORD-A', lineItemId: null, productId: 'PROD#cheese', orderDate: '2026-02-01T18:30:00Z' }, 2)).toThrow(
      /changed its date while the report was loading/,
    );
  });

  it('builds a fresh stateful identity per walk, so a memoized read can be retried after a refusal', async () => {
    const linesOf = (date: string) => [{ unitCampaignId: CAMPAIGN, orderId: 'ORD-A', lineItemId: null, productId: 'PROD#cheese', orderDate: date }];
    const spec = reportRead<{ unitCampaignId: string; orderId: string; lineItemId: string | null; productId: string; orderDate: string }>({
      label: 'lines',
      query: BALANCES,
      field: 'conn',
      variables: { unitCampaignId: CAMPAIGN, read: 'balances' },
      createIdentity: () => orderLineIdentity('line:'),
    });
    const moved = new Map<DocumentNode, Readonly<Record<string, unknown>>>([
      [BALANCES, { first: page([...linesOf('2026-03-05T18:30:00Z'), ...linesOf('2026-03-01T18:30:00Z').map((r) => ({ ...r, orderId: 'ORD-B' }))], 'p2'), p2: page(linesOf('2026-02-01T18:30:00Z')) }],
    ]);
    await expect(walkReportReads(clientOf(moved), [spec], { scope: { unitCampaignId: CAMPAIGN } })).rejects.toThrow(/changed its date/);

    const settled = new Map<DocumentNode, Readonly<Record<string, unknown>>>([
      [BALANCES, { first: page(linesOf('2026-02-01T18:30:00Z')) }],
    ]);
    const walk = await walkReportReads(clientOf(settled), [spec], { scope: { unitCampaignId: CAMPAIGN } });
    expect(walk.reads[0].rows).toHaveLength(1);
  });

  it('requires row types to extend RowScope and exposes version presence without casts', () => {
    const versioned = readOf('balances', inventoryBalanceSource);
    const unversioned = readOf('balances');
    expect(versioned.hasVersions).toBe(true);
    expect(unversioned.hasVersions).toBe(false);

    // @ts-expect-error row type has no properties compatible with RowScope
    const unrelated = reportRead<{ unrelated: number }>({
      label: 'unrelated',
      query: BALANCES,
      field: 'conn',
    });
    expect(unrelated.hasVersions).toBe(false);

    // @ts-expect-error unitCampaignId must be string | null | undefined, not number
    const badScope = reportRead<{ unitCampaignId: number }>({
      label: 'bad-scope',
      query: BALANCES,
      field: 'conn',
    });
    expect(badScope.hasVersions).toBe(false);
  });

  it('stops, and says so, when a page fails instead of reporting a short dataset', async () => {
    const pages = new Map<DocumentNode, Readonly<Record<string, unknown>>>([
      [
        BALANCES,
        {
          first: page([{ unitCampaignId: CAMPAIGN, productId: 'PROD#cheese', version: 3 }], 'bal-2'),
          'bal-2': page([{ unitCampaignId: CAMPAIGN, productId: 'PROD#caramel', version: 1 }]),
        },
      ],
    ]);

    await expect(
      walkReportReads(clientOf(pages, 'bal-2'), [readOf('balances')], { scope: { unitCampaignId: CAMPAIGN } }),
    ).rejects.toBeInstanceOf(ReportLoadError);
  });

  it('preserves an explicit kind discriminant on loaded reads and omits it when absent', async () => {
    const pages = new Map<DocumentNode, Readonly<Record<string, unknown>>>([
      [BALANCES, { first: page([{ unitCampaignId: CAMPAIGN, productId: 'PROD#cheese', version: 3 }]) }],
      [CUSTODY, { first: page([{ unitCampaignId: CAMPAIGN, productId: 'PROD#cheese', profileId: 'PROFILE#devon', version: 1 }]) }],
    ]);
    const tagged = reportRead<Record<string, string | number>, 'balances' | 'custody'>({
      kind: 'balances',
      label: 'balances',
      query: BALANCES,
      field: 'conn',
      variables: { unitCampaignId: CAMPAIGN, read: 'balances' },
      identity: (row) => `balances:${String(row.productId)}`,
    });
    const untagged = readOf('custody');

    const walk = await walkReportReads(clientOf(pages), [tagged, untagged], { scope: { unitCampaignId: CAMPAIGN } });

    expect(walk.reads[0].kind).toBe('balances');
    expect('kind' in walk.reads[1]).toBe(false);
  });

  it('walks independent reads concurrently with bounded concurrency and preserves read order', async () => {
    const labels = Array.from({ length: REPORT_FOLLOWUP_CONCURRENCY + 2 }, (_, index) => `read-${index}`);
    let inFlight = 0;
    let maxInFlight = 0;
    const resolvers: Array<() => void> = [];
    const client = {
      query: ({ variables }: { variables: Record<string, unknown> }) =>
        new Promise((resolve) => {
          inFlight += 1;
          maxInFlight = Math.max(maxInFlight, inFlight);
          const label = String(variables.label);
          resolvers.push(() => {
            inFlight -= 1;
            resolve({
              data: {
                conn: page([{ unitCampaignId: CAMPAIGN, productId: label, version: 1 }]),
              },
            });
          });
        }),
    } as unknown as ApolloClient;
    const reads = labels.map((label) =>
      reportRead<Record<string, string | number>>({
        label,
        query: BALANCES,
        field: 'conn',
        variables: { label },
        identity: (row) => String(row.productId),
      }),
    );

    const walkPromise = walkReportReads(client, reads, { scope: { unitCampaignId: CAMPAIGN } });
    // Flush queued microtasks until the bounded pool fills.
    await Promise.resolve();
    expect(maxInFlight).toBe(REPORT_FOLLOWUP_CONCURRENCY);
    while (resolvers.length > 0) {
      const next = resolvers.shift();
      next?.();
      await Promise.resolve();
      await Promise.resolve();
    }
    const result = await walkPromise;
    expect(result.reads.map((entry) => entry.label)).toEqual(labels);
    expect(maxInFlight).toBe(REPORT_FOLLOWUP_CONCURRENCY);
  });

  it('verifies version pictures through watermarkQuery using REPORT_MAX_PAGE_SIZE instead of re-walking full payloads', async () => {
    const WATERMARKS = gql`
      query BalanceWatermarks($unitCampaignId: ID!, $page: PageInput) {
        conn {
          items {
            unitCampaignId
            productId
            version
          }
          pageInfo {
            endCursor
            hasNextPage
          }
        }
      }
    `;
    const calls: Array<{ query: DocumentNode; limit: number | undefined }> = [];
    const client = {
      query: async ({ query, variables }: { query: DocumentNode; variables: Record<string, unknown> }) => {
        calls.push({ query, limit: (variables.page as { limit?: number } | undefined)?.limit });
        return {
          data: {
            conn: page([{ unitCampaignId: CAMPAIGN, productId: 'PROD#cheese', version: 3 }]),
          },
        };
      },
    } as unknown as ApolloClient;
    const spec = reportRead<{ unitCampaignId: string; productId: string; version: number }>({
      label: 'balances',
      query: BALANCES,
      watermarkQuery: WATERMARKS,
      field: 'conn',
      variables: { unitCampaignId: CAMPAIGN },
      identity: (row) => row.productId,
      versions: inventoryBalanceSource,
    });

    await verifyVersionPicture(
      client,
      [spec],
      { [`balance:${CAMPAIGN}:PROD#cheese`]: 3 },
      { scope: { unitCampaignId: CAMPAIGN } },
    );

    expect(calls).toEqual([{ query: WATERMARKS, limit: REPORT_MAX_PAGE_SIZE }]);
  });
});
