/**
 * ScoutOpportunitiesPage tests — the multi-kid parent Show & Sells hub.
 *
 * Covers the aggregation hook (owned + READ/WRITE shared profiles, active
 * campaign filtering, pagination, dedupe by showAndSellId, chronological
 * sort), the list view (summary chips, per-kid signup chips, empty state,
 * Include past toggle, card/View Slots navigation), and the detail view
 * (breadcrumbs, header, per-kid signup/cancel rows, mutation inputs,
 * dismissible errors, .ics payload, not-found state, and the includePast
 * direct-link guarantee). Also covers query-error surfacing — under Apollo
 * v4 `errorPolicy: 'all'` a failed query RESOLVES as { data, error } instead
 * of throwing, so GraphQL/network failures must render a retryable error
 * alert (with the non-owned share-access tolerance) — and stay-mounted
 * navigation across /show-sells <-> /show-sells/:id (zero-refetch drill-in,
 * past-window widening without a Not Found flash, mutationError reset).
 */

// cspell:ignore SHOWSELL

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent, act } from '@testing-library/react';
import type { ApolloClient } from '@apollo/client';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { GraphQLError } from 'graphql';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { ScoutOpportunitiesPage } from '../src/pages/ScoutOpportunitiesPage';
import { LIST_MY_PROFILES, LIST_MY_SHARES, LIST_CAMPAIGNS_BY_PROFILE } from '../src/lib/graphql';
import {
  SCOUT_CAMPAIGN_OPPORTUNITIES,
  SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT,
  CANCEL_SHOW_AND_SELL_SIGNUP,
} from '../src/lib/showAndSellGraphql';
import { PARTICIPANT_PAYMENT_METHOD_QR_DOWNLOAD_URL } from '../src/lib/unitGraphql';

// Capture the .ics payload instead of creating blob URLs in jsdom; the rest of
// the module (buildBoothSheetUrl) stays real so the page's deep-link builder runs.
const mockDownloadSignupIcs = vi.fn();
vi.mock('../src/lib/buildSignupIcs', async () => {
  const actual = await vi.importActual<typeof import('../src/lib/buildSignupIcs')>('../src/lib/buildSignupIcs');
  return {
    ...actual,
    downloadSignupIcs: (...args: unknown[]) => mockDownloadSignupIcs(...args),
  };
});

// Capture the booth PDF input instead of building a real PDF in jsdom.
const mockDownloadBoothSheetPdf = vi.fn();
vi.mock('../src/lib/boothSheetPdf', () => ({
  downloadBoothSheetPdf: (...args: unknown[]) => mockDownloadBoothSheetPdf(...args),
}));

// The QR sign pipeline: fetchQrAsDataUrl fetches each pre-signed QR URL and
// embeds the bytes. Stub fetch with a deterministic tiny PNG so the resolved
// data URLs are stable assertions.
const QR_BYTES = [137, 80, 78, 71, 13, 10, 26, 10];
const QR_DATA_URL = `data:image/png;base64,${btoa(String.fromCharCode(...QR_BYTES))}`;
const mockQrFetch = vi.fn(async () => ({
  ok: true,
  headers: { get: (name: string) => (name === 'content-type' ? 'image/png' : null) },
  arrayBuffer: async () => new Uint8Array(QR_BYTES).buffer as ArrayBuffer,
}));

beforeEach(() => {
  vi.stubGlobal('fetch', mockQrFetch);
});

// Navigation tests drive the REAL router (the page stays mounted across
// /show-sells <-> /show-sells/:id exactly like the AuthedRoutes pathless-layout
// mount); the default-off flag keeps the call-capture behavior every other
// test relies on. `realNavigate` is refreshed on every useNavigate call.
let realNavigate: ((to: string | number) => void) | null = null;
let delegateNavigation = false;
const mockNavigate = vi.fn((to: string | number) => {
  if (delegateNavigation) {
    realNavigate?.(to);
  }
});
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom');
  return {
    ...actual,
    useNavigate: () => {
      realNavigate = actual.useNavigate() as (to: string | number) => void;
      return mockNavigate;
    },
  };
});

const TS = '2026-01-01T00:00:00Z';
const PROFILE_A = 'PROFILE#prof-a'; // Alex — owned
const PROFILE_B = 'PROFILE#prof-b'; // Blair — owned
const PROFILE_C = 'PROFILE#prof-c'; // Casey — WRITE share
const PROFILE_D = 'PROFILE#prof-d'; // Dana — READ share
const CAMP_A1 = 'CAMPAIGN#camp-a1'; // active, Alex
const CAMP_A2 = 'CAMPAIGN#camp-a2'; // INACTIVE, Alex (noise-filtered)
const CAMP_A3 = 'CAMPAIGN#camp-a3'; // active, Alex (pagination page 2)
const CAMP_B1 = 'CAMPAIGN#camp-b1'; // active, Blair
const CAMP_C1 = 'CAMPAIGN#camp-c1'; // active, Casey
const CAMP_D1 = 'CAMPAIGN#camp-d1'; // active, Dana
const UNIT_CAMPAIGN_DB = 'UNITCAMPAIGN#uc-1';

// Far-future defaults keep every fixture slot "upcoming" no matter when the
// suite runs: the signup/cancel gate is the backend's self-service window
// (SCHEDULED/ACTIVE event + slot not yet started).
const FUTURE_SLOT_START = '2099-07-01T09:00:00Z';
const FUTURE_SLOT_END = '2099-07-01T11:00:00Z';
const PAST_EVENT_START = '2098-06-01T09:00:00Z';
const PAST_EVENT_END = '2098-06-01T12:00:00Z';

const sellerProfile = (profileId: string, sellerName: string) => ({
  __typename: 'SellerProfile',
  profileId,
  ownerAccountId: 'ACCOUNT#acct-1',
  sellerName,
  createdAt: TS,
  updatedAt: TS,
  isOwner: true,
  permissions: ['READ', 'WRITE'],
  latestCampaign: null,
});

const sharedProfile = (profileId: string, sellerName: string, permissions: string[]) => ({
  __typename: 'SharedProfile',
  profileId,
  ownerAccountId: 'ACCOUNT#acct-9',
  sellerName,
  unitType: 'Pack',
  unitNumber: 10,
  createdAt: TS,
  updatedAt: TS,
  isOwner: false,
  permissions,
  latestCampaign: null,
});

const campaign = (campaignId: string, profileId: string, isActive = true) => ({
  __typename: 'Campaign',
  campaignId,
  profileId,
  campaignName: 'Summer',
  campaignYear: 2099,
  startDate: '2099-06-01',
  endDate: '2099-08-31',
  catalogId: 'CAT~cat1',
  unitType: 'Troop',
  unitNumber: 12,
  city: 'Anytown',
  state: 'CA',
  isActive,
  createdAt: TS,
  updatedAt: TS,
  totalOrders: 0,
  totalRevenueCents: 0,
});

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
  profileId: string,
  campaignId: string,
  status: 'ACTIVE' | 'CANCELLED',
  actualMinutes: number,
  version: number,
) => ({
  __typename: 'ParticipantSignup',
  showAndSellId,
  slotId,
  unitCampaignId: UNIT_CAMPAIGN_DB,
  profileId,
  campaignId,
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
  campaignName: 'Summer Show & Sell',
  locationName: 'Community Library',
  address: null,
  startAt: '2099-07-01T09:00:00Z',
  endAt: '2099-07-01T12:00:00Z',
  effectiveStatus: 'SCHEDULED',
  weOweEnabled: false,
  catalogProducts: [
    { __typename: 'CatalogProductSummary', productId: 'prod-1', productName: 'Caramel Corn', priceCents: 1500, sortOrder: 1 },
  ],
  unitPaymentMethods: [
    { __typename: 'UnitPaymentMethodSummary', paymentMethodId: 'BUILTIN#CASH', displayName: 'Cash', isBuiltIn: true, isActive: true, hasQrCode: false },
    { __typename: 'UnitPaymentMethodSummary', paymentMethodId: 'pm-venmo', displayName: 'Venmo', isBuiltIn: false, isActive: true, hasQrCode: true },
  ],
  slots: [],
  mySignups: [],
  ...overrides,
});

