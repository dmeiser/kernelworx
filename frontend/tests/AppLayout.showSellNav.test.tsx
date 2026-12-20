
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import { BrowserRouter } from 'react-router-dom';
import { AppLayout } from '../src/components/AppLayout';
import { LIST_MY_PROFILES, LIST_MY_SHARED_CAMPAIGNS, LIST_MY_SHARES, LIST_SCOUT_CAMPAIGN_JOINS } from '../src/lib/graphql';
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
  return { request: { query: LIST_MY_SHARES, variables: {} }, result: { data: { listMyShares: shares } } };
}

function joinsMock(profileId: string, campaigns: unknown[]) {
  return {
    request: { query: LIST_SCOUT_CAMPAIGN_JOINS, variables: { profileId } },
    result: { data: { listCampaignsByProfile: { __typename: 'CampaignConnection', campaigns, nextToken: null } } },
  };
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
    await user.click(await screen.findByTestId('nav-scout-signups'));
    expect(navigate).toHaveBeenCalledWith(
      '/show-sell/campaigns/UNITCAMP%23pack-3149-fall/opportunities?profile=PROFILE%23devon',
    );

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

  it('falls back to the generic Scout report picker route when multiple joinable profiles exist', async () => {
    renderLayout([
      profilesMock([profile('PROFILE#devon', 'Devon Scout'), profile('PROFILE#emery', 'Emery Scout')]),
      sharesMock(),
    ]);

    const user = userEvent.setup();
    await user.click(await screen.findByTestId('nav-scout-report'));
    expect(navigate).toHaveBeenCalledWith('/show-sell/scout/report');
    expect(screen.queryByTestId('nav-scout-signups')).not.toBeInTheDocument();
  });
});
