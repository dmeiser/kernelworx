import { describe, expect, it } from 'vitest';
import { act, render, renderHook, waitFor } from '@testing-library/react';
import { ApolloClient, ApolloLink, InMemoryCache, Observable } from '@apollo/client';
import { ApolloProvider, useQuery } from '@apollo/client/react';
import React from 'react';
import { useCompleteMyProfiles, type CompleteMyProfilesResult } from '../../src/hooks/useCompleteMyProfiles';
import { LIST_MY_PROFILES } from '../../src/lib/graphql';
import type { GqlListMyProfilesQuery } from '../../src/types/graphql-generated';

type ProfileRow = GqlListMyProfilesQuery['listMyProfiles']['profiles'][number];

function profileRow(profileId: string, sellerName: string): ProfileRow {
  return {
    __typename: 'SellerProfile',
    profileId,
    ownerAccountId: 'ACCOUNT#owner',
    sellerName,
    createdAt: '2026-01-01T00:00:00Z',
    updatedAt: '2026-01-01T00:00:00Z',
    isOwner: true,
    permissions: [],
    latestCampaign: null,
  };
}

function pageOf(profiles: ProfileRow[], nextToken: string | null): GqlListMyProfilesQuery {
  return {
    listMyProfiles: {
      __typename: 'SellerProfileConnection',
      profiles,
      nextToken,
    },
  };
}

function wrapperFor(client: ApolloClient) {
  return ({ children }: { children: React.ReactNode }) => (
    <ApolloProvider client={client}>{children}</ApolloProvider>
  );
}