// evt-1 (SCHEDULED, 2099): morning = 1/3 open, afternoon = 1/1 FULL,
// evening = 0/2 open; Alex holds an ACTIVE morning signup (v4).
const evt1 = (overrides: Record<string, unknown> = {}) =>
  opportunity({
    slots: [
      slot('SLOT#morning', 'Morning shift', 3, 1),
      slot('SLOT#afternoon', null, 1, 1),
      slot('SLOT#evening', null, 2, 0),
    ],
    mySignups: [signup('SHOWSELL#evt-1', 'SLOT#morning', PROFILE_A, CAMP_A1, 'ACTIVE', 0, 4)],
    ...overrides,
  });

// evt-2 (ENDED, 2098): past event, only returned with includePast.
const evt2 = () =>
  opportunity({
    showAndSellId: 'SHOWSELL#evt-2',
    locationName: 'Park Pavilion',
    address: '123 Trail Rd',
    startAt: PAST_EVENT_START,
    endAt: PAST_EVENT_END,
    effectiveStatus: 'ENDED',
    slots: [
      slot('SLOT#park-a', 'Scout talk', 2, 0, '2098-06-01T09:00:00Z', '2098-06-01T11:00:00Z'),
      slot('SLOT#park-b', null, 2, 1, '2098-06-01T09:00:00Z', '2098-06-01T11:00:00Z'),
    ],
    mySignups: [signup('SHOWSELL#evt-2', 'SLOT#park-b', PROFILE_A, CAMP_A1, 'ACTIVE', 0, 7)],
  });

// evt-3 (SCHEDULED, no slots) and evt-4 (ACTIVE, every slot full).
const evt3 = (overrides: Record<string, unknown> = {}) =>
  opportunity({ showAndSellId: 'SHOWSELL#evt-3', locationName: 'Service Depot', ...overrides });

const evt4 = (overrides: Record<string, unknown> = {}) =>
  opportunity({
    showAndSellId: 'SHOWSELL#evt-4',
    locationName: 'Rec Center',
    effectiveStatus: 'ACTIVE',
    slots: [slot('SLOT#rec', 'Rec shift', 1, 1)],
    ...overrides,
  });

// --- Mock builders ---

// maxUsageCount: Infinity keeps these reusable across the refresh() refetches
// that mutation tests trigger (MockLink removes a mock after one use by default).
const profilesMock: MockedResponse = {
  request: { query: LIST_MY_PROFILES },
  maxUsageCount: Infinity,
  result: {
    data: {
      listMyProfiles: {
        profiles: [sellerProfile(PROFILE_A, 'Alex'), sellerProfile(PROFILE_B, 'Blair')],
        nextToken: null,
      },
    },
  },
};

const sharesMock: MockedResponse = {
  request: { query: LIST_MY_SHARES },
  maxUsageCount: Infinity,
  result: {
    data: {
      listMyShares: [sharedProfile(PROFILE_C, 'Casey', ['WRITE']), sharedProfile(PROFILE_D, 'Dana', ['READ'])],
    },
  },
};

/** One profile's campaign page (first page only; the fixtures never paginate). */
const campaignsMock = (profileId: string, campaigns: Record<string, unknown>[]): MockedResponse => ({
  request: {
    query: LIST_CAMPAIGNS_BY_PROFILE,
    variables: (vars: Record<string, unknown>) => vars.profileId === profileId && !vars.nextToken,
  },
  maxUsageCount: Infinity,
  result: { data: { listCampaignsByProfile: { campaigns, nextToken: null } } },
});

/** Standard campaign pages: Alex (active + inactive), Blair, Casey, Dana. */
const campaignMocks = (): MockedResponse[] => [
  campaignsMock(PROFILE_A, [campaign(CAMP_A1, PROFILE_A), campaign(CAMP_A2, PROFILE_A, false)]),
  campaignsMock(PROFILE_B, [campaign(CAMP_B1, PROFILE_B)]),
  campaignsMock(PROFILE_C, [campaign(CAMP_C1, PROFILE_C)]),
  campaignsMock(PROFILE_D, [campaign(CAMP_D1, PROFILE_D)]),
];

const opportunitiesMock = (
  campaignId: string,
  includePast: boolean,
  opportunities: Record<string, unknown>[],
): MockedResponse => ({
  request: {
    query: SCOUT_CAMPAIGN_OPPORTUNITIES,
    variables: (vars: Record<string, unknown>) =>
      vars.campaignId === campaignId && vars.includePast === includePast,
  },
  result: { data: { scoutCampaignOpportunities: opportunities } },
});

/** List-view opportunity mocks (includePast: false; camp-a2 is never queried). */
const listOpportunityMocks = (): MockedResponse[] => [
  opportunitiesMock(CAMP_A1, false, [evt1(), evt3(), evt4()]),
  opportunitiesMock(CAMP_B1, false, []),
  opportunitiesMock(CAMP_C1, false, [evt1()]),
  opportunitiesMock(CAMP_D1, false, [evt1()]),
];

/** Detail-view opportunity mocks: every campaign queried with includePast: true. */
const detailOpportunityMocks = (
  campA1Data: Record<string, unknown>[] = [evt1(), evt3(), evt4()],
): MockedResponse[] => [
  opportunitiesMock(CAMP_A1, true, campA1Data),
  opportunitiesMock(CAMP_A2, true, []),
  opportunitiesMock(CAMP_B1, true, []),
  opportunitiesMock(CAMP_C1, true, [evt1()]),
  opportunitiesMock(CAMP_D1, true, [evt1()]),
];

const PROD_DEFAULT_OPTIONS = {
  watchQuery: { errorPolicy: 'all' },
  query: { errorPolicy: 'all' },
} as unknown as ApolloClient.DefaultOptions;

function renderPage(mocks: MockedResponse[], initialEntry: string = '/show-sells') {
  return render(
    // Mirrors the production client (src/lib/apollo.ts): under errorPolicy
    // 'all' a failed query RESOLVES as { data: undefined, error } instead of
    // throwing — the error-surfacing tests below pin that the page surfaces
    // those errors instead of swallowing them into its empty state.
    <MockedProvider mocks={mocks} defaultOptions={PROD_DEFAULT_OPTIONS}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          {/* Mirrors the AuthedRoutes pathless-layout mount: the page stays
              mounted across /show-sells <-> /show-sells/:showAndSellId. */}
          <Route element={<ScoutOpportunitiesPage />}>
            <Route path="/show-sells" element={null} />
            <Route path="/show-sells/:showAndSellId" element={null} />
            <Route path="/show-sells/:showAndSellId/booth-sheet" element={null} />
          </Route>
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );
}

const LIST_MOCKS = (): MockedResponse[] => [profilesMock, sharesMock, ...campaignMocks(), ...listOpportunityMocks()];

async function renderListPage() {
  renderPage(LIST_MOCKS());
  await waitFor(() => {
    expect(screen.getByText('Community Library')).toBeInTheDocument();
  });
}

async function renderDetailPage(showAndSellId: string = 'SHOWSELL#evt-1') {
  renderPage(
    [profilesMock, sharesMock, ...campaignMocks(), ...detailOpportunityMocks()],
    `/show-sells/${encodeURIComponent(showAndSellId)}`,
  );
  await waitFor(() => {
    expect(screen.getByRole('heading', { level: 1, name: 'Community Library' })).toBeInTheDocument();
  });
}

/** Query-issue counters backing the zero-refetch navigation assertions. */
interface QueryHits {
  profiles: number;
  shares: number;
  campaigns: number;
  opportunities: number;
}

/**
 * Wraps a MockedResponse so every issue of its query bumps a counter —
 * counted at the matcher, i.e. when the query is issued, before any delay.
 */
function countingMock(mock: MockedResponse, hits: QueryHits, key: keyof QueryHits): MockedResponse {
  const { request, ...rest } = mock;
  const matcher = request.variables;
  return {
    ...rest,
    request: {
      query: request.query,
      variables: (vars: Record<string, unknown>) => {
        hits[key] += 1;
        return typeof matcher === 'function' ? matcher(vars) : true;
      },
    },
  };
}

/** A failed query result carrying a GraphQL error (optionally with a backend error code). */
const gqlErrorResult = (data: Record<string, unknown>, message: string, errorCode?: string) => ({
  data,
  errors: [new GraphQLError(message, errorCode ? { extensions: { errorCode } } : undefined)],
});

