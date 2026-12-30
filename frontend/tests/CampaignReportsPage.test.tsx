/**
 * CampaignReportsPage clean slash-URL tests.
 *
 * The page reads its state from the three Lane 2 slash routes only — zero
 * query strings anywhere:
 *
 * - `/campaign-reports` (bare) resolves to Unit Reports mode.
 * - `/campaign-reports/:mode` picks the tab (`scout` opens My Scout Report;
 *   anything else, including `unit`, opens Unit Reports), so a hard refresh
 *   keeps the active mode.
 * - `/campaign-reports/unit/:unitId/:unitCampaignId` pre-selects the unit and
 *   unit campaign; the last segment is the BARE campaign UUID and
 *   `ensureUnitCampaignId` re-composes the composite database id
 *   (`UC#<unitId>#<uuid>`), tolerating an already-prefixed (percent-encoded
 *   `#`) legacy segment.
 *
 * Tab switches and unit/campaign selections navigate with `replace: true`, so
 * these tests assert the committed location (pathname + empty search) through
 * a location probe instead of poking history directly.
 */
import '@testing-library/jest-dom';
import { describe, test, expect, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Routes, Route, useLocation, useNavigate } from 'react-router-dom';
import { useEffect } from 'react';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';

import { CampaignReportsPage } from '../src/pages/CampaignReportsPage';
import { MY_UNITS, GET_UNIT } from '../src/lib/unitGraphql';
import { LIST_MY_PROFILES, LIST_MY_SHARES, LIST_CAMPAIGNS_BY_PROFILE } from '../src/lib/graphql';
import {
  UNIT_CAMPAIGN_DATASET,
  UNIT_CAMPAIGN_ORDER_LINES,
  SCOUT_CAMPAIGN_DATASET,
  LIST_SCOUT_REPORT_ORDERS,
} from '../src/lib/reportingGraphql';

const UNIT_ID = 'unit-1';
const OTHER_UNIT_ID = 'unit-2';
const PROFILE_ID = 'profile-1';
const SCOUT_CAMPAIGN_ID = 'camp-scout-1';

/** The composite database ids; the URL segments are the bare parts after the last '#'. */
const UNIT_CAMPAIGN_DB_ID = `UC#${UNIT_ID}#camp-1`;
const WINTER_CAMPAIGN_DB_ID = `UC#${UNIT_ID}#camp-2`;
const OTHER_UNIT_CAMPAIGN_DB_ID = `UC#${OTHER_UNIT_ID}#uc-2`;
const SUMMER_CAMPAIGN_DB_ID = `UC#${OTHER_UNIT_ID}#summer-camp`;
const WINTER_UNIT_CAMPAIGN_DB_ID = `UC#${OTHER_UNIT_ID}#winter-camp`;

/** Loose fixture overrides: mock results are data, never type-checked shapes. */
type Overrides = Record<string, unknown>;

/** A scout unit; overrides replace individual fields. */
const makeUnit = (overrides: Overrides = {}): Overrides => ({
  __typename: 'Unit',
  unitId: UNIT_ID,
  unitType: 'Troop',
  unitNumber: 123,
  city: 'Springfield',
  state: 'IL',
  displayName: 'Springfield Troop 123',
  timezone: 'America/Chicago',
  campaigns: [makeUnitCampaign()],
  grants: [],
  invites: [],
  paymentMethods: [],
  ...overrides,
});

/** A unit campaign; overrides replace individual fields. */
const makeUnitCampaign = (overrides: Overrides = {}): Overrides => ({
  __typename: 'UnitCampaign',
  unitCampaignId: UNIT_CAMPAIGN_DB_ID,
  unitId: UNIT_ID,
  campaignName: 'Fall Fundraiser',
  campaignYear: 2025,
  catalogId: 'cat-1',
  catalogName: 'Fall Catalog',
  isActive: true,
  memberships: [],
  ...overrides,
});

