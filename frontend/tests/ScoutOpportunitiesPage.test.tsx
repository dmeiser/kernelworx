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
 *
 * The Unit Admin half: every test explicitly mocks MY_UNITS — the default
 * `noUnitsMock` (myUnits: []) proves non-admin parents never see the
 * Schedule Show & Sell / Manage Event surfaces, and the admin fixtures prove
 * the schedule action + CreateShowAndSellDialog flow (one target vs. the
 * Unit Campaign picker), the manage-only cards for administered events with
 * no scout presence, the dual scout+admin event's combined surface on both
 * the list card and the detail header, the inactive-campaign case, and the
 * retryable error alert on a failed MY_UNITS lookup.
 */

// cspell:ignore SHOWSELL

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent, act, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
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
  UNIT_CAMPAIGN_SHOW_AND_SELLS,
  CREATE_SHOW_AND_SELL,
} from '../src/lib/showAndSellGraphql';
import { MY_UNITS, PARTICIPANT_PAYMENT_METHOD_QR_DOWNLOAD_URL } from '../src/lib/unitGraphql';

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

/** The default MY_UNITS mock: the non-admin parent path (no administered units). */
const noUnitsMock: MockedResponse = {
  request: { query: MY_UNITS },
  maxUsageCount: Infinity,
  result: { data: { myUnits: [] } },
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

// --- Unit admin fixtures ---

const UC_ADMIN_1 = 'UC#UNIT#u-admin#camp-fall'; // administered campaign, active
const UC_ADMIN_2 = 'UC#UNIT#u-admin#camp-spring'; // administered campaign, active
const UC_ADMIN_INACTIVE = 'UC#UNIT#u-admin#camp-past'; // administered campaign, INACTIVE

/** One administered unit as MY_UNITS returns it (the UnitFields fragment). */
const adminUnit = (campaigns: Record<string, unknown>[], overrides: Record<string, unknown> = {}) => ({
  __typename: 'Unit',
  unitId: 'UNIT#u-admin',
  unitType: 'Troop',
  unitNumber: 12,
  city: 'Anytown',
  state: 'CA',
  displayName: null,
  timezone: 'America/Denver',
  splitDefault: 'EQUAL',
  councilNeedBasis: 'PHYSICAL_STOCK',
  adminCount: 1,
  activeInviteCount: 0,
  version: 1,
  createdAt: TS,
  updatedAt: TS,
  duplicateMetadataWarning: false,
  grants: [],
  invites: [],
  paymentMethods: [],
  campaigns,
  ...overrides,
});

/** One campaign row of an administered unit (the UnitCampaignFields fragment). */
const adminCampaign = (unitCampaignId: string, isActive = true, overrides: Record<string, unknown> = {}) => ({
  __typename: 'UnitCampaign',
  unitCampaignId,
  unitId: 'UNIT#u-admin',
  campaignName: 'Fall',
  campaignYear: 2099,
  catalogId: 'CAT~cat1',
  catalogName: null,
  joinCode: 'JOIN-CODE',
  isActive,
  version: 1,
  createdAt: TS,
  updatedAt: TS,
  memberships: [],
  ...overrides,
});

/** One Show & Sell row on an administered campaign (the ShowAndSellFields fragment). */
const adminShowAndSell = (overrides: Record<string, unknown> = {}) => ({
  __typename: 'ShowAndSell',
  showAndSellId: 'SHOWSELL#admin-1',
  unitId: 'UNIT#u-admin',
  unitCampaignId: UC_ADMIN_1,
  locationName: 'Admin Hall',
  address: null,
  startAt: '2099-08-01T09:00:00Z',
  endAt: '2099-08-01T12:00:00Z',
  status: 'SCHEDULED',
  effectiveStatus: 'SCHEDULED',
  splitMethod: 'EQUAL',
  slots: [],
  productIds: [],
  approvedFinalizationId: null,
  latestFinalizationId: null,
  cancellationReason: null,
  version: 1,
  createdAt: TS,
  updatedAt: TS,
  ...overrides,
});

/** MY_UNITS serving the given administered units. */
const myUnitsMock = (units: Record<string, unknown>[]): MockedResponse => ({
  request: { query: MY_UNITS },
  maxUsageCount: Infinity,
  result: { data: { myUnits: units } },
});

/** One administered campaign's UNIT_CAMPAIGN_SHOW_AND_SELLS result (single-use by default). */
const adminEventsMock = (unitCampaignId: string, events: Record<string, unknown>[]): MockedResponse => ({
  request: {
    query: UNIT_CAMPAIGN_SHOW_AND_SELLS,
    variables: (vars: Record<string, unknown>) => vars.unitCampaignId === unitCampaignId,
  },
  result: { data: { unitCampaignShowAndSells: events } },
});

/** A create-mutation mock recording every input it receives. */
const createShowAndSellMock = (capturedInputs: Record<string, unknown>[]): MockedResponse => ({
  request: {
    query: CREATE_SHOW_AND_SELL,
    variables: (vars: Record<string, unknown>) => {
      capturedInputs.push(vars.input as Record<string, unknown>);
      return true;
    },
  },
  result: { data: { createShowAndSell: adminShowAndSell() } },
});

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

const LIST_MOCKS = (): MockedResponse[] => [profilesMock, sharesMock, noUnitsMock, ...campaignMocks(), ...listOpportunityMocks()];

async function renderListPage() {
  renderPage(LIST_MOCKS());
  await waitFor(() => {
    expect(screen.getByText('Community Library')).toBeInTheDocument();
  });
}

async function renderDetailPage(showAndSellId: string = 'SHOWSELL#evt-1') {
  renderPage(
    [profilesMock, sharesMock, noUnitsMock, ...campaignMocks(), ...detailOpportunityMocks()],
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
      noUnitsMock,
      ...campaignMocks(),
      ...listOpportunityMocks(),
    ]);
    expect(screen.getByRole('progressbar')).toBeInTheDocument();
  });

  it('shows an error alert when the profile lookup fails', async () => {
    renderPage([
      { request: { query: LIST_MY_PROFILES }, error: new Error('Profiles lookup failed') },
      sharesMock,
      noUnitsMock,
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

    // A non-admin parent (myUnits: []) never sees the admin surfaces.
    expect(screen.queryByRole('button', { name: /schedule show & sell/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /manage event/i })).not.toBeInTheDocument();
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
      noUnitsMock,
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
      noUnitsMock,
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
      noUnitsMock,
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
      noUnitsMock,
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
      noUnitsMock,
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

  it('dedupes a shared profile that duplicates an owned profile (owned wins, single discovery)', async () => {
    renderPage([
      {
        request: { query: LIST_MY_PROFILES },
        maxUsageCount: Infinity,
        result: { data: { listMyProfiles: { profiles: [sellerProfile(PROFILE_A, 'Alex')], nextToken: null } } },
      },
      {
        request: { query: LIST_MY_SHARES },
        maxUsageCount: Infinity,
        result: { data: { listMyShares: [sharedProfile(PROFILE_A, 'Alex Shared', ['WRITE'])] } },
      },
      noUnitsMock,
      campaignsMock(PROFILE_A, [campaign(CAMP_A1, PROFILE_A)]),
      opportunitiesMock(CAMP_A1, false, [evt1()]),
    ]);
    await waitFor(() => {
      expect(screen.getByText('Community Library')).toBeInTheDocument();
    });
    // A double discovery would re-query Alex's campaign page (the single-use
    // mock is consumed) and fail the load — the clean render proves dedupe.
    expect(screen.queryByText(/Failed to load/)).not.toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'View Slots' })).toHaveLength(1);
  });

  it('ignores a shared profile that grants no permissions', async () => {
    renderPage([
      profilesMock,
      {
        request: { query: LIST_MY_SHARES },
        maxUsageCount: Infinity,
        result: {
          data: { listMyShares: [{ ...sharedProfile(PROFILE_C, 'Casey', ['WRITE']), permissions: undefined }] },
        },
      },
      noUnitsMock,
      campaignsMock(PROFILE_A, [campaign(CAMP_A1, PROFILE_A)]),
      campaignsMock(PROFILE_B, [campaign(CAMP_B1, PROFILE_B)]),
      opportunitiesMock(CAMP_A1, false, [evt1()]),
      opportunitiesMock(CAMP_B1, false, []),
    ]);
    await waitFor(() => {
      expect(screen.getByText('Community Library')).toBeInTheDocument();
    });
    // Casey (no permissions) is filtered out: her campaign is never queried,
    // so the load completes cleanly without a Casey campaigns mock.
    expect(screen.queryByText(/Failed to load/)).not.toBeInTheDocument();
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
      [profilesMock, sharesMock, noUnitsMock, ...campaignMocks(), ...detailOpportunityMocks(campA1Data)],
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
        noUnitsMock,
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
        noUnitsMock,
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
        noUnitsMock,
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
      [profilesMock, sharesMock, noUnitsMock, ...campaignMocks(), ...detailOpportunityMocks(), signupErrorMock],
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
      [profilesMock, sharesMock, noUnitsMock, ...campaignMocks(), ...detailOpportunityMocks(), cancelErrorMock],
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
      [profilesMock, sharesMock, noUnitsMock, ...campaignMocks(), ...detailOpportunityMocks()],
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
      noUnitsMock,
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

  it('shows the Confirmed minutes chip on a signup with logged minutes', async () => {
    renderPage(
      [
        profilesMock,
        sharesMock,
        noUnitsMock,
        ...campaignMocks(),
        ...detailOpportunityMocks([
          evt1({ mySignups: [signup('SHOWSELL#evt-1', 'SLOT#morning', PROFILE_A, CAMP_A1, 'ACTIVE', 45, 4)] }),
          evt3(),
          evt4(),
        ]),
      ],
      '/show-sells/SHOWSELL%23evt-1',
    );
    await waitFor(() => {
      expect(screen.getByText('Confirmed: 45 min')).toBeInTheDocument();
    });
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
      [profilesMock, sharesMock, noUnitsMock, ...campaignMocks(), ...detailOpportunityMocks()],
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
      [profilesMock, sharesMock, noUnitsMock, ...campaignMocks(), participantQrMock(qrQueries), ...detailOpportunityMocks()],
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
    renderPage([profilesMock, sharesMock, noUnitsMock, ...campaignMocks(), participantQrMock([]), ...listOpportunityMocks()]);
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
      [profilesMock, sharesMock, noUnitsMock, ...campaignMocks(), participantQrMock([]), ...detailOpportunityMocks()],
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
      [profilesMock, sharesMock, noUnitsMock, ...campaignMocks(), participantQrMock([]), ...detailOpportunityMocks()],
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
      [profilesMock, sharesMock, noUnitsMock, ...campaignMocks(), participantQrMock([]), ...detailOpportunityMocks()],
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
    renderPage([profilesMock, sharesMock, noUnitsMock, ...campaignMocks(), participantQrMock([]), ...listOpportunityMocks()]);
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

  it('shows the generic fallback when booth PDF generation fails without a message', async () => {
    mockDownloadBoothSheetPdf.mockRejectedValueOnce(new Error(''));
    renderPage(
      [profilesMock, sharesMock, noUnitsMock, ...campaignMocks(), participantQrMock([]), ...detailOpportunityMocks()],
      '/show-sells/SHOWSELL%23evt-1',
    );
    await waitFor(() => {
      expect(screen.getByRole('heading', { level: 1, name: 'Community Library' })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: 'Download Booth PDF' }));

    await waitFor(() => {
      expect(screen.getByText('Failed to generate the booth PDF.')).toBeInTheDocument();
    });
  });

  it('degrades the booth PDF when the participant QR query fails (dead QR)', async () => {
    renderPage(
      [
        profilesMock,
        sharesMock,
        noUnitsMock,
        ...campaignMocks(),
        {
          request: { query: PARTICIPANT_PAYMENT_METHOD_QR_DOWNLOAD_URL, variables: () => true },
          maxUsageCount: Infinity,
          result: gqlErrorResult({ participantPaymentMethodQrDownloadUrl: null }, 'QR unavailable'),
        },
        ...detailOpportunityMocks(),
      ],
      '/show-sells/SHOWSELL%23evt-1',
    );
    await waitFor(() => {
      expect(screen.getByRole('heading', { level: 1, name: 'Community Library' })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: 'Download Booth PDF' }));

    await waitFor(() => {
      expect(mockDownloadBoothSheetPdf).toHaveBeenCalledTimes(1);
    });
    // The dead QR degrades the sheet instead of blocking it: no QR data URLs.
    const input = mockDownloadBoothSheetPdf.mock.calls[0][0] as { qrDataUrls?: Record<string, string> };
    expect(input.qrDataUrls).toEqual({});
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
      noUnitsMock,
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
      noUnitsMock,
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
        noUnitsMock,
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
      noUnitsMock,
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
      noUnitsMock,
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
      noUnitsMock,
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
      noUnitsMock,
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

  it('surfaces a GraphQL error on LIST_MY_SHARES as a retryable error alert', async () => {
    renderPage([
      profilesMock,
      {
        request: { query: LIST_MY_SHARES },
        maxUsageCount: Infinity,
        result: gqlErrorResult({ listMyShares: null }, 'Shares lookup failed'),
      },
      noUnitsMock,
      ...campaignMocks(),
      ...listOpportunityMocks(),
    ]);
    await waitFor(() => {
      expect(screen.getByText(/Shares lookup failed/)).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    expect(screen.queryByText('No Show & Sell opportunities available right now.')).not.toBeInTheDocument();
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
        noUnitsMock,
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
        noUnitsMock,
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
      noUnitsMock,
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
        noUnitsMock,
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
      [profilesMock, sharesMock, noUnitsMock, ...campaignMocks(), ...detailOpportunityMocks(), signupErrorMock],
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

describe('ScoutOpportunitiesPage — unit admin scheduling & events', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    delegateNavigation = false;
  });

  it('schedules a new event for a unit admin with one active campaign and refreshes the hub', async () => {
    const user = userEvent.setup();
    const capturedInputs: Record<string, unknown>[] = [];
    renderPage([
      myUnitsMock([adminUnit([adminCampaign(UC_ADMIN_1)])]),
      profilesMock,
      sharesMock,
      ...campaignMocks(),
      { ...opportunitiesMock(CAMP_A1, false, [evt1(), evt3(), evt4()]), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_B1, false, []), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_C1, false, []), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_D1, false, []), maxUsageCount: Infinity },
      adminEventsMock(UC_ADMIN_1, [adminShowAndSell()]),
      createShowAndSellMock(capturedInputs),
      adminEventsMock(UC_ADMIN_1, [
        adminShowAndSell(),
        adminShowAndSell({
          showAndSellId: 'SHOWSELL#new-1',
          locationName: 'Popcorn Pavilion',
          address: '42 Fair St',
          startAt: '2099-09-15T15:00:00.000Z',
          endAt: '2099-09-15T18:00:00.000Z',
        }),
      ]),
    ]);
    await waitFor(() => {
      expect(screen.getByText('Community Library')).toBeInTheDocument();
    });

    // The admin-only header action and subtitle.
    expect(screen.getByRole('button', { name: /schedule show & sell/i })).toBeInTheDocument();
    expect(
      screen.getByText(
        'Sign your scouts up for booth shifts, download booth PDFs, or schedule Show & Sells for your unit.',
      ),
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /schedule show & sell/i }));
    const dialog = await screen.findByRole('dialog');
    expect(screen.getByRole('heading', { name: 'Create Show & Sell' })).toBeInTheDocument();
    // One target: no Unit Campaign select.
    expect(within(dialog).queryByRole('combobox', { name: /^unit campaign$/i })).not.toBeInTheDocument();

    await user.type(within(dialog).getByLabelText(/^Location Name/), 'Popcorn Pavilion');
    fireEvent.change(within(dialog).getByLabelText(/^Date/), { target: { value: '2099-09-15' } });
    fireEvent.change(within(dialog).getByLabelText(/^Start/), { target: { value: '09:00' } });
    fireEvent.change(within(dialog).getByLabelText(/^End/), { target: { value: '12:00' } });
    await user.click(within(dialog).getByRole('button', { name: /^create show & sell$/i }));

    await waitFor(() => {
      expect(capturedInputs).toHaveLength(1);
    });
    // September 15, 2099 is MDT (UTC-6) in America/Denver.
    expect(capturedInputs[0]).toEqual({
      unitCampaignId: UC_ADMIN_1,
      locationName: 'Popcorn Pavilion',
      address: null,
      startAt: '2099-09-15T15:00:00.000Z',
      endAt: '2099-09-15T18:00:00.000Z',
      splitMethod: 'EQUAL',
      idempotencyKey: expect.any(String),
    });

    // The dialog closed and the hub refreshed: the new event is on the list.
    await waitFor(() => {
      expect(screen.getByText('Popcorn Pavilion')).toBeInTheDocument();
    });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('shows the Unit Campaign picker for two active campaigns and creates into the selected one', async () => {
    const user = userEvent.setup();
    const capturedInputs: Record<string, unknown>[] = [];
    renderPage([
      myUnitsMock([
        adminUnit([
          adminCampaign(UC_ADMIN_2, true, { campaignName: 'Spring', campaignYear: 2100 }),
          adminCampaign(UC_ADMIN_1, true, { campaignName: 'Fall', campaignYear: 2099 }),
        ]),
      ]),
      profilesMock,
      sharesMock,
      ...campaignMocks(),
      { ...opportunitiesMock(CAMP_A1, false, [evt1()]), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_B1, false, []), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_C1, false, []), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_D1, false, []), maxUsageCount: Infinity },
      { ...adminEventsMock(UC_ADMIN_1, []), maxUsageCount: Infinity },
      { ...adminEventsMock(UC_ADMIN_2, []), maxUsageCount: Infinity },
      createShowAndSellMock(capturedInputs),
    ]);
    await waitFor(() => {
      expect(screen.getByText('Community Library')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /schedule show & sell/i }));
    const dialog = await screen.findByRole('dialog');

    // Two targets: the Unit Campaign select appears, sorted campaign-year desc.
    const picker = within(dialog).getByRole('combobox', { name: /^unit campaign$/i });
    await user.click(picker);
    const options = await screen.findAllByRole('option');
    expect(options.map((option) => option.textContent)).toEqual(['Troop 12 · Spring 2100', 'Troop 12 · Fall 2099']);

    // Switch to the Fall 2099 campaign and submit into it.
    await user.click(options[1]);
    await user.type(within(dialog).getByLabelText(/^Location Name/), 'Fall Booth');
    fireEvent.change(within(dialog).getByLabelText(/^Date/), { target: { value: '2099-10-01' } });
    fireEvent.change(within(dialog).getByLabelText(/^Start/), { target: { value: '09:00' } });
    fireEvent.change(within(dialog).getByLabelText(/^End/), { target: { value: '12:00' } });
    await user.click(within(dialog).getByRole('button', { name: /^create show & sell$/i }));

    await waitFor(() => {
      expect(capturedInputs).toHaveLength(1);
    });
    expect(capturedInputs[0]).toMatchObject({
      unitCampaignId: UC_ADMIN_1,
      locationName: 'Fall Booth',
      splitMethod: 'EQUAL',
    });
    expect(capturedInputs[0]?.idempotencyKey).toMatch(/^[0-9a-f-]{36}$/);
  });

  it('lists administered events with Manage Event for an admin without scouts of their own', async () => {
    renderPage([
      myUnitsMock([adminUnit([adminCampaign(UC_ADMIN_1)])]),
      profilesMock,
      sharesMock,
      ...campaignMocks(),
      { ...opportunitiesMock(CAMP_A1, false, []), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_B1, false, []), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_C1, false, []), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_D1, false, []), maxUsageCount: Infinity },
      adminEventsMock(UC_ADMIN_1, [
        adminShowAndSell(),
        adminShowAndSell({
          showAndSellId: 'SHOWSELL#admin-2',
          locationName: 'Riverside Picnic Area',
          address: '789 River Rd',
          startAt: '2099-05-01T09:00:00Z',
          endAt: '2099-05-01T12:00:00Z',
          status: 'ACTIVE',
          effectiveStatus: 'ACTIVE',
          slots: [
            slot('SLOT#river-a', 'Morning', 2, 0, '2099-05-01T09:00:00Z', '2099-05-01T11:00:00Z'),
            slot('SLOT#river-b', null, 2, 0, '2099-05-01T09:00:00Z', '2099-05-01T11:00:00Z'),
          ],
        }),
      ]),
    ]);
    await waitFor(() => {
      expect(screen.getByText('Admin Hall')).toBeInTheDocument();
    });

    // Chronological merge: the May event's card precedes the August one.
    const manageButtons = screen.getAllByRole('button', { name: 'Manage Event' });
    expect(manageButtons).toHaveLength(2);

    // The admin-only card carries context chips — and NO participant actions.
    expect(screen.getByText('Riverside Picnic Area')).toBeInTheDocument();
    expect(screen.getByText('789 River Rd')).toBeInTheDocument();
    expect(screen.getByText('Active')).toBeInTheDocument();
    expect(screen.getByText('2 slots')).toBeInTheDocument();
    // Both administered cards carry the same unit/campaign/timezone line.
    expect(screen.getAllByText('Troop 12 · Fall 2099 · America/Denver')).toHaveLength(2);
    expect(screen.queryByRole('button', { name: /view slots/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /booth pdf/i })).not.toBeInTheDocument();
    // An ACTIVE campaign still offers the header schedule action.
    expect(screen.getByRole('button', { name: /schedule show & sell/i })).toBeInTheDocument();

    // Manage Event navigates to the administered campaign's event page
    // (bare campaign uuid, percent-encoded ids).
    fireEvent.click(manageButtons[0]);
    expect(mockNavigate).toHaveBeenCalledWith(
      '/units/UNIT%23u-admin/campaigns/camp-fall/show-sells/SHOWSELL%23admin-2',
    );
  });

  it('keeps the participant surface AND Manage Event on a dual scout+admin event card, without drilling in', async () => {
    renderPage([
      myUnitsMock([adminUnit([adminCampaign(UC_ADMIN_1)])]),
      profilesMock,
      sharesMock,
      ...campaignMocks(),
      ...listOpportunityMocks(),
      adminEventsMock(UC_ADMIN_1, [adminShowAndSell({ showAndSellId: 'SHOWSELL#evt-1' })]),
    ]);
    await waitFor(() => {
      expect(screen.getByText('Community Library')).toBeInTheDocument();
    });

    // The dual card keeps its participant surface (every card keeps Booth
    // PDF + View Slots; Alex's signup chip exists only on the dual card)...
    expect(screen.getByText('Alex: 1 slot')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Booth PDF' })).toHaveLength(3);
    expect(screen.getAllByRole('button', { name: 'View Slots' })).toHaveLength(3);
    // ...and the dual card is the ONE with Manage Event, which navigates to
    // the admin page WITHOUT triggering the card's drill-in (exactly one
    // navigation, the admin one).
    const manage = screen.getByRole('button', { name: 'Manage Event' });
    fireEvent.click(manage);
    expect(mockNavigate).toHaveBeenCalledTimes(1);
    expect(mockNavigate).toHaveBeenCalledWith(
      '/units/UNIT%23u-admin/campaigns/camp-fall/show-sells/SHOWSELL%23evt-1',
    );
  });

  it('shows Manage Event next to Download Booth PDF in the detail header of a dual event', async () => {
    renderPage(
      [
        myUnitsMock([adminUnit([adminCampaign(UC_ADMIN_1)])]),
        profilesMock,
        sharesMock,
        ...campaignMocks(),
        ...detailOpportunityMocks(),
        adminEventsMock(UC_ADMIN_1, [adminShowAndSell({ showAndSellId: 'SHOWSELL#evt-1' })]),
      ],
      '/show-sells/SHOWSELL%23evt-1',
    );
    await waitFor(() => {
      expect(screen.getByRole('heading', { level: 1, name: 'Community Library' })).toBeInTheDocument();
    });

    expect(screen.getByRole('button', { name: 'Download Booth PDF' })).toBeInTheDocument();
    const manage = screen.getByRole('button', { name: 'Manage Event' });
    fireEvent.click(manage);
    expect(mockNavigate).toHaveBeenCalledTimes(1);
    expect(mockNavigate).toHaveBeenCalledWith(
      '/units/UNIT%23u-admin/campaigns/camp-fall/show-sells/SHOWSELL%23evt-1',
    );
  });

  it('keeps Manage Event on a dual scout+admin card when the hosting administered campaign is inactive', async () => {
    // The scout's seller campaign stays ACTIVE while the event's hosting
    // administered campaign is closed (isActive: false). With Include past
    // OFF the campaign's feed is never fetched, so the administered map
    // carries no event — but the caller still administers the (unitId,
    // unitCampaignId) pair, and the card must keep Manage Event.
    const hostedByInactiveCampaign = evt1({ unitId: 'UNIT#u-admin', unitCampaignId: UC_ADMIN_INACTIVE });
    let inactiveFeedQueries = 0;
    renderPage([
      myUnitsMock([adminUnit([adminCampaign(UC_ADMIN_INACTIVE, false)])]),
      profilesMock,
      sharesMock,
      ...campaignMocks(),
      { ...opportunitiesMock(CAMP_A1, false, [hostedByInactiveCampaign]), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_B1, false, []), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_C1, false, []), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_D1, false, []), maxUsageCount: Infinity },
      {
        request: {
          query: UNIT_CAMPAIGN_SHOW_AND_SELLS,
          variables: (vars: Record<string, unknown>) => {
            if (vars.unitCampaignId === UC_ADMIN_INACTIVE) {
              inactiveFeedQueries += 1;
            }
            return true;
          },
        },
        maxUsageCount: Infinity,
        result: { data: { unitCampaignShowAndSells: [] } },
      },
    ]);
    await waitFor(() => {
      expect(screen.getByText('Community Library')).toBeInTheDocument();
    });

    // The inactive campaign's event feed was never queried.
    expect(inactiveFeedQueries).toBe(0);

    // The dual card keeps its full participant surface (View Slots + Booth
    // PDF) AND Manage Event via the administered-pair fallback, navigating
    // to the administered campaign's event page (bare campaign uuid).
    expect(screen.getByText('Alex: 1 slot')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'View Slots' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Booth PDF' })).toBeInTheDocument();
    const manage = screen.getByRole('button', { name: 'Manage Event' });
    fireEvent.click(manage);
    expect(mockNavigate).toHaveBeenCalledTimes(1);
    expect(mockNavigate).toHaveBeenCalledWith(
      '/units/UNIT%23u-admin/campaigns/camp-past/show-sells/SHOWSELL%23evt-1',
    );
  });

  it('hides Schedule for an admin with only inactive campaigns and gates their past events behind Include past', async () => {
    renderPage([
      myUnitsMock([adminUnit([adminCampaign(UC_ADMIN_INACTIVE, false)])]),
      {
        request: { query: LIST_MY_PROFILES },
        maxUsageCount: Infinity,
        result: { data: { listMyProfiles: { profiles: [], nextToken: null } } },
      },
      { request: { query: LIST_MY_SHARES }, maxUsageCount: Infinity, result: { data: { listMyShares: [] } } },
      {
        ...adminEventsMock(UC_ADMIN_INACTIVE, [
          adminShowAndSell({
            showAndSellId: 'SHOWSELL#past-1',
            unitCampaignId: UC_ADMIN_INACTIVE,
            locationName: 'Legacy Hall',
            startAt: PAST_EVENT_START,
            endAt: PAST_EVENT_END,
            status: 'ENDED',
            effectiveStatus: 'ENDED',
          }),
        ]),
        maxUsageCount: Infinity,
      },
    ]);
    // Include past OFF: the inactive campaign falls outside the window, so
    // its event feed is never fetched and the hub shows its empty state.
    await waitFor(() => {
      expect(screen.getByText('No Show & Sell opportunities available right now.')).toBeInTheDocument();
    });
    expect(screen.queryByText('Legacy Hall')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Manage Event' })).not.toBeInTheDocument();
    // No ACTIVE campaign: no Schedule action, and the parent subtitle stays.
    expect(screen.queryByRole('button', { name: /schedule show & sell/i })).not.toBeInTheDocument();
    expect(screen.getByText('Browse upcoming Show & Sell events and sign up your scouts.')).toBeInTheDocument();

    // Toggling Include past widens the window: the administered campaign's
    // past event now renders — the feed is fetched only from this point on —
    // and it carries Manage Event, still without the Schedule action.
    fireEvent.click(screen.getByRole('switch'));
    await waitFor(() => {
      expect(screen.getByRole('switch')).toBeChecked();
    });
    await waitFor(() => {
      expect(screen.getByText('Legacy Hall')).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: 'Manage Event' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /schedule show & sell/i })).not.toBeInTheDocument();
  });

  it('gates admin-only events by the includePast window and never surfaces CANCELLED ones', async () => {
    // The dual scout+admin ENDED event: the participant feed returns it only
    // in the past window, while the administered feed always carries it.
    const dualEndedOpportunity = opportunity({
      showAndSellId: 'SHOWSELL#dual-ended',
      locationName: 'Dual Depot',
      effectiveStatus: 'ENDED',
      startAt: PAST_EVENT_START,
      endAt: PAST_EVENT_END,
      slots: [slot('SLOT#dual-a', 'Morning', 2, 0, PAST_EVENT_START, PAST_EVENT_END)],
    });
    renderPage([
      myUnitsMock([adminUnit([adminCampaign(UC_ADMIN_1)])]),
      profilesMock,
      sharesMock,
      ...campaignMocks(),
      { ...opportunitiesMock(CAMP_A1, false, []), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_A1, true, [dualEndedOpportunity]), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_A2, true, []), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_B1, false, []), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_B1, true, []), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_C1, false, []), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_C1, true, []), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_D1, false, []), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_D1, true, []), maxUsageCount: Infinity },
      // The ACTIVE administered campaign is visible in BOTH windows, so its
      // feed is fetched once per window — hence the Infinity usage count.
      {
        ...adminEventsMock(UC_ADMIN_1, [
          adminShowAndSell({
            showAndSellId: 'SHOWSELL#admin-live',
            locationName: 'Live Barn',
            status: 'SCHEDULED',
            effectiveStatus: 'SCHEDULED',
            startAt: '2099-08-01T09:00:00Z',
            endAt: '2099-08-01T12:00:00Z',
          }),
          adminShowAndSell({
            showAndSellId: 'SHOWSELL#admin-ended',
            locationName: 'Ended Orchard',
            status: 'ENDED',
            effectiveStatus: 'ENDED',
            startAt: PAST_EVENT_START,
            endAt: PAST_EVENT_END,
          }),
          adminShowAndSell({
            showAndSellId: 'SHOWSELL#admin-cancelled',
            locationName: 'Cancelled Corner',
            status: 'CANCELLED',
            effectiveStatus: 'CANCELLED',
            startAt: '2099-10-01T09:00:00Z',
            endAt: '2099-10-01T12:00:00Z',
          }),
          adminShowAndSell({
            showAndSellId: 'SHOWSELL#dual-ended',
            locationName: 'Dual Depot',
            unitCampaignId: UC_ADMIN_1,
            status: 'ENDED',
            effectiveStatus: 'ENDED',
            startAt: PAST_EVENT_START,
            endAt: PAST_EVENT_END,
          }),
        ]),
        maxUsageCount: Infinity,
      },
    ]);

    // Include past OFF: only the SCHEDULED admin-only event renders. The
    // ENDED and CANCELLED admin-only events stay hidden — and the dual
    // scout+admin ENDED event (absent from the live participant feed) is NOT
    // misclassified as an admin-only card.
    await waitFor(() => {
      expect(screen.getByText('Live Barn')).toBeInTheDocument();
    });
    expect(screen.queryByText('Ended Orchard')).not.toBeInTheDocument();
    expect(screen.queryByText('Cancelled Corner')).not.toBeInTheDocument();
    expect(screen.queryByText('Dual Depot')).not.toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Manage Event' })).toHaveLength(1);
    expect(screen.queryByRole('button', { name: 'View Slots' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Booth PDF' })).not.toBeInTheDocument();

    // Include past ON: the ENDED admin-only event appears with Manage Event,
    // the dual scout+admin ENDED event renders as a participant card, and the
    // CANCELLED admin-only event stays hidden.
    fireEvent.click(screen.getByRole('switch'));
    await waitFor(() => {
      expect(screen.getByRole('switch')).toBeChecked();
    });
    await waitFor(() => {
      expect(screen.getByText('Ended Orchard')).toBeInTheDocument();
    });
    expect(screen.getByText('Dual Depot')).toBeInTheDocument();
    expect(screen.queryByText('Cancelled Corner')).not.toBeInTheDocument();
    // Three cards (Live Barn, Ended Orchard, Dual Depot), each carrying
    // exactly one Manage Event; View Slots + Booth PDF exist only on the
    // participant card.
    expect(screen.getAllByRole('button', { name: 'Manage Event' })).toHaveLength(3);
    expect(screen.getAllByRole('button', { name: 'View Slots' })).toHaveLength(1);
    expect(screen.getAllByRole('button', { name: 'Booth PDF' })).toHaveLength(1);

    // The dual ENDED event is a participant card: View Slots + Booth PDF +
    // Manage Event all live on its own card...
    const dualCard = screen.getByText('Dual Depot').closest('div[class*="MuiCard"]') as HTMLElement;
    expect(dualCard).toBeInTheDocument();
    expect(within(dualCard).getByRole('button', { name: 'View Slots' })).toBeInTheDocument();
    expect(within(dualCard).getByRole('button', { name: 'Booth PDF' })).toBeInTheDocument();
    expect(within(dualCard).getByRole('button', { name: 'Manage Event' })).toBeInTheDocument();
    // ...and the ENDED admin-only card carries Manage Event.
    const endedCard = screen.getByText('Ended Orchard').closest('div[class*="MuiCard"]') as HTMLElement;
    expect(endedCard).toBeInTheDocument();
    expect(within(endedCard).getByRole('button', { name: 'Manage Event' })).toBeInTheDocument();
  });

  it('surfaces a MY_UNITS query error as a retryable error alert, not the empty state', async () => {
    renderPage([
      profilesMock,
      sharesMock,
      ...campaignMocks(),
      ...listOpportunityMocks(),
      {
        request: { query: MY_UNITS },
        maxUsageCount: Infinity,
        result: gqlErrorResult({ myUnits: null }, 'Units lookup failed'),
      },
    ]);
    await waitFor(() => {
      expect(screen.getByText(/Units lookup failed/)).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    expect(screen.queryByText('No Show & Sell opportunities available right now.')).not.toBeInTheDocument();
    // The admin controls never render on a failed unit lookup.
    expect(screen.queryByRole('button', { name: /schedule show & sell/i })).not.toBeInTheDocument();

    // Retry restarts the load: the spinner shows, then the same failure re-surfaces.
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => {
      expect(screen.getByRole('progressbar')).toBeInTheDocument();
    });
    await waitFor(() => {
      expect(screen.getByText(/Units lookup failed/)).toBeInTheDocument();
    });
  });

  it('sorts schedule targets by campaign year, createdAt, and unit display name', async () => {
    const user = userEvent.setup();
    renderPage([
      myUnitsMock([
        adminUnit([
          adminCampaign('UC#UNIT#u-admin#spring', true, { campaignName: 'Spring', campaignYear: 2100, createdAt: TS }),
          adminCampaign('UC#UNIT#u-admin#winter', true, {
            campaignName: 'Winter',
            campaignYear: 2099,
            createdAt: '2026-03-01T00:00:00Z',
          }),
          adminCampaign('UC#UNIT#u-admin#summer', true, {
            campaignName: 'Summer',
            campaignYear: 2099,
            createdAt: '2026-03-01T00:00:00Z',
          }),
          adminCampaign('UC#UNIT#u-admin#fall', true, {
            campaignName: 'Fall',
            campaignYear: 2099,
            createdAt: '2026-06-01T00:00:00Z',
          }),
        ]),
      ]),
      profilesMock,
      sharesMock,
      ...campaignMocks(),
      { ...opportunitiesMock(CAMP_A1, false, []), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_B1, false, []), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_C1, false, []), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_D1, false, []), maxUsageCount: Infinity },
      { ...adminEventsMock('UC#UNIT#u-admin#spring', []), maxUsageCount: Infinity },
      { ...adminEventsMock('UC#UNIT#u-admin#winter', []), maxUsageCount: Infinity },
      { ...adminEventsMock('UC#UNIT#u-admin#summer', []), maxUsageCount: Infinity },
      { ...adminEventsMock('UC#UNIT#u-admin#fall', []), maxUsageCount: Infinity },
    ]);
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Show & Sells' })).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /schedule show & sell/i }));
    const dialog = await screen.findByRole('dialog');
    const picker = within(dialog).getByRole('combobox', { name: /^unit campaign$/i });
    await user.click(picker);
    const options = await screen.findAllByRole('option');
    // Year desc, then createdAt desc, then the unit-name tie-break (same unit
    // → the tied pair keeps its discovery order).
    expect(options.map((option) => option.textContent)).toEqual([
      'Troop 12 · Spring 2100',
      'Troop 12 · Fall 2099',
      'Troop 12 · Winter 2099',
      'Troop 12 · Summer 2099',
    ]);
  });

  it('indexes the first feed when two administered campaigns report the same event', async () => {
    const ucX = 'UC#UNIT#u-admin#camp-x';
    const ucY = 'UC#UNIT#u-admin#camp-y';
    renderPage([
      myUnitsMock([adminUnit([adminCampaign(ucX), adminCampaign(ucY)])]),
      profilesMock,
      sharesMock,
      ...campaignMocks(),
      { ...opportunitiesMock(CAMP_A1, false, []), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_B1, false, []), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_C1, false, []), maxUsageCount: Infinity },
      { ...opportunitiesMock(CAMP_D1, false, []), maxUsageCount: Infinity },
      adminEventsMock(ucX, [adminShowAndSell({ showAndSellId: 'SHOWSELL#dup', unitCampaignId: ucX })]),
      adminEventsMock(ucY, [adminShowAndSell({ showAndSellId: 'SHOWSELL#dup', unitCampaignId: ucY })]),
    ]);
    await waitFor(() => {
      expect(screen.getByText('Admin Hall')).toBeInTheDocument();
    });

    // One card for the duplicated event, and Manage Event points at the
    // FIRST feed's campaign (first feed wins in the index).
    expect(screen.getAllByText('Admin Hall')).toHaveLength(1);
    expect(screen.getAllByRole('button', { name: 'Manage Event' })).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: 'Manage Event' }));
    expect(mockNavigate).toHaveBeenCalledWith('/units/UNIT%23u-admin/campaigns/camp-x/show-sells/SHOWSELL%23dup');
  });

  it('surfaces a UNIT_CAMPAIGN_SHOW_AND_SELLS error as a retryable error alert', async () => {
    renderPage([
      myUnitsMock([adminUnit([adminCampaign(UC_ADMIN_1)])]),
      profilesMock,
      sharesMock,
      ...campaignMocks(),
      ...listOpportunityMocks(),
      {
        request: { query: UNIT_CAMPAIGN_SHOW_AND_SELLS, variables: () => true },
        maxUsageCount: Infinity,
        result: gqlErrorResult({ unitCampaignShowAndSells: null }, 'Event feeds lookup failed'),
      },
    ]);
    await waitFor(() => {
      expect(screen.getByText(/Event feeds lookup failed/)).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    expect(screen.queryByText('No Show & Sell opportunities available right now.')).not.toBeInTheDocument();
  });
});