describe('ScoutOpportunitiesPage — list view (/show-sells)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    delegateNavigation = false;
  });

  it('renders a loading spinner while the aggregation is in flight', () => {
    renderPage([
      { ...profilesMock, delay: Infinity } as MockedResponse,
      sharesMock,
      ...campaignMocks(),
      ...listOpportunityMocks(),
    ]);
    expect(screen.getByRole('progressbar')).toBeInTheDocument();
  });

  it('shows an error alert when the profile lookup fails', async () => {
    renderPage([
      { request: { query: LIST_MY_PROFILES }, error: new Error('Profiles lookup failed') },
      sharesMock,
      ...campaignMocks(),
      ...listOpportunityMocks(),
    ]);
    await waitFor(() => {
      expect(screen.getByText(/Profiles lookup failed/)).toBeInTheDocument();
    });
  });

  it('renders the header, the Include past toggle, and one deduplicated card per event', async () => {
    await renderListPage();

    expect(screen.getByRole('heading', { name: 'Show & Sells' })).toBeInTheDocument();
    expect(
      screen.getByText('Browse upcoming Show & Sell events and sign up your scouts.'),
    ).toBeInTheDocument();
    expect(screen.getByRole('switch', { name: 'Include past Show & Sells' })).toBeInTheDocument();

    // evt-1 is discoverable through three campaigns (camp-a1, camp-c1,
    // camp-d1) but must render exactly one card.
    expect(screen.getAllByText('Community Library')).toHaveLength(1);
    expect(screen.getByText('Service Depot')).toBeInTheDocument();
    expect(screen.getByText('Rec Center')).toBeInTheDocument();
    // The inactive camp-a2 is filtered out, so no noise from it.
    expect(screen.getAllByText('Troop 12 · America/Denver')).toHaveLength(3);
    expect(screen.getAllByText('Scheduled')).toHaveLength(2);
    expect(screen.getByText('Active')).toBeInTheDocument();
    // Shared windows: the 09:00–12:00Z event window is 3:00–6:00 AM Denver.
    expect(screen.getAllByText('Jul 1, 2099, 3:00 AM – 6:00 AM')).toHaveLength(3);
  });

  it('shows the available-slots summary chip: open count, No slots yet, and Full', async () => {
    await renderListPage();

    // evt-1: morning (open) + evening (open) = 2 open; afternoon is full.
    expect(screen.getByText('2 slots open')).toBeInTheDocument();
    // evt-3 has no slots at all.
    expect(screen.getByText('No slots yet')).toBeInTheDocument();
    // evt-4 (ACTIVE) has every slot full.
    expect(screen.getByText('Full')).toBeInTheDocument();
  });

  it('shows a per-kid signup summary chip for each scout with ACTIVE signups', async () => {
    const mocks = [
      profilesMock,
      sharesMock,
      ...campaignMocks(),
      opportunitiesMock(CAMP_A1, false, [
        evt1({
          mySignups: [
            signup('SHOWSELL#evt-1', 'SLOT#morning', PROFILE_A, CAMP_A1, 'ACTIVE', 0, 4),
            signup('SHOWSELL#evt-1', 'SLOT#evening', PROFILE_A, CAMP_A1, 'ACTIVE', 0, 5),
          ],
        }),
        evt3(),
        evt4(),
      ]),
      // Casey's campaign copy carries Casey's own signup (the backend scopes
      // mySignups per profile), plus Alex's for the shared event.
      opportunitiesMock(CAMP_C1, false, [
        evt1({
          mySignups: [
            signup('SHOWSELL#evt-1', 'SLOT#morning', PROFILE_A, CAMP_A1, 'ACTIVE', 0, 4),
            signup('SHOWSELL#evt-1', 'SLOT#evening', PROFILE_A, CAMP_A1, 'ACTIVE', 0, 5),
            signup('SHOWSELL#evt-1', 'SLOT#evening', PROFILE_C, CAMP_C1, 'ACTIVE', 0, 2),
          ],
        }),
      ]),
      opportunitiesMock(CAMP_B1, false, []),
      opportunitiesMock(CAMP_D1, false, []),
    ];
    renderPage(mocks);
    await waitFor(() => {
      expect(screen.getByText('Community Library')).toBeInTheDocument();
    });

    // Two ACTIVE signups for Alex, one for Casey; sorted by seller name.
    expect(screen.getByText('Alex: 2 slots')).toBeInTheDocument();
    expect(screen.getByText('Casey: 1 slot')).toBeInTheDocument();
    const chips = screen.getAllByText(/: \d+ slots?$/);
    expect(chips.map((chip) => chip.textContent)).toEqual(['Alex: 2 slots', 'Casey: 1 slot']);
  });

  it('keeps READ-only shared profiles accessible (they see events and get signup chips)', async () => {
    renderPage([
      profilesMock,
      sharesMock,
      ...campaignMocks(),
      opportunitiesMock(CAMP_A1, false, [evt1(), evt3(), evt4()]),
      opportunitiesMock(CAMP_B1, false, []),
      opportunitiesMock(CAMP_C1, false, [evt1()]),
      // Dana's campaign copy carries Dana's own ACTIVE signup.
      opportunitiesMock(CAMP_D1, false, [
        evt1({
          mySignups: [signup('SHOWSELL#evt-1', 'SLOT#evening', PROFILE_D, CAMP_D1, 'ACTIVE', 0, 3)],
        }),
      ]),
    ]);
    await waitFor(() => {
      expect(screen.getByText('Community Library')).toBeInTheDocument();
    });

    // Dana (READ share) is aggregated into the event — her ACTIVE signup chip
    // proves the READ-only share survived the merge (the detail test below
    // proves her Sign Up button is disabled).
    expect(screen.getAllByText('Community Library')).toHaveLength(1);
    expect(screen.getByText('Alex: 1 slot')).toBeInTheDocument();
    expect(screen.getByText('Dana: 1 slot')).toBeInTheDocument();
  });

  it('walks paginated campaign pages and includes page-2 campaigns', async () => {
    renderPage([
      profilesMock,
      sharesMock,
      {
        request: {
          query: LIST_CAMPAIGNS_BY_PROFILE,
          variables: (vars: Record<string, unknown>) => vars.profileId === PROFILE_A && !vars.nextToken,
        },
        result: {
          data: { listCampaignsByProfile: { campaigns: [campaign(CAMP_A1, PROFILE_A)], nextToken: 'page-2' } },
        },
      },
      {
        request: {
          query: LIST_CAMPAIGNS_BY_PROFILE,
          variables: (vars: Record<string, unknown>) => vars.profileId === PROFILE_A && vars.nextToken === 'page-2',
        },
        result: {
          data: {
            listCampaignsByProfile: { campaigns: [campaign(CAMP_A3, PROFILE_A)], nextToken: null },
          },
        },
      },
      campaignsMock(PROFILE_B, [campaign(CAMP_B1, PROFILE_B)]),
      campaignsMock(PROFILE_C, [campaign(CAMP_C1, PROFILE_C)]),
      campaignsMock(PROFILE_D, [campaign(CAMP_D1, PROFILE_D)]),
      opportunitiesMock(CAMP_A1, false, [evt1()]),
      opportunitiesMock(CAMP_A3, false, [evt3({ locationName: 'Page Two Depot' })]),
      opportunitiesMock(CAMP_B1, false, []),
      opportunitiesMock(CAMP_C1, false, []),
      opportunitiesMock(CAMP_D1, false, []),
    ]);
    await waitFor(() => {
      expect(screen.getByText('Page Two Depot')).toBeInTheDocument();
    });
    expect(screen.getByText('Community Library')).toBeInTheDocument();
  });

  it('shows the empty state with a unit-campaign hint when there are no opportunities', async () => {
    renderPage([
      profilesMock,
      sharesMock,
      ...campaignMocks(),
      opportunitiesMock(CAMP_A1, false, []),
      opportunitiesMock(CAMP_B1, false, []),
      opportunitiesMock(CAMP_C1, false, []),
      opportunitiesMock(CAMP_D1, false, []),
    ]);
    await waitFor(() => {
      expect(screen.getByText('No Show & Sell opportunities available right now.')).toBeInTheDocument();
    });
    expect(
      screen.getByText(/join a unit campaign and your unit schedules one/i),
    ).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Show & Sells' })).toBeInTheDocument();
    expect(screen.getByRole('switch', { name: 'Include past Show & Sells' })).toBeInTheDocument();
  });

  it('refetches with includePast true when the toggle is switched on, sorting past events first', async () => {
    const capturedIncludePast: boolean[] = [];
    const toggleMocks: MockedResponse[] = [
      profilesMock,
      sharesMock,
      ...campaignMocks(),
      opportunitiesMock(CAMP_A1, false, [evt1(), evt3(), evt4()]),
      opportunitiesMock(CAMP_B1, false, []),
      opportunitiesMock(CAMP_C1, false, [evt1()]),
      opportunitiesMock(CAMP_D1, false, [evt1()]),
      {
        request: {
          query: SCOUT_CAMPAIGN_OPPORTUNITIES,
          variables: (vars: Record<string, unknown>) => {
            if (vars.campaignId === CAMP_A1) {
              capturedIncludePast.push(vars.includePast as boolean);
            }
            return vars.campaignId === CAMP_A1 && vars.includePast === true;
          },
        },
        result: { data: { scoutCampaignOpportunities: [evt2(), evt1(), evt3(), evt4()] } },
      },
      opportunitiesMock(CAMP_A2, true, []),
      opportunitiesMock(CAMP_B1, true, []),
      opportunitiesMock(CAMP_C1, true, [evt1()]),
      opportunitiesMock(CAMP_D1, true, [evt1()]),
    ];
    renderPage(toggleMocks);
    await waitFor(() => {
      expect(screen.getByText('Community Library')).toBeInTheDocument();
    });
    expect(screen.queryByText('Park Pavilion')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('switch'));

    await waitFor(() => {
      expect(screen.getByText('Park Pavilion')).toBeInTheDocument();
    });
    expect(capturedIncludePast).toContain(true);
    // Chronological order: the 2098 past event sorts before the 2099 events.
    const headings = screen.getAllByRole('heading', { level: 6 });
    expect(headings[0]).toHaveTextContent('Park Pavilion');
    expect(screen.getByRole('switch')).toBeChecked();
    // The past event's summary chip counts its slots (ENDED → not self-service).
    expect(screen.getByText('2 slots')).toBeInTheDocument();
  });

  it('navigates to the detail view from the card and from the View Slots button', async () => {
    await renderListPage();

    fireEvent.click(screen.getAllByRole('button', { name: 'View Slots' })[0]);
    expect(mockNavigate).toHaveBeenCalledWith('/show-sells/SHOWSELL%23evt-1');

    mockNavigate.mockClear();
    fireEvent.click(screen.getByText('Community Library'));
    expect(mockNavigate).toHaveBeenCalledWith('/show-sells/SHOWSELL%23evt-1');
  });
});