/** The unit campaign reporting dataset; overrides replace individual fields. */
const makeUnitDataset = (overrides: Overrides = {}): Overrides => ({
  __typename: 'UnitCampaignDataset',
  unitId: UNIT_ID,
  unitDisplayName: 'Springfield Troop 123',
  unitType: 'Troop',
  unitNumber: 123,
  city: 'Springfield',
  state: 'IL',
  unitTimezone: 'America/Chicago',
  councilNeedBasis: 'PHYSICAL_STOCK',
  unitCampaignId: UNIT_CAMPAIGN_DB_ID,
  campaignName: 'Fall Fundraiser',
  campaignYear: 2025,
  catalogProducts: [],
  roster: [],
  inventoryPositions: [],
  custodyBalances: [],
  events: [],
  allocations: [],
  signups: [],
  sales: [],
  finalizations: [],
  weOweObligations: [],
  creditSummaries: [],
  snapshotAt: '2025-11-01T12:00:00Z',
  ...overrides,
});

/** One unit campaign order line; overrides replace individual fields. */
const makeOrderLine = (overrides: Overrides = {}): Overrides => ({
  __typename: 'UnitCampaignOrderLine',
  orderId: 'order-1',
  lineItemId: 'line-1',
  profileId: 'profile-1',
  campaignId: 'campaign-1',
  sellerName: 'Scout Alpha',
  orderDate: '2025-10-01T00:00:00Z',
  productId: 'prod-1',
  productName: 'Caramel Corn',
  quantity: 2,
  fulfilledQuantity: 2,
  pricePerUnitCents: 500,
  subtotalCents: 1000,
  ...overrides,
});

/** One seller profile; overrides replace individual fields. */
const makeProfile = (overrides: Overrides = {}): Overrides => ({
  __typename: 'SellerProfile',
  profileId: PROFILE_ID,
  ownerAccountId: 'account-1',
  sellerName: 'Scout Alpha',
  createdAt: '2025-01-01T00:00:00Z',
  updatedAt: '2025-01-01T00:00:00Z',
  isOwner: true,
  permissions: ['READ', 'WRITE'],
  ...overrides,
});

/** One campaign on a profile; overrides replace individual fields. */
const makeProfileCampaign = (overrides: Overrides = {}): Overrides => ({
  __typename: 'Campaign',
  campaignId: SCOUT_CAMPAIGN_ID,
  profileId: PROFILE_ID,
  campaignName: 'Spring Fundraiser',
  campaignYear: 2026,
  catalogId: 'cat-2',
  isActive: true,
  createdAt: '2025-01-01T00:00:00Z',
  updatedAt: '2025-01-01T00:00:00Z',
  ...overrides,
});

/** The participant-safe scout campaign dataset; overrides replace individual fields. */
const makeScoutDataset = (overrides: Overrides = {}): Overrides => ({
  __typename: 'ScoutCampaignDataset',
  profileId: PROFILE_ID,
  sellerName: 'Scout Alpha',
  campaignId: SCOUT_CAMPAIGN_ID,
  campaignName: 'Spring Fundraiser',
  campaignYear: 2026,
  isJoinedToUnitCampaign: true,
  unitId: UNIT_ID,
  unitDisplayName: 'Springfield Troop 123',
  unitTimezone: 'America/Chicago',
  unitCampaignId: UNIT_CAMPAIGN_DB_ID,
  unitCampaignName: 'Fall Fundraiser',
  custodyScopes: [],
  opportunities: [],
  commitments: [],
  approvedCredits: [],
  approvedCreditTotalCents: 0,
  pendingAllocations: [],
  snapshotAt: '2026-03-01T09:00:00Z',
  ...overrides,
});

/** Every mock stays reusable: tab switches refetch on every mount. */
const REUSABLE = 8;

/** MY_UNITS returns the caller's units. */
const myUnitsMock = (units: Overrides[]): MockedResponse => ({
  request: { query: MY_UNITS },
  maxUsageCount: REUSABLE,
  result: () => ({ data: { __typename: 'Query', myUnits: units } }),
});

/** GET_UNIT returns one unit for the selected unit id. */
const getUnitMock = (unitId: string, unit: Overrides | null): MockedResponse => ({
  request: { query: GET_UNIT, variables: { unitId } },
  maxUsageCount: REUSABLE,
  result: () => ({ data: { __typename: 'Query', unit } }),
});

/** UNIT_CAMPAIGN_DATASET returns the campaign snapshot for the selected campaign. */
const unitDatasetMock = (unitCampaignId: string, dataset: Overrides): MockedResponse => ({
  request: { query: UNIT_CAMPAIGN_DATASET, variables: { unitCampaignId } },
  maxUsageCount: REUSABLE,
  result: () => ({ data: { __typename: 'Query', unitCampaignDataset: dataset } }),
});