describe('useCompleteMyProfiles', () => {
  it('reports hasCompletePages: false when no first page has been loaded yet', () => {
    const client = new ApolloClient({
      link: ApolloLink.empty(),
      cache: new InMemoryCache(),
    });

    const { result } = renderHook(() => useCompleteMyProfiles(undefined), { wrapper: wrapperFor(client) });

    expect(result.current.profiles).toEqual([]);
    expect(result.current.loadingRest).toBe(false);
    expect(result.current.failedRest).toBe(false);
    expect(result.current.hasCompletePages).toBe(false);
  });

  it('merges fresh first-page rows with prior continuation rows during and after a failed re-drain', async () => {
    let page2Calls = 0;
    const link = new ApolloLink(() => {
      page2Calls += 1;
      return new Observable((observer) => {
        queueMicrotask(() => {
          if (page2Calls === 1) {
            observer.next({
              data: pageOf([profileRow('PROFILE#cont', 'Continuation Scout')], null),
            });
            observer.complete();
          } else {
            observer.error(new Error('page 2 failed'));
          }
        });
      });
    });
    const client = new ApolloClient({ link, cache: new InMemoryCache() });

    const sourceA = pageOf([profileRow('PROFILE#a1', 'A1'), profileRow('PROFILE#removed', 'Removed')], 'tok-2');
    const sourceB = pageOf([profileRow('PROFILE#a1', 'A1 Updated'), profileRow('PROFILE#b1', 'B1 New')], 'tok-2');

    const { result, rerender } = renderHook(
      ({ firstPage }: { firstPage: GqlListMyProfilesQuery | undefined }) => useCompleteMyProfiles(firstPage),
      { initialProps: { firstPage: sourceA }, wrapper: wrapperFor(client) },
    );

    await waitFor(() => expect(result.current.hasCompletePages).toBe(true));
    expect(result.current.profiles.map((p) => `${p.profileId}:${p.sellerName}`)).toEqual([
      'PROFILE#a1:A1',
      'PROFILE#removed:Removed',
      'PROFILE#cont:Continuation Scout',
    ]);

    act(() => {
      rerender({ firstPage: sourceB });
    });

    // Immediately during re-drain, fresh sourceB page-1 rows replace sourceA page-1 rows
    // while keeping prior continuation rows.
    expect(result.current.loadingRest).toBe(true);
    expect(result.current.profiles.map((p) => `${p.profileId}:${p.sellerName}`)).toEqual([
      'PROFILE#a1:A1 Updated',
      'PROFILE#b1:B1 New',
      'PROFILE#cont:Continuation Scout',
    ]);

    await waitFor(() => expect(result.current.failedRest).toBe(true));
    expect(result.current.loadingRest).toBe(false);
    expect(result.current.profiles.map((p) => `${p.profileId}:${p.sellerName}`)).toEqual([
      'PROFILE#a1:A1 Updated',
      'PROFILE#b1:B1 New',
      'PROFILE#cont:Continuation Scout',
    ]);
  });
  it('coalesces a refresh first-page change into a single continuation drain', async () => {
    let page2Calls = 0;
    const link = new ApolloLink(() => {
      page2Calls += 1;
      return new Observable((observer) => {
        queueMicrotask(() => {
          observer.next({
            data: pageOf([profileRow('PROFILE#cont', 'Continuation Scout')], null),
          });
          observer.complete();
        });
      });
    });
    const client = new ApolloClient({ link, cache: new InMemoryCache() });

    const sourceA = pageOf([profileRow('PROFILE#a1', 'A1')], 'tok-2');
    const sourceB = pageOf([profileRow('PROFILE#a1', 'A1 Updated')], 'tok-2');

    const { result, rerender } = renderHook(
      ({ firstPage }: { firstPage: GqlListMyProfilesQuery | undefined }) => useCompleteMyProfiles(firstPage),
      { initialProps: { firstPage: sourceA }, wrapper: wrapperFor(client) },
    );

    await waitFor(() => expect(result.current.hasCompletePages).toBe(true));
    await waitFor(() => expect(result.current.loadingRest).toBe(false));
    expect(page2Calls).toBe(1);

    const pendingRefresh = result.current.refresh(async () => {
      rerender({ firstPage: sourceB });
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    await act(async () => {
      await pendingRefresh;
    });

    await waitFor(() => expect(result.current.loadingRest).toBe(false));
    expect(result.current.failedRest).toBe(false);
    expect(result.current.profiles.map((p) => `${p.profileId}:${p.sellerName}`)).toEqual([
      'PROFILE#a1:A1 Updated',
      'PROFILE#cont:Continuation Scout',
    ]);
    expect(page2Calls).toBe(2);
  });

  it('re-drains continuation pages on refresh when the first page reference is unchanged', async () => {
    let page2Calls = 0;
    const link = new ApolloLink(() => {
      page2Calls += 1;
      return new Observable((observer) => {
        queueMicrotask(() => {
          observer.next({
            data: pageOf([profileRow('PROFILE#cont', `Continuation ${page2Calls}`)], null),
          });
          observer.complete();
        });
      });
    });
    const client = new ApolloClient({ link, cache: new InMemoryCache() });
    const sourceA = pageOf([profileRow('PROFILE#a1', 'A1')], 'tok-2');

    const { result } = renderHook(() => useCompleteMyProfiles(sourceA), {
      wrapper: wrapperFor(client),
    });

    await waitFor(() => expect(result.current.hasCompletePages).toBe(true));
    expect(page2Calls).toBe(1);

    await act(async () => {
      await result.current.refresh(() => Promise.resolve());
    });

    await waitFor(() => expect(result.current.loadingRest).toBe(false));
    await waitFor(() => expect(result.current.profiles[1]?.sellerName).toBe('Continuation 2'));
    expect(page2Calls).toBe(2);
  });
  it('coalesces a microtask-only Apollo refetch into a single continuation drain', async () => {
    let page2Calls = 0;
    let page1Calls = 0;
    const sourceA = pageOf([profileRow('PROFILE#a1', 'A1')], 'tok-2');
    const sourceB = pageOf([profileRow('PROFILE#a1', 'A1 Updated')], 'tok-2');
    const link = new ApolloLink((operation) => {
      return new Observable((observer) => {
        queueMicrotask(() => {
          if (operation.variables.nextToken) {
            page2Calls += 1;
            observer.next({
              data: pageOf([profileRow('PROFILE#cont', 'Continuation Scout')], null),
            });
          } else {
            page1Calls += 1;
            observer.next({ data: page1Calls === 1 ? sourceA : sourceB });
          }
          observer.complete();
        });
      });
    });
    const client = new ApolloClient({ link, cache: new InMemoryCache() });
    let latest: CompleteMyProfilesResult | undefined;
    let refetchFirst: (() => Promise<unknown>) | undefined;

    function Harness() {
      const query = useQuery<GqlListMyProfilesQuery>(LIST_MY_PROFILES, { fetchPolicy: 'network-only' });
      refetchFirst = () => query.refetch();
      latest = useCompleteMyProfiles(query.data);
      return null;
    }

    render(
      <ApolloProvider client={client}>
        <Harness />
      </ApolloProvider>,
    );

    await waitFor(() => expect(latest?.hasCompletePages).toBe(true));
    await waitFor(() => expect(latest?.loadingRest).toBe(false));
    expect(page2Calls).toBe(1);
    expect(page1Calls).toBe(1);

    await act(async () => {
      await latest!.refresh(() => refetchFirst!());
    });

    await waitFor(() => expect(latest?.loadingRest).toBe(false));
    expect(latest?.failedRest).toBe(false);
    expect(page1Calls).toBe(2);
    expect(latest?.profiles.map((p) => `${p.profileId}:${p.sellerName}`)).toEqual([
      'PROFILE#a1:A1 Updated',
      'PROFILE#cont:Continuation Scout',
    ]);
    expect(page2Calls).toBe(2);
  });

  it('routes an empty-string nextToken cursor to failedRest without fetching continuation pages', async () => {
    let page2Calls = 0;
    const link = new ApolloLink(() => {
      page2Calls += 1;
      return new Observable((observer) => {
        observer.next({ data: pageOf([profileRow('PROFILE#cont', 'Continuation Scout')], null) });
        observer.complete();
      });
    });
    const client = new ApolloClient({ link, cache: new InMemoryCache() });
    const page1Only = pageOf([profileRow('PROFILE#a1', 'A1')], '');

    const { result } = renderHook(() => useCompleteMyProfiles(page1Only), {
      wrapper: wrapperFor(client),
    });

    await waitFor(() => expect(result.current.failedRest).toBe(true));
    expect(result.current.loadingRest).toBe(false);
    expect(result.current.hasCompletePages).toBe(false);
    expect(result.current.profiles.map((p) => p.profileId)).toEqual(['PROFILE#a1']);
    expect(page2Calls).toBe(0);
  });
});
