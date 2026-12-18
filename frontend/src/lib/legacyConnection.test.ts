/**
 * The legacy connection adapter (§8.1.2).
 *
 * Everything the legacy reports trust about pagination passes through this thin
 * translation, so its three decisions are tested directly: a token means more
 * rows, an empty page with a token is skipped rather than published, and an
 * answer that names no row list is a failure rather than an empty report.
 */

import { describe, expect, it } from 'vitest';
import { LegacyAccessRevokedError, legacyAnswerOf, legacyConnectionFetcher } from './legacyConnection';
import { isRetryableReportError, loadReportDataset } from './reportLoader';

/** A client that answers each queued response in order, recording what it was asked for. */
function fakeClient(responses: Record<string, unknown>[]) {
  const asked: Record<string, unknown>[] = [];
  let index = 0;
  const client = {
    query: async ({ variables }: { variables: Record<string, unknown> }) => {
      asked.push(variables);
      const response = responses[index] ?? {};
      index += 1;
      return { data: response };
    },
  };
  return { client: client as never, asked };
}

const read = { rootField: 'listCampaignsByProfile', rowsField: 'campaigns', emptyContinuationMeansRefusal: true };

describe('a legacy connection in the walker shape', () => {
  it('derives the cursor and whether more rows follow from the token alone', async () => {
    const { client, asked } = fakeClient([
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#a' }], nextToken: 't2' } },
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#b' }], nextToken: null } },
    ]);
    const dataset = await loadReportDataset(legacyConnectionFetcher<{ campaignId: string }>({ client, query: {} as never, ...read }));
    expect(dataset.rows.map((row) => row.campaignId)).toEqual(['CAMPAIGN#a', 'CAMPAIGN#b']);
    expect(asked[1]).toMatchObject({ nextToken: 't2', limit: 50 });
    expect(asked[0]).not.toHaveProperty('nextToken');
  });

  it('steps past an empty page that still carries a token, which is a filtered page, not the end', async () => {
    const { client, asked } = fakeClient([
      { listCampaignsByProfile: { campaigns: [], nextToken: 't2' } },
      { listCampaignsByProfile: { campaigns: [], nextToken: 't3' } },
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#c' }], nextToken: null } },
    ]);
    const dataset = await loadReportDataset(legacyConnectionFetcher<{ campaignId: string }>({ client, query: {} as never, ...read }));
    expect(dataset.rows).toHaveLength(1);
    expect(asked).toHaveLength(3);
  });

  it('refuses a token it already stepped past instead of walking forever', async () => {
    const { client } = fakeClient([
      { listCampaignsByProfile: { campaigns: [], nextToken: 't2' } },
      { listCampaignsByProfile: { campaigns: [], nextToken: 't2' } },
    ]);
    const fetch = legacyConnectionFetcher({ client, query: {} as never, ...read });
    await expect(fetch(null, 50)).rejects.toThrow('answered token t2 twice');
  });

  it('catches a connection that answers with the token it was just given, on the first repeat', async () => {
    // The caller asked with t1, so a connection handing t1 back has stalled. It
    // is caught without spending another round trip on the token that stalled.
    const { client, asked } = fakeClient([
      { listCampaignsByProfile: { campaigns: [], nextToken: 't1' } },
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#stall' }], nextToken: null } },
    ]);
    const fetch = legacyConnectionFetcher({ client, query: {} as never, ...read });
    await expect(fetch('t1', 50)).rejects.toThrow('answered token t1 twice');
    expect(asked).toHaveLength(1);
  });

  it('survives the walker retrying a page after a transient failure mid-skip', async () => {
    // The loader replays the cursor it was standing on. The skip loop then re-asks
    // the empty page's token, which is the same read, not a loop it already saw —
    // so the token memory belongs to one page request, not to the fetcher.
    const { client, asked } = fakeClient([
      { listCampaignsByProfile: { campaigns: [], nextToken: 't2' } },
      { error: new Error('a transient refusal') },
      { listCampaignsByProfile: { campaigns: [], nextToken: 't2' } },
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#d' }], nextToken: null } },
    ]);
    const dataset = await loadReportDataset(
      legacyConnectionFetcher<{ campaignId: string }>({ client, query: {} as never, ...read }),
      { retry: { attempts: 2, baseDelayMs: 0 } },
    );
    expect(dataset.rows).toHaveLength(1);
    expect(asked).toHaveLength(4);
  });

  it('refuses a continuation page that answered nothing, which is what these resolvers answer when access changed', async () => {
    // `query_campaigns_fn.js` and `query_orders_by_campaign_fn.js` both return an
    // empty connection when the authorization check fails. A walk that already has
    // rows and is handed that shape mid-flight must stop: publishing the prefix
    // would certify half a unit's sales, and for orders, half a seller's customers.
    const { client } = fakeClient([
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#a' }], nextToken: 't2' } },
      { listCampaignsByProfile: { campaigns: [], nextToken: null } },
    ]);
    const fetch = legacyConnectionFetcher<{ campaignId: string }>({ client, query: {} as never, ...read });
    await expect(fetch(null, 50)).resolves.toHaveProperty('items.length', 1);
    const failure = await fetch('t2', 50).then(() => null, (error: unknown) => error);
    expect(failure).toBeInstanceOf(LegacyAccessRevokedError);
    expect((failure as Error).message).toContain('access changed while the report was loading');
    // The walker treats it as final rather than spending retries on a refusal.
    expect(isRetryableReportError(failure)).toBe(false);
  });

  it('refuses an empty page reached past an empty page that carried a token', async () => {
    // The walker's cursor is still null here — the empty-with-token page was the
    // first answer — but the empty page that ended the chain was asked from a token,
    // and that is the chain the refusal is about.
    const { client, asked } = fakeClient([
      { listCampaignsByProfile: { campaigns: [], nextToken: 't1' } },
      { listCampaignsByProfile: { campaigns: [], nextToken: null } },
    ]);
    const fetch = legacyConnectionFetcher({ client, query: {} as never, ...read });
    await expect(fetch(null, 50)).rejects.toThrow('access changed while the report was loading');
    expect(asked).toHaveLength(2);
  });

  it('takes an empty continuation page as the end on a read that filters rows after the query', async () => {
    // `list_my_profiles_fn.js:69-70` drops records with no `createdAt` after the
    // query, so a page of filtered-out profiles is a page, not a refusal.
    const profileRead = { rootField: 'listMyProfiles', rowsField: 'profiles' };
    const { client } = fakeClient([
      { listMyProfiles: { profiles: [{ profileId: 'PROFILE#a' }], nextToken: 't2' } },
      { listMyProfiles: { profiles: [], nextToken: null } },
    ]);
    const fetch = legacyConnectionFetcher({ client, query: {} as never, ...profileRead });
    await expect(fetch(null, 50)).resolves.toHaveProperty('items.length', 1);
    await expect(fetch('t2', 50)).resolves.toHaveProperty('items.length', 0);
  });

  it('still reports an empty first page as an empty connection, which is an empty unit', async () => {
    const { client } = fakeClient([{ listCampaignsByProfile: { campaigns: [], nextToken: null } }]);
    const fetch = legacyConnectionFetcher({ client, query: {} as never, ...read });
    await expect(fetch(null, 50)).resolves.toHaveProperty('items.length', 0);
  });

  it('refuses a page that answers rows but omits the selected nextToken', async () => {
    // Every legacy document selects nextToken, so an answer without it answered
    // part of a page. Reading an absent field as the end would publish a prefix.
    const { client, asked } = fakeClient([
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#a' }], nextToken: 't2' } },
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#b' }] } },
    ]);
    const fetch = legacyConnectionFetcher<{ campaignId: string }>({ client, query: {} as never, ...read });
    await expect(fetch(null, 50)).resolves.toHaveProperty('items.length', 1);
    await expect(fetch('t2', 50)).rejects.toThrow('answered a page with no nextToken field');
    expect(asked).toHaveLength(2);
  });

  it('refuses a nextToken that is neither a string nor null', async () => {
    const { client } = fakeClient([{ listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#a' }], nextToken: 7 } }]);
    const fetch = legacyConnectionFetcher({ client, query: {} as never, ...read });
    await expect(fetch(null, 50)).rejects.toThrow('answered nextToken as number');
  });

  it('refuses a connection that answers no row list, rather than an empty dataset', () => {
    expect(() => legacyAnswerOf({ listCampaignsByProfile: { nextToken: null } }, read)).toThrow(
      'listCampaignsByProfile read answered no campaigns list',
    );
    expect(() => legacyAnswerOf(undefined, read)).toThrow('answered no campaigns list');
  });

  it('fails the load when the read reports an error of its own', async () => {
    const client = { query: async () => ({ data: {}, error: new Error('the API refused the page') }) };
    await expect(loadReportDataset(legacyConnectionFetcher({ client: client as never, query: {} as never, ...read }))).rejects.toThrow(
      'the API refused the page',
    );
  });

  it('carries the caller signal through cancellation', async () => {
    const controller = new AbortController();
    controller.abort();
    const { client } = fakeClient([{ listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#a' }], nextToken: null } }]);
    const fetch = legacyConnectionFetcher({ client, query: {} as never, ...read, signal: controller.signal });
    const page = await fetch(null, 50);
    expect(page?.items).toHaveLength(1);
  });

  it('passes the caller variables and cursor through to every page', async () => {
    const { client, asked } = fakeClient([
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#a' }], nextToken: 't2' } },
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#b' }], nextToken: null } },
    ]);
    await loadReportDataset(legacyConnectionFetcher({ client, query: {} as never, ...read, variables: { profileId: 'PROFILE#ada' } }));
    expect(asked.every((variables) => variables.profileId === 'PROFILE#ada')).toBe(true);
  });
});
