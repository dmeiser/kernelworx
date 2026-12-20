/**
 * The report walk: every page, one version picture, or nothing (checklist §7.4.1).
 *
 * `walkReportReads` is the gate five screens share, so it is tested on its refusals
 * rather than on its happy path: a report that stopped early, read across a write,
 * or picked up a row from another campaign has to arrive as a refusal, because the
 * alternative is a figure that looks finished and is wrong.
 */

import { describe, expect, it } from 'vitest';
import { gql } from '@apollo/client';
import type { ApolloClient, DocumentNode } from '@apollo/client';
import { ReportLoadError } from '../src/lib/reportLoader';
import { orderLineIdentity, reportRead, walkReportReads } from '../src/lib/reportScreen';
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

/** One page as the server answers it. */
function page<T>(items: readonly T[], nextCursor: string | null = null) {
  return { items, pageInfo: { endCursor: nextCursor, hasNextPage: nextCursor !== null } };
}

/**
 * A client that answers each read from a list of pages.
 *
 * The pages are consumed by cursor, which is what the walk asks for, so a read that
 * stopped before the last page is visible in these tests as a missing row rather
 * than as a call count nobody checks.
 */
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

/** Which DocumentNode belongs to which named read, so the stub can answer by name. */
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
    // The picture names both records the two pages contributed, at the version each
    // answered with — which is what the report's "assembled from" line prints.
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

    // Both reads answer for the same custody key, so the conflict only shows when
    // the two version pictures are merged: a Council Needs figure that summed the
    // v3 balance and the v9 custody would be a number no single moment ever held.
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

    // A date edit moved ORD-A behind the page-1 cursor, so page 2 answers it again.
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
});
