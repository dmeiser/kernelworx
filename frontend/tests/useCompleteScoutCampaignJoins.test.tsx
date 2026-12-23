import { describe, expect, it } from 'vitest';
import { render, waitFor } from '@testing-library/react';
import { ApolloClient, ApolloLink, InMemoryCache, Observable } from '@apollo/client';
import { ApolloProvider } from '@apollo/client/react';
import {
  useCompleteScoutCampaignJoins,
  type CompleteScoutCampaignJoinsState,
} from '../src/hooks/useCompleteScoutCampaignJoins';
import type { GqlListScoutCampaignJoinsQuery } from '../src/types/graphql-generated';

type FirstPage = GqlListScoutCampaignJoinsQuery['listCampaignsByProfile'];
type CampaignRow = FirstPage['campaigns'][number];

function joinRow(campaignId: string): CampaignRow {
  return {
    __typename: 'Campaign',
    campaignId,
    campaignName: campaignId,
    campaignYear: 2026,
    isActive: true,
    unitCampaignId: `UNITCAMP#${campaignId}`,
  };
}

function pageOf(campaigns: CampaignRow[], nextToken: string | null): FirstPage {
  return { __typename: 'CampaignConnection', campaigns, nextToken };
}

interface Snapshot {
  campaignIds: string[];
  loadingRest: boolean;
  failedRest: boolean;
}

function snapshotOf(state: CompleteScoutCampaignJoinsState): Snapshot {
  return {
    campaignIds: state.campaigns.map((c) => c.campaignId),
    loadingRest: state.loadingRest,
    failedRest: state.failedRest,
  };
}

function makeDeferredClient() {
  const pending: Array<{
    cursor: string;
    resolve: (campaigns: CampaignRow[], nextToken?: string | null) => void;
    reject: (error: Error) => void;
  }> = [];
  const link = new ApolloLink((operation) => {
    const cursor = String(operation.variables.nextToken ?? '');
    return new Observable((observer) => {
      pending.push({
        cursor,
        resolve: (campaigns, nextToken = null) => {
          observer.next({
            data: { listCampaignsByProfile: pageOf(campaigns, nextToken) },
          });
          observer.complete();
        },
        reject: (error) => observer.error(error),
      });
    });
  });
  const client = new ApolloClient({ cache: new InMemoryCache(), link });
  return { client, pending };
}

function Probe({
  firstPage,
  profileId,
  limit = 100,
  onRender,
}: {
  firstPage: FirstPage | undefined;
  profileId: string;
  limit?: number;
  onRender: (snapshot: Snapshot) => void;
}) {
  const state = useCompleteScoutCampaignJoins(firstPage, profileId, limit);
  onRender(snapshotOf(state));
  return null;
}

describe('useCompleteScoutCampaignJoins', () => {
  it('reports loadingRest: true on the first render when nextToken requires draining', async () => {
    const { client, pending } = makeDeferredClient();
    const renders: Snapshot[] = [];
    const firstPage = pageOf([joinRow('c1')], 'cursor-1');

    render(
      <ApolloProvider client={client}>
        <Probe firstPage={firstPage} profileId="PROFILE#ada" onRender={(s) => renders.push(s)} />
      </ApolloProvider>,
    );

    expect(renders[0]).toEqual({ campaignIds: ['c1'], loadingRest: true, failedRest: false });
    await waitFor(() => expect(pending).toHaveLength(1));

    pending[0].resolve([joinRow('c2')], null);
    await waitFor(() => {
      expect(renders.at(-1)).toEqual({
        campaignIds: ['c1', 'c2'],
        loadingRest: false,
        failedRest: false,
      });
    });
  });

  it('reports loadingRest: true and new first-page campaigns when nextToken changes for the same profile', async () => {
    const { client, pending } = makeDeferredClient();
    const renders: Snapshot[] = [];

    const { rerender } = render(
      <ApolloProvider client={client}>
        <Probe
          firstPage={pageOf([joinRow('c1')], 'cursor-1')}
          profileId="PROFILE#ada"
          onRender={(s) => renders.push(s)}
        />
      </ApolloProvider>,
    );

    await waitFor(() => expect(pending).toHaveLength(1));
    pending[0].resolve([joinRow('c2')], null);
    await waitFor(() => {
      expect(renders.at(-1)).toEqual({
        campaignIds: ['c1', 'c2'],
        loadingRest: false,
        failedRest: false,
      });
    });

    const beforeRefetch = renders.length;
    rerender(
      <ApolloProvider client={client}>
        <Probe
          firstPage={pageOf([joinRow('c10')], 'cursor-2')}
          profileId="PROFILE#ada"
          onRender={(s) => renders.push(s)}
        />
      </ApolloProvider>,
    );

    const afterRefetch = renders.slice(beforeRefetch);
    expect(afterRefetch.length).toBeGreaterThan(0);
    expect(afterRefetch[0]).toEqual({
      campaignIds: ['c10'],
      loadingRest: true,
      failedRest: false,
    });
    expect(afterRefetch.some((s) => !s.loadingRest && s.campaignIds.includes('c2'))).toBe(false);

    await waitFor(() => expect(pending).toHaveLength(2));
    pending[1].resolve([joinRow('c20')], null);
    await waitFor(() => {
      expect(renders.at(-1)).toEqual({
        campaignIds: ['c10', 'c20'],
        loadingRest: false,
        failedRest: false,
      });
    });
  });

  it('does not trigger an extra state update on single-page loads and clears stale state when returning to single-page', async () => {
    const { client, pending } = makeDeferredClient();
    const singleRenders: Snapshot[] = [];

    const { rerender } = render(
      <ApolloProvider client={client}>
        <Probe
          firstPage={pageOf([joinRow('only')], null)}
          profileId="PROFILE#ada"
          onRender={(s) => singleRenders.push(s)}
        />
      </ApolloProvider>,
    );

    expect(singleRenders).toEqual([{ campaignIds: ['only'], loadingRest: false, failedRest: false }]);
    expect(pending).toHaveLength(0);

    // Transition to a multi-page walk, complete it, then return to a single-page result.
    rerender(
      <ApolloProvider client={client}>
        <Probe
          firstPage={pageOf([joinRow('p1')], 'cursor-1')}
          profileId="PROFILE#ada"
          onRender={(s) => singleRenders.push(s)}
        />
      </ApolloProvider>,
    );
    await waitFor(() => expect(pending).toHaveLength(1));
    pending[0].resolve([joinRow('p2')], null);
    await waitFor(() => {
      expect(singleRenders.at(-1)).toEqual({
        campaignIds: ['p1', 'p2'],
        loadingRest: false,
        failedRest: false,
      });
    });

    rerender(
      <ApolloProvider client={client}>
        <Probe
          firstPage={pageOf([joinRow('fresh')], null)}
          profileId="PROFILE#ada"
          onRender={(s) => singleRenders.push(s)}
        />
      </ApolloProvider>,
    );
    expect(singleRenders.at(-1)).toEqual({
      campaignIds: ['fresh'],
      loadingRest: false,
      failedRest: false,
    });
  });

  it('reports loadingRest: false when profileId is empty even if nextToken is non-null', () => {
    const { client, pending } = makeDeferredClient();
    const renders: Snapshot[] = [];

    render(
      <ApolloProvider client={client}>
        <Probe
          firstPage={pageOf([joinRow('c1')], 'cursor-1')}
          profileId=""
          onRender={(s) => renders.push(s)}
        />
      </ApolloProvider>,
    );

    expect(renders).toEqual([{ campaignIds: ['c1'], loadingRest: false, failedRest: false }]);
    expect(pending).toHaveLength(0);
  });
});
