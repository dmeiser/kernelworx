/**
 * CampaignReportsPage behavior tests (Slice 6A reporting suite).
 *
 * Covers both report modes behind the top tabs:
 *
 * - Unit Reports: selector loading / error / empty states, the multi-page
 *   UNIT_CAMPAIGN_ORDER_LINES walk (proving a failed page fails loudly with a
 *   Retry instead of silently truncating), the clean slash-route
 *   /campaign-reports/unit/:unitId/:unitCampaignId pre-selection (the bare
 *   campaign UUID segment re-composes into the composite database id),
 *   Refresh refetching the snapshot and re-walking the order lines, and
 *   CSV/XLSX formula-injection sanitization ('=SUM(A1)', '+123', the
 *   fullwidth '＝1+1').
 * - My Scout Report (the /campaign-reports/scout route): tab switching, selector states, the
 *   participant-safe happy path (approved credits, zero finalization IDs),
 *   error + Retry, and Refresh.
 *
 * The legacy GET_UNIT_REPORT / UnitReport / dollar-Float code is gone; every
 * money surface here is integer cents rendered through formatCents by the
 * report panels.
 */
import '@testing-library/jest-dom';
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { GraphQLError, print } from 'graphql';

vi.mock('xlsx', async (importOriginal) => {
  const mod = await importOriginal<typeof import('xlsx')>();
  return {
    ...mod,
    writeFile: vi.fn(),
  };
});

/** Flipped by the non-Error walk-failure test only; every other test uses the real loader. */
const walkControl = vi.hoisted(() => ({ rejectWithNonError: false }));

// The page normalizes ANY thrown value from the order-line walk into an Error;
// only a non-Error rejection exercises that arm, so the loader is mockable here.
vi.mock('../src/lib/reports', async (importOriginal) => {
  const mod = await importOriginal<typeof import('../src/lib/reports')>();
  return {
    ...mod,
    loadAllUnitOrderLines: (...args: Parameters<typeof mod.loadAllUnitOrderLines>) =>
      walkControl.rejectWithNonError ? Promise.reject('plain string failure') : mod.loadAllUnitOrderLines(...args),
  };
});

import * as XLSX from 'xlsx';
import { CampaignReportsPage } from '../src/pages/CampaignReportsPage';
import { MY_UNITS, GET_UNIT } from '../src/lib/unitGraphql';
import { LIST_MY_PROFILES, LIST_MY_SHARES, LIST_CAMPAIGNS_BY_PROFILE } from '../src/lib/graphql';
import {
  UNIT_CAMPAIGN_DATASET,
  UNIT_CAMPAIGN_ORDER_LINES,
  SCOUT_CAMPAIGN_DATASET,
  LIST_SCOUT_REPORT_ORDERS,
} from '../src/lib/reportingGraphql';

// The xlsx mock above replaces writeFile; every XLSX export ends here.
const writeFileMock = vi.mocked(XLSX.writeFile);

const UNIT_ID = 'unit-1';
const OTHER_UNIT_ID = 'unit-2';
const UNIT_CAMPAIGN_ID = 'uc-1';
const OTHER_UNIT_CAMPAIGN_ID = 'uc-2';
const PROFILE_ID = 'profile-1';
const SCOUT_CAMPAIGN_ID = 'camp-1';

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
  unitCampaignId: UNIT_CAMPAIGN_ID,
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
  unitCampaignId: UNIT_CAMPAIGN_ID,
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
  unitCampaignId: UNIT_CAMPAIGN_ID,
  unitCampaignName: 'Fall Fundraiser',
  custodyScopes: [
    {
      __typename: 'ParticipantCustodyBalance',
      productId: 'prod-1',
      productName: 'Caramel Corn',
      withScoutQty: 3,
      version: 1,
      updatedAt: '2026-01-01T00:00:00Z',
    },
  ],
  opportunities: [],
  commitments: [
    {
      __typename: 'ParticipantCommitment',
      showAndSellId: 'ss-1',
      slotId: 'slot-1',
      slotLabel: 'Saturday Morning',
      locationName: 'Springfield Community Center',
      address: '123 Main St',
      unitDisplayName: 'Springfield Troop 123',
      unitTimezone: 'America/Chicago',
      startAt: '2026-03-07T09:00:00Z',
      endAt: '2026-03-07T12:00:00Z',
      actualMinutes: 120,
      status: 'ACTIVE',
    },
  ],
  approvedCredits: [
    {
      __typename: 'ParticipantApprovedCredit',
      showAndSellId: 'ss-1',
      locationName: 'Springfield Community Center',
      startAt: '2026-03-07T09:00:00Z',
      endAt: '2026-03-07T12:00:00Z',
      amountCents: 1200,
      actualMinutes: 120,
    },
  ],
  approvedCreditTotalCents: 1200,
  pendingAllocations: [],
  snapshotAt: '2026-03-01T09:00:00Z',
  ...overrides,
});

/** One of the scout's own orders; overrides replace individual fields. */
const makeScoutOrder = (overrides: Overrides = {}): Overrides => ({
  __typename: 'Order',
  orderId: 'order-1',
  profileId: PROFILE_ID,
  campaignId: SCOUT_CAMPAIGN_ID,
  customerName: 'John Doe',
  customerPhone: '5550100123',
  orderDate: '2026-02-01T00:00:00Z',
  paymentMethod: 'Cash',
  status: 'NEW',
  totalAmountCents: 1800,
  lineItems: [
    {
      __typename: 'LineItem',
      productId: 'prod-1',
      productName: 'Caramel Corn',
      quantity: 3,
      pricePerUnitCents: 600,
      subtotalCents: 1800,
      fulfilledQuantity: 3,
    },
  ],
  ...overrides,
});

/** Every mock stays reusable: loading states, retries, and Refresh all refetch. */
const REUSABLE = 8;

/** MY_UNITS returns the caller's units. */
const myUnitsMock = (units: Overrides[]): MockedResponse => ({
  request: { query: MY_UNITS },
  maxUsageCount: REUSABLE,
  result: () => ({ data: { __typename: 'Query', myUnits: units } }),
});

/** GET_UNIT returns one unit (or null) for the selected unit id. */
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

/** One page of UNIT_CAMPAIGN_ORDER_LINES for the selected campaign and token. */
const orderLinesMock = (
  unitCampaignId: string,
  nextToken: string | null,
  items: Overrides[],
  responseNextToken?: string | null,
): MockedResponse => ({
  request: { query: UNIT_CAMPAIGN_ORDER_LINES, variables: { unitCampaignId, nextToken } },
  maxUsageCount: REUSABLE,
  result: () => ({
    data: { __typename: 'Query', unitCampaignOrderLines: { items, nextToken: responseNextToken } },
  }),
});

