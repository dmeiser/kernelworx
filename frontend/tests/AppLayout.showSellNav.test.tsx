
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import { BrowserRouter } from 'react-router-dom';
import { AppLayout } from '../src/components/AppLayout';
import { LIST_MY_PROFILES, LIST_MY_SHARED_CAMPAIGNS, LIST_SCOUT_CAMPAIGN_JOINS } from '../src/lib/graphql';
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

function renderLayout(extraMocks: unknown[] = []) {
  render(
    <MockedProvider
      mocks={[
        { request: { query: LIST_MY_SHARED_CAMPAIGNS }, result: { data: { listMySharedCampaigns: [] } } },
        ...extraMocks,
      ] as never}
    >
      <BrowserRouter>
        <AppLayout>
          <p>Page</p>
        </AppLayout>
      </BrowserRouter>
    </MockedProvider>,
  );
}

describe('AppLayout Show & Sell navigation', () => {
  it('offers Units and the join screen to an account with no preview group, and routes both', async () => {
    renderLayout([
      {
        request: { query: LIST_MY_PROFILES, variables: { limit: 100 } },
        result: { data: { listMyProfiles: { __typename: 'ProfileConnection', profiles: [], nextToken: null } } },
      },
    ]);

    await userEvent.setup().click(await screen.findByTestId('nav-units'));
    expect(navigate).toHaveBeenCalledWith('/show-sell/units');

    await userEvent.setup().click(await screen.findByTestId('nav-join-campaign'));
    expect(navigate).toHaveBeenCalledWith('/show-sell/join');

    expect(screen.queryByTestId('nav-scout-signups')).not.toBeInTheDocument();
    await userEvent.setup().click(await screen.findByTestId('nav-scout-report'));
    expect(navigate).toHaveBeenCalledWith('/show-sell/scout/report');
  });

  it('gives returning joined Scouts persistent links to their signups and Scout report', async () => {
    renderLayout([
      {
        request: { query: LIST_MY_PROFILES, variables: { limit: 100 } },
        result: {
          data: {
            listMyProfiles: {
              __typename: 'ProfileConnection',
              profiles: [
                {
                  __typename: 'SellerProfile',
                  profileId: 'PROFILE#devon',
                  ownerAccountId: 'ACCOUNT#avery',
                  sellerName: 'Devon Scout',
                  unitType: 'Pack',
                  unitNumber: 3149,
                  createdAt: '2026-01-01T00:00:00Z',
                  updatedAt: '2026-01-01T00:00:00Z',
                  isOwner: true,
                  permissions: null,
                  latestCampaign: null,
                },
              ],
              nextToken: null,
            },
          },
        },
      },
      {
        request: { query: LIST_SCOUT_CAMPAIGN_JOINS, variables: { profileId: 'PROFILE#devon' } },
        result: {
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
        },
      },
    ]);

    const user = userEvent.setup();
    await user.click(await screen.findByTestId('nav-scout-signups'));
    expect(navigate).toHaveBeenCalledWith('/show-sell/campaigns/UNITCAMP%23pack-3149-fall/opportunities');

    await user.click(await screen.findByTestId('nav-scout-report'));
    expect(navigate).toHaveBeenCalledWith(
      '/show-sell/campaigns/UNITCAMP%23pack-3149-fall/scout-report/PROFILE%23devon',
    );
  });

  it('omits signups nav when a Scout profile has not joined a Unit Campaign', async () => {
    renderLayout([
      {
        request: { query: LIST_MY_PROFILES, variables: { limit: 100 } },
        result: {
          data: {
            listMyProfiles: {
              __typename: 'ProfileConnection',
              profiles: [
                {
                  __typename: 'SellerProfile',
                  profileId: 'PROFILE#devon',
                  ownerAccountId: 'ACCOUNT#avery',
                  sellerName: 'Devon Scout',
                  unitType: 'Pack',
                  unitNumber: 3149,
                  createdAt: '2026-01-01T00:00:00Z',
                  updatedAt: '2026-01-01T00:00:00Z',
                  isOwner: true,
                  permissions: null,
                  latestCampaign: null,
                },
              ],
              nextToken: null,
            },
          },
        },
      },
      {
        request: { query: LIST_SCOUT_CAMPAIGN_JOINS, variables: { profileId: 'PROFILE#devon' } },
        result: {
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
                  unitCampaignId: null,
                },
              ],
              nextToken: null,
            },
          },
        },
      },
    ]);

    const user = userEvent.setup();
    await user.click(await screen.findByTestId('nav-scout-report'));
    expect(navigate).toHaveBeenCalledWith('/show-sell/scout/report/PROFILE%23devon');
    expect(screen.queryByTestId('nav-scout-signups')).not.toBeInTheDocument();
  });
});