/** UNIT_CAMPAIGN_ORDER_LINES returns one (only) page for the selected campaign. */
const orderLinesMock = (unitCampaignId: string): MockedResponse => ({
  request: { query: UNIT_CAMPAIGN_ORDER_LINES, variables: { unitCampaignId, nextToken: null } },
  maxUsageCount: REUSABLE,
  result: () => ({
    data: { __typename: 'Query', unitCampaignOrderLines: { items: [makeOrderLine()], nextToken: null } },
  }),
});

/** LIST_MY_PROFILES returns one page of the caller's profiles. */
const profilesMock = (): MockedResponse => ({
  request: { query: LIST_MY_PROFILES },
  maxUsageCount: REUSABLE,
  result: () => ({
    data: { __typename: 'Query', listMyProfiles: { profiles: [makeProfile()], nextToken: null } },
  }),
});

/** LIST_MY_SHARES returns no shared profiles. */
const sharesMock = (): MockedResponse => ({
  request: { query: LIST_MY_SHARES },
  maxUsageCount: REUSABLE,
  result: () => ({ data: { __typename: 'Query', listMyShares: [] } }),
});

/** LIST_CAMPAIGNS_BY_PROFILE returns one page of one profile's campaigns. */
const profileCampaignsMock = (): MockedResponse => ({
  request: { query: LIST_CAMPAIGNS_BY_PROFILE, variables: { profileId: PROFILE_ID } },
  maxUsageCount: REUSABLE,
  result: () => ({
    data: { __typename: 'Query', listCampaignsByProfile: { campaigns: [makeProfileCampaign()], nextToken: null } },
  }),
});

/** SCOUT_CAMPAIGN_DATASET returns the participant-safe dataset for one campaign. */
const scoutDatasetMock = (): MockedResponse => ({
  request: { query: SCOUT_CAMPAIGN_DATASET, variables: { campaignId: SCOUT_CAMPAIGN_ID } },
  maxUsageCount: REUSABLE,
  result: () => ({ data: { __typename: 'Query', scoutCampaignDataset: makeScoutDataset() } }),
});

/** LIST_SCOUT_REPORT_ORDERS returns one page of the scout's own orders. */
const scoutOrdersMock = (): MockedResponse => ({
  request: { query: LIST_SCOUT_REPORT_ORDERS, variables: { campaignId: SCOUT_CAMPAIGN_ID, nextToken: null } },
  maxUsageCount: REUSABLE,
  result: () => ({ data: { __typename: 'Query', listOrdersByCampaign: { orders: [], nextToken: null } } }),
});

/** The scout-mode mock set (tab-switch tests only). */
const scoutModeMocks = (): MockedResponse[] => [
  profilesMock(),
  sharesMock(),
  profileCampaignsMock(),
  scoutDatasetMock(),
  scoutOrdersMock(),
];

/** The latest location the router committed, for zero-query-string assertions. */
let latestLocation = { pathname: '', search: '' };

/** Every location the router committed, in order: proves a stale selection
 * never overwrote a Back/Forward or link transition after the fact. */
let locationHistory: Array<{ pathname: string; search: string }> = [];

/** Renders nothing; records every location the router commits (effect-safe). */
const LocationProbe: React.FC = () => {
  const location = useLocation();
  useEffect(() => {
    latestLocation = { pathname: location.pathname, search: location.search };
    locationHistory.push(latestLocation);
  }, [location.pathname, location.search]);
  return null;
};

/** Exposes the router's navigate as a button: clicking it simulates Browser
 * Back/Forward or an in-app <Link> landing on a new /campaign-reports URL
 * while the page stays mounted under the pathless layout route. */
const NavigateControl: React.FC<{ to: string; testId: string }> = ({ to, testId }) => {
  const navigate = useNavigate();
  return <button data-testid={testId} onClick={() => void navigate(to)} />;
};

/** Renders the page at the given location over the given mocks (the three slash routes). */
function renderPage(mocks: MockedResponse[], initialEntry = '/campaign-reports') {
  return render(
    <MockedProvider mocks={mocks}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <LocationProbe />
        <Routes>
          <Route path="/campaign-reports" element={<CampaignReportsPage />} />
          <Route path="/campaign-reports/:mode" element={<CampaignReportsPage />} />
          <Route path="/campaign-reports/unit/:unitId/:unitCampaignId" element={<CampaignReportsPage />} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );
}