/** A page whose response carries no connection at all: the walk must fail loudly. */
const orderLinesNoDataMock = (unitCampaignId: string, nextToken: string | null): MockedResponse => ({
  request: { query: UNIT_CAMPAIGN_ORDER_LINES, variables: { unitCampaignId, nextToken } },
  maxUsageCount: REUSABLE,
  result: { data: {} },
});

/** LIST_MY_PROFILES returns one page of the caller's profiles. */
const profilesMock = (
  profiles: Overrides[],
  nextToken: string | undefined = undefined,
  responseNextToken: string | null = null,
): MockedResponse => ({
  request: nextToken === undefined ? { query: LIST_MY_PROFILES } : { query: LIST_MY_PROFILES, variables: { nextToken } },
  maxUsageCount: REUSABLE,
  result: () => ({ data: { __typename: 'Query', listMyProfiles: { profiles, nextToken: responseNextToken } } }),
});

/** LIST_MY_SHARES returns profiles shared with the caller. */
const sharesMock = (shares: Overrides[] = []): MockedResponse => ({
  request: { query: LIST_MY_SHARES },
  maxUsageCount: REUSABLE,
  result: () => ({ data: { __typename: 'Query', listMyShares: shares } }),
});

/** LIST_CAMPAIGNS_BY_PROFILE returns one page of one profile's campaigns. */
const profileCampaignsMock = (
  profileId: string,
  campaigns: Overrides[],
  nextToken: string | undefined = undefined,
  responseNextToken: string | null = null,
): MockedResponse => ({
  request: {
    query: LIST_CAMPAIGNS_BY_PROFILE,
    variables: nextToken === undefined ? { profileId } : { profileId, nextToken },
  },
  maxUsageCount: REUSABLE,
  result: () => ({ data: { __typename: 'Query', listCampaignsByProfile: { campaigns, nextToken: responseNextToken } } }),
});

/** SCOUT_CAMPAIGN_DATASET returns the participant-safe dataset for one campaign. */
const scoutDatasetMock = (campaignId: string, dataset: Overrides): MockedResponse => ({
  request: { query: SCOUT_CAMPAIGN_DATASET, variables: { campaignId } },
  maxUsageCount: REUSABLE,
  result: () => ({ data: { __typename: 'Query', scoutCampaignDataset: dataset } }),
});

/** LIST_SCOUT_REPORT_ORDERS returns one page of the scout's own orders for one campaign. */
const scoutOrdersMock = (
  campaignId: string,
  orders: Overrides[],
  nextToken: string | null = null,
  responseNextToken: string | null = null,
): MockedResponse => ({
  request: { query: LIST_SCOUT_REPORT_ORDERS, variables: { campaignId, nextToken } },
  maxUsageCount: REUSABLE,
  result: () => ({ data: { __typename: 'Query', listOrdersByCampaign: { orders, nextToken: responseNextToken } } }),
});

/** A mock that never resolves: the query stays in its loading state (MockLink's delay: Infinity). */
const pendingMock = (request: MockedResponse['request']): MockedResponse => ({ request, delay: Infinity });

/** The full unit-mode mock set: one unit, one campaign, snapshot, and one order-line page. */
const unitModeMocks = (datasetOverrides: Overrides = {}, orderItems: Overrides[] = [makeOrderLine()]): MockedResponse[] => [
  myUnitsMock([makeUnit({ campaigns: [makeUnitCampaign()] })]),
  getUnitMock(UNIT_ID, makeUnit({ campaigns: [makeUnitCampaign()] })),
  unitDatasetMock(UNIT_CAMPAIGN_ID, makeUnitDataset(datasetOverrides)),
  orderLinesMock(UNIT_CAMPAIGN_ID, null, orderItems),
];

/** The full scout-mode mock set: one profile, one campaign, dataset, and orders. */
const scoutModeMocks = (datasetOverrides: Overrides = {}, orders: Overrides[] = [makeScoutOrder()]): MockedResponse[] => [
  profilesMock([makeProfile()]),
  sharesMock([]),
  profileCampaignsMock(PROFILE_ID, [makeProfileCampaign()]),
  scoutDatasetMock(SCOUT_CAMPAIGN_ID, makeScoutDataset(datasetOverrides)),
  scoutOrdersMock(SCOUT_CAMPAIGN_ID, orders),
];

/** Renders the page at the given location over the given mocks (the three slash routes). */
function renderPage(mocks: MockedResponse[], initialEntry = '/campaign-reports') {
  return render(
    <MockedProvider mocks={mocks}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route path="/campaign-reports" element={<CampaignReportsPage />} />
          <Route path="/campaign-reports/:mode" element={<CampaignReportsPage />} />
          <Route path="/campaign-reports/unit/:unitId/:unitCampaignId" element={<CampaignReportsPage />} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );
}

/** Stubs the browser download flow and collects every Blob the exports create. */
function captureDownloads() {
  const blobs: Blob[] = [];
  const createObjectURL = vi.fn((blob: Blob) => {
    blobs.push(blob);
    return 'blob:mock-url';
  });
  // The object-URL methods are the only jsdom-missing pieces, so they ride as
  // statics on a subclass of the REAL URL constructor: the page's clean-URL
  // navigation still builds URLs through the global during these tests.
  const StubURL = class extends URL {};
  vi.stubGlobal('URL', Object.assign(StubURL, { createObjectURL, revokeObjectURL: vi.fn() }));
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  return blobs;
}

/** The rows of one workbook sheet as a plain array-of-arrays. */
function rowsFromWorkbook(workbook: XLSX.WorkBook, sheetName: string): unknown[][] {
  const sheet = workbook.Sheets[sheetName];
  if (!sheet) {
    throw new Error(`Sheet "${sheetName}" not found in workbook`);
  }
  return XLSX.utils.sheet_to_json(sheet, { header: 1, defval: '' }) as unknown[][];
}

/** Opens a MUI select and clicks the option whose accessible name matches. */
async function pickOption(user: ReturnType<typeof userEvent.setup>, selectIndex: number, optionName: string | RegExp) {
  fireEvent.mouseDown(screen.getAllByRole('combobox')[selectIndex]);
  const option = await screen.findByRole('option', { name: optionName });
  await user.click(option);
}

/** Every test starts with a clean slate: the xlsx write spy is reset per test. */
beforeEach(() => {
  writeFileMock.mockReset();
  writeFileMock.mockImplementation(() => undefined);
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

/** Reads a Blob's text the way jsdom allows (jsdom's Blob has no .text()). */
async function blobText(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(reader.error);
    reader.readAsText(blob);
  });
}

/** Splits CSV text into unquoted cell rows (every cell is quoted by escapeCsvCell). */
function parseCsvRows(csv: string): string[][] {
  return csv.split('\n').map((line) => line.split('","').map((cell) => cell.replace(/^"|"$/g, '')));
}

