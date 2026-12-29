/**
 * ScoutOpportunitiesPage tests — the loading gate, both query error paths,
 * the missing-campaign and empty-opportunities states, the "Include past
 * Show & Sells" toggle refetching with includePast: true, every slot state
 * (open / full / non-self-serviceable / signed up / confirmed minutes), the
 * signup and cancel mutations (exact input capture + refetch), the
 * self-service window gating (SCHEDULED/ACTIVE events, upcoming slots only),
 * the friendly status-label chips, the dismissible mutation error alerts,
 * the .ics download payload (including a null address), the back navigation,
 * and the no-campaign-id route.
 */

// cspell:ignore SHOWSELL

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { ScoutOpportunitiesPage } from '../src/pages/ScoutOpportunitiesPage';
import { GET_CAMPAIGN } from '../src/lib/graphql';
import {
  SCOUT_CAMPAIGN_OPPORTUNITIES,
  SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT,
  CANCEL_SHOW_AND_SELL_SIGNUP,
} from '../src/lib/showAndSellGraphql';

// Capture the .ics payload instead of creating blob URLs in jsdom.
const mockDownloadSignupIcs = vi.fn();
vi.mock('../src/lib/buildSignupIcs', () => ({
  downloadSignupIcs: (...args: unknown[]) => mockDownloadSignupIcs(...args),
}));

const mockNavigate = vi.fn();
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom');
  return { ...actual, useNavigate: () => mockNavigate };
});

const CAMPAIGN_RAW = 'camp-001';
const CAMPAIGN_DB = `CAMPAIGN#${CAMPAIGN_RAW}`;
const PROFILE_RAW = 'prof-001';
const PROFILE_DB = `PROFILE#${PROFILE_RAW}`;
const UNIT_CAMPAIGN_DB = 'UNITCAMPAIGN#uc-1';