/** Renders the page under AuthedRoutes' pathless layout route — the page stays
 * mounted across /campaign-reports URL transitions — plus a navigation control
 * that drives a programmatic transition to `goto`. */
function renderPreservedMountPage(mocks: MockedResponse[], initialEntry: string, goto: string) {
  return render(
    <MockedProvider mocks={mocks}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <LocationProbe />
        <NavigateControl to={goto} testId="goto-target" />
        <Routes>
          <Route element={<CampaignReportsPage />}>
            <Route path="/campaign-reports" element={null} />
            <Route path="/campaign-reports/:mode" element={null} />
            <Route path="/campaign-reports/unit/:unitId/:unitCampaignId" element={null} />
          </Route>
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );
}

/** Opens a MUI select and clicks the option whose accessible name matches. */
async function pickOption(user: ReturnType<typeof userEvent.setup>, selectIndex: number, optionName: string | RegExp) {
  fireEvent.mouseDown(screen.getAllByRole('combobox')[selectIndex]);
  const option = await screen.findByRole('option', { name: optionName });
  await user.click(option);
}

beforeEach(() => {
  latestLocation = { pathname: '', search: '' };
  locationHistory = [];
});

describe('CampaignReportsPage — clean slash URLs', () => {
  test('the bare route resolves to Unit Reports and the auto-selected unit + campaign sync into a clean slash URL', async () => {
    renderPage([
      myUnitsMock([makeUnit()]),
      getUnitMock(UNIT_ID, makeUnit()),
      unitDatasetMock(UNIT_CAMPAIGN_DB_ID, makeUnitDataset()),
      orderLinesMock(UNIT_CAMPAIGN_DB_ID),
    ]);

    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();
    expect(screen.getByTestId('report-mode-tab-unit')).toHaveAttribute('aria-selected', 'true');

    // The selection lands in the slash route — bare campaign UUID segment, zero query strings.
    await waitFor(() =>
      expect(latestLocation).toEqual({ pathname: `/campaign-reports/unit/${UNIT_ID}/camp-1`, search: '' }),
    );
  });

  test('the /campaign-reports/scout route opens the scout tab (a hard refresh keeps the mode)', async () => {
    renderPage(scoutModeMocks(), '/campaign-reports/scout');

    expect(screen.getByTestId('report-mode-tab-scout')).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByTestId('report-mode-tab-unit')).toHaveAttribute('aria-selected', 'false');
    expect(await screen.findByTestId('scout-report-generated-at')).toBeInTheDocument();
    expect(latestLocation.search).toBe('');
  });

  test('tab switches navigate to the slash routes with replace and never a query string', async () => {
    const user = userEvent.setup();
    renderPage([
      myUnitsMock([makeUnit()]),
      getUnitMock(UNIT_ID, makeUnit()),
      unitDatasetMock(UNIT_CAMPAIGN_DB_ID, makeUnitDataset()),
      orderLinesMock(UNIT_CAMPAIGN_DB_ID),
      ...scoutModeMocks(),
    ]);

    await screen.findByTestId('report-generated-at');
    await user.click(screen.getByRole('tab', { name: 'My Scout Report' }));

    await waitFor(() => expect(latestLocation.pathname).toBe('/campaign-reports/scout'));
    expect(latestLocation.search).toBe('');
    expect(await screen.findByTestId('scout-report-generated-at')).toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: 'Unit Reports' }));

    // The unit mode remounts and re-syncs the selection; still zero query strings.
    await waitFor(() => expect(latestLocation.pathname.startsWith('/campaign-reports/unit')).toBe(true));
    expect(latestLocation.search).toBe('');
    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();
  });

  test('selecting a unit updates the URL to the clean slash route for the new unit', async () => {
    const user = userEvent.setup();
    const otherUnit = makeUnit({
      unitId: OTHER_UNIT_ID,
      unitType: 'Troop',
      unitNumber: 456,
      campaigns: [makeUnitCampaign({ unitId: OTHER_UNIT_ID, unitCampaignId: OTHER_UNIT_CAMPAIGN_DB_ID })],
    });
    renderPage([
      myUnitsMock([makeUnit(), otherUnit]),
      getUnitMock(UNIT_ID, makeUnit()),
      getUnitMock(OTHER_UNIT_ID, otherUnit),
      unitDatasetMock(UNIT_CAMPAIGN_DB_ID, makeUnitDataset()),
      unitDatasetMock(OTHER_UNIT_CAMPAIGN_DB_ID, makeUnitDataset({ unitCampaignId: OTHER_UNIT_CAMPAIGN_DB_ID })),
      orderLinesMock(UNIT_CAMPAIGN_DB_ID),
      orderLinesMock(OTHER_UNIT_CAMPAIGN_DB_ID),
    ]);

    await screen.findByTestId('report-generated-at');
    await pickOption(user, 0, /Troop 456/);

    await waitFor(() =>
      expect(latestLocation).toEqual({ pathname: `/campaign-reports/unit/${OTHER_UNIT_ID}/uc-2`, search: '' }),
    );
    expect(screen.getByRole('combobox', { name: /^unit$/i })).toHaveTextContent('Troop 456');
  });

  test('selecting a campaign updates the last URL segment to the bare campaign id', async () => {
    const user = userEvent.setup();
    const winterCampaign = makeUnitCampaign({
      unitCampaignId: WINTER_CAMPAIGN_DB_ID,
      campaignName: 'Winter Fundraiser',
      campaignYear: 2025,
    });
    const unit = makeUnit({ campaigns: [makeUnitCampaign(), winterCampaign] });
    renderPage([
      myUnitsMock([unit]),
      getUnitMock(UNIT_ID, unit),
      unitDatasetMock(UNIT_CAMPAIGN_DB_ID, makeUnitDataset()),
      unitDatasetMock(
        WINTER_CAMPAIGN_DB_ID,
        makeUnitDataset({ unitCampaignId: WINTER_CAMPAIGN_DB_ID, campaignName: 'Winter Fundraiser', campaignYear: 2025 }),
      ),
      orderLinesMock(UNIT_CAMPAIGN_DB_ID),
      orderLinesMock(WINTER_CAMPAIGN_DB_ID),
    ]);

    await screen.findByTestId('report-generated-at');
    await pickOption(user, 1, 'Winter Fundraiser 2025');

    await waitFor(() =>
      expect(latestLocation).toEqual({ pathname: `/campaign-reports/unit/${UNIT_ID}/camp-2`, search: '' }),
    );
  });

  test('pre-selects the URL campaign (not merely the first) and keeps the URL stable', async () => {
    // Summer is FIRST in the list: only the ensureUnitCampaignId re-composition
    // of the URL segment can select Winter, proving the reconstruction works.
    const otherUnit = makeUnit({
      unitId: OTHER_UNIT_ID,
      unitType: 'Troop',
      unitNumber: 456,
      campaigns: [
        makeUnitCampaign({ unitId: OTHER_UNIT_ID, unitCampaignId: SUMMER_CAMPAIGN_DB_ID, campaignName: 'Summer Fundraiser', campaignYear: 2026 }),
        makeUnitCampaign({ unitId: OTHER_UNIT_ID, unitCampaignId: WINTER_UNIT_CAMPAIGN_DB_ID, campaignName: 'Winter Fundraiser', campaignYear: 2025 }),
      ],
    });
    renderPage(
      [
        myUnitsMock([otherUnit]),
        getUnitMock(OTHER_UNIT_ID, otherUnit),
        unitDatasetMock(WINTER_UNIT_CAMPAIGN_DB_ID, makeUnitDataset({ unitCampaignId: WINTER_UNIT_CAMPAIGN_DB_ID, campaignName: 'Winter Fundraiser', campaignYear: 2025 })),
        orderLinesMock(WINTER_UNIT_CAMPAIGN_DB_ID),
      ],
      `/campaign-reports/unit/${OTHER_UNIT_ID}/winter-camp`,
    );

    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: /^unit$/i })).toHaveTextContent('Troop 456');
    expect(screen.getByRole('combobox', { name: /unit campaign/i })).toHaveTextContent('Winter Fundraiser 2025');
    // The selection round-trips through the URL without a second navigation.
    expect(latestLocation).toEqual({ pathname: `/campaign-reports/unit/${OTHER_UNIT_ID}/winter-camp`, search: '' });
  });

  test('tolerates an already-prefixed (percent-encoded #) legacy unitCampaignId segment', async () => {
    const otherUnit = makeUnit({
      unitId: OTHER_UNIT_ID,
      unitType: 'Troop',
      unitNumber: 456,
      campaigns: [
        makeUnitCampaign({ unitId: OTHER_UNIT_ID, unitCampaignId: SUMMER_CAMPAIGN_DB_ID, campaignName: 'Summer Fundraiser', campaignYear: 2026 }),
        makeUnitCampaign({ unitId: OTHER_UNIT_ID, unitCampaignId: WINTER_UNIT_CAMPAIGN_DB_ID, campaignName: 'Winter Fundraiser', campaignYear: 2025 }),
      ],
    });
    renderPage(
      [
        myUnitsMock([otherUnit]),
        getUnitMock(OTHER_UNIT_ID, otherUnit),
        unitDatasetMock(WINTER_UNIT_CAMPAIGN_DB_ID, makeUnitDataset({ unitCampaignId: WINTER_UNIT_CAMPAIGN_DB_ID, campaignName: 'Winter Fundraiser', campaignYear: 2025 })),
        orderLinesMock(WINTER_UNIT_CAMPAIGN_DB_ID),
      ],
      `/campaign-reports/unit/${OTHER_UNIT_ID}/UC%23${OTHER_UNIT_ID}%23winter-camp`,
    );

    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: /unit campaign/i })).toHaveTextContent('Winter Fundraiser 2025');
  });

  test('a route-param transition under the preserved mount re-targets the selection and is never overwritten', async () => {
    // The pathless layout route keeps the page mounted across the transition
    // (Browser Back/Forward or an in-app <Link>), so the selection must follow
    // the new :unitId/:unitCampaignId params — and the URL sync must NOT
    // clobber the new URL back to the stale selection while it converges.
    const otherUnit = makeUnit({
      unitId: OTHER_UNIT_ID,
      unitType: 'Troop',
      unitNumber: 456,
      campaigns: [
        makeUnitCampaign({ unitId: OTHER_UNIT_ID, unitCampaignId: OTHER_UNIT_CAMPAIGN_DB_ID, campaignName: 'Winter Fundraiser', campaignYear: 2025 }),
      ],
    });
    renderPreservedMountPage(
      [
        myUnitsMock([makeUnit(), otherUnit]),
        getUnitMock(UNIT_ID, makeUnit()),
        getUnitMock(OTHER_UNIT_ID, otherUnit),
        unitDatasetMock(UNIT_CAMPAIGN_DB_ID, makeUnitDataset()),
        unitDatasetMock(
          OTHER_UNIT_CAMPAIGN_DB_ID,
          makeUnitDataset({ unitCampaignId: OTHER_UNIT_CAMPAIGN_DB_ID, campaignName: 'Winter Fundraiser', campaignYear: 2025 }),
        ),
        orderLinesMock(UNIT_CAMPAIGN_DB_ID),
        orderLinesMock(OTHER_UNIT_CAMPAIGN_DB_ID),
      ],
      `/campaign-reports/unit/${UNIT_ID}/camp-1`,
      `/campaign-reports/unit/${OTHER_UNIT_ID}/uc-2`,
    );

    // The initial URL's selection is pre-selected and the URL stays stable.
    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: /^unit$/i })).toHaveTextContent('Troop 123');
    expect(latestLocation).toEqual({ pathname: `/campaign-reports/unit/${UNIT_ID}/camp-1`, search: '' });

    // Simulate Back/Forward (or an in-app <Link>) landing on the other unit.
    fireEvent.click(screen.getByTestId('goto-target'));

    // The selection follows the new route params (not the stale selection).
    await waitFor(() =>
      expect(screen.getByRole('combobox', { name: /^unit$/i })).toHaveTextContent('Troop 456'),
    );
    await waitFor(() =>
      expect(screen.getByRole('combobox', { name: /unit campaign/i })).toHaveTextContent('Winter Fundraiser 2025'),
    );
    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();

    // The committed URL is the new route — and no stale-selection navigation
    // ever landed after it.
    await waitFor(() =>
      expect(latestLocation).toEqual({ pathname: `/campaign-reports/unit/${OTHER_UNIT_ID}/uc-2`, search: '' }),
    );
    const firstTargetIndex = locationHistory.findIndex((loc) => loc.pathname === `/campaign-reports/unit/${OTHER_UNIT_ID}/uc-2`);
    expect(firstTargetIndex).toBeGreaterThan(-1);
    expect(locationHistory.slice(firstTargetIndex).some((loc) => loc.pathname.startsWith(`/campaign-reports/unit/${UNIT_ID}`))).toBe(
      false,
    );
  });

  test('dropdown selection publishes the URL with percent-encoded path segments', async () => {
    const user = userEvent.setup();
    // A campaign whose bare URL segment needs percent-encoding (a space): the
    // published slash route must carry the encoded segment, exactly like the
    // other campaign-detail pages.
    const spacedCampaignDbId = `UC#${UNIT_ID}#camp 2`;
    const spacedCampaign = makeUnitCampaign({ unitCampaignId: spacedCampaignDbId, campaignName: 'Spaced Fundraiser', campaignYear: 2025 });
    const unit = makeUnit({ campaigns: [makeUnitCampaign(), spacedCampaign] });
    renderPage([
      myUnitsMock([unit]),
      getUnitMock(UNIT_ID, unit),
      unitDatasetMock(UNIT_CAMPAIGN_DB_ID, makeUnitDataset()),
      unitDatasetMock(spacedCampaignDbId, makeUnitDataset({ unitCampaignId: spacedCampaignDbId, campaignName: 'Spaced Fundraiser', campaignYear: 2025 })),
      orderLinesMock(UNIT_CAMPAIGN_DB_ID),
      orderLinesMock(spacedCampaignDbId),
    ]);

    await screen.findByTestId('report-generated-at');
    await pickOption(user, 1, 'Spaced Fundraiser 2025');

    await waitFor(() =>
      expect(latestLocation).toEqual({ pathname: `/campaign-reports/unit/${UNIT_ID}/camp%202`, search: '' }),
    );
  });
});

