
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApolloClient, ApolloLink, InMemoryCache, Observable } from '@apollo/client';
import { ApolloProvider } from '@apollo/client/react';
import { MockedProvider } from '@apollo/client/testing/react';
import { Link, MemoryRouter } from 'react-router-dom';
import { AppLayout } from '../src/components/AppLayout';
import { LIST_MY_PROFILES, LIST_MY_SHARED_CAMPAIGNS, LIST_MY_SHARES_SUMMARY, LIST_SCOUT_CAMPAIGN_JOINS } from '../src/lib/graphql';
import { REPORT_FOLLOWUP_CONCURRENCY } from '../src/lib/reportLoader';
import { notifyScoutCampaignJoinsChanged } from '../src/lib/units';
import type { Account } from '../src/types/auth';

const navigate = vi.fn();
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom');
  return { ...actual, useNavigate: () => navigate };
});

vi.mock('../src/contexts/AuthContext', () => ({
  useAuth: () => ({
    account: {
      accountId: 'ACCOUNT#avery',
      email: 'avery@example.com',
      givenName: 'Avery',
      familyName: 'Admin',
      isAdmin: false,
    } as Account,
    logout: vi.fn(),
  }),
}));

beforeEach(() => {
  navigate.mockReset();
});

function renderLayout(extraMocks: unknown[] = [], initialEntry = '/home') {
  render(
    <MockedProvider
      mocks={[
        { request: { query: LIST_MY_SHARED_CAMPAIGNS }, result: { data: { listMySharedCampaigns: [] } } },
        ...extraMocks,
      ] as never}
    >
      <MemoryRouter initialEntries={[initialEntry]}>
        <AppLayout>
          <p>Page</p>
        </AppLayout>
      </MemoryRouter>
    </MockedProvider>,
  );
}

function profile(profileId: string, sellerName: string) {
  return {
    __typename: 'SellerProfile',
    profileId,
    ownerAccountId: 'ACCOUNT#avery',
    sellerName,
    unitType: 'Pack',
    unitNumber: 3149,
    createdAt: '2026-01-01T00:00:00Z',
    updatedAt: '2026-01-01T00:00:00Z',
    isOwner: true,
    permissions: null,
    latestCampaign: null,
  };
}

function profilesMock(profiles: unknown[]) {
  return {
    request: { query: LIST_MY_PROFILES, variables: { limit: 100 } },
    result: { data: { listMyProfiles: { __typename: 'ProfileConnection', profiles, nextToken: null } } },
  };
}

function sharesMock(shares: unknown[] = []) {
  return { request: { query: LIST_MY_SHARES_SUMMARY, variables: {} }, result: { data: { listMyShares: shares } } };
}

function joinsMock(profileId: string, campaigns: unknown[]) {
  return {
    request: { query: LIST_SCOUT_CAMPAIGN_JOINS, variables: { profileId, limit: 100 } },
    result: { data: { listCampaignsByProfile: { __typename: 'CampaignConnection', campaigns, nextToken: null } } },
  };
}

function joinsPage2(profileId: string, campaigns: unknown[]) {
  return {
    request: { query: LIST_SCOUT_CAMPAIGN_JOINS, variables: { profileId, limit: 100, nextToken: 'PAGE2' } },
    result: { data: { listCampaignsByProfile: { __typename: 'CampaignConnection', campaigns, nextToken: null } } },
  };
}

function reportLinkCount(node: Node): number {
  if (!(node instanceof HTMLElement)) return 0;
  const selfCount = node.dataset.testid === 'nav-scout-report' ? 1 : 0;
  return selfCount + node.querySelectorAll('[data-testid="nav-scout-report"]').length;
}

