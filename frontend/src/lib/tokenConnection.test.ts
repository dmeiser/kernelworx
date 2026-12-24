import { describe, expect, it } from 'vitest';
import {
  drainTokenConnection,
  tokenAnswerOf,
  tokenConnectionFetcher,
  TokenPageLimitError,
} from './tokenConnection';
import { loadReportDataset, ReportLoadError } from './reportLoader';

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

const read = { rootField: 'listCampaignsByProfile', rowsField: 'campaigns' };

describe('a legacy connection in the walker shape', () => {
  it('derives the cursor and whether more rows follow from the token alone', async () => {
    const { client, asked } = fakeClient([
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#a' }], nextToken: 't2' } },
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#b' }], nextToken: null } },
    ]);
    const dataset = await loadReportDataset(
      tokenConnectionFetcher<{ campaignId: string }>({ client, query: {} as never, ...read }),
    );
    expect(dataset.rows.map((row) => row.campaignId)).toEqual(['CAMPAIGN#a', 'CAMPAIGN#b']);
    expect(asked[1]).toMatchObject({ nextToken: 't2', limit: 100 });
    expect(asked[0]).not.toHaveProperty('nextToken');
  });

  it('steps past an empty page that still carries a token, which is a filtered page, not the end', async () => {
    const { client, asked } = fakeClient([
      { listCampaignsByProfile: { campaigns: [], nextToken: 't2' } },
      { listCampaignsByProfile: { campaigns: [], nextToken: 't3' } },
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#c' }], nextToken: null } },
    ]);
    const dataset = await loadReportDataset(
      tokenConnectionFetcher<{ campaignId: string }>({ client, query: {} as never, ...read }),
    );
    expect(dataset.rows).toHaveLength(1);
    expect(asked).toHaveLength(3);
  });

  it('refuses a token it already stepped past instead of walking forever', async () => {
    const { client } = fakeClient([
      { listCampaignsByProfile: { campaigns: [], nextToken: 't2' } },
      { listCampaignsByProfile: { campaigns: [], nextToken: 't2' } },
    ]);
    const fetch = tokenConnectionFetcher({ client, query: {} as never, ...read });
    await expect(fetch(null, 50)).rejects.toThrow('answered token t2 twice');
  });

  it('catches a connection that answers with the token it was just given, on the first repeat', async () => {
    const { client, asked } = fakeClient([
      { listCampaignsByProfile: { campaigns: [], nextToken: 't1' } },
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#stall' }], nextToken: null } },
    ]);
    const fetch = tokenConnectionFetcher({ client, query: {} as never, ...read });
    await expect(fetch('t1', 50)).rejects.toThrow('answered token t1 twice');
    expect(asked).toHaveLength(1);
  });

  it('survives the walker retrying a page after a transient failure mid-skip', async () => {
    const { client, asked } = fakeClient([
      { listCampaignsByProfile: { campaigns: [], nextToken: 't2' } },
      { error: new Error('a transient refusal') },
      { listCampaignsByProfile: { campaigns: [], nextToken: 't2' } },
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#d' }], nextToken: null } },
    ]);
    const dataset = await loadReportDataset(
      tokenConnectionFetcher<{ campaignId: string }>({ client, query: {} as never, ...read }),
      { retry: { attempts: 2, baseDelayMs: 0 } },
    );
    expect(dataset.rows).toHaveLength(1);
    expect(asked).toHaveLength(4);
  });

  it('ends the walk at an page with no token, which is how a page-size multiple ends', async () => {
    const { client, asked } = fakeClient([
      {
        listCampaignsByProfile: {
          campaigns: [{ campaignId: 'CAMPAIGN#a' }, { campaignId: 'CAMPAIGN#b' }],
          nextToken: 'trailing',
        },
      },
      { listCampaignsByProfile: { campaigns: [], nextToken: null } },
    ]);
    const dataset = await loadReportDataset(
      tokenConnectionFetcher<{ campaignId: string }>({ client, query: {} as never, ...read }),
      { limit: 2 },
    );
    expect(dataset.rows.map((row) => row.campaignId)).toEqual(['CAMPAIGN#a', 'CAMPAIGN#b']);
    expect(asked).toHaveLength(2);
  });

  it('ends the walk at an page with no token reached past an empty page that carried a token', async () => {
    const { client } = fakeClient([
      { listCampaignsByProfile: { campaigns: [], nextToken: 't1' } },
      { listCampaignsByProfile: { campaigns: [], nextToken: null } },
    ]);
    const fetch = tokenConnectionFetcher({ client, query: {} as never, ...read });
    await expect(fetch(null, 50)).resolves.toHaveProperty('items.length', 0);
  });

  it('refuses a page that answers rows but omits the selected nextToken', async () => {
    const { client, asked } = fakeClient([
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#a' }], nextToken: 't2' } },
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#b' }] } },
    ]);
    const fetch = tokenConnectionFetcher<{ campaignId: string }>({ client, query: {} as never, ...read });
    await expect(fetch(null, 50)).resolves.toHaveProperty('items.length', 1);
    await expect(fetch('t2', 50)).rejects.toThrow('answered a page with no nextToken field');
    expect(asked).toHaveLength(2);
  });

  it('refuses a nextToken that is neither a string nor null', async () => {
    const { client } = fakeClient([
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#a' }], nextToken: 7 } },
    ]);
    const fetch = tokenConnectionFetcher({ client, query: {} as never, ...read });
    await expect(fetch(null, 50)).rejects.toThrow('answered nextToken as number');
  });

  it('refuses a connection that answers no row list, rather than an empty dataset', () => {
    expect(() => tokenAnswerOf({ listCampaignsByProfile: { nextToken: null } }, read)).toThrow(
      'listCampaignsByProfile read answered no campaigns list',
    );
    expect(() => tokenAnswerOf(undefined, read)).toThrow('answered no campaigns list');
  });

  it('fails the load when the read reports an error of its own', async () => {
    const client = { query: async () => ({ data: {}, error: new Error('the API refused the page') }) };
    await expect(
      loadReportDataset(tokenConnectionFetcher({ client: client as never, query: {} as never, ...read })),
    ).rejects.toMatchObject({
      failure: 'failed-page',
      message: 'Could not load the report. Please reload and try again.',
      cause: expect.objectContaining({ message: 'the API refused the page' }),
    });
  });

  it('carries the caller signal through cancellation', async () => {
    const controller = new AbortController();
    controller.abort();
    const { client } = fakeClient([
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#a' }], nextToken: null } },
    ]);
    const fetch = tokenConnectionFetcher({ client, query: {} as never, ...read, signal: controller.signal });
    const page = await fetch(null, 50);
    expect(page?.items).toHaveLength(1);
  });

  it('passes the caller variables and cursor through to every page', async () => {
    const { client, asked } = fakeClient([
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#a' }], nextToken: 't2' } },
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#b' }], nextToken: null } },
    ]);
    await loadReportDataset(
      tokenConnectionFetcher({ client, query: {} as never, ...read, variables: { profileId: 'PROFILE#ada' } }),
    );
    expect(asked.every((variables) => variables.profileId === 'PROFILE#ada')).toBe(true);
  });

  it('rejects an empty nextToken on an empty page via claimNextCursor', async () => {
    const { client, asked } = fakeClient([
      { listCampaignsByProfile: { campaigns: [], nextToken: '' } },
    ]);
    const fetch = tokenConnectionFetcher({ client, query: {} as never, ...read });
    await expect(fetch(null, 50)).rejects.toThrow('answered an empty nextToken');
    expect(asked).toHaveLength(1);
  });
});