/** A formula-triggering credit summary: fullwidth '＝1+1' seller on another profile. */
const makeCreditSummary = (overrides: Overrides = {}): Overrides => ({
  __typename: 'ScoutCampaignCreditSummary',
  approvedAmountCents: 500,
  campaignId: 'campaign-2',
  entries: [],
  profileId: 'profile-2',
  sellerName: '＝1+1',
  unitCampaignId: UNIT_CAMPAIGN_ID,
  updatedAt: '2025-10-01T00:00:00Z',
  ...overrides,
});

/** The sanitization fixture set: formula-triggering seller, product, and credit names. */
const sanitizationMocks = (): MockedResponse[] => [
  myUnitsMock([makeUnit()]),
  getUnitMock(UNIT_ID, makeUnit()),
  unitDatasetMock(UNIT_CAMPAIGN_ID, makeUnitDataset({ creditSummaries: [makeCreditSummary()] })),
  orderLinesMock(UNIT_CAMPAIGN_ID, null, [makeOrderLine({ sellerName: '=SUM(A1)', productName: '+123' })]),
];

describe('CampaignReportsPage — Unit Reports mode', () => {
  test('renders the page header and shows the selector while the units list loads', async () => {
    renderPage([pendingMock({ query: MY_UNITS })]);

    expect(screen.getByRole('heading', { name: 'Campaign Reports' })).toBeInTheDocument();
    expect(screen.getByText('Generate and export unit and scout reports in your browser.')).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Unit Reports' })).toBeInTheDocument();
    expect(await screen.findByRole('progressbar')).toBeInTheDocument();
    expect(screen.queryByTestId('report-unit-select')).not.toBeInTheDocument();
  });

  test('shows the unit selector while the selected unit still loads', async () => {
    renderPage([myUnitsMock([makeUnit()]), pendingMock({ query: GET_UNIT, variables: { unitId: UNIT_ID } })]);

    expect(await screen.findByTestId('report-unit-select')).toBeInTheDocument();
    expect(screen.getByRole('progressbar')).toBeInTheDocument();
    expect(screen.queryByTestId('report-unit-campaign-select')).not.toBeInTheDocument();
  });

  test('fails loudly when the units query fails', async () => {
    renderPage([
      { request: { query: MY_UNITS }, error: new Error('Units service unavailable'), maxUsageCount: 1 } as MockedResponse,
    ]);

    expect(await screen.findByText(/Failed to load units: Units service unavailable/)).toBeInTheDocument();
  });

  test('shows the empty state when the caller has no units', async () => {
    renderPage([myUnitsMock([])]);

    expect(await screen.findByText('No units available')).toBeInTheDocument();
    expect(screen.getByText('Create or join a unit to view unit campaign reports.')).toBeInTheDocument();
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
  });

  test('shows the empty state when the selected unit has no campaigns', async () => {
    renderPage([
      myUnitsMock([makeUnit({ campaigns: [] })]),
      getUnitMock(UNIT_ID, makeUnit({ campaigns: [] })),
    ]);

    expect(await screen.findByText('No unit campaigns yet')).toBeInTheDocument();
    expect(screen.getByText('Create a unit campaign to view unit reports.')).toBeInTheDocument();
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
  });

  test('fails loudly when the selected unit fails to load', async () => {
    renderPage([
      myUnitsMock([makeUnit()]),
      {
        request: { query: GET_UNIT, variables: { unitId: UNIT_ID } },
        error: new Error('Unit not found'),
        maxUsageCount: 1,
      } as MockedResponse,
    ]);

    expect(await screen.findByText(/Failed to load unit campaigns: Unit not found/)).toBeInTheDocument();
  });

  test('pre-selects the unit and campaign from the slash-route path params', async () => {
    // The URL segment is the bare campaign UUID; ensureUnitCampaignId must
    // re-compose the composite database id (UC#<unitId>#<uuid>) or the
    // dataset/order-line queries below would find no mock for it.
    const winterCampaignDbId = `UC#${OTHER_UNIT_ID}#winter-camp`;
    const winterUnit = makeUnit({
      unitId: OTHER_UNIT_ID,
      unitType: 'Troop',
      unitNumber: 456,
      campaigns: [makeUnitCampaign({ unitId: OTHER_UNIT_ID, unitCampaignId: winterCampaignDbId, campaignName: 'Winter Fundraiser', campaignYear: 2025 })],
    });
    const user = userEvent.setup();
    renderPage(
      [
        myUnitsMock([winterUnit]),
        getUnitMock(OTHER_UNIT_ID, winterUnit),
        unitDatasetMock(winterCampaignDbId, makeUnitDataset({ unitCampaignId: winterCampaignDbId, campaignName: 'Winter Fundraiser', campaignYear: 2025 })),
        orderLinesMock(winterCampaignDbId, null, [makeOrderLine()]),
      ],
      `/campaign-reports/unit/${OTHER_UNIT_ID}/winter-camp`,
    );

    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: /^unit$/i })).toHaveTextContent('Troop 456');
    expect(screen.getByRole('combobox', { name: /unit campaign/i })).toHaveTextContent('Winter Fundraiser 2025');

    // Re-picking the preselected unit through its selector still works.
    await pickOption(user, 0, /Troop 456/);
    expect(screen.getByTestId('report-generated-at')).toBeInTheDocument();
  });

  test('switches units through the unit selector', async () => {
    const user = userEvent.setup();
    const secondUnit = makeUnit({
      unitId: OTHER_UNIT_ID,
      unitType: 'Troop',
      unitNumber: 456,
      campaigns: [
        makeUnitCampaign({
          unitId: OTHER_UNIT_ID,
          unitCampaignId: OTHER_UNIT_CAMPAIGN_ID,
          campaignName: 'Winter Fundraiser',
          campaignYear: 2025,
        }),
      ],
    });
    renderPage(
      [
        myUnitsMock([makeUnit(), secondUnit]),
        getUnitMock(UNIT_ID, makeUnit()),
        getUnitMock(OTHER_UNIT_ID, secondUnit),
        unitDatasetMock(UNIT_CAMPAIGN_ID, makeUnitDataset()),
        unitDatasetMock(
          OTHER_UNIT_CAMPAIGN_ID,
          makeUnitDataset({
            unitCampaignId: OTHER_UNIT_CAMPAIGN_ID,
            campaignName: 'Winter Fundraiser',
            campaignYear: 2025,
            snapshotAt: '2025-12-25T09:00:00Z',
          }),
        ),
        orderLinesMock(UNIT_CAMPAIGN_ID, null, [makeOrderLine()]),
        orderLinesMock(OTHER_UNIT_CAMPAIGN_ID, null, [makeOrderLine({ orderId: 'order-2', lineItemId: 'line-2' })]),
      ],
      // A :unitId segment that matches nothing falls back to the first unit.
      '/campaign-reports/unit/no-such-unit/no-such-campaign',
    );

    const firstGeneratedAt = await screen.findByTestId('report-generated-at');
    const firstText = firstGeneratedAt.textContent ?? '';
    expect(screen.getByRole('combobox', { name: /^unit$/i })).toHaveTextContent('Troop 123');

    await pickOption(user, 0, /Troop 456/);
    await waitFor(() => expect(screen.getByTestId('report-generated-at').textContent).not.toBe(firstText));
  });

  test('switches campaigns through the campaign selector', async () => {
    const user = userEvent.setup();
    const winterCampaign = makeUnitCampaign({
      unitCampaignId: OTHER_UNIT_CAMPAIGN_ID,
      campaignName: 'Winter Fundraiser',
      campaignYear: 2025,
    });
    renderPage([
      myUnitsMock([makeUnit({ campaigns: [makeUnitCampaign(), winterCampaign] })]),
      getUnitMock(UNIT_ID, makeUnit({ campaigns: [makeUnitCampaign(), winterCampaign] })),
      unitDatasetMock(UNIT_CAMPAIGN_ID, makeUnitDataset()),
      unitDatasetMock(
        OTHER_UNIT_CAMPAIGN_ID,
        makeUnitDataset({ unitCampaignId: OTHER_UNIT_CAMPAIGN_ID, campaignName: 'Winter Fundraiser', campaignYear: 2025, snapshotAt: '2025-12-25T09:00:00Z' }),
      ),
      orderLinesMock(UNIT_CAMPAIGN_ID, null, [makeOrderLine()]),
      orderLinesMock(OTHER_UNIT_CAMPAIGN_ID, null, [makeOrderLine({ orderId: 'order-2', lineItemId: 'line-2' })]),
    ]);

    const firstGeneratedAt = await screen.findByTestId('report-generated-at');
    const firstText = firstGeneratedAt.textContent ?? '';

    await pickOption(user, 1, 'Winter Fundraiser 2025');
    await waitFor(() => expect(screen.getByTestId('report-generated-at').textContent).not.toBe(firstText));
  });

  test('walks every order-line page and renders products from all pages', async () => {
    const user = userEvent.setup();
    renderPage([
      myUnitsMock([makeUnit()]),
      getUnitMock(UNIT_ID, makeUnit()),
      unitDatasetMock(UNIT_CAMPAIGN_ID, makeUnitDataset()),
      orderLinesMock(UNIT_CAMPAIGN_ID, null, [makeOrderLine({ sellerName: null })], 'page-2'),
      orderLinesMock(UNIT_CAMPAIGN_ID, 'page-2', [makeOrderLine({ lineItemId: 'line-2', productName: 'Popcorn', sellerName: 'Scout Alpha' })], null),
    ]);

    // The report area only renders once the whole walk finished.
    await screen.findByTestId('report-generated-at');
    await user.click(screen.getByRole('tab', { name: 'Seller Report' }));

    expect(await screen.findByText(/Caramel Corn/i)).toBeInTheDocument();
    expect(screen.getByText(/Popcorn/i)).toBeInTheDocument();
  });

  test('fails loudly with an alert and retry when a later order-line page fails', async () => {
    const user = userEvent.setup();
    renderPage([
      myUnitsMock([makeUnit()]),
      getUnitMock(UNIT_ID, makeUnit()),
      unitDatasetMock(UNIT_CAMPAIGN_ID, makeUnitDataset()),
      orderLinesMock(UNIT_CAMPAIGN_ID, null, [makeOrderLine()], 'page-2'),
      {
        request: { query: UNIT_CAMPAIGN_ORDER_LINES, variables: { unitCampaignId: UNIT_CAMPAIGN_ID, nextToken: 'page-2' } },
        error: new Error('Order line fetch failed'),
        maxUsageCount: 1,
      } as MockedResponse,
      orderLinesMock(UNIT_CAMPAIGN_ID, 'page-2', [makeOrderLine({ lineItemId: 'line-2', productName: 'Popcorn' })], null),
    ]);

    // The failed page surfaces as an error alert instead of a truncated report.
    expect(await screen.findByText('Order line fetch failed')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    expect(screen.queryByTestId('report-generated-at')).not.toBeInTheDocument();

    // Retry refetches the dataset and re-walks from the first page.
    await user.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();
  });

  test('fails loudly when an order-line page returns no data', async () => {
    renderPage([
      myUnitsMock([makeUnit()]),
      getUnitMock(UNIT_ID, makeUnit()),
      unitDatasetMock(UNIT_CAMPAIGN_ID, makeUnitDataset()),
      orderLinesNoDataMock(UNIT_CAMPAIGN_ID, null),
    ]);

    expect(await screen.findByText(/returned no data/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });

  test('normalizes a non-Error walk failure into the error alert', async () => {
    walkControl.rejectWithNonError = true;
    try {
      renderPage([
        myUnitsMock([makeUnit()]),
        getUnitMock(UNIT_ID, makeUnit()),
        unitDatasetMock(UNIT_CAMPAIGN_ID, makeUnitDataset()),
      ]);

      // The plain-string rejection becomes an Error carrying its string form.
      expect(await screen.findByText('plain string failure')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    } finally {
      walkControl.rejectWithNonError = false;
    }
  });

  test('shows an alert with retry when the campaign dataset fails, and retry recovers', async () => {
    const user = userEvent.setup();
    renderPage([
      myUnitsMock([makeUnit()]),
      getUnitMock(UNIT_ID, makeUnit()),
      {
        request: { query: UNIT_CAMPAIGN_DATASET, variables: { unitCampaignId: UNIT_CAMPAIGN_ID } },
        error: new Error('Dataset unavailable'),
        maxUsageCount: 1,
      } as MockedResponse,
      unitDatasetMock(UNIT_CAMPAIGN_ID, makeUnitDataset()),
      orderLinesMock(UNIT_CAMPAIGN_ID, null, [makeOrderLine()]),
    ]);

    expect(await screen.findByText('Dataset unavailable')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();
  });

  test('refresh refetches the snapshot and re-walks the order lines', async () => {
    const user = userEvent.setup();
    let snapshotCount = 0;
    let walkCount = 0;
    const datasetMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_DATASET, variables: { unitCampaignId: UNIT_CAMPAIGN_ID } },
      maxUsageCount: REUSABLE,
      result: () => {
        snapshotCount += 1;
        return {
          data: {
            __typename: 'Query',
            unitCampaignDataset: makeUnitDataset({
              snapshotAt: snapshotCount === 1 ? '2025-11-01T12:00:00Z' : '2025-11-02T08:00:00Z',
            }),
          },
        };
      },
    };
    const walkMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_ORDER_LINES, variables: { unitCampaignId: UNIT_CAMPAIGN_ID, nextToken: null } },
      maxUsageCount: REUSABLE,
      result: () => {
        walkCount += 1;
        return {
          data: {
            __typename: 'Query',
            unitCampaignOrderLines: {
              items: [makeOrderLine({ productName: walkCount === 1 ? 'Caramel Corn' : 'Popcorn Refreshed' })],
              nextToken: null,
            },
          },
        };
      },
    };
    renderPage([myUnitsMock([makeUnit()]), getUnitMock(UNIT_ID, makeUnit()), datasetMock, walkMock]);

    const firstGeneratedAt = await screen.findByTestId('report-generated-at');
    const firstText = firstGeneratedAt.textContent ?? '';

    await user.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(screen.getByTestId('report-generated-at').textContent).not.toBe(firstText));

    await user.click(screen.getByRole('tab', { name: 'Seller Report' }));
    expect(await screen.findByText(/Popcorn Refreshed/i)).toBeInTheDocument();
  });

  test('CSV exports neutralize formula-triggering seller, product, and credit names', async () => {
    const user = userEvent.setup();
    const blobs = captureDownloads();
    renderPage(sanitizationMocks());

    await screen.findByTestId('report-generated-at');
    await user.click(screen.getByRole('tab', { name: 'Seller Report' }));
    await user.click(screen.getByTestId('download-seller-csv'));
    await user.click(screen.getByTestId('download-order-details-csv'));

    expect(blobs).toHaveLength(2);
    const sellerRows = parseCsvRows(await blobText(blobs[0]));
    const detailRows = parseCsvRows(await blobText(blobs[1]));

    // The seller summary carries both formula-triggering seller names, apostrophe-prefixed.
    expect(sellerRows[1][0]).toBe(`'=SUM(A1)`);
    expect(sellerRows[2][0]).toBe("'＝1+1");
    // The order details carry the triggering seller and product names.
    expect(detailRows[1][1]).toBe(`'=SUM(A1)`);
    expect(detailRows[1][3]).toBe("'+123");
  });

  test('the XLSX export neutralizes formula-triggering cells', async () => {
    const user = userEvent.setup();
    renderPage(sanitizationMocks());

    await screen.findByTestId('report-generated-at');
    await user.click(screen.getByRole('tab', { name: 'Seller Report' }));
    await user.click(screen.getByTestId('download-seller-xlsx'));

    await waitFor(() => expect(writeFileMock).toHaveBeenCalledTimes(1));
    const workbook = writeFileMock.mock.calls[0][0] as XLSX.WorkBook;
    const summaryRows = rowsFromWorkbook(workbook, 'Seller Summary');
    const detailRows = rowsFromWorkbook(workbook, 'Order Details');

    expect(summaryRows[1][0]).toBe(`'=SUM(A1)`);
    expect(summaryRows[2][0]).toBe("'＝1+1");
    expect(detailRows[1][1]).toBe(`'=SUM(A1)`);
    expect(detailRows[1][3]).toBe("'+123");
  });

  test('aborts an in-flight order-line walk when the campaign changes, without surfacing an error', async () => {
    const user = userEvent.setup();
    const winterCampaign = makeUnitCampaign({
      unitCampaignId: OTHER_UNIT_CAMPAIGN_ID,
      campaignName: 'Winter Fundraiser',
      campaignYear: 2025,
    });
    // Page one resolves slowly, so the campaign switch aborts it in flight.
    // The delay is long enough that the switch always lands mid-walk, even
    // under full-suite load; the test then waits for the aborted continuation
    // to run so the swallowed-error branch is exercised deterministically.
    const slowPage1: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_ORDER_LINES, variables: { unitCampaignId: UNIT_CAMPAIGN_ID, nextToken: null } },
      maxUsageCount: REUSABLE,
      delay: 2000,
      result: () => ({
        data: { __typename: 'Query', unitCampaignOrderLines: { items: [makeOrderLine()], nextToken: 'page-2' } },
      }),
    };
    renderPage([
      myUnitsMock([makeUnit({ campaigns: [makeUnitCampaign(), winterCampaign] })]),
      getUnitMock(UNIT_ID, makeUnit({ campaigns: [makeUnitCampaign(), winterCampaign] })),
      unitDatasetMock(UNIT_CAMPAIGN_ID, makeUnitDataset()),
      unitDatasetMock(
        OTHER_UNIT_CAMPAIGN_ID,
        makeUnitDataset({ unitCampaignId: OTHER_UNIT_CAMPAIGN_ID, campaignName: 'Winter Fundraiser', campaignYear: 2025 }),
      ),
      slowPage1,
      orderLinesMock(OTHER_UNIT_CAMPAIGN_ID, null, [makeOrderLine({ orderId: 'order-2', lineItemId: 'line-2' })]),
    ]);

    // Wait until the campaign selector renders and the slow walk is in flight.
    await screen.findByTestId('report-unit-campaign-select');
    await new Promise((resolve) => setTimeout(resolve, 50));

    await pickOption(user, 1, 'Winter Fundraiser 2025');

    // The aborted walk's error is swallowed; the new campaign's report renders.
    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();

    // Let the slow page-one resolve after the abort so the loader's
    // AbortError reaches the walk's catch and gets swallowed there.
    await new Promise((resolve) => setTimeout(resolve, 2100));
    expect(screen.getByTestId('report-generated-at')).toBeInTheDocument();
  });

  test('distinguishes duplicate unit type/number pairs via displayName or city, state', async () => {
    const unitA = makeUnit({ unitId: 'unit-a', displayName: null, city: 'Springfield', state: 'IL' });
    const unitB = makeUnit({ unitId: 'unit-b', displayName: null, city: 'Austin', state: 'TX' });
    const unitC = makeUnit({ unitId: 'unit-c', displayName: 'Friendly Unit' });
    renderPage([
      myUnitsMock([unitA, unitB, unitC]),
      getUnitMock('unit-a', unitA),
      unitDatasetMock(UNIT_CAMPAIGN_ID, makeUnitDataset()),
      orderLinesMock(UNIT_CAMPAIGN_ID, null, [makeOrderLine()]),
    ]);

    await screen.findByTestId('report-generated-at');
    expect(screen.getByRole('combobox', { name: /^unit$/i })).toHaveTextContent('Troop 123 (Springfield, IL)');

    fireEvent.mouseDown(screen.getAllByRole('combobox')[0]);
    expect(await screen.findByRole('option', { name: 'Troop 123 (Springfield, IL)' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Troop 123 (Austin, TX)' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: /Friendly Unit/ })).toBeInTheDocument();
  });

  test('keeps UnitReportsPanel mounted on the active tab during and after Refresh', async () => {
    const user = userEvent.setup();
    renderPage(unitModeMocks());

    await screen.findByTestId('report-generated-at');
    await user.click(screen.getByRole('tab', { name: 'Inventory & Council Needs' }));
    expect(screen.getByTestId('unit-report-tab-inventory')).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByTestId('council-need-basis-chip')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Refresh' }));

    // Immediately after Refresh and once it settles: never bounced back to show-sell.
    expect(screen.getByTestId('unit-report-tab-inventory')).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByTestId('council-need-basis-chip')).toBeInTheDocument();
    expect(screen.getByTestId('unit-report-tab-show-sell')).toHaveAttribute('aria-selected', 'false');

    await user.click(screen.getByRole('tab', { name: 'Seller Report' }));
    await user.click(screen.getByRole('button', { name: 'Refresh' }));
    expect(screen.getByTestId('unit-report-tab-seller')).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('table', { name: 'Seller summaries' })).toBeInTheDocument();
  });

  test('fails loudly when an order-line page resolves with GraphQL errors instead of partial data', async () => {
    renderPage([
      myUnitsMock([makeUnit()]),
      getUnitMock(UNIT_ID, makeUnit()),
      unitDatasetMock(UNIT_CAMPAIGN_ID, makeUnitDataset()),
      {
        request: { query: UNIT_CAMPAIGN_ORDER_LINES, variables: { unitCampaignId: UNIT_CAMPAIGN_ID, nextToken: null } },
        maxUsageCount: REUSABLE,
        result: {
          data: { __typename: 'Query', unitCampaignOrderLines: { items: [makeOrderLine()], nextToken: null } },
          errors: [new GraphQLError('GraphQL page failure')],
        },
      },
    ]);

    expect(await screen.findByText(/GraphQL page failure/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    expect(screen.queryByTestId('report-generated-at')).not.toBeInTheDocument();
  });
});

describe('CampaignReportsPage — My Scout Report mode', () => {
  const scoutHappyOrders = (): Overrides[] => [
    makeScoutOrder(),
    makeScoutOrder({
      orderId: 'order-2',
      totalAmountCents: 600,
      // Exercises the status ?? undefined and fulfilledQuantity ?? 0 arms.
      status: undefined,
      lineItems: [
        {
          __typename: 'LineItem',
          productId: 'prod-2',
          productName: 'Butter Corn',
          quantity: 2,
          pricePerUnitCents: 300,
          subtotalCents: 600,
        },
      ],
    }),
  ];

  test('opens the scout tab from the /campaign-reports/scout route and renders the participant-safe report', async () => {
    renderPage(scoutModeMocks(), '/campaign-reports/scout');

    expect(screen.getByTestId('report-mode-tab-scout')).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByTestId('report-mode-tab-unit')).toHaveAttribute('aria-selected', 'false');

    expect(await screen.findByTestId('report-profile-select')).toBeInTheDocument();
    expect(await screen.findByTestId('scout-report-generated-at')).toBeInTheDocument();
  });

  test('switches between the two report modes through the tabs', async () => {
    const user = userEvent.setup();
    renderPage([...unitModeMocks(), ...scoutModeMocks()]);

    await screen.findByTestId('report-generated-at');
    await user.click(screen.getByRole('tab', { name: 'My Scout Report' }));

    expect(await screen.findByTestId('scout-report-generated-at')).toBeInTheDocument();
    expect(screen.getByTestId('report-profile-select')).toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: 'Unit Reports' }));
    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();
    expect(screen.getByTestId('report-unit-select')).toBeInTheDocument();
  });

  test('switches profiles and campaigns through the scout selectors', async () => {
    const user = userEvent.setup();
    const secondProfile = makeProfile({ profileId: 'profile-2', sellerName: 'Scout Beta' });
    const summerCampaign = makeProfileCampaign({
      campaignId: 'camp-2',
      profileId: 'profile-2',
      campaignName: 'Summer Fundraiser',
      campaignYear: 2026,
    });
    const fallCampaign = makeProfileCampaign({
      campaignId: 'camp-3',
      profileId: 'profile-2',
      campaignName: 'Fall Fundraiser',
      campaignYear: 2026,
    });
    renderPage(
      [
        profilesMock([makeProfile(), secondProfile]),
        sharesMock([]),
        profileCampaignsMock(PROFILE_ID, [makeProfileCampaign()]),
        profileCampaignsMock('profile-2', [summerCampaign, fallCampaign]),
        scoutDatasetMock(SCOUT_CAMPAIGN_ID, makeScoutDataset()),
        scoutDatasetMock(
          'camp-2',
          makeScoutDataset({
            profileId: 'profile-2',
            sellerName: 'Scout Beta',
            campaignId: 'camp-2',
            campaignName: 'Summer Fundraiser',
            campaignYear: 2026,
            snapshotAt: '2026-04-01T09:00:00Z',
          }),
        ),
        scoutDatasetMock(
          'camp-3',
          makeScoutDataset({
            profileId: 'profile-2',
            sellerName: 'Scout Beta',
            campaignId: 'camp-3',
            campaignName: 'Fall Fundraiser',
            campaignYear: 2026,
            snapshotAt: '2026-05-01T09:00:00Z',
          }),
        ),
        scoutOrdersMock(SCOUT_CAMPAIGN_ID, [makeScoutOrder()]),
        scoutOrdersMock('camp-2', [makeScoutOrder({ orderId: 'order-2', profileId: 'profile-2', campaignId: 'camp-2' })]),
        scoutOrdersMock('camp-3', [makeScoutOrder({ orderId: 'order-3', profileId: 'profile-2', campaignId: 'camp-3' })]),
      ],
      '/campaign-reports/scout',
    );

    const firstGeneratedAt = await screen.findByTestId('scout-report-generated-at');
    const firstText = firstGeneratedAt.textContent ?? '';

    // Switching the profile loads its campaigns and auto-selects the first.
    await pickOption(user, 0, 'Scout Beta');
    await waitFor(() => expect(screen.getByTestId('scout-report-generated-at').textContent).not.toBe(firstText));
    const secondText = screen.getByTestId('scout-report-generated-at').textContent ?? '';

    // Switching the campaign within the profile re-renders its report.
    await pickOption(user, 1, 'Fall Fundraiser 2026');
    await waitFor(() => expect(screen.getByTestId('scout-report-generated-at').textContent).not.toBe(secondText));
  });

  test('shows the loading state while the seller profiles load', async () => {
    renderPage(
      [pendingMock({ query: LIST_MY_PROFILES }), pendingMock({ query: LIST_MY_SHARES })],
      '/campaign-reports/scout',
    );

    expect(await screen.findByRole('progressbar')).toBeInTheDocument();
    expect(screen.queryByTestId('report-profile-select')).not.toBeInTheDocument();
  });

  test('fails loudly when the seller profiles query fails', async () => {
    renderPage([
      {
        request: { query: LIST_MY_PROFILES },
        error: new Error('Profiles service unavailable'),
        maxUsageCount: 1,
      } as MockedResponse,
      sharesMock([]),
    ], '/campaign-reports/scout');

    expect(await screen.findByText(/Failed to load seller profiles: Profiles service unavailable/)).toBeInTheDocument();
  });

  test('shows the empty state when the caller has no seller profiles', async () => {
    renderPage([profilesMock([]), sharesMock([])], '/campaign-reports/scout');

    expect(await screen.findByText('No seller profiles yet')).toBeInTheDocument();
    expect(screen.getByText('Create a seller profile to view the scout campaign report.')).toBeInTheDocument();
  });

  test('shows the empty state when the selected profile has no campaigns', async () => {
    renderPage([profilesMock([makeProfile()]), sharesMock([]), profileCampaignsMock(PROFILE_ID, [])], '/campaign-reports/scout');

    expect(await screen.findByText('No campaigns yet')).toBeInTheDocument();
    expect(screen.getByText('Create a campaign on this profile to view the scout report.')).toBeInTheDocument();
  });

  test('fails loudly when the profile campaigns query fails', async () => {
    renderPage([
      profilesMock([makeProfile()]),
      sharesMock([]),
      {
        request: { query: LIST_CAMPAIGNS_BY_PROFILE, variables: { profileId: PROFILE_ID } },
        error: new Error('Campaigns service unavailable'),
        maxUsageCount: 1,
      } as MockedResponse,
    ], '/campaign-reports/scout');

    expect(await screen.findByText(/Failed to load campaigns: Campaigns service unavailable/)).toBeInTheDocument();
  });

  test('shows an alert with retry when the scout dataset fails, and retry recovers without a unit timezone', async () => {
    const user = userEvent.setup();
    renderPage([
      profilesMock([makeProfile()]),
      sharesMock([]),
      profileCampaignsMock(PROFILE_ID, [makeProfileCampaign()]),
      {
        request: { query: SCOUT_CAMPAIGN_DATASET, variables: { campaignId: SCOUT_CAMPAIGN_ID } },
        error: new Error('Scout dataset unavailable'),
        maxUsageCount: 1,
      } as MockedResponse,
      // The retry snapshot carries no unitTimezone: the stamp falls back to UTC.
      scoutDatasetMock(SCOUT_CAMPAIGN_ID, makeScoutDataset({ unitTimezone: undefined })),
      scoutOrdersMock(SCOUT_CAMPAIGN_ID, [makeScoutOrder()]),
    ], '/campaign-reports/scout');

    expect(await screen.findByText('Scout dataset unavailable')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByTestId('scout-report-generated-at')).toBeInTheDocument();
  });

  test('shows an alert with retry when the orders query fails, and retry recovers', async () => {
    const user = userEvent.setup();
    renderPage([
      profilesMock([makeProfile()]),
      sharesMock([]),
      profileCampaignsMock(PROFILE_ID, [makeProfileCampaign()]),
      scoutDatasetMock(SCOUT_CAMPAIGN_ID, makeScoutDataset()),
      {
        request: { query: LIST_SCOUT_REPORT_ORDERS, variables: { campaignId: SCOUT_CAMPAIGN_ID, nextToken: null } },
        error: new Error('Orders service unavailable'),
        maxUsageCount: 1,
      } as MockedResponse,
      scoutOrdersMock(SCOUT_CAMPAIGN_ID, [makeScoutOrder()]),
    ], '/campaign-reports/scout');

    expect(await screen.findByText('Orders service unavailable')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByTestId('scout-report-generated-at')).toBeInTheDocument();
  });

  test('renders the participant-safe happy path with approved credits and no finalization data', async () => {
    renderPage(scoutModeMocks({}, scoutHappyOrders()), '/campaign-reports/scout');

    expect(await screen.findByTestId('scout-report-generated-at')).toBeInTheDocument();
    // 1800 + 600 cents of individual sales, 1200 cents of approved credits.
    expect(screen.getByText(/Individual Sales: \$24\.00/)).toBeInTheDocument();
    expect(screen.getByText(/Approved Show & Sell Credits: \$12\.00/)).toBeInTheDocument();
    expect(screen.getByText(/Combined Total: \$36\.00/)).toBeInTheDocument();
    // The approved credit's event shows, and no finalization ID leaks anywhere.
    expect((await screen.findAllByText(/Springfield Community Center/i)).length).toBeGreaterThan(0);
    expect(screen.queryByText(/finalization/i)).not.toBeInTheDocument();
  });

  test('refresh refetches the scout dataset with a new snapshot timestamp', async () => {
    const user = userEvent.setup();
    let snapshotCount = 0;
    const datasetMock: MockedResponse = {
      request: { query: SCOUT_CAMPAIGN_DATASET, variables: { campaignId: SCOUT_CAMPAIGN_ID } },
      maxUsageCount: REUSABLE,
      result: () => {
        snapshotCount += 1;
        return {
          data: {
            __typename: 'Query',
            scoutCampaignDataset: makeScoutDataset({
              snapshotAt: snapshotCount === 1 ? '2026-03-01T09:00:00Z' : '2026-03-05T14:00:00Z',
            }),
          },
        };
      },
    };
    renderPage([
      profilesMock([makeProfile()]),
      sharesMock([]),
      profileCampaignsMock(PROFILE_ID, [makeProfileCampaign()]),
      datasetMock,
      scoutOrdersMock(SCOUT_CAMPAIGN_ID, [makeScoutOrder()]),
    ], '/campaign-reports/scout');

    const firstGeneratedAt = await screen.findByTestId('scout-report-generated-at');
    const firstText = firstGeneratedAt.textContent ?? '';

    await user.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(screen.getByTestId('scout-report-generated-at').textContent).not.toBe(firstText));
  });

  test('walks every nextToken page of LIST_SCOUT_REPORT_ORDERS for the scout totals', async () => {
    renderPage(
      [
        profilesMock([makeProfile()]),
        sharesMock([]),
        profileCampaignsMock(PROFILE_ID, [makeProfileCampaign()]),
        scoutDatasetMock(SCOUT_CAMPAIGN_ID, makeScoutDataset()),
        scoutOrdersMock(SCOUT_CAMPAIGN_ID, [makeScoutOrder()], null, 'scout-page-2'),
        scoutOrdersMock(SCOUT_CAMPAIGN_ID, [makeScoutOrder({ orderId: 'order-2', totalAmountCents: 600 })], 'scout-page-2', null),
      ],
      '/campaign-reports/scout',
    );

    expect(await screen.findByTestId('scout-report-generated-at')).toBeInTheDocument();
    await waitFor(() => {
      // 1800 + 600 cents from BOTH pages; plus 1200 cents approved credit = $36.00.
      expect(screen.getByText(/Individual Sales: \$24\.00/)).toBeInTheDocument();
    });
    expect(screen.getByText(/Combined Total: \$36\.00/)).toBeInTheDocument();
  });

  test('fails loudly with retry when a scout orders page resolves with GraphQL errors', async () => {
    renderPage(
      [
        profilesMock([makeProfile()]),
        sharesMock([]),
        profileCampaignsMock(PROFILE_ID, [makeProfileCampaign()]),
        scoutDatasetMock(SCOUT_CAMPAIGN_ID, makeScoutDataset()),
        {
          request: { query: LIST_SCOUT_REPORT_ORDERS, variables: { campaignId: SCOUT_CAMPAIGN_ID, nextToken: null } },
          maxUsageCount: REUSABLE,
          result: {
            data: { __typename: 'Query', listOrdersByCampaign: { orders: [makeScoutOrder()], nextToken: null } },
            errors: [new GraphQLError('Scout orders GraphQL failure')],
          },
        },
      ],
      '/campaign-reports/scout',
    );

    expect(await screen.findByText(/Scout orders GraphQL failure/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });

  test('merges paginated owned profiles and READ/WRITE shared profiles (owned wins on overlap)', async () => {
    const ownedOverlap = makeProfile({ profileId: PROFILE_ID, sellerName: 'Owned Alpha' });
    const ownedPage2 = makeProfile({ profileId: 'profile-2', sellerName: 'Owned Page 2' });
    const sharedRead = {
      __typename: 'SharedProfile',
      profileId: 'shared-read',
      ownerAccountId: 'acct-9',
      sellerName: 'Shared Read Scout',
      unitType: 'Pack',
      unitNumber: 1,
      createdAt: '2025-01-01T00:00:00Z',
      updatedAt: '2025-01-01T00:00:00Z',
      isOwner: false,
      permissions: ['READ'],
      latestCampaign: null,
    };
    const sharedWrite = { ...sharedRead, profileId: 'shared-write', sellerName: 'Shared Write Scout', permissions: ['WRITE'] };
    const sharedOverlap = { ...sharedRead, profileId: PROFILE_ID, sellerName: 'Duplicate Shared Alpha' };
    const sharedNoPerms = { ...sharedRead, profileId: 'shared-none', sellerName: 'No Perms Scout', permissions: [] };

    renderPage(
      [
        profilesMock([ownedOverlap], undefined, 'prof-page-2'),
        profilesMock([ownedPage2], 'prof-page-2', null),
        sharesMock([sharedOverlap, sharedRead, sharedWrite, sharedNoPerms]),
        profileCampaignsMock(PROFILE_ID, [makeProfileCampaign()]),
        scoutDatasetMock(SCOUT_CAMPAIGN_ID, makeScoutDataset()),
        scoutOrdersMock(SCOUT_CAMPAIGN_ID, [makeScoutOrder()]),
      ],
      '/campaign-reports/scout',
    );

    await screen.findByTestId('scout-report-generated-at');
    fireEvent.mouseDown(screen.getAllByRole('combobox')[0]);
    expect(await screen.findByRole('option', { name: 'Owned Alpha' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Owned Page 2' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Shared Read Scout' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Shared Write Scout' })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: 'Duplicate Shared Alpha' })).not.toBeInTheDocument();
    expect(screen.queryByRole('option', { name: 'No Perms Scout' })).not.toBeInTheDocument();
  });

  test('fails loudly when LIST_MY_SHARES errors on the scout tab', async () => {
    renderPage(
      [
        profilesMock([makeProfile()]),
        {
          request: { query: LIST_MY_SHARES },
          error: new Error('Shares unavailable'),
          maxUsageCount: 1,
        } as MockedResponse,
      ],
      '/campaign-reports/scout',
    );

    expect(await screen.findByText(/Failed to load seller profiles: Shares unavailable/)).toBeInTheDocument();
  });

  test('paginates LIST_CAMPAIGNS_BY_PROFILE across nextToken pages', async () => {
    const campaign2 = makeProfileCampaign({ campaignId: 'camp-2', campaignName: 'Winter Fundraiser', campaignYear: 2026 });
    renderPage(
      [
        profilesMock([makeProfile()]),
        sharesMock([]),
        profileCampaignsMock(PROFILE_ID, [makeProfileCampaign()], undefined, 'camp-page-2'),
        profileCampaignsMock(PROFILE_ID, [campaign2], 'camp-page-2', null),
        scoutDatasetMock(SCOUT_CAMPAIGN_ID, makeScoutDataset()),
        scoutOrdersMock(SCOUT_CAMPAIGN_ID, [makeScoutOrder()]),
      ],
      '/campaign-reports/scout',
    );

    await screen.findByTestId('scout-report-generated-at');
    fireEvent.mouseDown(screen.getAllByRole('combobox')[1]);
    expect(await screen.findByRole('option', { name: 'Spring Fundraiser 2026' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Winter Fundraiser 2026' })).toBeInTheDocument();
  });

  test('fails loudly on cyclic LIST_CAMPAIGNS_BY_PROFILE nextToken', async () => {
    renderPage(
      [
        profilesMock([makeProfile()]),
        sharesMock([]),
        profileCampaignsMock(PROFILE_ID, [makeProfileCampaign()], undefined, 'loop-tok'),
        profileCampaignsMock(PROFILE_ID, [], 'loop-tok', 'loop-tok'),
      ],
      '/campaign-reports/scout',
    );

    expect(await screen.findByText(/Cyclic campaign pagination: "loop-tok"/)).toBeInTheDocument();
  });

  test('LIST_SCOUT_REPORT_ORDERS selects ONLY report fields — zero buyer PII and zero fulfillments', () => {
    const queryText = print(LIST_SCOUT_REPORT_ORDERS);

    for (const field of [
      'orderId',
      'orderDate',
      'status',
      'totalAmountCents',
      'productId',
      'productName',
      'quantity',
      'fulfilledQuantity',
      'pricePerUnitCents',
      'subtotalCents',
      'nextToken',
    ]) {
      expect(queryText).toContain(field);
    }
    for (const forbidden of [
      'fulfillments',
      'actorAccountId',
      'customerName',
      'customerPhone',
      'customerAddress',
      'confirmedBy',
      'paymentMethod',
      'profileId',
      'notes',
    ]) {
      expect(queryText).not.toContain(forbidden);
    }
  });
});