describe('AppLayout Show & Sell navigation', () => {
  it('offers Units and the join screen to an account with no preview group, and hides Scout links when no profile exists', async () => {
    renderLayout([profilesMock([]), sharesMock()]);

    await userEvent.setup().click(await screen.findByTestId('nav-units'));
    expect(navigate).toHaveBeenCalledWith('/show-sell/units');

    await userEvent.setup().click(await screen.findByTestId('nav-join-campaign'));
    expect(navigate).toHaveBeenCalledWith('/show-sell/join');

    expect(screen.queryByTestId('nav-scout-signups')).not.toBeInTheDocument();
    expect(screen.queryByTestId('nav-scout-report')).not.toBeInTheDocument();
  });

  it('gives a single returning joined Scout links to the latest active campaign', async () => {
    renderLayout([
      profilesMock([profile('PROFILE#devon', 'Devon Scout')]),
      sharesMock(),
      joinsMock('PROFILE#devon', [
        {
          __typename: 'Campaign',
          campaignId: 'CAMPAIGN#old',
          campaignName: 'Devon 2025',
          campaignYear: 2025,
          isActive: true,
          unitCampaignId: 'UNITCAMP#pack-3149-2025',
        },
        {
          __typename: 'Campaign',
          campaignId: 'CAMPAIGN#inactive',
          campaignName: 'Devon 2027',
          campaignYear: 2027,
          isActive: false,
          unitCampaignId: 'UNITCAMP#pack-3149-inactive',
        },
        {
          __typename: 'Campaign',
          campaignId: 'CAMPAIGN#devon',
          campaignName: 'Devon 2026',
          campaignYear: 2026,
          isActive: true,
          unitCampaignId: 'UNITCAMP#pack-3149-fall',
        },
      ]),
    ]);

    const user = userEvent.setup();
    await user.click(await screen.findByTestId('nav-scout-signups-UNITCAMP#pack-3149-fall'));
    expect(navigate).toHaveBeenCalledWith(
      '/show-sell/campaigns/UNITCAMP%23pack-3149-fall/opportunities?profile=PROFILE%23devon',
    );
    expect(screen.getByTestId('nav-scout-signups-UNITCAMP#pack-3149-2025')).toBeInTheDocument();
    expect(screen.queryByTestId('nav-scout-signups-UNITCAMP#pack-3149-inactive')).not.toBeInTheDocument();

    await user.click(await screen.findByTestId('nav-scout-report'));
    expect(navigate).toHaveBeenCalledWith(
      '/show-sell/campaigns/UNITCAMP%23pack-3149-fall/scout-report/PROFILE%23devon',
    );
  });

  it('omits signups nav when a Scout profile has no active joined Unit Campaign', async () => {
    renderLayout([
      profilesMock([profile('PROFILE#devon', 'Devon Scout')]),
      sharesMock(),
      joinsMock('PROFILE#devon', [
        {
          __typename: 'Campaign',
          campaignId: 'CAMPAIGN#devon',
          campaignName: 'Devon 2026',
          campaignYear: 2026,
          isActive: true,
          unitCampaignId: null,
        },
      ]),
    ]);

    const user = userEvent.setup();
    await user.click(await screen.findByTestId('nav-scout-report'));
    expect(navigate).toHaveBeenCalledWith('/show-sell/scout/report/PROFILE%23devon');
    expect(screen.queryByTestId('nav-scout-signups')).not.toBeInTheDocument();
  });

  it('marks signups nav selected when on the opportunities route even with a ?profile= query param', async () => {
    renderLayout(
      [
        profilesMock([profile('PROFILE#devon', 'Devon Scout')]),
        sharesMock(),
        joinsMock('PROFILE#devon', [
          {
            __typename: 'Campaign',
            campaignId: 'CAMPAIGN#devon',
            campaignName: 'Devon 2026',
            campaignYear: 2026,
            isActive: true,
            unitCampaignId: 'UNITCAMP#pack-3149-fall',
          },
        ]),
      ],
      '/show-sell/campaigns/UNITCAMP%23pack-3149-fall/opportunities',
    );

    const signups = await screen.findByTestId('nav-scout-signups');
    expect(signups).toHaveClass('Mui-selected');
  });

  it('links multi-Scout accounts on one shared Unit Campaign to signups without guessing a profile', async () => {
    renderLayout([
      profilesMock([profile('PROFILE#devon', 'Devon Scout'), profile('PROFILE#emery', 'Emery Scout')]),
      sharesMock(),
      joinsMock('PROFILE#devon', [
        {
          __typename: 'Campaign',
          campaignId: 'CAMPAIGN#devon',
          campaignName: 'Fall 2026',
          campaignYear: 2026,
          isActive: true,
          unitCampaignId: 'UNITCAMP#shared',
        },
      ]),
      joinsMock('PROFILE#emery', [
        {
          __typename: 'Campaign',
          campaignId: 'CAMPAIGN#emery',
          campaignName: 'Fall 2026',
          campaignYear: 2026,
          isActive: true,
          unitCampaignId: 'UNITCAMP#shared',
        },
      ]),
    ]);

    const user = userEvent.setup();
    await user.click(await screen.findByTestId('nav-scout-signups'));
    expect(navigate).toHaveBeenCalledWith('/show-sell/campaigns/UNITCAMP%23shared/opportunities');

    await user.click(await screen.findByTestId('nav-scout-report'));
    expect(navigate).toHaveBeenCalledWith('/show-sell/scout/report');
  });

  it('renders a signups link per distinct active Unit Campaign for multi-Scout accounts', async () => {
    renderLayout([
      profilesMock([profile('PROFILE#devon', 'Devon Scout'), profile('PROFILE#emery', 'Emery Scout')]),
      sharesMock(),
      joinsMock('PROFILE#devon', [
        {
          __typename: 'Campaign',
          campaignId: 'CAMPAIGN#devon',
          campaignName: 'Pack 3149 Fall',
          campaignYear: 2026,
          isActive: true,
          unitCampaignId: 'UNITCAMP#pack-3149',
        },
      ]),
      joinsMock('PROFILE#emery', [
        {
          __typename: 'Campaign',
          campaignId: 'CAMPAIGN#emery',
          campaignName: 'Troop 101 Fall',
          campaignYear: 2026,
          isActive: true,
          unitCampaignId: 'UNITCAMP#troop-101',
        },
      ]),
    ]);

    const user = userEvent.setup();
    await user.click(await screen.findByTestId('nav-scout-signups-UNITCAMP#pack-3149'));
    expect(navigate).toHaveBeenCalledWith(
      '/show-sell/campaigns/UNITCAMP%23pack-3149/opportunities?profile=PROFILE%23devon',
    );

    await user.click(await screen.findByTestId('nav-scout-signups-UNITCAMP#troop-101'));
    expect(navigate).toHaveBeenCalledWith(
      '/show-sell/campaigns/UNITCAMP%23troop-101/opportunities?profile=PROFILE%23emery',
    );

    await user.click(await screen.findByTestId('nav-scout-report'));
    expect(navigate).toHaveBeenCalledWith('/show-sell/scout/report');
  });

  it('shows the Scout report link for a READ-only shared Scout profile without signups nav when unjoined', async () => {
    renderLayout([
      profilesMock([]),
      sharesMock([
        {
          __typename: 'SharedProfile',
          profileId: 'PROFILE#read-only',
          ownerAccountId: 'ACCOUNT#other',
          sellerName: 'Read-only Scout',
          unitType: 'Pack',
          unitNumber: 3149,
          createdAt: '2026-01-01T00:00:00Z',
          updatedAt: '2026-01-01T00:00:00Z',
          isOwner: false,
          permissions: ['READ'],
        },
      ]),
      joinsMock('PROFILE#read-only', []),
    ]);

    await userEvent.setup().click(await screen.findByTestId('nav-scout-report'));
    expect(navigate).toHaveBeenCalledWith('/show-sell/scout/report/PROFILE%23read-only');
    expect(screen.queryByTestId('nav-scout-signups')).not.toBeInTheDocument();
  });

  it('shows signups nav and scoped report link for a READ-only shared Scout with an active join', async () => {
    renderLayout([
      profilesMock([]),
      sharesMock([
        {
          __typename: 'SharedProfile',
          profileId: 'PROFILE#read-only',
          ownerAccountId: 'ACCOUNT#other',
          sellerName: 'Read-only Scout',
          unitType: 'Pack',
          unitNumber: 3149,
          createdAt: '2026-01-01T00:00:00Z',
          updatedAt: '2026-01-01T00:00:00Z',
          isOwner: false,
          permissions: ['READ'],
        },
      ]),
      joinsMock('PROFILE#read-only', [
        {
          __typename: 'Campaign',
          campaignId: 'CAMPAIGN#read-only',
          campaignName: 'Read-only 2026',
          campaignYear: 2026,
          isActive: true,
          unitCampaignId: 'UNITCAMP#pack-3149-fall',
        },
      ]),
    ]);

    const user = userEvent.setup();
    await user.click(await screen.findByTestId('nav-scout-signups'));
    expect(navigate).toHaveBeenCalledWith(
      '/show-sell/campaigns/UNITCAMP%23pack-3149-fall/opportunities?profile=PROFILE%23read-only',
    );
    await user.click(await screen.findByTestId('nav-scout-report'));
    expect(navigate).toHaveBeenCalledWith(
      '/show-sell/campaigns/UNITCAMP%23pack-3149-fall/scout-report/PROFILE%23read-only',
    );
  });

  it('keeps owned-profile navigation working when LIST_MY_SHARES_SUMMARY fails', async () => {
    renderLayout([
      profilesMock([profile('PROFILE#devon', 'Devon Scout')]),
      { request: { query: LIST_MY_SHARES_SUMMARY, variables: {} }, error: new Error('shares unavailable') },
      joinsMock('PROFILE#devon', [
        {
          __typename: 'Campaign',
          campaignId: 'CAMPAIGN#devon',
          campaignName: 'Devon 2026',
          campaignYear: 2026,
          isActive: true,
          unitCampaignId: 'UNITCAMP#pack-3149-fall',
        },
      ]),
    ]);

    const user = userEvent.setup();
    await user.click(await screen.findByTestId('nav-scout-signups'));
    expect(navigate).toHaveBeenCalledWith(
      '/show-sell/campaigns/UNITCAMP%23pack-3149-fall/opportunities?profile=PROFILE%23devon',
    );
    await user.click(await screen.findByTestId('nav-scout-report'));
    expect(navigate).toHaveBeenCalledWith('/show-sell/scout/report');
  });

  it('prefers the higher campaignYear label when multiple profiles join the same unit campaign', async () => {
    renderLayout([
      profilesMock([profile('PROFILE#devon', 'Devon Scout'), profile('PROFILE#emery', 'Emery Scout')]),
      sharesMock(),
      joinsMock('PROFILE#devon', [
        {
          __typename: 'Campaign',
          campaignId: 'CAMPAIGN#devon',
          campaignName: 'Shared Pack Fall',
          campaignYear: 2025,
          isActive: true,
          unitCampaignId: 'UNITCAMP#same',
        },
        {
          __typename: 'Campaign',
          campaignId: 'CAMPAIGN#other',
          campaignName: '',
          campaignYear: 2026,
          isActive: true,
          unitCampaignId: 'UNITCAMP#alpha',
        },
      ]),
      joinsMock('PROFILE#emery', [
        {
          __typename: 'Campaign',
          campaignId: 'CAMPAIGN#emery',
          campaignName: '',
          campaignYear: 2026,
          isActive: true,
          unitCampaignId: 'UNITCAMP#same',
        },
      ]),
    ]);

    expect(await screen.findByTestId('nav-scout-signups-UNITCAMP#alpha')).toHaveTextContent('Unit Campaign signups');
    expect(await screen.findByTestId('nav-scout-signups-UNITCAMP#same')).toHaveTextContent('Shared Pack Fall signups');
  });

  it('drains joins page 2 so an active join beyond page 1 yields signups nav', async () => {
    renderLayout([
      profilesMock([profile('PROFILE#devon', 'Devon Scout')]),
      sharesMock(),
      {
        request: { query: LIST_SCOUT_CAMPAIGN_JOINS, variables: { profileId: 'PROFILE#devon', limit: 100 } },
        result: {
          data: {
            listCampaignsByProfile: {
              __typename: 'CampaignConnection',
              campaigns: [
                {
                  __typename: 'Campaign',
                  campaignId: 'CAMPAIGN#old',
                  campaignName: 'Old 2024',
                  campaignYear: 2024,
                  isActive: true,
                  unitCampaignId: null,
                },
              ],
              nextToken: 'PAGE2',
            },
          },
        },
      },
      joinsPage2('PROFILE#devon', [
        {
          __typename: 'Campaign',
          campaignId: 'CAMPAIGN#devon',
          campaignName: 'Devon 2026',
          campaignYear: 2026,
          isActive: true,
          unitCampaignId: 'UNITCAMP#pack-3149-fall',
        },
      ]),
    ]);

    await userEvent.setup().click(await screen.findByTestId('nav-scout-signups'));
    expect(navigate).toHaveBeenCalledWith(
      '/show-sell/campaigns/UNITCAMP%23pack-3149-fall/opportunities?profile=PROFILE%23devon',
    );
  });

  it('never emits an unscoped report link before joins page 2 finishes draining', async () => {
    let page2Asked = false;
    let reportLinkAppearances = 0;
    const observer = new MutationObserver((records) => {
      for (const record of records) {
        for (const node of Array.from(record.addedNodes)) {
          reportLinkAppearances += reportLinkCount(node);
        }
      }
    });
    observer.observe(document.body, { childList: true, subtree: true });

    try {
      renderLayout([
        profilesMock([profile('PROFILE#devon', 'Devon Scout')]),
        sharesMock(),
        {
          request: { query: LIST_SCOUT_CAMPAIGN_JOINS, variables: { profileId: 'PROFILE#devon', limit: 100 } },
          result: {
            data: {
              listCampaignsByProfile: {
                __typename: 'CampaignConnection',
                campaigns: [
                  {
                    __typename: 'Campaign',
                    campaignId: 'CAMPAIGN#unscoped',
                    campaignName: 'Unscoped 2024',
                    campaignYear: 2024,
                    isActive: true,
                    unitCampaignId: null,
                  },
                ],
                nextToken: 'PAGE2',
              },
            },
          },
        },
        {
          request: {
            query: LIST_SCOUT_CAMPAIGN_JOINS,
            variables: { profileId: 'PROFILE#devon', limit: 100, nextToken: 'PAGE2' },
          },
          delay: () => {
            page2Asked = true;
            return 60000;
          },
          result: {
            data: {
              listCampaignsByProfile: {
                __typename: 'CampaignConnection',
                campaigns: [],
                nextToken: null,
              },
            },
          },
        },
      ]);

      await waitFor(() => expect(page2Asked).toBe(true));
      await new Promise((resolve) => setTimeout(resolve, 50));

      expect(reportLinkAppearances).toBe(0);
      expect(screen.queryByTestId('nav-scout-report')).not.toBeInTheDocument();
      expect(screen.queryByTestId('nav-scout-signups')).not.toBeInTheDocument();
    } finally {
      observer.disconnect();
    }
  });

  it('shows no signups nav and unscoped report when the joins read fails', async () => {
    renderLayout([
      profilesMock([profile('PROFILE#devon', 'Devon Scout')]),
      sharesMock(),
      {
        request: { query: LIST_SCOUT_CAMPAIGN_JOINS, variables: { profileId: 'PROFILE#devon', limit: 100 } },
        error: new Error('joins down'),
      },
    ]);

    await userEvent.setup().click(await screen.findByTestId('nav-scout-report'));
    expect(navigate).toHaveBeenCalledWith('/show-sell/scout/report/PROFILE%23devon');
    expect(screen.queryByTestId('nav-scout-signups')).not.toBeInTheDocument();
  });

  it('falls back to the unscoped report when joins page 2 fails to load', async () => {
    renderLayout([
      profilesMock([profile('PROFILE#devon', 'Devon Scout')]),
      sharesMock(),
      {
        request: { query: LIST_SCOUT_CAMPAIGN_JOINS, variables: { profileId: 'PROFILE#devon', limit: 100 } },
        result: {
          data: {
            listCampaignsByProfile: {
              __typename: 'CampaignConnection',
              campaigns: [],
              nextToken: 'PAGE2',
            },
          },
        },
      },
      {
        request: {
          query: LIST_SCOUT_CAMPAIGN_JOINS,
          variables: { profileId: 'PROFILE#devon', limit: 100, nextToken: 'PAGE2' },
        },
        error: new Error('page 2 down'),
      },
    ]);

    await userEvent.setup().click(await screen.findByTestId('nav-scout-report'));
    expect(navigate).toHaveBeenCalledWith('/show-sell/scout/report/PROFILE%23devon');
    expect(screen.queryByTestId('nav-scout-signups')).not.toBeInTheDocument();
  });

  function deferredJoinsHarness(profileIds: readonly string[]) {
    type Deferred = {
      resolve: (campaigns: unknown[]) => void;
      failGraphQL: (message: string, code: string) => void;
    };
    const started: string[] = [];
    const pending = new Map<string, Deferred>();
    const signals = new Map<string, AbortSignal | undefined>();
    let inFlight = 0;
    let maxInFlight = 0;

    function immediate(result: unknown): Observable<ApolloLink.Result> {
      return new Observable((observer) => {
        queueMicrotask(() => {
          observer.next(result as ApolloLink.Result);
          observer.complete();
        });
      });
    }

    const handleJoins = (operation: ApolloLink.Operation): Observable<ApolloLink.Result> => {
      const profileId = String(operation.variables.profileId);
      const context = operation.getContext() as { fetchOptions?: { signal?: AbortSignal } };
      const signal = context.fetchOptions?.signal;
      signals.set(profileId, signal);
      started.push(profileId);
      inFlight += 1;
      maxInFlight = Math.max(maxInFlight, inFlight);
      return new Observable((observer) => {
        let settled = false;
        const finish = () => {
          if (settled) return;
          settled = true;
          inFlight -= 1;
          pending.delete(profileId);
        };
        const onAbort = () => {
          finish();
          observer.error(new DOMException('The operation was aborted.', 'AbortError'));
        };
        signal?.addEventListener('abort', onAbort, { once: true });
        pending.set(profileId, {
          resolve: (campaigns) => {
            signal?.removeEventListener('abort', onAbort);
            finish();
            observer.next({
              data: { listCampaignsByProfile: { __typename: 'CampaignConnection', campaigns, nextToken: null } },
            });
            observer.complete();
          },
          failGraphQL: (message, code) => {
            signal?.removeEventListener('abort', onAbort);
            finish();
            observer.next({ errors: [{ message, extensions: { code } }] });
            observer.complete();
          },
        });
        return () => {
          signal?.removeEventListener('abort', onAbort);
          finish();
        };
      });
    };

    const staticResponses = (): Record<string, ApolloLink.Result> => ({
      ListMySharedCampaigns: { data: { listMySharedCampaigns: [] } },
      ListMyProfiles: {
        data: {
          listMyProfiles: {
            __typename: 'ProfileConnection',
            profiles: profileIds.map((id) => profile(id, id)),
            nextToken: null,
          },
        },
      },
      ListMySharesSummary: { data: { listMyShares: [] } },
    });

    const producerRows: Record<string, unknown[]> = {};
    const handleProducerJoins = (operation: ApolloLink.Operation): Observable<ApolloLink.Result> => {
      const profileId = String(operation.variables.profileId);
      return immediate({
        data: {
          listCampaignsByProfile: {
            __typename: 'CampaignConnection',
            campaigns: producerRows[profileId] ?? [],
            nextToken: null,
          },
        },
      });
    };
    const link = new ApolloLink((operation) => {
      const name = operation.operationName ?? '';
      if (name === 'ListScoutCampaignJoins') {
        return operation.variables.limit === undefined ? handleProducerJoins(operation) : handleJoins(operation);
      }
      const response = staticResponses()[name];
      if (response) return immediate(response);
      throw new Error(`Unexpected operation ${name}`);
    });

    const client = new ApolloClient({
      cache: new InMemoryCache(),
      link,
      defaultOptions: {
        query: { errorPolicy: 'all' },
        watchQuery: { errorPolicy: 'all' },
      } as unknown as NonNullable<ConstructorParameters<typeof ApolloClient>[0]['defaultOptions']>,
    });

    return {
      client,
      started,
      pending,
      signals,
      getMaxInFlight: () => maxInFlight,
      producerRows,
    };
  }

  function joinCampaign(index: number) {
    return {
      __typename: 'Campaign',
      campaignId: `CAMPAIGN#${index}`,
      campaignName: `Pack ${index} Fall`,
      campaignYear: 2026,
      isActive: true,
      unitCampaignId: `UNITCAMP#pack-${index}`,
    };
  }

  it('fetches Scout campaign joins with bounded concurrency and commits one batched nav update', async () => {
    const profileIds = [1, 2, 3, 4, 5, 6].map((n) => `PROFILE#${n}`);
    const harness = deferredJoinsHarness(profileIds);

    render(
      <ApolloProvider client={harness.client}>
        <MemoryRouter initialEntries={['/home']}>
          <AppLayout>
            <p>Page</p>
          </AppLayout>
        </MemoryRouter>
      </ApolloProvider>,
    );

    await waitFor(() => {
      expect(harness.started).toHaveLength(REPORT_FOLLOWUP_CONCURRENCY);
    });
    await new Promise((resolve) => setTimeout(resolve, 25));

    expect(harness.getMaxInFlight()).toBe(REPORT_FOLLOWUP_CONCURRENCY);
    expect(harness.started).toEqual(profileIds.slice(0, REPORT_FOLLOWUP_CONCURRENCY));

    harness.pending.get('PROFILE#1')!.resolve([joinCampaign(1)]);
    harness.pending.get('PROFILE#2')!.resolve([joinCampaign(2)]);

    await waitFor(() => {
      expect(harness.started).toHaveLength(profileIds.length);
    });
    expect(harness.getMaxInFlight()).toBeLessThanOrEqual(REPORT_FOLLOWUP_CONCURRENCY);
    expect(screen.queryByTestId('nav-scout-signups-UNITCAMP#pack-1')).not.toBeInTheDocument();
    expect(screen.queryByTestId('nav-scout-signups-UNITCAMP#pack-2')).not.toBeInTheDocument();

    for (const index of [3, 4, 5, 6]) {
      harness.pending.get(`PROFILE#${index}`)!.resolve([joinCampaign(index)]);
    }

    for (const index of [1, 2, 3, 4, 5, 6]) {
      expect(await screen.findByTestId(`nav-scout-signups-UNITCAMP#pack-${index}`)).toBeInTheDocument();
    }
  });

  it('isolates a failing profile join under errorPolicy all when more than four profiles are loaded', async () => {
    const profileIds = [1, 2, 3, 4, 5, 6].map((n) => `PROFILE#${n}`);
    const harness = deferredJoinsHarness(profileIds);

    render(
      <ApolloProvider client={harness.client}>
        <MemoryRouter initialEntries={['/home']}>
          <AppLayout>
            <p>Page</p>
          </AppLayout>
        </MemoryRouter>
      </ApolloProvider>,
    );

    for (const index of [1, 2, 3, 4, 5, 6]) {
      await waitFor(() => {
        expect(harness.pending.has(`PROFILE#${index}`)).toBe(true);
      });
      if (index === 2) {
        harness.pending.get(`PROFILE#${index}`)!.failGraphQL('forbidden', 'FORBIDDEN');
      } else {
        harness.pending.get(`PROFILE#${index}`)!.resolve([joinCampaign(index)]);
      }
    }

    expect(await screen.findByTestId('nav-scout-signups-UNITCAMP#pack-1')).toBeInTheDocument();
    for (const index of [3, 4, 5, 6]) {
      expect(screen.getByTestId(`nav-scout-signups-UNITCAMP#pack-${index}`)).toBeInTheDocument();
    }
    expect(screen.queryByTestId('nav-scout-signups-UNITCAMP#pack-2')).not.toBeInTheDocument();
  });

  it('aborts in-flight join queries and stops queuing remaining profiles on unmount', async () => {
    const profileIds = [1, 2, 3, 4, 5, 6].map((n) => `PROFILE#${n}`);
    const harness = deferredJoinsHarness(profileIds);

    const view = render(
      <ApolloProvider client={harness.client}>
        <MemoryRouter initialEntries={['/home']}>
          <AppLayout>
            <p>Page</p>
          </AppLayout>
        </MemoryRouter>
      </ApolloProvider>,
    );

    await waitFor(() => {
      expect(harness.started).toHaveLength(REPORT_FOLLOWUP_CONCURRENCY);
    });
    const activeSignals = profileIds.slice(0, REPORT_FOLLOWUP_CONCURRENCY).map((id) => harness.signals.get(id));

    view.unmount();
    await new Promise((resolve) => setTimeout(resolve, 25));

    for (const signal of activeSignals) {
      expect(signal?.aborted).toBe(true);
    }
    expect(harness.started).toHaveLength(REPORT_FOLLOWUP_CONCURRENCY);
  });

  it('refreshes joins with bounded concurrency on join invalidation without per-profile fan-out', async () => {
    const profileIds = [1, 2, 3, 4, 5, 6].map((n) => `PROFILE#${n}`);
    const harness = deferredJoinsHarness(profileIds);

    render(
      <ApolloProvider client={harness.client}>
        <MemoryRouter initialEntries={['/show-sell/join']}>
          <AppLayout>
            <p>Page</p>
          </AppLayout>
        </MemoryRouter>
      </ApolloProvider>,
    );

    for (const id of profileIds) {
      await waitFor(() => expect(harness.pending.has(id)).toBe(true));
      harness.pending.get(id)!.resolve([]);
    }
    expect(await screen.findByTestId('nav-scout-report')).toBeInTheDocument();
    expect(screen.queryByTestId('nav-scout-signups-UNITCAMP#pack-2')).not.toBeInTheDocument();

    harness.started.length = 0;
    act(() => {
      notifyScoutCampaignJoinsChanged();
    });

    await waitFor(() => {
      expect(harness.started).toHaveLength(REPORT_FOLLOWUP_CONCURRENCY);
    });
    expect(harness.getMaxInFlight()).toBe(REPORT_FOLLOWUP_CONCURRENCY);

    for (const index of [1, 2, 3, 4, 5, 6]) {
      const id = `PROFILE#${index}`;
      await waitFor(() => expect(harness.pending.has(id)).toBe(true));
      harness.pending.get(id)!.resolve(index === 2 ? [joinCampaign(2)] : []);
    }

    await userEvent.setup().click(await screen.findByTestId('nav-scout-signups'));
    expect(navigate).toHaveBeenCalledWith(
      '/show-sell/campaigns/UNITCAMP%23pack-2/opportunities?profile=PROFILE%232',
    );
    expect(harness.started).toHaveLength(profileIds.length);
  });

  it('refreshes once in a batch when real producer cache reads ({ profileId }) update', async () => {
    const profileIds = ['PROFILE#1', 'PROFILE#2'];
    const harness = deferredJoinsHarness(profileIds);

    render(
      <ApolloProvider client={harness.client}>
        <MemoryRouter initialEntries={['/home']}>
          <AppLayout>
            <p>Page</p>
          </AppLayout>
        </MemoryRouter>
      </ApolloProvider>,
    );

    for (const id of profileIds) {
      await waitFor(() => expect(harness.pending.has(id)).toBe(true));
      harness.pending.get(id)!.resolve([]);
    }
    expect(await screen.findByTestId('nav-scout-report')).toBeInTheDocument();

    await act(async () => {
      for (const profileId of profileIds) {
        await harness.client.query({
          query: LIST_SCOUT_CAMPAIGN_JOINS,
          variables: { profileId },
        });
      }
    });
    await new Promise((resolve) => setTimeout(resolve, 30));
    for (const id of profileIds) {
      if (harness.pending.has(id)) harness.pending.get(id)!.resolve([]);
    }
    await waitFor(() => expect(screen.getByTestId('nav-scout-report')).toBeInTheDocument());
    await new Promise((resolve) => setTimeout(resolve, 30));

    harness.started.length = 0;
    for (const profileId of profileIds) {
      harness.producerRows[profileId] = [joinCampaign(Number(profileId.split('#')[1]))];
    }
    await act(async () => {
      await Promise.all(
        profileIds.map((profileId) =>
          harness.client.query({
            query: LIST_SCOUT_CAMPAIGN_JOINS,
            variables: { profileId },
            fetchPolicy: 'network-only',
          }),
        ),
      );
    });

    await waitFor(() => {
      expect(harness.started).toEqual(profileIds);
    });
    harness.pending.get('PROFILE#1')!.resolve(harness.producerRows['PROFILE#1']);
    expect(screen.queryByTestId('nav-scout-signups-UNITCAMP#pack-1')).not.toBeInTheDocument();
    harness.pending.get('PROFILE#2')!.resolve(harness.producerRows['PROFILE#2']);

    expect(await screen.findByTestId('nav-scout-signups-UNITCAMP#pack-1')).toBeInTheDocument();
    expect(screen.getByTestId('nav-scout-signups-UNITCAMP#pack-2')).toBeInTheDocument();
    expect(harness.started).toEqual(profileIds);
  });

  it('hides a single-profile Scout report link until a refresh batch settles', async () => {
    const profileIds = ['PROFILE#1'];
    const harness = deferredJoinsHarness(profileIds);

    render(
      <ApolloProvider client={harness.client}>
        <MemoryRouter initialEntries={['/home']}>
          <AppLayout>
            <p>Page</p>
          </AppLayout>
        </MemoryRouter>
      </ApolloProvider>,
    );

    await waitFor(() => expect(harness.pending.has('PROFILE#1')).toBe(true));
    harness.pending.get('PROFILE#1')!.resolve([]);

    await userEvent.setup().click(await screen.findByTestId('nav-scout-report'));
    expect(navigate).toHaveBeenCalledWith('/show-sell/scout/report/PROFILE%231');

    harness.started.length = 0;
    act(() => {
      notifyScoutCampaignJoinsChanged();
    });

    await waitFor(() => expect(harness.pending.has('PROFILE#1')).toBe(true));
    await waitFor(() => expect(screen.queryByTestId('nav-scout-report')).not.toBeInTheDocument());

    harness.pending.get('PROFILE#1')!.resolve([joinCampaign(1)]);

    await userEvent.setup().click(await screen.findByTestId('nav-scout-report'));
    expect(navigate).toHaveBeenLastCalledWith(
      '/show-sell/campaigns/UNITCAMP%23pack-1/scout-report/PROFILE%231',
    );
    expect(harness.started).toEqual(['PROFILE#1']);
  });

  it('keeps the multi-profile report picker link visible while joins load and refresh', async () => {
    const profileIds = ['PROFILE#1', 'PROFILE#2'];
    const harness = deferredJoinsHarness(profileIds);

    render(
      <ApolloProvider client={harness.client}>
        <MemoryRouter initialEntries={['/home']}>
          <AppLayout>
            <p>Page</p>
          </AppLayout>
        </MemoryRouter>
      </ApolloProvider>,
    );

    await userEvent.setup().click(await screen.findByTestId('nav-scout-report'));
    expect(navigate).toHaveBeenCalledWith('/show-sell/scout/report');

    for (const id of profileIds) {
      await waitFor(() => expect(harness.pending.has(id)).toBe(true));
      harness.pending.get(id)!.resolve([]);
    }
    expect(screen.getByTestId('nav-scout-report')).toBeInTheDocument();

    act(() => {
      notifyScoutCampaignJoinsChanged();
    });
    await waitFor(() => {
      expect(harness.pending.has('PROFILE#1') || harness.pending.has('PROFILE#2')).toBe(true);
    });
    expect(screen.getByTestId('nav-scout-report')).toBeInTheDocument();
  });

  it('keeps an unreadable single-profile report link without readable joins', async () => {
    renderLayout([
      profilesMock([]),
      sharesMock([
        {
          __typename: 'SharedProfile',
          profileId: 'PROFILE#no-access',
          ownerAccountId: 'ACCOUNT#other',
          sellerName: 'No Access Scout',
          unitType: 'Pack',
          unitNumber: 3149,
          createdAt: '2026-01-01T00:00:00Z',
          updatedAt: '2026-01-01T00:00:00Z',
          isOwner: false,
          permissions: [],
        },
      ]),
    ]);

    await userEvent.setup().click(await screen.findByTestId('nav-scout-report'));
    expect(navigate).toHaveBeenCalledWith('/show-sell/scout/report/PROFILE%23no-access');
    expect(screen.queryByTestId('nav-scout-signups')).not.toBeInTheDocument();
  });

  function isEmptyBatchInitial(initial: unknown): boolean {
    if (!initial || typeof initial !== 'object') return false;
    return 'key' in initial && 'joins' in initial && (initial as { key: string }).key === '';
  }

  it('bails out of the empty-batch state update when joins are already empty', async () => {
    const batchUpdates: boolean[] = [];
    const originalUseState = React.useState;
    const applyAction = (prev: unknown, action: unknown): unknown =>
      typeof action === 'function' ? (action as (p: unknown) => unknown)(prev) : action;
    const useStateSpy = vi.spyOn(React, 'useState').mockImplementation(((initial: unknown) => {
      const pair = originalUseState(initial as never);
      if (!isEmptyBatchInitial(initial)) return pair;
      const setState = pair[1] as React.Dispatch<unknown>;
      return [
        pair[0],
        (action: unknown) => {
          setState((prev: unknown) => {
            const next = applyAction(prev, action);
            batchUpdates.push(next === prev);
            return next;
          });
        },
      ];
    }) as unknown as typeof React.useState);
    try {
      renderLayout([profilesMock([]), sharesMock()]);
      expect(await screen.findByTestId('nav-units')).toBeInTheDocument();
      await waitFor(() => expect(batchUpdates).toEqual([true]));
    } finally {
      useStateSpy.mockRestore();
    }
  });

  it('retries a failed joins load on route navigation without re-firing healthy joins', async () => {
    const user = userEvent.setup();
    let joinsCalls = 0;
    const answers: Record<string, Record<string, unknown>> = {
      ListMySharedCampaigns: { listMySharedCampaigns: [] },
      ListMySharesSummary: { listMyShares: [] },
      ListMyProfiles: {
        listMyProfiles: {
          __typename: 'ProfileConnection',
          profiles: [profile('PROFILE#devon', 'Devon Scout')],
          nextToken: null,
        },
      },
    };
    const link = new ApolloLink(
      (operation) =>
        new Observable<ApolloLink.Result>((observer) => {
          const name = operation.operationName ?? '';
          if (name === 'ListScoutCampaignJoins') {
            joinsCalls += 1;
            if (joinsCalls === 1) {
              observer.error(new Error('transient joins failure'));
              return;
            }
            observer.next({
              data: {
                listCampaignsByProfile: {
                  __typename: 'CampaignConnection',
                  campaigns: [
                    {
                      __typename: 'Campaign',
                      campaignId: 'CAMPAIGN#devon',
                      campaignName: 'Devon 2026',
                      campaignYear: 2026,
                      isActive: true,
                      unitCampaignId: 'UNITCAMP#pack-3149-fall',
                    },
                  ],
                  nextToken: null,
                },
              },
            });
            observer.complete();
            return;
          }
          observer.next({ data: answers[name] ?? {} });
          observer.complete();
        }),
    );
    const client = new ApolloClient({ link, cache: new InMemoryCache() });

    render(
      <ApolloProvider client={client}>
        <MemoryRouter initialEntries={['/home']}>
          <AppLayout>
            <Link to="/settings">To settings</Link>
            <Link to="/scouts">To scouts</Link>
          </AppLayout>
        </MemoryRouter>
      </ApolloProvider>,
    );

    await waitFor(() => expect(joinsCalls).toBe(1));
    expect(screen.queryByTestId('nav-scout-signups')).not.toBeInTheDocument();

    await user.click(screen.getByText('To settings'));
    expect(await screen.findByTestId('nav-scout-signups')).toBeInTheDocument();
    expect(joinsCalls).toBe(2);

    await user.click(screen.getByText('To scouts'));
    expect(screen.getByTestId('nav-scout-signups')).toBeInTheDocument();
    expect(joinsCalls).toBe(2);
  });

  it('FUNC-9: drains listMyProfiles page 2 so a Scout on page 2 yields nav links and multi-Scout report routing', async () => {
    renderLayout([
      {
        request: { query: LIST_MY_PROFILES, variables: { limit: 100 } },
        result: {
          data: {
            listMyProfiles: {
              __typename: 'ProfileConnection',
              profiles: [profile('PROFILE#devon', 'Devon Scout')],
              nextToken: 'PROFILES_PAGE_2',
            },
          },
        },
      },
      {
        request: { query: LIST_MY_PROFILES, variables: { limit: 100, nextToken: 'PROFILES_PAGE_2' } },
        result: {
          data: {
            listMyProfiles: {
              __typename: 'ProfileConnection',
              profiles: [profile('PROFILE#emery', 'Emery Scout')],
              nextToken: null,
            },
          },
        },
      },
      sharesMock(),
      joinsMock('PROFILE#devon', []),
      joinsMock('PROFILE#emery', [
        {
          __typename: 'Campaign',
          campaignId: 'CAMPAIGN#emery',
          campaignName: 'Emery 2026',
          campaignYear: 2026,
          isActive: true,
          unitCampaignId: 'UNITCAMP#troop-page-2',
        },
      ]),
    ]);

    const user = userEvent.setup();
    await user.click(await screen.findByTestId('nav-scout-signups'));
    expect(navigate).toHaveBeenCalledWith(
      '/show-sell/campaigns/UNITCAMP%23troop-page-2/opportunities?profile=PROFILE%23emery',
    );
    await user.click(await screen.findByTestId('nav-scout-report'));
    expect(navigate).toHaveBeenCalledWith('/show-sell/scout/report');
  });

  it('FUNC-9: falls back to the unscoped report link when listMyProfiles page 2 fails', async () => {
    renderLayout([
      {
        request: { query: LIST_MY_PROFILES, variables: { limit: 100 } },
        result: {
          data: {
            listMyProfiles: {
              __typename: 'ProfileConnection',
              profiles: [profile('PROFILE#devon', 'Devon Scout')],
              nextToken: 'PROFILES_PAGE_2',
            },
          },
        },
      },
      {
        request: { query: LIST_MY_PROFILES, variables: { limit: 100, nextToken: 'PROFILES_PAGE_2' } },
        error: new Error('profiles page 2 failed'),
      },
      sharesMock(),
      joinsMock('PROFILE#devon', [
        {
          __typename: 'Campaign',
          campaignId: 'CAMPAIGN#devon',
          campaignName: 'Devon 2026',
          campaignYear: 2026,
          isActive: true,
          unitCampaignId: 'UNITCAMP#pack-3149-fall',
        },
      ]),
    ]);

    const user = userEvent.setup();
    await user.click(await screen.findByTestId('nav-scout-report'));
    expect(navigate).toHaveBeenCalledWith('/show-sell/scout/report');
  });

  it('FUNC-9 (OCR): keeps sidebar links and does not restart join drains while listMyProfiles re-drains', async () => {
    let profilePage2Calls = 0;
    let joinsCalls = 0;
    let resolveReDrain: ((profiles: unknown[]) => void) | undefined;

    function emit(observer: { next: (value: ApolloLink.Result) => void; complete: () => void }, data: unknown) {
      queueMicrotask(() => {
        observer.next({ data } as ApolloLink.Result);
        observer.complete();
      });
    }

    function handleProfiles(variables: Record<string, unknown>) {
      if (!variables.nextToken) {
        return new Observable<ApolloLink.Result>((observer) =>
          emit(observer, {
            listMyProfiles: {
              __typename: 'ProfileConnection',
              profiles: [profile('PROFILE#devon', 'Devon Scout')],
              nextToken: 'PROFILES_PAGE_2',
            },
          }),
        );
      }
      profilePage2Calls += 1;
      if (profilePage2Calls === 1) {
        return new Observable<ApolloLink.Result>((observer) =>
          emit(observer, {
            listMyProfiles: {
              __typename: 'ProfileConnection',
              profiles: [profile('PROFILE#emery', 'Emery Scout')],
              nextToken: null,
            },
          }),
        );
      }
      return new Observable<ApolloLink.Result>((observer) => {
        resolveReDrain = (profiles) => {
          observer.next({
            data: { listMyProfiles: { __typename: 'ProfileConnection', profiles, nextToken: null } },
          } as ApolloLink.Result);
          observer.complete();
        };
      });
    }

    function handleJoins(variables: Record<string, unknown>) {
      joinsCalls += 1;
      const isEmery = variables.profileId === 'PROFILE#emery';
      const campaigns = isEmery
        ? [
            {
              __typename: 'Campaign',
              campaignId: 'CAMPAIGN#emery',
              campaignName: 'Emery 2026',
              campaignYear: 2026,
              isActive: true,
              unitCampaignId: 'UNITCAMP#troop-page-2',
            },
          ]
        : [];
      return new Observable<ApolloLink.Result>((observer) =>
        emit(observer, {
          listCampaignsByProfile: { __typename: 'CampaignConnection', campaigns, nextToken: null },
        }),
      );
    }

    const handlers: Record<string, (variables: Record<string, unknown>) => Observable<ApolloLink.Result>> = {
      ListMySharedCampaigns: () => new Observable((observer) => emit(observer, { listMySharedCampaigns: [] })),
      ListMySharesSummary: () => new Observable((observer) => emit(observer, { listMyShares: [] })),
      ListMyProfiles: handleProfiles,
      ListScoutCampaignJoins: handleJoins,
    };

    const link = new ApolloLink((operation) => {
      const handler = handlers[operation.operationName ?? ''];
      if (!handler) throw new Error(`Unexpected operation: ${operation.operationName}`);
      return handler(operation.variables);
    });

    const client = new ApolloClient({ link, cache: new InMemoryCache() });

    render(
      <ApolloProvider client={client}>
        <MemoryRouter initialEntries={['/home']}>
          <AppLayout>
            <p>Page</p>
          </AppLayout>
        </MemoryRouter>
      </ApolloProvider>,
    );

    const signupsLink = await screen.findByTestId('nav-scout-signups');
    expect(profilePage2Calls).toBe(1);

    // Trigger a page-1 cache update (new object reference, same nextToken) so
    // useCompleteMyProfiles starts a background re-drain of page 2.
    act(() => {
      client.cache.writeQuery({
        query: LIST_MY_PROFILES,
        variables: { limit: 100 },
        data: {
          listMyProfiles: {
            __typename: 'ProfileConnection',
            profiles: [profile('PROFILE#devon', 'Devon Updated')],
            nextToken: 'PROFILES_PAGE_2',
          },
        },
      });
    });

    await waitFor(() => expect(profilePage2Calls).toBe(2));
    // Sidebar link must stay mounted (same DOM node) throughout the re-drain,
    // never resetting profileIds to [] or dropping page-2 Scouts.
    expect(screen.getByTestId('nav-scout-signups')).toBe(signupsLink);

    act(() => {
      resolveReDrain?.([profile('PROFILE#emery', 'Emery Scout')]);
    });

    await waitFor(() => expect(screen.getByTestId('nav-scout-signups')).toBe(signupsLink));
    expect(joinsCalls).toBeGreaterThanOrEqual(2);
  });

  it('FUNC-9 (OCR r2): waits for initial listMyProfiles page 2 before dispatching join fetches', async () => {
    const joinsByProfile: string[] = [];
    let resolvePage2: (() => void) | undefined;

    function emit(observer: { next: (value: ApolloLink.Result) => void; complete: () => void }, data: unknown) {
      queueMicrotask(() => {
        observer.next({ data } as ApolloLink.Result);
        observer.complete();
      });
    }

    const handleProfiles = (variables: Record<string, unknown>) => {
      if (!variables.nextToken) {
        return new Observable<ApolloLink.Result>((observer) =>
          emit(observer, {
            listMyProfiles: {
              __typename: 'ProfileConnection',
              profiles: [profile('PROFILE#devon', 'Devon Scout')],
              nextToken: 'PROFILES_PAGE_2',
            },
          }),
        );
      }
      return new Observable<ApolloLink.Result>((observer) => {
        resolvePage2 = () => {
          observer.next({
            data: {
              listMyProfiles: {
                __typename: 'ProfileConnection',
                profiles: [profile('PROFILE#emery', 'Emery Scout')],
                nextToken: null,
              },
            },
          } as ApolloLink.Result);
          observer.complete();
        };
      });
    };

    const handleJoins = (variables: Record<string, unknown>) => {
      joinsByProfile.push(String(variables.profileId));
      const campaigns =
        variables.profileId === 'PROFILE#emery'
          ? [
              {
                __typename: 'Campaign',
                campaignId: 'CAMPAIGN#emery',
                campaignName: 'Emery 2026',
                campaignYear: 2026,
                isActive: true,
                unitCampaignId: 'UNITCAMP#troop-page-2',
              },
            ]
          : [];
      return new Observable<ApolloLink.Result>((observer) =>
        emit(observer, {
          listCampaignsByProfile: { __typename: 'CampaignConnection', campaigns, nextToken: null },
        }),
      );
    };

    const handlers: Record<string, (variables: Record<string, unknown>) => Observable<ApolloLink.Result>> = {
      ListMySharedCampaigns: () => new Observable((observer) => emit(observer, { listMySharedCampaigns: [] })),
      ListMySharesSummary: () => new Observable((observer) => emit(observer, { listMyShares: [] })),
      ListMyProfiles: handleProfiles,
      ListScoutCampaignJoins: handleJoins,
    };

    const client = new ApolloClient({
      link: new ApolloLink((operation) => handlers[operation.operationName ?? ''](operation.variables)),
      cache: new InMemoryCache(),
    });

    render(
      <ApolloProvider client={client}>
        <MemoryRouter initialEntries={['/home']}>
          <AppLayout>
            <p>Page</p>
          </AppLayout>
        </MemoryRouter>
      </ApolloProvider>,
    );

    await waitFor(() => expect(resolvePage2).toBeDefined());
    expect(joinsByProfile).toEqual([]);

    act(() => {
      resolvePage2?.();
    });

    expect(await screen.findByTestId('nav-scout-signups')).toBeInTheDocument();
    expect(joinsByProfile.sort()).toEqual(['PROFILE#devon', 'PROFILE#emery']);
  });

  it('FUNC-9 (OCR r2): retries a failed listMyProfiles continuation drain on route navigation', async () => {
    let page2Calls = 0;

    function emit(observer: { next: (value: ApolloLink.Result) => void; complete: () => void }, data: unknown) {
      queueMicrotask(() => {
        observer.next({ data } as ApolloLink.Result);
        observer.complete();
      });
    }

    const handleProfiles = (variables: Record<string, unknown>) => {
      if (!variables.nextToken) {
        return new Observable<ApolloLink.Result>((observer) =>
          emit(observer, {
            listMyProfiles: {
              __typename: 'ProfileConnection',
              profiles: [profile('PROFILE#devon', 'Devon Scout')],
              nextToken: 'PROFILES_PAGE_2',
            },
          }),
        );
      }
      page2Calls += 1;
      if (page2Calls === 1) {
        return new Observable<ApolloLink.Result>((observer) => {
          queueMicrotask(() => observer.error(new Error('transient page 2 failure')));
        });
      }
      return new Observable<ApolloLink.Result>((observer) =>
        emit(observer, {
          listMyProfiles: {
            __typename: 'ProfileConnection',
            profiles: [profile('PROFILE#emery', 'Emery Scout')],
            nextToken: null,
          },
        }),
      );
    };

    const handleJoins = (variables: Record<string, unknown>) => {
      const campaigns =
        variables.profileId === 'PROFILE#emery'
          ? [
              {
                __typename: 'Campaign',
                campaignId: 'CAMPAIGN#emery',
                campaignName: 'Emery 2026',
                campaignYear: 2026,
                isActive: true,
                unitCampaignId: 'UNITCAMP#troop-page-2',
              },
            ]
          : [];
      return new Observable<ApolloLink.Result>((observer) =>
        emit(observer, {
          listCampaignsByProfile: { __typename: 'CampaignConnection', campaigns, nextToken: null },
        }),
      );
    };

    const handlers: Record<string, (variables: Record<string, unknown>) => Observable<ApolloLink.Result>> = {
      ListMySharedCampaigns: () => new Observable((observer) => emit(observer, { listMySharedCampaigns: [] })),
      ListMySharesSummary: () => new Observable((observer) => emit(observer, { listMyShares: [] })),
      ListMyProfiles: handleProfiles,
      ListScoutCampaignJoins: handleJoins,
    };

    const client = new ApolloClient({
      link: new ApolloLink((operation) => handlers[operation.operationName ?? ''](operation.variables)),
      cache: new InMemoryCache(),
    });
    const user = userEvent.setup();

    render(
      <ApolloProvider client={client}>
        <MemoryRouter initialEntries={['/home']}>
          <AppLayout>
            <Link to="/settings">Go settings</Link>
          </AppLayout>
        </MemoryRouter>
      </ApolloProvider>,
    );

    await waitFor(() => expect(page2Calls).toBe(1));
    expect(screen.queryByTestId('nav-scout-signups')).not.toBeInTheDocument();

    await user.click(screen.getByText('Go settings'));
    expect(await screen.findByTestId('nav-scout-signups')).toBeInTheDocument();
    expect(page2Calls).toBe(2);
  });
});