describe('drainTokenConnection', () => {
  it('drains pages from an initialPage without re-fetching page 1', async () => {
    const { client, asked } = fakeClient([
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#b' }], nextToken: null } },
    ]);
    const rows = await drainTokenConnection<{ campaignId: string }>(
      { client, query: {} as never, ...read, variables: { profileId: 'PROFILE#ada' } },
      {
        limit: 100,
        initialPage: { rows: [{ campaignId: 'CAMPAIGN#a' }], nextToken: 't2' },
      },
    );
    expect(rows.map((row) => row.campaignId)).toEqual(['CAMPAIGN#a', 'CAMPAIGN#b']);
    expect(asked).toEqual([{ profileId: 'PROFILE#ada', limit: 100, nextToken: 't2' }]);
  });

  it('includes nextToken: null on page 1 when includeInitialNullToken is set', async () => {
    const withNull = fakeClient([
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#a' }], nextToken: null } },
    ]);
    await drainTokenConnection(
      { client: withNull.client, query: {} as never, ...read, variables: { profileId: 'PROFILE#ada' } },
      { limit: 100, includeInitialNullToken: true },
    );
    expect(withNull.asked).toEqual([{ profileId: 'PROFILE#ada', limit: 100, nextToken: null }]);

    const omitted = fakeClient([
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#a' }], nextToken: null } },
    ]);
    await drainTokenConnection(
      { client: omitted.client, query: {} as never, ...read, variables: { profileId: 'PROFILE#ada' } },
      { limit: 100 },
    );
    expect(omitted.asked).toEqual([{ profileId: 'PROFILE#ada', limit: 100 }]);
  });

  it('rejects an empty nextToken as ReportLoadError(no-cursor)', async () => {
    const { client } = fakeClient([
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#a' }], nextToken: '' } },
    ]);
    await expect(
      drainTokenConnection({ client, query: {} as never, ...read }, { limit: 100 }),
    ).rejects.toMatchObject({ name: 'ReportLoadError', failure: 'no-cursor' });
  });

  it('rejects stalled and multi-step cyclic cursors as ReportLoadError(stalled-cursor)', async () => {
    const { client, asked } = fakeClient([
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#a' }], nextToken: 't2' } },
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#b' }], nextToken: 't3' } },
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#c' }], nextToken: 't2' } },
    ]);
    await expect(
      drainTokenConnection({ client, query: {} as never, ...read }, { limit: 100 }),
    ).rejects.toMatchObject({ name: 'ReportLoadError', failure: 'stalled-cursor' });
    expect(asked).toHaveLength(3);
  });

  it('allows finishing on maxPages and rejects before issuing page maxPages + 1', async () => {
    const exact = fakeClient([
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#a' }], nextToken: 't2' } },
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#b' }], nextToken: null } },
    ]);
    const rows = await drainTokenConnection<{ campaignId: string }>(
      { client: exact.client, query: {} as never, ...read },
      { limit: 100, maxPages: 2 },
    );
    expect(rows).toHaveLength(2);
    expect(exact.asked).toHaveLength(2);

    const over = fakeClient([
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#a' }], nextToken: 't2' } },
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#b' }], nextToken: 't3' } },
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#c' }], nextToken: null } },
    ]);
    await expect(
      drainTokenConnection({ client: over.client, query: {} as never, ...read }, { limit: 100, maxPages: 2 }),
    ).rejects.toBeInstanceOf(TokenPageLimitError);
    expect(over.asked).toHaveLength(2);
  });

  it('wraps structural errors as malformed-page and propagates query errors raw', async () => {
    const malformed = fakeClient([{}]);
    await expect(
      drainTokenConnection({ client: malformed.client, query: {} as never, ...read }, { limit: 100 }),
    ).rejects.toMatchObject({ name: 'ReportLoadError', failure: 'malformed-page' });

    const queryError = new Error('transient network failure');
    const failedClient = { query: async () => ({ error: queryError }) } as never;
    await expect(
      drainTokenConnection({ client: failedClient, query: {} as never, ...read }, { limit: 100 }),
    ).rejects.toBe(queryError);
  });

  it('aborts before issuing a request when the signal is already aborted', async () => {
    const controller = new AbortController();
    controller.abort();
    const { client, asked } = fakeClient([
      { listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#a' }], nextToken: null } },
    ]);
    await expect(
      drainTokenConnection({ client, query: {} as never, ...read, signal: controller.signal }, { limit: 100 }),
    ).rejects.toSatisfy((error) => error instanceof ReportLoadError && error.failure === 'aborted');
    expect(asked).toHaveLength(0);
  });
});
