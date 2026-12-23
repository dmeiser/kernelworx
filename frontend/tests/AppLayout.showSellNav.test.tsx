
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import { MemoryRouter } from 'react-router-dom';
import { AppLayout } from '../src/components/AppLayout';
import { LIST_MY_PROFILES, LIST_MY_SHARED_CAMPAIGNS, LIST_MY_SHARES_SUMMARY, LIST_SCOUT_CAMPAIGN_JOINS } from '../src/lib/graphql';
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
});
