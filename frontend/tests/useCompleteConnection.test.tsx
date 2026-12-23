
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import { useMemo } from 'react';
import { ApolloClient, ApolloLink, InMemoryCache, Observable } from '@apollo/client';
import { ErrorLink } from '@apollo/client/link/error';
import { ApolloProvider, useQuery } from '@apollo/client/react';
import { MockedProvider } from '@apollo/client/testing/react';
import { GraphQLError } from 'graphql';
import { useCompleteConnection } from '../src/hooks/useCompleteConnection';
import { handleApolloError } from '../src/lib/apollo';
import { LIST_UNIT_CAMPAIGN_ROSTER } from '../src/lib/graphql';
import { membershipFixture } from './helpers/unitFixtures';
import type { GqlListUnitCampaignRosterQuery } from '../src/types/graphql-generated';

const CAMPAIGN_ID = 'UNITCAMP#pack-3149-fall';
const FIRST_PAGE = { unitCampaignId: CAMPAIGN_ID, status: undefined, page: { limit: 2 } };
const REST_PAGE = { unitCampaignId: CAMPAIGN_ID, status: undefined, page: { limit: 2, cursor: 'cursor-1' } };

function connection(items: readonly unknown[], endCursor: string | null, hasNextPage: boolean) {
  return {
    __typename: 'UnitCampaignMembershipConnection',
    items,
    pageInfo: { __typename: 'PageInfo', endCursor, hasNextPage },
  };
}

function firstPageMock() {
  return {
    request: { query: LIST_UNIT_CAMPAIGN_ROSTER, variables: FIRST_PAGE },
    result: {
      data: { unitCampaignRoster: connection([membershipFixture({ profileId: 'PROFILE#one' })], 'cursor-1', true) },
    },
  };
}

function restMock(fail = false) {
  return {
    request: { query: LIST_UNIT_CAMPAIGN_ROSTER, variables: REST_PAGE },
    ...(fail
      ? { error: new GraphQLError('the roster read dropped') }
      : { result: { data: { unitCampaignRoster: connection([membershipFixture({ profileId: 'PROFILE#two' })], null, false) } } }),
  };
}

function Probe() {
  const query = useQuery<GqlListUnitCampaignRosterQuery>(LIST_UNIT_CAMPAIGN_ROSTER, { variables: FIRST_PAGE });
  const read = useMemo(
    () => ({ query: LIST_UNIT_CAMPAIGN_ROSTER, field: 'unitCampaignRoster', limit: 2, variables: { unitCampaignId: CAMPAIGN_ID } }),
    [],
  );
  const rest = useCompleteConnection(query.data?.unitCampaignRoster, read);
  const second = rest.items[1];
  return (
    <div>
      <span data-testid="rest-count">{rest.items.length}</span>
      <span data-testid="rest-failed">{String(rest.failedRest)}</span>
      <span data-testid="rest-second-name">{second ? (second as { scoutName?: string }).scoutName ?? '' : ''}</span>
      <button type="button" data-testid="rest-retry" onClick={rest.retry}>
        Try again
      </button>
      <button
        type="button"
        data-testid="rest-refresh"
        onClick={() => void rest.refresh(() => query.refetch()).catch(() => undefined)}
      >
        Refresh
      </button>
    </div>
  );
}

function renderProbe(mocks: unknown[]) {
  render(
    <MockedProvider mocks={mocks as never}>
      <Probe />
    </MockedProvider>,
  );
}