describe('CampaignReportsPage — legacy query-string redirects', () => {
  test('?mode=scout silently redirects to /campaign-reports/scout (replace)', async () => {
    renderPage(scoutModeMocks(), '/campaign-reports?mode=scout');

    // The first commit renders only <Navigate>; the tab appears after the
    // redirect lands on /campaign-reports/scout.
    expect(await screen.findByTestId('report-mode-tab-scout')).toHaveAttribute('aria-selected', 'true');
    expect(await screen.findByTestId('scout-report-generated-at')).toBeInTheDocument();
    await waitFor(() => expect(latestLocation).toEqual({ pathname: '/campaign-reports/scout', search: '' }));
  });

  test('?unitId + ?unitCampaignId silently redirect to the full selection route (replace)', async () => {
    renderPage(
      [
        myUnitsMock([makeUnit()]),
        getUnitMock(UNIT_ID, makeUnit()),
        unitDatasetMock(UNIT_CAMPAIGN_DB_ID, makeUnitDataset()),
        orderLinesMock(UNIT_CAMPAIGN_DB_ID),
      ],
      `/campaign-reports?unitId=${UNIT_ID}&unitCampaignId=UC%23${UNIT_ID}%23camp-1`,
    );

    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: /^unit$/i })).toHaveTextContent('Troop 123');
    expect(screen.getByRole('combobox', { name: /unit campaign/i })).toHaveTextContent('Fall Fundraiser 2025');
    // The composite ?unitCampaignId rides the route as the bare UUID segment.
    await waitFor(() =>
      expect(latestLocation).toEqual({ pathname: `/campaign-reports/unit/${UNIT_ID}/camp-1`, search: '' }),
    );
  });

  test('?mode=unit silently redirects to /campaign-reports/unit and re-syncs the selection (replace)', async () => {
    renderPage(
      [
        myUnitsMock([makeUnit()]),
        getUnitMock(UNIT_ID, makeUnit()),
        unitDatasetMock(UNIT_CAMPAIGN_DB_ID, makeUnitDataset()),
        orderLinesMock(UNIT_CAMPAIGN_DB_ID),
      ],
      '/campaign-reports?mode=unit',
    );

    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();
    // The redirect lands on /campaign-reports/unit first, then the selection
    // sync publishes the full slash route (zero query strings throughout).
    expect(locationHistory.some((loc) => loc.pathname === '/campaign-reports/unit')).toBe(true);
    await waitFor(() =>
      expect(latestLocation).toEqual({ pathname: `/campaign-reports/unit/${UNIT_ID}/camp-1`, search: '' }),
    );
  });
});