describe('ScoutOpportunitiesPage — detail view (/show-sells/:showAndSellId)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    delegateNavigation = false;
  });

  /** Renders a detail page and waits for the event's header heading. */
  async function renderDetail(showAndSellId: string, campA1Data: Record<string, unknown>[], expectedTitle: string) {
    renderPage(
      [profilesMock, sharesMock, ...campaignMocks(), ...detailOpportunityMocks(campA1Data)],
      `/show-sells/${encodeURIComponent(showAndSellId)}`,
    );
    await waitFor(() => {
      expect(screen.getByRole('heading', { level: 1, name: expectedTitle })).toBeInTheDocument();
    });
  }

  it('renders breadcrumbs, header, status chip, and one action row per eligible scout per slot', async () => {
    await renderDetailPage();

    // Breadcrumbs: Show & Sells → Community Library; the header title repeats
    // the location, so the text appears twice (breadcrumb + h1 heading).
    expect(screen.getAllByText('Community Library')).toHaveLength(2);
    expect(screen.getByRole('button', { name: 'Show & Sells' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 1, name: 'Community Library' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Back to Show & Sells' })).toBeInTheDocument();
    // Status chip in the header action slot + the subtitle window line.
    expect(screen.getByText('Scheduled')).toBeInTheDocument();
    expect(
      screen.getByText('Jul 1, 2099, 3:00 AM – 6:00 AM · Troop 12 · America/Denver'),
    ).toBeInTheDocument();

    // Slot rows: capacity chips and the Full chip on the saturated afternoon slot.
    expect(screen.getAllByText('1 / 3')).toHaveLength(1);
    expect(screen.getAllByText('1 / 1')).toHaveLength(1);
    expect(screen.getAllByText('0 / 2')).toHaveLength(1);
    expect(screen.getAllByText('Full')).toHaveLength(1);
    expect(screen.getAllByText('Morning shift')).toHaveLength(1);
    // Every slot shares the 09:00–11:00Z window (3:00–5:00 AM Denver).
    expect(screen.getAllByText('Jul 1, 2099, 3:00 AM – 5:00 AM')).toHaveLength(3);

    // Per-kid rows: Alex (signed up on morning), Casey (WRITE), Dana (READ).
    expect(screen.getAllByText('Alex')).toHaveLength(3);
    expect(screen.getAllByText('Casey')).toHaveLength(3);
    expect(screen.getAllByText('Dana')).toHaveLength(3);
    expect(screen.getAllByText('Signed Up')).toHaveLength(1);
    expect(screen.getAllByRole('button', { name: /download calendar/i })).toHaveLength(1);
    expect(screen.getAllByRole('button', { name: /cancel signup/i })).toHaveLength(1);

    // Sign Up buttons in DOM order: morning Casey (open), morning Dana
    // (READ share), afternoon Alex/Casey/Dana (full), evening Alex/Casey
    // (open), evening Dana (READ share).
    const signUpButtons = screen.getAllByRole('button', { name: /^sign up$/i });
    expect(signUpButtons).toHaveLength(8);
    expect(signUpButtons[0]).not.toBeDisabled(); // morning, Casey
    expect(signUpButtons[1]).toBeDisabled(); // morning, Dana (READ share)
    expect(signUpButtons[2]).toBeDisabled(); // afternoon, Alex (full)
    expect(signUpButtons[3]).toBeDisabled(); // afternoon, Casey (full)
    expect(signUpButtons[4]).toBeDisabled(); // afternoon, Dana (full + READ)
    expect(signUpButtons[5]).not.toBeDisabled(); // evening, Alex
    expect(signUpButtons[6]).not.toBeDisabled(); // evening, Casey
    expect(signUpButtons[7]).toBeDisabled(); // evening, Dana (READ share)
  });

  it('navigates back via the header back button and the breadcrumb', async () => {
    await renderDetailPage();

    fireEvent.click(screen.getByRole('button', { name: 'Back to Show & Sells' }));
    expect(mockNavigate).toHaveBeenCalledWith('/show-sells');

    mockNavigate.mockClear();
    fireEvent.click(screen.getByRole('button', { name: 'Show & Sells' }));
    expect(mockNavigate).toHaveBeenCalledWith('/show-sells');
  });

  it('signs a scout up with the scout profile and campaign, then refetches', async () => {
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
        data: {
          signupScoutForShowAndSellSlot: signup('SHOWSELL#evt-1', 'SLOT#evening', PROFILE_A, CAMP_A1, 'ACTIVE', 0, 1),
        },
      },
    };
    const refetchData = [
      evt1({
        slots: [
          slot('SLOT#morning', 'Morning shift', 3, 1),
          slot('SLOT#afternoon', null, 1, 1),
          slot('SLOT#evening', null, 2, 1),
        ],
        mySignups: [
          signup('SHOWSELL#evt-1', 'SLOT#morning', PROFILE_A, CAMP_A1, 'ACTIVE', 0, 4),
          signup('SHOWSELL#evt-1', 'SLOT#evening', PROFILE_A, CAMP_A1, 'ACTIVE', 0, 1),
        ],
      }),
      evt3(),
      evt4(),
    ];
    // One render: the initial opportunity set (standard evt1), the mutation,
    // then the post-mutation refetch set (MockLink consumes mocks in order).
    renderPage(
      [
        profilesMock,
        sharesMock,
        ...campaignMocks(),
        ...detailOpportunityMocks(),
        signupMock,
        ...detailOpportunityMocks(refetchData),
      ],
      '/show-sells/SHOWSELL%23evt-1',
    );
    await waitFor(() => {
      expect(screen.getByRole('heading', { level: 1, name: 'Community Library' })).toBeInTheDocument();
    });

    // DOM order of Sign Up buttons: morning Casey (0, enabled), morning Dana
    // (1), afternoon Alex/Casey/Dana (2-4, full), evening Alex (5, enabled),
    // evening Casey (6, enabled), evening Dana (7). Click the evening Alex.
    const signUpButtons = screen.getAllByRole('button', { name: /^sign up$/i });
    fireEvent.click(signUpButtons[5]);

    await waitFor(() => {
      expect(screen.getAllByText('Signed Up')).toHaveLength(2);
    });

    expect(capturedInput).toEqual({
      showAndSellId: 'SHOWSELL#evt-1',
      slotId: 'SLOT#evening',
      campaignId: CAMP_A1,
      profileId: PROFILE_A,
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
        data: {
          cancelShowAndSellSignup: signup('SHOWSELL#evt-1', 'SLOT#morning', PROFILE_A, CAMP_A1, 'CANCELLED', 0, 5),
        },
      },
    };
    const refetchData = [
      evt1({
        slots: [
          slot('SLOT#morning', 'Morning shift', 3, 0),
          slot('SLOT#afternoon', null, 1, 1),
          slot('SLOT#evening', null, 2, 0),
        ],
        mySignups: [signup('SHOWSELL#evt-1', 'SLOT#morning', PROFILE_A, CAMP_A1, 'CANCELLED', 0, 5)],
      }),
      evt3(),
      evt4(),
    ];
    renderPage(
      [
        profilesMock,
        sharesMock,
        ...campaignMocks(),
        ...detailOpportunityMocks(),
        cancelMock,
        ...detailOpportunityMocks(refetchData),
      ],
      '/show-sells/SHOWSELL%23evt-1',
    );
    await waitFor(() => {
      expect(screen.getByRole('heading', { level: 1, name: 'Community Library' })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /cancel signup/i }));

    await waitFor(() => {
      expect(screen.queryByText('Signed Up')).not.toBeInTheDocument();
    });

    expect(capturedInput).toEqual({
      showAndSellId: 'SHOWSELL#evt-1',
      slotId: 'SLOT#morning',
      profileId: PROFILE_A,
      expectedVersion: 4,
      idempotencyKey: expect.any(String),
    });
    expect(capturedInput?.idempotencyKey).toMatch(/^[0-9a-f-]{36}$/);
  });

  it('disables Cancel Signup while the cancel mutation is in flight', async () => {
    const slowCancelMock: MockedResponse = {
      request: { query: CANCEL_SHOW_AND_SELL_SIGNUP, variables: () => true },
      delay: 200,
      result: {
        data: {
          cancelShowAndSellSignup: signup('SHOWSELL#evt-1', 'SLOT#morning', PROFILE_A, CAMP_A1, 'CANCELLED', 0, 5),
        },
      },
    };
    const refetchData = [
      evt1({
        slots: [
          slot('SLOT#morning', 'Morning shift', 3, 0),
          slot('SLOT#afternoon', null, 1, 1),
          slot('SLOT#evening', null, 2, 0),
        ],
        mySignups: [signup('SHOWSELL#evt-1', 'SLOT#morning', PROFILE_A, CAMP_A1, 'CANCELLED', 0, 5)],
      }),
      evt3(),
      evt4(),
    ];
    renderPage(
      [
        profilesMock,
        sharesMock,
        ...campaignMocks(),
        ...detailOpportunityMocks(),
        slowCancelMock,
        ...detailOpportunityMocks(refetchData),
      ],
      '/show-sells/SHOWSELL%23evt-1',
    );
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /cancel signup/i })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /cancel signup/i }));
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /cancel signup/i })).toBeDisabled();
    });

    await waitFor(() => {
      expect(screen.queryByRole('button', { name: /cancel signup/i })).not.toBeInTheDocument();
    }, { timeout: 3000 });
  });

  it('shows a dismissible error alert when the signup mutation fails', async () => {
    const signupErrorMock: MockedResponse = {
      request: { query: SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT, variables: () => true },
      error: new Error('Signup failed'),
    };
    renderPage(
      [profilesMock, sharesMock, ...campaignMocks(), ...detailOpportunityMocks(), signupErrorMock],
      '/show-sells/SHOWSELL%23evt-1',
    );
    await waitFor(() => {
      expect(screen.getByRole('heading', { level: 1, name: 'Community Library' })).toBeInTheDocument();
    });

    fireEvent.click(screen.getAllByRole('button', { name: /^sign up$/i })[5]);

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
    renderPage(
      [profilesMock, sharesMock, ...campaignMocks(), ...detailOpportunityMocks(), cancelErrorMock],
      '/show-sells/SHOWSELL%23evt-1',
    );
    await waitFor(() => {
      expect(screen.getByRole('heading', { level: 1, name: 'Community Library' })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /cancel signup/i }));

    await waitFor(() => {
      expect(screen.getByText('Cancel failed')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    await waitFor(() => {
      expect(screen.queryByText('Cancel failed')).not.toBeInTheDocument();
    });
  });

  it('downloads the signup calendar file with the exact slot details', async () => {
    await renderDetailPage();

    fireEvent.click(screen.getAllByRole('button', { name: /download calendar/i })[0]);

    expect(mockDownloadSignupIcs).toHaveBeenCalledWith({
      showAndSellId: 'SHOWSELL#evt-1',
      slotId: 'SLOT#morning',
      profileId: PROFILE_A,
      locationName: 'Community Library',
      address: null,
      unitDisplayName: 'Troop 12',
      campaignName: 'Summer Show & Sell',
      unitTimezone: 'America/Denver',
      slotLabel: 'Morning shift',
      startAt: '2099-07-01T09:00:00Z',
      endAt: '2099-07-01T11:00:00Z',
      boothSheetUrl: `${window.location.origin}/show-sells/SHOWSELL%23evt-1/booth-sheet`,
    });
  });

  it('shows the not-found empty state for an unknown event and navigates back', async () => {
    renderPage(
      [profilesMock, sharesMock, ...campaignMocks(), ...detailOpportunityMocks()],
      '/show-sells/SHOWSELL%23nope',
    );

    await waitFor(() => {
      expect(screen.getByText('Show & Sell Not Found')).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: 'Back to Show & Sells' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Back to Show & Sells' }));
    expect(mockNavigate).toHaveBeenCalledWith('/show-sells');
  });

  it('opens a direct link to an ended event with includePast true (no 404), closing signups', async () => {
    const capturedIncludePast: unknown[] = [];
    const mocks = [
      profilesMock,
      sharesMock,
      ...campaignMocks(),
      {
        request: {
          query: SCOUT_CAMPAIGN_OPPORTUNITIES,
          variables: (vars: Record<string, unknown>) => {
            capturedIncludePast.push(vars.includePast);
            return vars.campaignId === CAMP_A1;
          },
        },
        result: { data: { scoutCampaignOpportunities: [evt2(), evt1(), evt3(), evt4()] } },
      },
      opportunitiesMock(CAMP_A2, true, []),
      opportunitiesMock(CAMP_B1, true, []),
      opportunitiesMock(CAMP_C1, true, [evt1()]),
      opportunitiesMock(CAMP_D1, true, [evt1()]),
    ];
    renderPage(mocks, '/show-sells/SHOWSELL%23evt-2');

    await waitFor(() => {
      expect(screen.getByRole('heading', { level: 1, name: 'Park Pavilion' })).toBeInTheDocument();
    });

    // The direct-link guarantee: every opportunity query ran with includePast true.
    expect(capturedIncludePast).toContain(true);
    expect(capturedIncludePast.every((value) => value === true)).toBe(true);

    // ENDED event: status chip, address in the subtitle, past window.
    expect(screen.getByText('Ended')).toBeInTheDocument();
    expect(
      screen.getByText('Jun 1, 2098, 3:00 AM – 6:00 AM · Troop 12 · America/Denver · 123 Trail Rd'),
    ).toBeInTheDocument();

    // The ended event admits no self-service: Alex's park-b signup shows
    // Signed Up + download but NO cancel; every Sign Up button is disabled.
    expect(screen.getAllByText('Signed Up')).toHaveLength(1);
    expect(screen.getAllByRole('button', { name: /download calendar/i })).toHaveLength(1);
    expect(screen.queryByRole('button', { name: /cancel signup/i })).not.toBeInTheDocument();
    const signUpButtons = screen.getAllByRole('button', { name: /^sign up$/i });
    expect(signUpButtons.length).toBeGreaterThan(0);
    for (const button of signUpButtons) {
      expect(button).toBeDisabled();
    }
  });

  it('shows the no-slots state when the event has no slots configured', async () => {
    await renderDetail('SHOWSELL#evt-3', [evt1(), evt3(), evt4()], 'Service Depot');

    expect(screen.getByText('No slots configured yet.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^sign up$/i })).not.toBeInTheDocument();
  });
});

// --- Booth PDF download ---

/**
 * The participant-scoped QR pre-signed URL query: records every issued
 * request (so tests can pin exactly which methods are queried) and always
 * serves a pre-signed URL.
 */
function participantQrMock(queries: Record<string, unknown>[]): MockedResponse {
  return {
    request: {
      query: PARTICIPANT_PAYMENT_METHOD_QR_DOWNLOAD_URL,
      variables: (vars: Record<string, unknown>) => {
        queries.push(vars);
        return true;
      },
    },
    maxUsageCount: Infinity,
    result: { data: { participantPaymentMethodQrDownloadUrl: 'https://exports.example.com/pm-venmo.png' } },
  };
}

describe('ScoutOpportunitiesPage — booth PDF download', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    delegateNavigation = false;
  });

  it('passes the booth-sheet deep link to every calendar invite', async () => {
    renderPage(
      [profilesMock, sharesMock, ...campaignMocks(), ...detailOpportunityMocks()],
      '/show-sells/SHOWSELL%23evt-1',
    );
    await waitFor(() => {
      expect(screen.getByRole('heading', { level: 1, name: 'Community Library' })).toBeInTheDocument();
    });

    fireEvent.click(screen.getAllByRole('button', { name: /download calendar/i })[0]);

    const icsInput = mockDownloadSignupIcs.mock.calls[0][0] as { boothSheetUrl?: string };
    expect(icsInput.boothSheetUrl).toMatch(/\/show-sells\/SHOWSELL%23evt-1\/booth-sheet$/);
  });

  it('downloads the booth PDF with the event catalog, payment methods, and resolved QR data URLs', async () => {
    const qrQueries: Record<string, unknown>[] = [];
    renderPage(
      [profilesMock, sharesMock, ...campaignMocks(), participantQrMock(qrQueries), ...detailOpportunityMocks()],
      '/show-sells/SHOWSELL%23evt-1',
    );
    await waitFor(() => {
      expect(screen.getByRole('heading', { level: 1, name: 'Community Library' })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: 'Download Booth PDF' }));

    await waitFor(() => {
      expect(mockDownloadBoothSheetPdf).toHaveBeenCalledTimes(1);
    });
    // Only the active method with a QR upload is queried (Cash carries none),
    // and the hosting campaign (Alex's, the first eligible scout) authorizes it.
    expect(qrQueries).toEqual([{ campaignId: CAMP_A1, paymentMethodId: 'pm-venmo' }]);
    const input = mockDownloadBoothSheetPdf.mock.calls[0][0] as Record<string, unknown>;
    expect(input).toMatchObject({
      unitDisplayName: 'Troop 12',
      campaignName: 'Summer Show & Sell',
      locationName: 'Community Library',
      address: null,
      startAt: '2099-07-01T09:00:00Z',
      endAt: '2099-07-01T12:00:00Z',
      unitTimezone: 'America/Denver',
      weOweEnabled: false,
      catalogProducts: [
        { __typename: 'CatalogProductSummary', productId: 'prod-1', productName: 'Caramel Corn', priceCents: 1500, sortOrder: 1 },
      ],
      paymentMethods: [
        { __typename: 'UnitPaymentMethodSummary', paymentMethodId: 'BUILTIN#CASH', displayName: 'Cash', isBuiltIn: true, isActive: true, hasQrCode: false },
        { __typename: 'UnitPaymentMethodSummary', paymentMethodId: 'pm-venmo', displayName: 'Venmo', isBuiltIn: false, isActive: true, hasQrCode: true },
      ],
      qrDataUrls: { 'pm-venmo': QR_DATA_URL },
    });
  });

  it('downloads the booth PDF from a list card without navigating to the detail view', async () => {
    renderPage([profilesMock, sharesMock, ...campaignMocks(), participantQrMock([]), ...listOpportunityMocks()]);
    await waitFor(() => {
      expect(screen.getByText('Community Library')).toBeInTheDocument();
    });

    fireEvent.click(screen.getAllByRole('button', { name: 'Booth PDF' })[0]);

    await waitFor(() => {
      expect(mockDownloadBoothSheetPdf).toHaveBeenCalledTimes(1);
    });
    // The card's own click-to-navigate must not fire (stopPropagation).
    expect(mockNavigate).not.toHaveBeenCalled();
  });

  it('renders the booth-sheet banner with a single Download Booth PDF button and auto-downloads once', async () => {
    renderPage(
      [profilesMock, sharesMock, ...campaignMocks(), participantQrMock([]), ...detailOpportunityMocks()],
      '/show-sells/SHOWSELL%23evt-1/booth-sheet',
    );
    await waitFor(() => {
      expect(screen.getByTestId('booth-sheet-banner')).toBeInTheDocument();
    });

    expect(screen.getByText('Booth Sales Sheet (Landscape PDF)')).toBeInTheDocument();
    expect(screen.getByText(/Print or save this landscape sheet before your shift/)).toBeInTheDocument();

    // The one-shot automatic download fired exactly once.
    await waitFor(() => {
      expect(mockDownloadBoothSheetPdf).toHaveBeenCalledTimes(1);
    });
    // Strict-mode guard: once the auto-download settles back to the idle
    // label, the route hosts exactly one prominent "Download Booth PDF".
    await waitFor(() => {
      expect(screen.getAllByRole('button', { name: 'Download Booth PDF' })).toHaveLength(1);
    });
  });

  it('shows a dismissible error alert when booth PDF generation fails', async () => {
    mockDownloadBoothSheetPdf.mockRejectedValueOnce(new Error('PDF generation failed'));
    renderPage(
      [profilesMock, sharesMock, ...campaignMocks(), participantQrMock([]), ...detailOpportunityMocks()],
      '/show-sells/SHOWSELL%23evt-1',
    );
    await waitFor(() => {
      expect(screen.getByRole('heading', { level: 1, name: 'Community Library' })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: 'Download Booth PDF' }));

    await waitFor(() => {
      expect(screen.getByText('PDF generation failed')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    await waitFor(() => {
      expect(screen.queryByText('PDF generation failed')).not.toBeInTheDocument();
    });
  });

  it('clears a stale booth PDF error when navigating to a different event', async () => {
    delegateNavigation = true;
    mockDownloadBoothSheetPdf.mockRejectedValueOnce(new Error('PDF generation failed'));
    renderPage(
      [profilesMock, sharesMock, ...campaignMocks(), participantQrMock([]), ...detailOpportunityMocks()],
      '/show-sells/SHOWSELL%23evt-1',
    );
    await waitFor(() => {
      expect(screen.getByRole('heading', { level: 1, name: 'Community Library' })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: 'Download Booth PDF' }));
    await waitFor(() => {
      expect(screen.getByText('PDF generation failed')).toBeInTheDocument();
    });

    // Navigate to a different event (evt-3 is already in the loaded snapshot — no refetch).
    act(() => {
      mockNavigate('/show-sells/SHOWSELL%23evt-3');
    });
    await waitFor(() => {
      expect(screen.getByRole('heading', { level: 1, name: 'Service Depot' })).toBeInTheDocument();
    });
    await waitFor(() => {
      expect(screen.queryByText('PDF generation failed')).not.toBeInTheDocument();
    });
  });

  it('shows a dismissible error alert on the list view when booth PDF generation fails', async () => {
    mockDownloadBoothSheetPdf.mockRejectedValueOnce(new Error('List PDF failed'));
    renderPage([profilesMock, sharesMock, ...campaignMocks(), participantQrMock([]), ...listOpportunityMocks()]);
    await waitFor(() => {
      expect(screen.getByText('Community Library')).toBeInTheDocument();
    });

    fireEvent.click(screen.getAllByRole('button', { name: 'Booth PDF' })[0]);

    await waitFor(() => {
      expect(screen.getByText('List PDF failed')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    await waitFor(() => {
      expect(screen.queryByText('List PDF failed')).not.toBeInTheDocument();
    });
  });
});

describe('ScoutOpportunitiesPage — query error surfacing', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    delegateNavigation = false;
  });

  it('surfaces a GraphQL error on LIST_CAMPAIGNS_BY_PROFILE as a retryable error alert, not the empty state', async () => {
    renderPage([
      profilesMock,
      sharesMock,
      {
        request: {
          query: LIST_CAMPAIGNS_BY_PROFILE,
          variables: (vars: Record<string, unknown>) => vars.profileId === PROFILE_A && !vars.nextToken,
        },
        maxUsageCount: Infinity,
        result: gqlErrorResult({ listCampaignsByProfile: null }, 'Campaign lookup failed'),
      },
      campaignsMock(PROFILE_B, [campaign(CAMP_B1, PROFILE_B)]),
      campaignsMock(PROFILE_C, [campaign(CAMP_C1, PROFILE_C)]),
      campaignsMock(PROFILE_D, [campaign(CAMP_D1, PROFILE_D)]),
      // Infinity everywhere: the Retry refetch must re-serve every query so
      // the ONLY failure is the campaign-page error, deterministically.
      { ...opportunitiesMock(CAMP_B1, false, []), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_C1, false, [evt1()]), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_D1, false, [evt1()]), maxUsageCount: Infinity },
    ]);
    await waitFor(() => {
      expect(screen.getByText(/Campaign lookup failed/)).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    expect(screen.queryByText('No Show & Sell opportunities available right now.')).not.toBeInTheDocument();

    // Retry restarts the load: the spinner shows, then the same failure re-surfaces.
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => {
      expect(screen.getByRole('progressbar')).toBeInTheDocument();
    });
    await waitFor(() => {
      expect(screen.getByText(/Campaign lookup failed/)).toBeInTheDocument();
    });
  });

  it('surfaces a GraphQL error on SCOUT_CAMPAIGN_OPPORTUNITIES as a retryable error alert, not the empty state', async () => {
    renderPage([
      profilesMock,
      sharesMock,
      ...campaignMocks(),
      {
        request: {
          query: SCOUT_CAMPAIGN_OPPORTUNITIES,
          variables: (vars: Record<string, unknown>) => vars.campaignId === CAMP_A1 && vars.includePast === false,
        },
        maxUsageCount: Infinity,
        result: gqlErrorResult({ scoutCampaignOpportunities: null }, 'Opportunities lookup failed'),
      },
      opportunitiesMock(CAMP_B1, false, []),
      opportunitiesMock(CAMP_C1, false, [evt1()]),
      opportunitiesMock(CAMP_D1, false, [evt1()]),
    ]);
    await waitFor(() => {
      expect(screen.getByText(/Opportunities lookup failed/)).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    expect(screen.queryByText('No Show & Sell opportunities available right now.')).not.toBeInTheDocument();
  });

  it('surfaces a GraphQL error on SCOUT_CAMPAIGN_OPPORTUNITIES on the detail route instead of Show & Sell Not Found', async () => {
    renderPage(
      [
        profilesMock,
        sharesMock,
        ...campaignMocks(),
        {
          request: {
            query: SCOUT_CAMPAIGN_OPPORTUNITIES,
            variables: (vars: Record<string, unknown>) => vars.campaignId === CAMP_A1 && vars.includePast === true,
          },
          maxUsageCount: Infinity,
          result: gqlErrorResult({ scoutCampaignOpportunities: null }, 'Opportunities lookup failed'),
        },
        opportunitiesMock(CAMP_A2, true, []),
        opportunitiesMock(CAMP_B1, true, []),
        opportunitiesMock(CAMP_C1, true, [evt1()]),
        opportunitiesMock(CAMP_D1, true, [evt1()]),
      ],
      '/show-sells/SHOWSELL%23evt-1',
    );
    await waitFor(() => {
      expect(screen.getByText(/Opportunities lookup failed/)).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    expect(screen.queryByText('Show & Sell Not Found')).not.toBeInTheDocument();
  });

  it('surfaces a network error on either aggregation query as a retryable error alert', async () => {
    renderPage([
      profilesMock,
      sharesMock,
      ...campaignMocks(),
      {
        request: { query: SCOUT_CAMPAIGN_OPPORTUNITIES, variables: () => true },
        maxUsageCount: Infinity,
        error: new Error('Network request failed'),
      },
    ]);
    await waitFor(() => {
      expect(screen.getByText(/Network request failed/)).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    expect(screen.queryByText('No Show & Sell opportunities available right now.')).not.toBeInTheDocument();
  });

  it('tolerates FORBIDDEN and NOT_FOUND on non-owned shared profiles without blanking the other kids', async () => {
    renderPage([
      profilesMock,
      sharesMock,
      ...campaignMocks(),
      opportunitiesMock(CAMP_A1, false, [evt1(), evt3(), evt4()]),
      opportunitiesMock(CAMP_B1, false, []),
      {
        request: {
          query: SCOUT_CAMPAIGN_OPPORTUNITIES,
          variables: (vars: Record<string, unknown>) => vars.campaignId === CAMP_C1 && vars.includePast === false,
        },
        maxUsageCount: Infinity,
        result: gqlErrorResult({ scoutCampaignOpportunities: null }, 'Share revoked', 'FORBIDDEN'),
      },
      {
        request: {
          query: SCOUT_CAMPAIGN_OPPORTUNITIES,
          variables: (vars: Record<string, unknown>) => vars.campaignId === CAMP_D1 && vars.includePast === false,
        },
        maxUsageCount: Infinity,
        result: gqlErrorResult({ scoutCampaignOpportunities: null }, 'Campaign vanished', 'NOT_FOUND'),
      },
    ]);
    // Casey (WRITE share) and Dana (READ share) fail, but their profiles only
    // blank themselves: Alex/Blair's owned events still render, no error alert.
    await waitFor(() => {
      expect(screen.getByText('Community Library')).toBeInTheDocument();
    });
    expect(screen.getByText('Service Depot')).toBeInTheDocument();
    expect(screen.getByText('Rec Center')).toBeInTheDocument();
    expect(screen.queryByText(/Failed to load/)).not.toBeInTheDocument();
  });

  it('still surfaces a FORBIDDEN error on an owned profile as the retryable error alert', async () => {
    renderPage([
      profilesMock,
      sharesMock,
      ...campaignMocks(),
      {
        request: {
          query: SCOUT_CAMPAIGN_OPPORTUNITIES,
          variables: (vars: Record<string, unknown>) => vars.campaignId === CAMP_A1 && vars.includePast === false,
        },
        maxUsageCount: Infinity,
        result: gqlErrorResult({ scoutCampaignOpportunities: null }, 'Forbidden', 'FORBIDDEN'),
      },
      opportunitiesMock(CAMP_B1, false, []),
      opportunitiesMock(CAMP_C1, false, [evt1()]),
      opportunitiesMock(CAMP_D1, false, [evt1()]),
    ]);
    await waitFor(() => {
      expect(screen.getByText(/Failed to load Show & Sell opportunities: Forbidden/)).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });

  it('surfaces a non-access error on a non-owned profile as the error alert — tolerance is FORBIDDEN/NOT_FOUND only', async () => {
    renderPage([
      profilesMock,
      sharesMock,
      ...campaignMocks(),
      opportunitiesMock(CAMP_A1, false, [evt1(), evt3(), evt4()]),
      opportunitiesMock(CAMP_B1, false, []),
      {
        request: {
          query: SCOUT_CAMPAIGN_OPPORTUNITIES,
          variables: (vars: Record<string, unknown>) => vars.campaignId === CAMP_C1 && vars.includePast === false,
        },
        maxUsageCount: Infinity,
        result: gqlErrorResult({ scoutCampaignOpportunities: null }, 'Lambda timed out', 'INTERNAL_ERROR'),
      },
      opportunitiesMock(CAMP_D1, false, [evt1()]),
    ]);
    await waitFor(() => {
      expect(screen.getByText(/Lambda timed out/)).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });
});

describe('ScoutOpportunitiesPage — stay-mounted navigation', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    delegateNavigation = true;
  });

  it('drills into an active event without refetching, and back without refetching or flashing past events', async () => {
    const hits: QueryHits = { profiles: 0, shares: 0, campaigns: 0, opportunities: 0 };
    renderPage(
      [
        countingMock(profilesMock, hits, 'profiles'),
        countingMock(sharesMock, hits, 'shares'),
        countingMock(
          campaignsMock(PROFILE_A, [campaign(CAMP_A1, PROFILE_A), campaign(CAMP_A2, PROFILE_A, false)]),
          hits,
          'campaigns',
        ),
        countingMock(campaignsMock(PROFILE_B, [campaign(CAMP_B1, PROFILE_B)]), hits, 'campaigns'),
        countingMock(campaignsMock(PROFILE_C, [campaign(CAMP_C1, PROFILE_C)]), hits, 'campaigns'),
        countingMock(campaignsMock(PROFILE_D, [campaign(CAMP_D1, PROFILE_D)]), hits, 'campaigns'),
        countingMock(
          { ...opportunitiesMock(CAMP_A1, false, [evt1(), evt3(), evt4()]), maxUsageCount: Infinity },
          hits,
          'opportunities',
        ),
        countingMock({ ...opportunitiesMock(CAMP_B1, false, []), maxUsageCount: Infinity }, hits, 'opportunities'),
        countingMock({ ...opportunitiesMock(CAMP_C1, false, [evt1()]), maxUsageCount: Infinity }, hits, 'opportunities'),
        countingMock({ ...opportunitiesMock(CAMP_D1, false, [evt1()]), maxUsageCount: Infinity }, hits, 'opportunities'),
        // A wrongly-widened fetch would surface these past events; the test
        // asserts they never render and the query counters never move.
        countingMock(
          {
            request: {
              query: SCOUT_CAMPAIGN_OPPORTUNITIES,
              variables: (vars: Record<string, unknown>) =>
                vars.campaignId === CAMP_A1 && vars.includePast === true,
            },
            maxUsageCount: Infinity,
            result: { data: { scoutCampaignOpportunities: [evt2(), evt1(), evt3(), evt4()] } },
          },
          hits,
          'opportunities',
        ),
        countingMock(
          {
            request: {
              query: SCOUT_CAMPAIGN_OPPORTUNITIES,
              variables: (vars: Record<string, unknown>) => vars.includePast === true,
            },
            maxUsageCount: Infinity,
            result: { data: { scoutCampaignOpportunities: [evt1()] } },
          },
          hits,
          'opportunities',
        ),
      ],
      '/show-sells',
    );
    await waitFor(() => {
      expect(screen.getByText('Community Library')).toBeInTheDocument();
    });
    const baseline = { ...hits };

    // Drill in via View Slots on evt-1: the detail renders from the loaded
    // snapshot — zero refetch of profiles, campaigns, or opportunities.
    fireEvent.click(screen.getAllByRole('button', { name: 'View Slots' })[0]);
    await waitFor(() => {
      expect(screen.getByRole('heading', { level: 1, name: 'Community Library' })).toBeInTheDocument();
    });
    expect(hits).toEqual(baseline);
    expect(screen.queryByText('Park Pavilion')).not.toBeInTheDocument();

    // Back to the list: no refetch, and no past-event flash.
    fireEvent.click(screen.getByRole('button', { name: 'Back to Show & Sells' }));
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Show & Sells' })).toBeInTheDocument();
    });
    expect(hits).toEqual(baseline);
    expect(screen.queryByText('Park Pavilion')).not.toBeInTheDocument();
    expect(screen.getAllByText('Community Library')).toHaveLength(1);
  });

  it('finds a past event from a direct link, showing the spinner (never Not Found) until the fetch lands', async () => {
    renderPage(
      [
        profilesMock,
        sharesMock,
        ...campaignMocks(),
        {
          request: { query: SCOUT_CAMPAIGN_OPPORTUNITIES, variables: () => true },
          maxUsageCount: Infinity,
          delay: 150,
          result: { data: { scoutCampaignOpportunities: [evt2(), evt1(), evt3(), evt4()] } },
        },
      ],
      '/show-sells/SHOWSELL%23evt-2',
    );
    // In flight: the spinner stands in — never the Not Found state.
    expect(screen.getByRole('progressbar')).toBeInTheDocument();
    expect(screen.queryByText('Show & Sell Not Found')).not.toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByRole('heading', { level: 1, name: 'Park Pavilion' })).toBeInTheDocument();
    });
    expect(screen.queryByText('Show & Sell Not Found')).not.toBeInTheDocument();
  });

  it('widens to the past window for a detail id missing from the loaded list, without flashing Not Found', async () => {
    const capturedIncludePast: unknown[] = [];
    renderPage([
      profilesMock,
      sharesMock,
      ...campaignMocks(),
      ...listOpportunityMocks(),
      {
        request: {
          query: SCOUT_CAMPAIGN_OPPORTUNITIES,
          variables: (vars: Record<string, unknown>) => {
            capturedIncludePast.push(vars.includePast);
            return vars.includePast === true;
          },
        },
        maxUsageCount: Infinity,
        result: { data: { scoutCampaignOpportunities: [] } },
      },
    ]);
    await waitFor(() => {
      expect(screen.getByText('Community Library')).toBeInTheDocument();
    });

    // Navigate to an id the active snapshot does not contain.
    act(() => {
      mockNavigate('/show-sells/SHOWSELL%23ghost');
    });

    // The widened fetch is in flight: the spinner stands in — never Not Found.
    expect(screen.getByRole('progressbar')).toBeInTheDocument();
    expect(screen.queryByText('Show & Sell Not Found')).not.toBeInTheDocument();

    // The past-window snapshot lands without the ghost: a conclusive Not Found.
    await waitFor(() => {
      expect(screen.getByText('Show & Sell Not Found')).toBeInTheDocument();
    });
    expect(capturedIncludePast).toContain(true);
  });

  it('returns from a past event detail to the list without flashing past events while the active-window snapshot refetches', async () => {
    renderPage(
      [
        profilesMock,
        sharesMock,
        ...campaignMocks(),
        {
          request: {
            query: SCOUT_CAMPAIGN_OPPORTUNITIES,
            variables: (vars: Record<string, unknown>) => vars.includePast === true,
          },
          maxUsageCount: Infinity,
          result: { data: { scoutCampaignOpportunities: [evt2(), evt1(), evt3(), evt4()] } },
        },
        {
          request: {
            query: SCOUT_CAMPAIGN_OPPORTUNITIES,
            variables: (vars: Record<string, unknown>) => vars.includePast === false,
          },
          maxUsageCount: Infinity,
          result: { data: { scoutCampaignOpportunities: [evt1(), evt3(), evt4()] } },
        },
      ],
      '/show-sells/SHOWSELL%23evt-2',
    );
    await waitFor(() => {
      expect(screen.getByRole('heading', { level: 1, name: 'Park Pavilion' })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: 'Back to Show & Sells' }));

    // The list refetches with includePast false; the spinner stands in until
    // that snapshot lands, so the past-window snapshot never renders on
    // /show-sells with the Include past switch off.
    expect(screen.queryByText('Park Pavilion')).not.toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Show & Sells' })).toBeInTheDocument();
    });
    expect(screen.queryByText('Park Pavilion')).not.toBeInTheDocument();
    expect(screen.getByText('Community Library')).toBeInTheDocument();
  });

  it('clears a stale mutation error when navigating from one event detail to another', async () => {
    const signupErrorMock: MockedResponse = {
      request: { query: SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT, variables: () => true },
      error: new Error('Signup failed'),
    };
    renderPage(
      [profilesMock, sharesMock, ...campaignMocks(), ...detailOpportunityMocks(), signupErrorMock],
      '/show-sells/SHOWSELL%23evt-1',
    );
    await waitFor(() => {
      expect(screen.getByRole('heading', { level: 1, name: 'Community Library' })).toBeInTheDocument();
    });

    // DOM order of Sign Up buttons (as in the signup tests): index 5 is evening/Alex.
    fireEvent.click(screen.getAllByRole('button', { name: /^sign up$/i })[5]);
    await waitFor(() => {
      expect(screen.getByText('Signup failed')).toBeInTheDocument();
    });

    // Navigate to a different event (evt-3 is already in the loaded snapshot — no refetch).
    act(() => {
      mockNavigate('/show-sells/SHOWSELL%23evt-3');
    });
    await waitFor(() => {
      expect(screen.getByRole('heading', { level: 1, name: 'Service Depot' })).toBeInTheDocument();
    });
    await waitFor(() => {
      expect(screen.queryByText('Signup failed')).not.toBeInTheDocument();
    });
  });
});