describe('useCompleteConnection', () => {
  it('hands back the rows past the first page, in order', async () => {
    renderProbe([firstPageMock(), restMock()]);

    await waitFor(() => expect(screen.getByTestId('rest-count').textContent).toBe('2'));
    expect(screen.getByTestId('rest-failed').textContent).toBe('false');
  });

  it('says the list is short when the first page promises more and names no way to reach it', async () => {
    renderProbe([
      {
        request: { query: LIST_UNIT_CAMPAIGN_ROSTER, variables: FIRST_PAGE },
        result: { data: { unitCampaignRoster: connection([membershipFixture({ profileId: 'PROFILE#one' })], null, true) } },
      },
    ]);

    await waitFor(() => expect(screen.getByTestId('rest-failed').textContent).toBe('true'));
    expect(screen.getByTestId('rest-count').textContent).toBe('1');
  });

  it('says the list is short when the continuation failed, and reads it again when asked', async () => {
    renderProbe([firstPageMock(), restMock(true), restMock()]);

    await waitFor(() => expect(screen.getByTestId('rest-failed').textContent).toBe('true'));
    expect(screen.getByTestId('rest-count').textContent).toBe('1');

    act(() => screen.getByTestId('rest-retry').click());

    await waitFor(() => expect(screen.getByTestId('rest-count').textContent).toBe('2'));
    expect(screen.getByTestId('rest-failed').textContent).toBe('false');
  });

  it('re-drains continuation pages on refresh even when the first page is unchanged', async () => {
    renderProbe([
      firstPageMock(),
      {
        request: { query: LIST_UNIT_CAMPAIGN_ROSTER, variables: REST_PAGE },
        result: {
          data: {
            unitCampaignRoster: connection([membershipFixture({ profileId: 'PROFILE#two', scoutName: 'Before' })], null, false),
          },
        },
      },
      firstPageMock(),
      {
        request: { query: LIST_UNIT_CAMPAIGN_ROSTER, variables: REST_PAGE },
        result: {
          data: {
            unitCampaignRoster: connection([membershipFixture({ profileId: 'PROFILE#two', scoutName: 'After' })], null, false),
          },
        },
      },
    ]);

    await waitFor(() => expect(screen.getByTestId('rest-second-name').textContent).toBe('Before'));

    act(() => screen.getByTestId('rest-refresh').click());

    await waitFor(() => expect(screen.getByTestId('rest-second-name').textContent).toBe('After'));
  });

  it('still re-drains continuation pages when the first-page refetch rejects', async () => {
    renderProbe([
      firstPageMock(),
      {
        request: { query: LIST_UNIT_CAMPAIGN_ROSTER, variables: REST_PAGE },
        result: {
          data: {
            unitCampaignRoster: connection([membershipFixture({ profileId: 'PROFILE#two', scoutName: 'Initial' })], null, false),
          },
        },
      },
      {
        request: { query: LIST_UNIT_CAMPAIGN_ROSTER, variables: FIRST_PAGE },
        error: new GraphQLError('first page temporarily failed'),
      },
      {
        request: { query: LIST_UNIT_CAMPAIGN_ROSTER, variables: REST_PAGE },
        result: {
          data: {
            unitCampaignRoster: connection([membershipFixture({ profileId: 'PROFILE#two', scoutName: 'Refreshed' })], null, false),
          },
        },
      },
    ]);

    await waitFor(() => expect(screen.getByTestId('rest-second-name').textContent).toBe('Initial'));

    act(() => screen.getByTestId('rest-refresh').click());

    await waitFor(() => expect(screen.getByTestId('rest-second-name').textContent).toBe('Refreshed'));
  });

  it('aborts an in-flight pagination walk and issues no further pages when filters change', async () => {
    const requestedCursors: string[] = [];
    const signalsByCursor = new Map<string, AbortSignal | undefined>();
    const resolvers = new Map<string, (data: unknown) => void>();

    const link = new ApolloLink((operation) => {
      const cursor = (operation.variables as { page?: { cursor?: string } }).page?.cursor ?? 'first';
      const signal = (operation.getContext().fetchOptions as { signal?: AbortSignal } | undefined)?.signal;
      requestedCursors.push(cursor);
      signalsByCursor.set(cursor, signal);
      return new Observable((observer) => {
        resolvers.set(cursor, (data) => {
          observer.next({ data: data as Record<string, unknown> });
          observer.complete();
        });
      });
    });

    const client = new ApolloClient({ link, cache: new InMemoryCache() });

    function FilterProbe({ status }: { status: string }) {
      const firstPage = useMemo(
        () =>
          connection([membershipFixture({ profileId: `PROFILE#${status}-1`, scoutName: `${status}-1` })], `${status}-cursor-1`, true),
        [status],
      );
      const read = useMemo(
        () => ({ query: LIST_UNIT_CAMPAIGN_ROSTER, field: 'unitCampaignRoster', limit: 2, variables: { unitCampaignId: CAMPAIGN_ID, status } }),
        [status],
      );
      const rest = useCompleteConnection(firstPage, read);
      return (
        <div>
          <span data-testid="filter-count">{rest.items.length}</span>
          <span data-testid="filter-failed">{String(rest.failedRest)}</span>
          <span data-testid="filter-loading">{String(rest.loadingRest)}</span>
        </div>
      );
    }

    const { rerender } = render(
      <ApolloProvider client={client}>
        <FilterProbe status="ACTIVE" />
      </ApolloProvider>,
    );

    await waitFor(() => expect(requestedCursors).toEqual(['ACTIVE-cursor-1']));
    const firstSignal = signalsByCursor.get('ACTIVE-cursor-1');
    expect(firstSignal).toBeInstanceOf(AbortSignal);
    expect(firstSignal?.aborted).toBe(false);

    rerender(
      <ApolloProvider client={client}>
        <FilterProbe status="INACTIVE" />
      </ApolloProvider>,
    );

    await waitFor(() => expect(requestedCursors).toEqual(['ACTIVE-cursor-1', 'INACTIVE-cursor-1']));
    expect(firstSignal?.aborted).toBe(true);

    // Resolve the superseded page with another cursor; no ACTIVE-cursor-2 should ever be requested.
    act(() => {
      resolvers.get('ACTIVE-cursor-1')?.({
        unitCampaignRoster: connection(
          [membershipFixture({ profileId: 'PROFILE#ACTIVE-2', scoutName: 'ACTIVE-2' })],
          'ACTIVE-cursor-2',
          true,
        ),
      });
    });

    await waitFor(() => expect(resolvers.has('INACTIVE-cursor-1')).toBe(true));
    expect(requestedCursors).toEqual(['ACTIVE-cursor-1', 'INACTIVE-cursor-1']);
    expect(screen.getByTestId('filter-failed').textContent).toBe('false');

    // Completing the new filter's walk updates state cleanly.
    act(() => {
      resolvers.get('INACTIVE-cursor-1')?.({
        unitCampaignRoster: connection(
          [membershipFixture({ profileId: 'PROFILE#INACTIVE-2', scoutName: 'INACTIVE-2' })],
          null,
          false,
        ),
      });
    });

    await waitFor(() => expect(screen.getByTestId('filter-count').textContent).toBe('2'));
    expect(screen.getByTestId('filter-loading').textContent).toBe('false');
    expect(screen.getByTestId('filter-failed').textContent).toBe('false');
  });

  it('aborts an in-flight pagination walk and issues no further pages on unmount', async () => {
    const requestedCursors: string[] = [];
    const signalsByCursor = new Map<string, AbortSignal | undefined>();
    const resolvers = new Map<string, (data: unknown) => void>();

    const link = new ApolloLink((operation) => {
      const cursor = (operation.variables as { page?: { cursor?: string } }).page?.cursor ?? 'first';
      const signal = (operation.getContext().fetchOptions as { signal?: AbortSignal } | undefined)?.signal;
      requestedCursors.push(cursor);
      signalsByCursor.set(cursor, signal);
      return new Observable((observer) => {
        resolvers.set(cursor, (data) => {
          observer.next({ data: data as Record<string, unknown> });
          observer.complete();
        });
      });
    });

    const client = new ApolloClient({ link, cache: new InMemoryCache() });

    function UnmountProbe() {
      const firstPage = useMemo(
        () => connection([membershipFixture({ profileId: 'PROFILE#one', scoutName: 'One' })], 'cursor-1', true),
        [],
      );
      const read = useMemo(
        () => ({ query: LIST_UNIT_CAMPAIGN_ROSTER, field: 'unitCampaignRoster', limit: 2, variables: { unitCampaignId: CAMPAIGN_ID } }),
        [],
      );
      useCompleteConnection(firstPage, read);
      return <div data-testid="unmount-probe" />;
    }

    const { unmount } = render(
      <ApolloProvider client={client}>
        <UnmountProbe />
      </ApolloProvider>,
    );

    await waitFor(() => expect(requestedCursors).toEqual(['cursor-1']));
    const signal = signalsByCursor.get('cursor-1');
    expect(signal).toBeInstanceOf(AbortSignal);
    expect(signal?.aborted).toBe(false);

    unmount();
    expect(signal?.aborted).toBe(true);

    // Resolving the aborted request must not trigger cursor-2.
    act(() => {
      resolvers.get('cursor-1')?.({
        unitCampaignRoster: connection(
          [membershipFixture({ profileId: 'PROFILE#two', scoutName: 'Two' })],
          'cursor-2',
          true,
        ),
      });
    });

    await Promise.resolve();
    await Promise.resolve();
    expect(requestedCursors).toEqual(['cursor-1']);
  });

  it('does not dispatch graphql-error through ErrorLink when an in-flight walk is aborted', async () => {
    const errorEvents: Event[] = [];
    const onGraphQLError = (event: Event) => errorEvents.push(event);
    window.addEventListener('graphql-error', onGraphQLError);

    try {
      const link = new ApolloLink((operation) => {
        const signal = (operation.getContext().fetchOptions as { signal?: AbortSignal } | undefined)?.signal;
        return new Observable((observer) => {
          const onAbort = () => {
            observer.error(new DOMException('The operation was aborted.', 'AbortError'));
          };
          if (signal?.aborted) {
            onAbort();
            return;
          }
          signal?.addEventListener('abort', onAbort);
          return () => signal?.removeEventListener('abort', onAbort);
        });
      });

      const client = new ApolloClient({
        link: ApolloLink.from([new ErrorLink(handleApolloError), link]),
        cache: new InMemoryCache(),
      });

      function AbortErrorProbe() {
        const firstPage = useMemo(
          () => connection([membershipFixture({ profileId: 'PROFILE#one', scoutName: 'One' })], 'cursor-1', true),
          [],
        );
        const read = useMemo(
          () => ({ query: LIST_UNIT_CAMPAIGN_ROSTER, field: 'unitCampaignRoster', limit: 2, variables: { unitCampaignId: CAMPAIGN_ID } }),
          [],
        );
        useCompleteConnection(firstPage, read);
        return <div data-testid="abort-error-probe" />;
      }

      const { unmount } = render(
        <ApolloProvider client={client}>
          <AbortErrorProbe />
        </ApolloProvider>,
      );

      await Promise.resolve();
      unmount();
      await Promise.resolve();
      await Promise.resolve();

      expect(errorEvents).toEqual([]);
    } finally {
      window.removeEventListener('graphql-error', onGraphQLError);
    }
  });

  it('preserves the items array reference across re-renders when firstPage items and rest.items are unchanged', async () => {
    const first = membershipFixture({ profileId: 'PROFILE#one', scoutName: 'One' });
    const second = membershipFixture({ profileId: 'PROFILE#two', scoutName: 'Two' });
    const third = membershipFixture({ profileId: 'PROFILE#three', scoutName: 'Three' });
    const initialPage = connection([first], 'cursor-1', true);
    const updatedPage = connection([third], 'cursor-1', true);

    const link = new ApolloLink(() =>
      new Observable((observer) => {
        observer.next({
          data: {
            unitCampaignRoster: connection([second], null, false),
          },
        });
        observer.complete();
      }),
    );
    const client = new ApolloClient({ link, cache: new InMemoryCache() });

    const observedItems: unknown[][] = [];
    function IdentityProbe({
      firstPage,
      tick,
    }: {
      firstPage: ReturnType<typeof connection> | undefined;
      tick: number;
    }) {
      const read = useMemo(
        () => ({ query: LIST_UNIT_CAMPAIGN_ROSTER, field: 'unitCampaignRoster', limit: 2, variables: { unitCampaignId: CAMPAIGN_ID } }),
        [],
      );
      const result = useCompleteConnection(firstPage, read);
      observedItems.push(result.items);
      return (
        <div>
          <span data-testid="identity-tick">{tick}</span>
          <span data-testid="identity-count">{result.items.length}</span>
          <span data-testid="identity-loading">{String(result.loadingRest)}</span>
        </div>
      );
    }

    const { rerender } = render(
      <ApolloProvider client={client}>
        <IdentityProbe firstPage={initialPage} tick={0} />
      </ApolloProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('identity-count').textContent).toBe('2');
      expect(screen.getByTestId('identity-loading').textContent).toBe('false');
    });
    const settledItems = observedItems[observedItems.length - 1];
    expect(settledItems).toEqual([first, second]);

    // Unrelated parent re-render with unchanged firstPage and rest.items.
    rerender(
      <ApolloProvider client={client}>
        <IdentityProbe firstPage={initialPage} tick={1} />
      </ApolloProvider>,
    );
    await waitFor(() => expect(screen.getByTestId('identity-tick').textContent).toBe('1'));
    expect(observedItems[observedItems.length - 1]).toBe(settledItems);

    // New firstPage.items produces an updated items array, which stays stable across unrelated re-renders.
    rerender(
      <ApolloProvider client={client}>
        <IdentityProbe firstPage={updatedPage} tick={2} />
      </ApolloProvider>,
    );
    await waitFor(() => {
      expect(screen.getByTestId('identity-tick').textContent).toBe('2');
      expect(screen.getByTestId('identity-loading').textContent).toBe('false');
    });
    const updatedItems = observedItems[observedItems.length - 1];
    expect(updatedItems).toEqual([third, second]);
    expect(updatedItems).not.toBe(settledItems);

    rerender(
      <ApolloProvider client={client}>
        <IdentityProbe firstPage={updatedPage} tick={3} />
      </ApolloProvider>,
    );
    await waitFor(() => expect(screen.getByTestId('identity-tick').textContent).toBe('3'));
    expect(observedItems[observedItems.length - 1]).toBe(updatedItems);

    // Undefined firstPage also keeps a stable empty items reference across unrelated re-renders.
    rerender(
      <ApolloProvider client={client}>
        <IdentityProbe firstPage={undefined} tick={4} />
      </ApolloProvider>,
    );
    await waitFor(() => {
      expect(screen.getByTestId('identity-tick').textContent).toBe('4');
      expect(screen.getByTestId('identity-count').textContent).toBe('0');
    });
    const emptyItems = observedItems[observedItems.length - 1];
    expect(emptyItems).toEqual([]);

    rerender(
      <ApolloProvider client={client}>
        <IdentityProbe firstPage={undefined} tick={5} />
      </ApolloProvider>,
    );
    await waitFor(() => expect(screen.getByTestId('identity-tick').textContent).toBe('5'));
    expect(observedItems[observedItems.length - 1]).toBe(emptyItems);
  });

  it('routes every mutating consumer refresh through complete.refresh(() => query.refetch())', () => {
    const consumers: readonly { file: string; required: readonly string[]; forbidden: readonly RegExp[] }[] = [
      {
        file: 'src/pages/UnitsPage.tsx',
        required: ['completeUnits.refresh(() => unitList.refetch())'],
        forbidden: [/onRedeemed=\{unitList\.refetch\}/, /onCreated=\{unitList\.refetch\}/],
      },
      {
        file: 'src/components/UnitAccessPanel.tsx',
        required: [
          'refreshAdminsConn(() => refetchAdminsQuery())',
          'refreshInvitesConn(() => refetchInvitesQuery())',
        ],
        forbidden: [/refetchAdmins:\s*admins\.refetch/, /refetchInvites:\s*invites\.refetch/],
      },
      {
        file: 'src/components/UnitCampaignsPanel.tsx',
        required: ['refreshCampaignsConn(() => refetchCampaignsQuery())'],
        forbidden: [/refreshQuery\((?:campaigns\.refetch|refetchCampaigns)\)/],
      },
      {
        file: 'src/components/UnitRosterPanel.tsx',
        required: ['completeRoster.refresh(() => roster.refetch())'],
        forbidden: [/refreshQuery\(roster\.refetch\)/],
      },
      {
        file: 'src/components/ScoutCustodyPanel.tsx',
        required: [
          'completeBalances.refresh(() => balances.refetch())',
          'completePositions.refresh(() => positions.refetch())',
        ],
        forbidden: [/useCustodyWrites\([^)]*(?:balances|positions)\.refetch/],
      },
      {
        file: 'src/components/OrderFulfillmentPanel.tsx',
        required: ['completeAdmin.refresh(() => admin.refetch())'],
        forbidden: [/await\s+admin\.refetch\(\)/],
      },
      {
        file: 'src/components/showSell/AllocationEditor.tsx',
        required: ['campaignAllocations.refresh(() => allocations.refetch())'],
        forbidden: [/refreshQuery\(\(\) => allocations\.refetch\(\)\)/],
      },
      {
        file: 'src/components/showSell/SignupWorkBoard.tsx',
        required: ['allSignups.refresh(() => signups.refetch())'],
        forbidden: [/Promise\.all\(\[signups\.refetch\(\)/],
      },
      {
        file: 'src/components/showSell/SalesDesk.tsx',
        required: [
          'allSales.refresh(() => sales.refetch())',
          'allObligations.refresh(() => obligations.refetch())',
        ],
        forbidden: [/await\s+sales\.refetch\(\)/, /await\s+obligations\.refetch\(\)/],
      },
      {
        file: 'src/components/showSell/FinalizationPanel.tsx',
        required: ['refresh(() => refetch())'],
        forbidden: [/void\s+refetch\(\)/],
      },
      {
        file: 'src/pages/ShowSellEventListPage.tsx',
        required: ['events.refresh(() => eventsQuery.refetch())'],
        forbidden: [/onRefresh=\{\(\) => eventsQuery\.refetch\(\)\}/],
      },
      {
        file: 'src/pages/ShowSellOpportunitiesPage.tsx',
        required: [
          'allOpportunities.refresh(() => opportunities.refetch())',
          'allCommitments.refresh(() => commitments.refetch())',
        ],
        forbidden: [/refreshQuery\(opportunities\.refetch\)/, /refreshQuery\(commitments\.refetch\)/],
      },
      {
        file: 'src/components/InventoryMovementHistory.tsx',
        required: ['refresh(() => movements.refetch())'],
        forbidden: [/void\s+movements\.refetch\(\)/],
      },
    ];

    for (const { file, required, forbidden } of consumers) {
      const source = readFileSync(resolve(process.cwd(), file), 'utf8');
      for (const snippet of required) {
        expect(source, `${file} must route refresh through ${snippet}`).toContain(snippet);
      }
      for (const pattern of forbidden) {
        expect(source, `${file} must not call raw refetch (${pattern})`).not.toMatch(pattern);
      }
    }
  });

  it('ignores stale continuation items synchronously when firstPage changes after a completed drain', async () => {
    const a1 = membershipFixture({ profileId: 'PROFILE#a-1', scoutName: 'A1' });
    const a2 = membershipFixture({ profileId: 'PROFILE#a-2', scoutName: 'A2' });
    const b1 = membershipFixture({ profileId: 'PROFILE#b-1', scoutName: 'B1' });
    const c1 = membershipFixture({ profileId: 'PROFILE#c-1', scoutName: 'C1' });
    const c2 = membershipFixture({ profileId: 'PROFILE#c-2', scoutName: 'C2' });

    const pageA = connection([a1], 'cursor-a', true);
    const pageB = connection([b1], null, false);
    const pageC = connection([c1], 'cursor-c', true);

    const link = new ApolloLink((operation) => {
      const cursor = (operation.variables as { page?: { cursor?: string } }).page?.cursor;
      const item = cursor === 'cursor-c' ? c2 : a2;
      return new Observable((observer) => {
        observer.next({ data: { unitCampaignRoster: connection([item], null, false) } });
        observer.complete();
      });
    });
    const client = new ApolloClient({ link, cache: new InMemoryCache() });

    const renders: { page: string; items: unknown[] }[] = [];
    const itemsFor = (from: number, label: string) =>
      renders
        .slice(from)
        .filter((entry) => entry.page === label)
        .map((entry) => entry.items);

    function SwitchProbe({
      label,
      firstPage,
    }: {
      label: string;
      firstPage: ReturnType<typeof connection> | undefined;
    }) {
      const read = useMemo(
        () => ({ query: LIST_UNIT_CAMPAIGN_ROSTER, field: 'unitCampaignRoster', limit: 2, variables: { unitCampaignId: CAMPAIGN_ID, status: label } }),
        [label],
      );
      const result = useCompleteConnection(firstPage, read);
      renders.push({ page: label, items: result.items });
      return (
        <div>
          <span data-testid="switch-page">{label}</span>
          <span data-testid="switch-count">{result.items.length}</span>
          <span data-testid="switch-loading">{String(result.loadingRest)}</span>
        </div>
      );
    }

    const { rerender } = render(
      <ApolloProvider client={client}>
        <SwitchProbe label="A" firstPage={pageA} />
      </ApolloProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('switch-count').textContent).toBe('2');
      expect(screen.getByTestId('switch-loading').textContent).toBe('false');
    });
    expect(itemsFor(0, 'A').at(-1)).toEqual([a1, a2]);

    // Switch to a cached page without continuation; stale A2 must never appear synchronously.
    const beforeB = renders.length;
    rerender(
      <ApolloProvider client={client}>
        <SwitchProbe label="B" firstPage={pageB} />
      </ApolloProvider>,
    );
    await waitFor(() => {
      expect(screen.getByTestId('switch-page').textContent).toBe('B');
      expect(screen.getByTestId('switch-count').textContent).toBe('1');
    });
    const itemsForB = itemsFor(beforeB, 'B');
    expect(itemsForB.length).toBeGreaterThan(0);
    expect(itemsForB[0]).toEqual([b1]);
    expect(itemsForB.every((items) => !items.includes(a2))).toBe(true);

    // Switch from a drained page A to a cached page C that has its own continuation.
    const beforeBackToA = renders.length;
    rerender(
      <ApolloProvider client={client}>
        <SwitchProbe label="A" firstPage={pageA} />
      </ApolloProvider>,
    );
    await waitFor(() => {
      expect(itemsFor(beforeBackToA, 'A').at(-1)).toEqual([a1, a2]);
      expect(screen.getByTestId('switch-loading').textContent).toBe('false');
    });

    const beforeC = renders.length;
    rerender(
      <ApolloProvider client={client}>
        <SwitchProbe label="C" firstPage={pageC} />
      </ApolloProvider>,
    );
    await waitFor(() => {
      expect(screen.getByTestId('switch-page').textContent).toBe('C');
      expect(screen.getByTestId('switch-count').textContent).toBe('2');
      expect(screen.getByTestId('switch-loading').textContent).toBe('false');
    });
    const itemsForC = itemsFor(beforeC, 'C');
    expect(itemsForC.length).toBeGreaterThan(0);
    expect(itemsForC[0]).toEqual([c1]);
    expect(itemsForC.every((items) => !items.includes(a2))).toBe(true);
    expect(itemsForC.at(-1)).toEqual([c1, c2]);

    // Switch from drained page C to undefined; stale C2 must never appear synchronously.
    const beforeUndefined = renders.length;
    rerender(
      <ApolloProvider client={client}>
        <SwitchProbe label="U" firstPage={undefined} />
      </ApolloProvider>,
    );
    await waitFor(() => {
      expect(screen.getByTestId('switch-page').textContent).toBe('U');
      expect(screen.getByTestId('switch-count').textContent).toBe('0');
    });
    const itemsForU = itemsFor(beforeUndefined, 'U');
    expect(itemsForU.length).toBeGreaterThan(0);
    expect(itemsForU[0]).toEqual([]);
    expect(itemsForU.every((items) => !items.includes(c2))).toBe(true);
  });

  it('gates loadingRest and failedRest synchronously when firstPage changes', async () => {
    const a1 = membershipFixture({ profileId: 'PROFILE#a-1', scoutName: 'A1' });
    const a2 = membershipFixture({ profileId: 'PROFILE#a-2', scoutName: 'A2' });
    const b1 = membershipFixture({ profileId: 'PROFILE#b-1', scoutName: 'B1' });
    const c1 = membershipFixture({ profileId: 'PROFILE#c-1', scoutName: 'C1' });
    const c2 = membershipFixture({ profileId: 'PROFILE#c-2', scoutName: 'C2' });
    const d1 = membershipFixture({ profileId: 'PROFILE#d-1', scoutName: 'D1' });
    const f1 = membershipFixture({ profileId: 'PROFILE#f-1', scoutName: 'F1' });

    const pageA = connection([a1], 'cursor-a', true);
    const pageB = connection([b1], null, false);
    const pageC = connection([c1], 'cursor-c', true);
    const pageNoCursor = connection([d1], null, true);
    const pageFail = connection([f1], 'cursor-fail', true);

    const link = new ApolloLink((operation) => {
      const cursor = (operation.variables as { page?: { cursor?: string } }).page?.cursor;
      return new Observable((observer) => {
        if (cursor === 'cursor-fail') {
          observer.error(new GraphQLError('continuation failed'));
          return;
        }
        const item = cursor === 'cursor-c' ? c2 : a2;
        observer.next({ data: { unitCampaignRoster: connection([item], null, false) } });
        observer.complete();
      });
    });
    const client = new ApolloClient({ link, cache: new InMemoryCache() });

    type Snapshot = { page: string; items: unknown[]; loadingRest: boolean; failedRest: boolean };
    const renders: Snapshot[] = [];
    const rendersFor = (from: number, label: string) =>
      renders.slice(from).filter((entry) => entry.page === label);

    function FlagProbe({
      label,
      firstPage,
    }: {
      label: string;
      firstPage: ReturnType<typeof connection> | undefined;
    }) {
      const read = useMemo(
        () => ({ query: LIST_UNIT_CAMPAIGN_ROSTER, field: 'unitCampaignRoster', limit: 2, variables: { unitCampaignId: CAMPAIGN_ID, status: label } }),
        [label],
      );
      const result = useCompleteConnection(firstPage, read);
      renders.push({
        page: label,
        items: result.items,
        loadingRest: result.loadingRest,
        failedRest: result.failedRest,
      });
      return (
        <div>
          <span data-testid="flag-page">{label}</span>
          <span data-testid="flag-count">{result.items.length}</span>
          <span data-testid="flag-loading">{String(result.loadingRest)}</span>
          <span data-testid="flag-failed">{String(result.failedRest)}</span>
        </div>
      );
    }

    const { rerender } = render(
      <ApolloProvider client={client}>
        <FlagProbe label="A" firstPage={pageA} />
      </ApolloProvider>,
    );
    await waitFor(() => {
      expect(screen.getByTestId('flag-count').textContent).toBe('2');
      expect(screen.getByTestId('flag-loading').textContent).toBe('false');
    });

    // Drained A -> cached C (hasNextPage with cursor): loadingRest must start true synchronously.
    const beforeC = renders.length;
    rerender(
      <ApolloProvider client={client}>
        <FlagProbe label="C" firstPage={pageC} />
      </ApolloProvider>,
    );
    await waitFor(() => {
      expect(screen.getByTestId('flag-page').textContent).toBe('C');
      expect(screen.getByTestId('flag-count').textContent).toBe('2');
      expect(screen.getByTestId('flag-loading').textContent).toBe('false');
    });
    expect(rendersFor(beforeC, 'C')[0]).toEqual({
      page: 'C',
      items: [c1],
      loadingRest: true,
      failedRest: false,
    });

    // Fail on F, then switch to complete B: stale failedRest must not flash true.
    rerender(
      <ApolloProvider client={client}>
        <FlagProbe label="F" firstPage={pageFail} />
      </ApolloProvider>,
    );
    await waitFor(() => {
      expect(screen.getByTestId('flag-page').textContent).toBe('F');
      expect(screen.getByTestId('flag-failed').textContent).toBe('true');
    });

    const beforeB = renders.length;
    rerender(
      <ApolloProvider client={client}>
        <FlagProbe label="B" firstPage={pageB} />
      </ApolloProvider>,
    );
    await waitFor(() => {
      expect(screen.getByTestId('flag-page').textContent).toBe('B');
      expect(screen.getByTestId('flag-failed').textContent).toBe('false');
    });
    expect(rendersFor(beforeB, 'B')[0]).toEqual({
      page: 'B',
      items: [b1],
      loadingRest: false,
      failedRest: false,
    });

    // Fail on F again, then switch to cursorless page: loadingRest and failedRest both start false.
    rerender(
      <ApolloProvider client={client}>
        <FlagProbe label="F" firstPage={pageFail} />
      </ApolloProvider>,
    );
    await waitFor(() => {
      expect(screen.getByTestId('flag-page').textContent).toBe('F');
      expect(screen.getByTestId('flag-failed').textContent).toBe('true');
    });

    const beforeNoCursor = renders.length;
    rerender(
      <ApolloProvider client={client}>
        <FlagProbe label="D" firstPage={pageNoCursor} />
      </ApolloProvider>,
    );
    await waitFor(() => {
      expect(screen.getByTestId('flag-page').textContent).toBe('D');
      expect(screen.getByTestId('flag-failed').textContent).toBe('true');
    });
    expect(rendersFor(beforeNoCursor, 'D')[0]).toEqual({
      page: 'D',
      items: [d1],
      loadingRest: false,
      failedRest: false,
    });
  });
});