const mockCampaign = {
  getCampaign: {
    __typename: 'Campaign',
    campaignId: CAMPAIGN_DB,
    profileId: PROFILE_DB,
    campaignName: 'Fall',
    campaignYear: 2026,
    startDate: '2026-09-01',
    endDate: '2026-11-30',
    catalogId: 'CAT~cat1',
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

// Far-future defaults keep every fixture slot "upcoming" no matter when the
// suite runs: the page's signup/cancel gate is the backend's self-service
// window (SCHEDULED/ACTIVE event + slot not yet started).
const FUTURE_SLOT_START = '2099-06-01T09:00:00Z';
const FUTURE_SLOT_END = '2099-06-01T11:00:00Z';

const slot = (
  slotId: string,
  label: string | null,
  capacity: number,
  activeCount: number,
  startAt: string = FUTURE_SLOT_START,
  endAt: string = FUTURE_SLOT_END,
) => ({
  __typename: 'ShowAndSellSlot',
  slotId,
  label,
  startAt,
  endAt,
  capacity,
  activeCount,
  version: 1,
});

const signup = (
  showAndSellId: string,
  slotId: string,
  status: 'ACTIVE' | 'CANCELLED',
  actualMinutes: number,
  version: number,
) => ({
  __typename: 'ParticipantSignup',
  showAndSellId,
  slotId,
  unitCampaignId: UNIT_CAMPAIGN_DB,
  profileId: PROFILE_DB,
  campaignId: CAMPAIGN_DB,
  status,
  actualMinutes,
  version,
});

const opportunity = (overrides: Record<string, unknown> = {}) => ({
  __typename: 'ShowAndSellOpportunity',
  showAndSellId: 'SHOWSELL#evt-1',
  unitId: 'UNIT#u-1',
  unitDisplayName: 'Troop 12',
  unitTimezone: 'America/Denver',
  unitCampaignId: UNIT_CAMPAIGN_DB,
  campaignName: 'Fall Show & Sell',
  locationName: 'Community Library',
  address: null,
  startAt: '2099-06-01T09:00:00Z',
  endAt: '2099-06-01T12:00:00Z',
  effectiveStatus: 'SCHEDULED',
  slots: [],
  mySignups: [],
  ...overrides,
});

// evt-1 (SCHEDULED): morning = signed up (0 min), afternoon = full with a
// CANCELLED signup, evening = open. evt-2 (ENDED): park-a = signup closed by
// the ended event, park-b = signed up (no cancel). evt-3 (SCHEDULED):
// depot = signed up with 45 confirmed minutes.
const baseOpportunities = () => ({
  scoutCampaignOpportunities: [
    opportunity({
      slots: [
        slot('SLOT#morning', 'Morning shift', 3, 1),
        slot('SLOT#afternoon', 'Afternoon shift', 1, 1),
        slot('SLOT#evening', null, 2, 0),
      ],
      mySignups: [
        signup('SHOWSELL#evt-1', 'SLOT#morning', 'ACTIVE', 0, 4),
        signup('SHOWSELL#evt-1', 'SLOT#afternoon', 'CANCELLED', 0, 9),
      ],
    }),
    opportunity({
      showAndSellId: 'SHOWSELL#evt-2',
      locationName: 'Park Pavilion',
      address: '123 Trail Rd',
      effectiveStatus: 'ENDED',
      slots: [slot('SLOT#park-a', 'Scout talk', 2, 0), slot('SLOT#park-b', null, 2, 1)],
      mySignups: [signup('SHOWSELL#evt-2', 'SLOT#park-b', 'ACTIVE', 0, 7)],
    }),
    opportunity({
      showAndSellId: 'SHOWSELL#evt-3',
      locationName: 'Service Depot',
      slots: [slot('SLOT#depot', 'Work session', 2, 1)],
      mySignups: [signup('SHOWSELL#evt-3', 'SLOT#depot', 'ACTIVE', 45, 3)],
    }),
  ],
});

const campaignMock: MockedResponse = {
  request: { query: GET_CAMPAIGN, variables: { campaignId: CAMPAIGN_DB } },
  result: { data: mockCampaign },
};

const opportunitiesMock = (includePast: boolean, data = baseOpportunities()): MockedResponse => ({
  request: { query: SCOUT_CAMPAIGN_OPPORTUNITIES, variables: { campaignId: CAMPAIGN_DB, includePast } },
  result: { data },
});

const OPPORTUNITIES_PATH = `/scouts/${encodeURIComponent(PROFILE_RAW)}/campaigns/${encodeURIComponent(CAMPAIGN_RAW)}/opportunities`;

function renderPage(mocks: MockedResponse[], initialEntry: string = OPPORTUNITIES_PATH) {
  return render(
    <MockedProvider mocks={mocks}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route path="/scouts/:profileId/campaigns/:campaignId/opportunities" element={<ScoutOpportunitiesPage />} />
          <Route path="/" element={<ScoutOpportunitiesPage />} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );
}

async function renderPopulatedPage(mocks: MockedResponse[]) {
  renderPage(mocks);
  await waitFor(() => {
    expect(screen.getByText('Community Library')).toBeInTheDocument();
  });
}

describe('ScoutOpportunitiesPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('renders a loading spinner while the queries are in flight', () => {
    renderPage([campaignMock, opportunitiesMock(false)]);
    expect(screen.getByRole('progressbar')).toBeInTheDocument();
  });

  it('shows an error alert when the campaign query fails', async () => {
    const campaignErrorMock: MockedResponse = {
      request: { query: GET_CAMPAIGN, variables: { campaignId: CAMPAIGN_DB } },
      error: new Error('Campaign lookup failed'),
    };
    renderPage([campaignErrorMock, opportunitiesMock(false)]);
    await waitFor(() => {
      expect(screen.getByText(/Campaign lookup failed/)).toBeInTheDocument();
    });
  });

  it('shows an error alert when the opportunities query fails', async () => {
    const opportunitiesErrorMock: MockedResponse = {
      request: { query: SCOUT_CAMPAIGN_OPPORTUNITIES, variables: { campaignId: CAMPAIGN_DB, includePast: false } },
      error: new Error('Opportunities lookup failed'),
    };
    renderPage([campaignMock, opportunitiesErrorMock]);
    await waitFor(() => {
      expect(screen.getByText(/Opportunities lookup failed/)).toBeInTheDocument();
    });
  });

  it('shows the empty state when the campaign is missing', async () => {
    renderPage([
      {
        request: { query: GET_CAMPAIGN, variables: { campaignId: CAMPAIGN_DB } },
        result: { data: { getCampaign: null } },
      },
      opportunitiesMock(false),
    ]);
    await waitFor(() => {
      expect(screen.getByText('No Show & Sell opportunities available right now.')).toBeInTheDocument();
    });
  });

  it('shows the empty state below the header and Include past control when there are no opportunities', async () => {
    renderPage([
      campaignMock,
      {
        request: { query: SCOUT_CAMPAIGN_OPPORTUNITIES, variables: { campaignId: CAMPAIGN_DB, includePast: false } },
        result: { data: { scoutCampaignOpportunities: [] } },
      },
    ]);
    await waitFor(() => {
      expect(screen.getByText('No Show & Sell opportunities available right now.')).toBeInTheDocument();
    });

    expect(screen.getByRole('heading', { name: 'Show & Sell Opportunities' })).toBeInTheDocument();
    expect(screen.getByRole('switch', { name: 'Include past Show & Sells' })).toBeInTheDocument();
    expect(screen.queryByText('Fall 2026')).toBeInTheDocument();
  });

  it('keeps the header and toggle mounted while toggling Include past refetches', async () => {
    const slowPastMock: MockedResponse = {
      request: {
        query: SCOUT_CAMPAIGN_OPPORTUNITIES,
        variables: { campaignId: CAMPAIGN_DB, includePast: true },
      },
      delay: 200,
      result: {
        data: {
          scoutCampaignOpportunities: [
            opportunity({ showAndSellId: 'SHOWSELL#past-1', locationName: 'Old Armory', effectiveStatus: 'ENDED' }),
          ],
        },
      },
    };
    renderPage([campaignMock, opportunitiesMock(false), slowPastMock]);

    await waitFor(() => {
      expect(screen.getByText('Community Library')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('switch'));

    // Mid-refetch: no full-page spinner and header/toggle never unmounted.
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Show & Sell Opportunities' })).toBeInTheDocument();
    expect(screen.getByRole('switch')).toBeChecked();

    expect(await screen.findByText('Old Armory')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Show & Sell Opportunities' })).toBeInTheDocument();
    expect(screen.getByRole('switch')).toBeChecked();
  });

  it('shows the empty state when the route carries no campaign id', async () => {
    renderPage([], '/');
    await waitFor(() => {
      expect(screen.getByText('No Show & Sell opportunities available right now.')).toBeInTheDocument();
    });
  });

  it('renders the header, event summaries, and slot details', async () => {
    await renderPopulatedPage([campaignMock, opportunitiesMock(false)]);

    expect(screen.getByText('Show & Sell Opportunities')).toBeInTheDocument();
    expect(screen.getByText('Fall 2026')).toBeInTheDocument();
    expect(screen.getByText('Community Library')).toBeInTheDocument();
    expect(screen.getByText('Park Pavilion')).toBeInTheDocument();
    expect(screen.getByText('123 Trail Rd')).toBeInTheDocument();
    expect(screen.getAllByText('Troop 12 · America/Denver')).toHaveLength(3);
    expect(screen.getAllByText('Scheduled')).toHaveLength(2);
    expect(screen.getByText('Ended')).toBeInTheDocument();
    expect(screen.getByText('Morning shift')).toBeInTheDocument();
    expect(screen.getByText('Scout talk')).toBeInTheDocument();
    expect(screen.getByText('1 / 3')).toBeInTheDocument();
    expect(screen.getByText('Full')).toBeInTheDocument();
    expect(screen.getAllByText('Signed Up')).toHaveLength(3);
    expect(screen.getByText('Confirmed: 45 min')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: /download calendar/i })).toHaveLength(3);
    // All six slots share the 09:00–11:00Z window (03:00–05:00 in Denver time);
    // the shared window formatter collapses the same-day date and uses 12-hour time.
    expect(screen.getAllByText('Jun 1, 2099, 3:00 AM – 5:00 AM')).toHaveLength(6);
    // The three event summaries carry the 09:00–12:00Z window (03:00–06:00 Denver).
    expect(screen.getAllByText('Jun 1, 2099, 3:00 AM – 6:00 AM')).toHaveLength(3);

    // Sign Up buttons in DOM order: afternoon (full), evening (open), park-a (ended).
    const signUpButtons = screen.getAllByRole('button', { name: /^sign up$/i });
    expect(signUpButtons).toHaveLength(3);
    expect(signUpButtons[0]).toBeDisabled();
    expect(signUpButtons[1]).not.toBeDisabled();
    expect(signUpButtons[2]).toBeDisabled();

    // Cancel Signup appears for upcoming slots on SCHEDULED/ACTIVE events
    // (morning, depot); the ENDED event's signup carries none.
    expect(screen.getAllByRole('button', { name: /cancel signup/i })).toHaveLength(2);
  });

  it('opens signup and cancel only for upcoming slots on SCHEDULED or ACTIVE events', async () => {
    // evt-4 (ACTIVE): an upcoming slot (open), a started slot (closed), and a
    // signed-up upcoming slot whose cancel stays open. evt-5 (REOPENED): a
    // future slot the scout may neither take nor release.
    const activeEvent = opportunity({
      showAndSellId: 'SHOWSELL#evt-4',
      locationName: 'Live Depot',
      effectiveStatus: 'ACTIVE',
      startAt: '2099-06-01T08:00:00Z',
      endAt: '2099-06-01T20:00:00Z',
      slots: [
        slot('SLOT#live-open', 'Upcoming shift', 2, 0),
        slot('SLOT#live-started', 'Started shift', 2, 0, '2000-01-01T09:00:00Z', '2000-01-01T11:00:00Z'),
        slot('SLOT#live-signed', 'Signed shift', 2, 1),
      ],
      mySignups: [signup('SHOWSELL#evt-4', 'SLOT#live-signed', 'ACTIVE', 0, 2)],
    });
    const reopenedEvent = opportunity({
      showAndSellId: 'SHOWSELL#evt-5',
      locationName: 'Reopened Depot',
      effectiveStatus: 'REOPENED',
      slots: [slot('SLOT#reopen-future', 'Future shift', 2, 0)],
    });

    renderPage([
      campaignMock,
      opportunitiesMock(false, { scoutCampaignOpportunities: [activeEvent, reopenedEvent] }),
    ]);
    await waitFor(() => {
      expect(screen.getByText('Live Depot')).toBeInTheDocument();
    });

    // Friendly status labels, not the raw enum spellings.
    expect(screen.getByText('Active')).toBeInTheDocument();
    expect(screen.getByText('Reopened')).toBeInTheDocument();

    // Sign Up buttons in DOM order: upcoming (enabled), started (disabled),
    // reopened-future (disabled). The signed slot renders its actions instead.
    const signUpButtons = screen.getAllByRole('button', { name: /^sign up$/i });
    expect(signUpButtons).toHaveLength(3);
    expect(signUpButtons[0]).not.toBeDisabled();
    expect(signUpButtons[1]).toBeDisabled();
    expect(signUpButtons[2]).toBeDisabled();

    // Cancel Signup: only the ACTIVE event's upcoming signed slot; the
    // started slot's and every REOPENED slot carry none.
    expect(screen.getAllByRole('button', { name: /cancel signup/i })).toHaveLength(1);
  });

  it('refetches with includePast true when the toggle is switched on', async () => {
    let capturedVariables: Record<string, unknown> | undefined;
    const pastMock: MockedResponse = {
      request: {
        query: SCOUT_CAMPAIGN_OPPORTUNITIES,
        variables: (vars: Record<string, unknown>) => {
          capturedVariables = vars;
          return true;
        },
      },
      result: {
        data: {
          scoutCampaignOpportunities: [
            ...baseOpportunities().scoutCampaignOpportunities,
            opportunity({
              showAndSellId: 'SHOWSELL#past-1',
              locationName: 'Old Armory',
              effectiveStatus: 'ENDED',
            }),
          ],
        },
      },
    };
    renderPage([campaignMock, opportunitiesMock(false), pastMock]);

    await waitFor(() => {
      expect(screen.getByText('Community Library')).toBeInTheDocument();
    });

    const toggle = screen.getByRole('switch');
    expect(toggle).not.toBeChecked();
    fireEvent.click(toggle);

    await waitFor(() => {
      expect(screen.getByText('Old Armory')).toBeInTheDocument();
    });
    expect(capturedVariables?.includePast).toBe(true);
    expect(screen.getByRole('switch')).toBeChecked();
  });

  it('signs up for an open slot with the campaign profile and an idempotency key, then refetches', async () => {
    let capturedInput: Record<string, unknown> | undefined;
    const signupMock: MockedResponse = {
      request: {
        query: SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT,
        variables: (vars: Record<string, unknown>) => {
          capturedInput = vars.input as Record<string, unknown>;
          return true;
        },
      },
      result: {
        data: { signupScoutForShowAndSellSlot: signup('SHOWSELL#evt-1', 'SLOT#evening', 'ACTIVE', 0, 1) },
      },
    };
    const refetchMock = opportunitiesMock(false, {
      scoutCampaignOpportunities: [
        opportunity({
          slots: [
            slot('SLOT#morning', 'Morning shift', 3, 1),
            slot('SLOT#afternoon', 'Afternoon shift', 1, 1),
            slot('SLOT#evening', null, 2, 1),
          ],
          mySignups: [
            signup('SHOWSELL#evt-1', 'SLOT#morning', 'ACTIVE', 0, 4),
            signup('SHOWSELL#evt-1', 'SLOT#afternoon', 'CANCELLED', 0, 9),
            signup('SHOWSELL#evt-1', 'SLOT#evening', 'ACTIVE', 0, 1),
          ],
        }),
        ...baseOpportunities().scoutCampaignOpportunities.slice(1),
      ],
    });
    await renderPopulatedPage([campaignMock, opportunitiesMock(false), signupMock, refetchMock]);

    const signUpButtons = screen.getAllByRole('button', { name: /^sign up$/i });
    fireEvent.click(signUpButtons[1]); // the open evening slot

    await waitFor(() => {
      expect(screen.getAllByText('Signed Up')).toHaveLength(4);
    });

    expect(capturedInput).toEqual({
      showAndSellId: 'SHOWSELL#evt-1',
      slotId: 'SLOT#evening',
      campaignId: CAMPAIGN_DB,
      profileId: PROFILE_DB,
      idempotencyKey: expect.any(String),
    });
    expect(capturedInput?.idempotencyKey).toMatch(/^[0-9a-f-]{36}$/);
  });

  it('cancels a signup with the signup profile and expected version, then refetches', async () => {
    let capturedInput: Record<string, unknown> | undefined;
    const cancelMock: MockedResponse = {
      request: {
        query: CANCEL_SHOW_AND_SELL_SIGNUP,
        variables: (vars: Record<string, unknown>) => {
          capturedInput = vars.input as Record<string, unknown>;
          return true;
        },
      },
      result: {
        data: { cancelShowAndSellSignup: signup('SHOWSELL#evt-1', 'SLOT#morning', 'CANCELLED', 0, 5) },
      },
    };
    const refetchMock = opportunitiesMock(false, {
      scoutCampaignOpportunities: [
        opportunity({
          slots: [
            slot('SLOT#morning', 'Morning shift', 3, 0),
            slot('SLOT#afternoon', 'Afternoon shift', 1, 1),
            slot('SLOT#evening', null, 2, 0),
          ],
          mySignups: [
            signup('SHOWSELL#evt-1', 'SLOT#morning', 'CANCELLED', 0, 5),
            signup('SHOWSELL#evt-1', 'SLOT#afternoon', 'CANCELLED', 0, 9),
          ],
        }),
        ...baseOpportunities().scoutCampaignOpportunities.slice(1),
      ],
    });
    await renderPopulatedPage([campaignMock, opportunitiesMock(false), cancelMock, refetchMock]);

    fireEvent.click(screen.getAllByRole('button', { name: /cancel signup/i })[0]); // morning slot

    await waitFor(() => {
      expect(screen.getAllByText('Signed Up')).toHaveLength(2);
    });

    expect(capturedInput).toEqual({
      showAndSellId: 'SHOWSELL#evt-1',
      slotId: 'SLOT#morning',
      profileId: PROFILE_DB,
      expectedVersion: 4,
      idempotencyKey: expect.any(String),
    });
  });

  it('shows a dismissible error alert when the signup mutation fails', async () => {
    const signupErrorMock: MockedResponse = {
      request: { query: SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT, variables: () => true },
      error: new Error('Signup failed'),
    };
    await renderPopulatedPage([campaignMock, opportunitiesMock(false), signupErrorMock]);

    const signUpButtons = screen.getAllByRole('button', { name: /^sign up$/i });
    fireEvent.click(signUpButtons[1]);

    await waitFor(() => {
      expect(screen.getByText('Signup failed')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: 'Close' }));

    await waitFor(() => {
      expect(screen.queryByText('Signup failed')).not.toBeInTheDocument();
    });
  });

  it('shows a dismissible error alert when the cancel mutation fails', async () => {
    const cancelErrorMock: MockedResponse = {
      request: { query: CANCEL_SHOW_AND_SELL_SIGNUP, variables: () => true },
      error: new Error('Cancel failed'),
    };
    await renderPopulatedPage([campaignMock, opportunitiesMock(false), cancelErrorMock]);

    fireEvent.click(screen.getAllByRole('button', { name: /cancel signup/i })[0]);

    await waitFor(() => {
      expect(screen.getByText('Cancel failed')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: 'Close' }));

    await waitFor(() => {
      expect(screen.queryByText('Cancel failed')).not.toBeInTheDocument();
    });
  });

  it('disables Cancel Signup while a cancel mutation is in flight', async () => {
    const slowCancelMock: MockedResponse = {
      request: { query: CANCEL_SHOW_AND_SELL_SIGNUP, variables: () => true },
      delay: 200,
      result: {
        data: { cancelShowAndSellSignup: signup('SHOWSELL#evt-1', 'SLOT#morning', 'CANCELLED', 0, 5) },
      },
    };
    const refetchMock = opportunitiesMock(false, {
      scoutCampaignOpportunities: [
        opportunity({
          slots: [slot('SLOT#morning', 'Morning shift', 3, 0)],
          mySignups: [],
        }),
      ],
    });
    await renderPopulatedPage([campaignMock, opportunitiesMock(false), slowCancelMock, refetchMock]);

    const cancelButtons = screen.getAllByRole('button', { name: /cancel signup/i });
    fireEvent.click(cancelButtons[0]);

    await waitFor(() => {
      for (const button of screen.getAllByRole('button', { name: /cancel signup/i })) {
        expect(button).toBeDisabled();
      }
    });

    await waitFor(() => {
      expect(screen.queryByRole('button', { name: /cancel signup/i })).not.toBeInTheDocument();
    }, { timeout: 3000 });
  });

  it('clears a previous mutation error on a new action and keeps it cleared on success', async () => {
    const signupErrorOnce: MockedResponse = {
      request: { query: SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT, variables: () => true },
      error: new Error('Signup failed'),
      maxUsageCount: 1,
    };
    const signupSuccess: MockedResponse = {
      request: { query: SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT, variables: () => true },
      result: {
        data: { signupScoutForShowAndSellSlot: signup('SHOWSELL#evt-1', 'SLOT#evening', 'ACTIVE', 0, 1) },
      },
      maxUsageCount: 1,
    };
    const refetchMock = opportunitiesMock(false, {
      scoutCampaignOpportunities: [
        opportunity({
          locationName: 'Refetched Library',
          slots: [slot('SLOT#evening', null, 2, 1)],
          mySignups: [signup('SHOWSELL#evt-1', 'SLOT#evening', 'ACTIVE', 0, 1)],
        }),
      ],
    });
    await renderPopulatedPage([campaignMock, opportunitiesMock(false), signupErrorOnce, signupSuccess, refetchMock]);

    const openSignUpButton = () => {
      const buttons = screen.getAllByRole('button', { name: /^sign up$/i }).filter((b) => !b.hasAttribute('disabled'));
      return buttons[0];
    };

    fireEvent.click(openSignUpButton());
    await waitFor(() => {
      expect(screen.getByText('Signup failed')).toBeInTheDocument();
    });

    // Second attempt without dismissing the alert first: starts clean and succeeds.
    fireEvent.click(openSignUpButton());
    expect(screen.queryByText('Signup failed')).not.toBeInTheDocument();
    expect(await screen.findByText('Refetched Library')).toBeInTheDocument();
    expect(screen.queryByText('Signup failed')).not.toBeInTheDocument();
  });

  it('downloads the signup calendar file with the exact slot details', async () => {
    await renderPopulatedPage([campaignMock, opportunitiesMock(false)]);

    fireEvent.click(screen.getAllByRole('button', { name: /download calendar/i })[0]); // morning slot

    expect(mockDownloadSignupIcs).toHaveBeenCalledWith({
      showAndSellId: 'SHOWSELL#evt-1',
      slotId: 'SLOT#morning',
      profileId: PROFILE_DB,
      locationName: 'Community Library',
      address: null,
      unitDisplayName: 'Troop 12',
      campaignName: 'Fall Show & Sell',
      unitTimezone: 'America/Denver',
      slotLabel: 'Morning shift',
      startAt: '2099-06-01T09:00:00Z',
      endAt: '2099-06-01T11:00:00Z',
    });
  });

  it('navigates back to the campaign page when the back button is clicked', async () => {
    await renderPopulatedPage([campaignMock, opportunitiesMock(false)]);

    fireEvent.click(screen.getByRole('button', { name: /back to campaigns/i }));

    expect(mockNavigate).toHaveBeenCalledWith(
      `/scouts/${encodeURIComponent(PROFILE_DB)}/campaigns/${encodeURIComponent(CAMPAIGN_DB)}`,
    );
  });
});
