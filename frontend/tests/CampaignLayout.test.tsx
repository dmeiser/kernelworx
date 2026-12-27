/**
 * CampaignLayout tests: header action ("Show & Sell") navigation to
 * /campaigns/:campaignId/opportunities, tab rendering by permission, back
 * navigation, loading and error gates.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { CampaignLayout } from '../src/pages/CampaignLayout';
import { GET_CAMPAIGN, GET_PROFILE } from '../src/lib/graphql';

// Stub the nested route pages so CampaignLayout tests never fire their queries.
vi.mock('../src/pages/OrdersPage', () => ({ OrdersPage: () => <div>Orders Page Stub</div> }));
vi.mock('../src/pages/OrderEditorPage', () => ({ OrderEditorPage: () => <div>Order Editor Stub</div> }));
vi.mock('../src/pages/ReportsPage', () => ({ ReportsPage: () => <div>Reports Page Stub</div> }));
vi.mock('../src/pages/CampaignSettingsPage', () => ({ CampaignSettingsPage: () => <div>Settings Page Stub</div> }));
vi.mock('../src/pages/CampaignSummaryPage', () => ({ CampaignSummaryPage: () => <div>Summary Page Stub</div> }));

const mockNavigate = vi.fn();
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom');
  return { ...actual, useNavigate: () => mockNavigate };
});

const PROFILE_DB = 'PROFILE#prof-1';
const CAMPAIGN_DB = 'CAMPAIGN#camp-1';

const campaignData = {
  getCampaign: {
    __typename: 'Campaign',
    campaignId: CAMPAIGN_DB,
    profileId: PROFILE_DB,
    campaignName: 'Fall',
    campaignYear: 2026,
    startDate: '2026-09-01',
    endDate: '2026-11-30',
    catalogId: 'CAT~cat-1',
    unitType: 'Pack',
    unitNumber: 42,
    city: 'Anytown',
    state: 'CA',
    isActive: true,
    createdAt: '2026-01-01T00:00:00Z',
    updatedAt: '2026-01-01T00:00:00Z',
    totalOrders: 0,
    totalRevenueCents: 0,
    catalog: null,
  },
};

const profileData = (overrides: Record<string, unknown> = {}) => ({
  getProfile: {
    __typename: 'SellerProfile',
    profileId: PROFILE_DB,
    ownerAccountId: 'ACCOUNT#acct-1',
    sellerName: 'Scout One',
    createdAt: '2026-01-01T00:00:00Z',
    updatedAt: '2026-01-01T00:00:00Z',
    isOwner: true,
    permissions: ['READ', 'WRITE'],
    ...overrides,
  },
});

function defaultLayoutMocks(campaignResult?: unknown, profileResult?: unknown): MockedResponse[] {
  return [
    {
      request: { query: GET_CAMPAIGN, variables: { campaignId: CAMPAIGN_DB } },
      result: (campaignResult ?? { data: campaignData }) as MockedResponse['result'],
    },
    {
      request: { query: GET_PROFILE, variables: { profileId: PROFILE_DB } },
      result: (profileResult ?? { data: profileData() }) as MockedResponse['result'],
    },
  ];
}

function renderLayout(mocks?: MockedResponse[], rawCampaignId = 'camp-1') {
  const entry = `/scouts/prof-1/campaigns/${encodeURIComponent(rawCampaignId)}/orders`;
  return render(
    <MockedProvider mocks={mocks ?? defaultLayoutMocks()}>
      <MemoryRouter initialEntries={[entry]}>
        <Routes>
          <Route path="/scouts/:profileId/campaigns/:campaignId/*" element={<CampaignLayout />} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );
}

describe('CampaignLayout', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('shows a loading spinner while the campaign and profile load', () => {
    renderLayout([
      { request: { query: GET_CAMPAIGN, variables: { campaignId: CAMPAIGN_DB } }, delay: Infinity },
      { request: { query: GET_PROFILE, variables: { profileId: PROFILE_DB } }, delay: Infinity },
    ]);

    expect(screen.getByRole('progressbar')).toBeInTheDocument();
  });

  it('renders the Show & Sell header action and navigates to the prefixed opportunities URL', async () => {
    renderLayout();

    const button = await screen.findByRole('button', { name: 'Show & Sell' });
    fireEvent.click(button);

    expect(mockNavigate).toHaveBeenCalledWith(`/campaigns/${encodeURIComponent(CAMPAIGN_DB)}/opportunities`);
    expect(screen.getByRole('heading', { name: 'Fall 2026' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Orders' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Settings' })).toBeInTheDocument();
    expect(screen.getByText('Orders Page Stub')).toBeInTheDocument();
  });

  it('URL-encodes the normalized campaign id in the Show & Sell action URL', async () => {
    // Route param carrying a slash must survive encodeURIComponent in the target path.
    const rawId = 'camp/sub';
    const prefixed = `CAMPAIGN#${rawId}`;
    renderLayout(
      [
        { request: { query: GET_CAMPAIGN, variables: { campaignId: prefixed } }, result: { data: campaignData } },
        { request: { query: GET_PROFILE, variables: { profileId: PROFILE_DB } }, result: { data: profileData() } },
      ],
      rawId,
    );

    fireEvent.click(await screen.findByRole('button', { name: 'Show & Sell' }));
    expect(mockNavigate).toHaveBeenCalledWith(`/campaigns/${encodeURIComponent(prefixed)}/opportunities`);
  });

  it('hides the Settings tab for read-only profiles and navigates back to the campaign list', async () => {
    renderLayout(defaultLayoutMocks(undefined, { data: profileData({ isOwner: false, permissions: ['READ'] }) }));

    await screen.findByRole('button', { name: 'Show & Sell' });
    expect(screen.queryByRole('tab', { name: 'Settings' })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Back to campaigns' }));
    expect(mockNavigate).toHaveBeenCalledWith('/scouts/prof-1/campaigns');
  });

  it('shows an error alert when the campaign is not found', async () => {
    renderLayout(defaultLayoutMocks({ data: { getCampaign: null } }));

    await waitFor(() => {
      expect(screen.getByText(/Campaign not found or you don't have access/)).toBeInTheDocument();
    });
  });

  it('navigates via breadcrumbs and tab clicks', async () => {
    renderLayout();

    await screen.findByRole('button', { name: 'Show & Sell' });
    fireEvent.click(screen.getByText('Scouts'));
    expect(mockNavigate).toHaveBeenCalledWith('/scouts');

    fireEvent.click(screen.getByText('Scout One'));
    expect(mockNavigate).toHaveBeenCalledWith('/scouts/prof-1/campaigns');

    fireEvent.click(screen.getByRole('tab', { name: 'Summary' }));
    expect(mockNavigate).toHaveBeenCalledWith('/scouts/prof-1/campaigns/camp-1/summary');
  });

  it('formats missing, start-only, and end-only date ranges and falls back to Orders on unknown sub-paths', async () => {
    const noDates = { getCampaign: { ...campaignData.getCampaign, startDate: null, endDate: null } };
    const { unmount } = render(
      <MockedProvider mocks={defaultLayoutMocks({ data: noDates })}>
        <MemoryRouter initialEntries={['/scouts/prof-1/campaigns/camp-1/unknown']}>
          <Routes>
            <Route path="/scouts/:profileId/campaigns/:campaignId/*" element={<CampaignLayout />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );
    await screen.findByRole('button', { name: 'Show & Sell' });
    expect(screen.getByRole('tab', { name: 'Orders' })).toHaveAttribute('aria-selected', 'true');
    unmount();

    const startOnly = { getCampaign: { ...campaignData.getCampaign, startDate: '2026-09-01', endDate: null } };
    const { unmount: unmountStart } = renderLayout(defaultLayoutMocks({ data: startOnly }));
    expect(await screen.findByText(/September 1, 2026/)).toBeInTheDocument();
    unmountStart();

    const endOnly = { getCampaign: { ...campaignData.getCampaign, startDate: null, endDate: '2026-11-30' } };
    renderLayout(defaultLayoutMocks({ data: endOnly }));
    expect(await screen.findByText(/- November 30, 2026/)).toBeInTheDocument();
  });

  it('shows Loading... breadcrumb when profile is missing and shows Settings for WRITE-share non-owners', async () => {
    const { unmount } = renderLayout(defaultLayoutMocks(undefined, { data: { getProfile: null } }));
    await screen.findByRole('button', { name: 'Show & Sell' });
    expect(screen.getByText('Loading...')).toBeInTheDocument();
    expect(screen.queryByRole('tab', { name: 'Settings' })).not.toBeInTheDocument();
    unmount();

    renderLayout(defaultLayoutMocks(undefined, { data: profileData({ isOwner: false, permissions: ['WRITE'] }) }));
    await screen.findByRole('button', { name: 'Show & Sell' });
    expect(screen.getByRole('tab', { name: 'Settings' })).toBeInTheDocument();
  });
});
