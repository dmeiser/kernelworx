/**
 * UnitReportsSection tests (reports reorg Lane R1-A).
 *
 * The section is the unit-scoped home of the reporting suite that used to
 * live on the retired CampaignReportsPage's unit mode. Covered here:
 *
 * - the muted empty state for a unit without campaigns;
 * - the default selection (selectLatestUnitCampaign: active campaigns beat
 *   newer inactive ones, then year, then createdAt);
 * - pre-selection from `selectedCampaignParam` — the bare campaign UUID
 *   (re-composed into the UC# composite by ensureUnitCampaignId), an
 *   already-composite segment, the just-in-case direct match against a
 *   bare-id campaign entry, and a stale param falling back to the latest;
 * - the dropdown pick invoking `onSelectCampaign` with the composite id, the
 *   unchanged-param-never-clobbers-a-pick rule, and Back/Forward route-param
 *   transitions winning the selection (the ref-tracked pattern the old page
 *   used);
 * - the multi-page UNIT_CAMPAIGN_ORDER_LINES walk (both pages reach the
 *   Seller Report) and its loud failures with Retry: a failed dataset, a
 *   failed later order-line page, a page with no data, GraphQL errors
 *   instead of partial data, and a non-Error rejection;
 * - Refresh running ONE atomic dataset+order-line cycle (the panel stays in
 *   the loading state mid-cycle — never a mixed pre/post-refresh pair — and
 *   the active report sub-tab is preserved across the swap), stamping a fresh
 *   generated-at time;
 * - the report panel waiting for both the snapshot and the order-line walk
 *   (never rendering against empty or another campaign's lines mid-walk),
 *   and a rejecting Refresh refetch caught cleanly (no unhandled rejection);
 * - an in-flight walk aborted by a campaign switch (no error surfaced);
 * - CSV/XLSX formula-injection sanitization ('=SUM(A1)', '+123', the
 *   fullwidth '＝1+1') — the security coverage carried over from the retired
 *   CampaignReportsPage.xlsx-sanitize.test.tsx.
 */
import '@testing-library/jest-dom';
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { GraphQLError } from 'graphql';

vi.mock('xlsx', async (importOriginal) => {
  const mod = await importOriginal<typeof import('xlsx')>();
  return {
    ...mod,
    writeFile: vi.fn(),
  };
});

/** Flipped by the non-Error walk-failure test only; every other test uses the real loader. */
const walkControl = vi.hoisted(() => ({ rejectWithNonError: false, resolveLate: false }));

// The section normalizes ANY thrown value from the order-line walk into an
// Error; only a non-Error rejection exercises that arm, so the loader is
// mockable here. `resolveLate` swaps in a slow-resolving promise so a walk
// landing AFTER its campaign changed (aborted controller) exercises the
// stale-resolution guard deterministically.
vi.mock('../../../src/lib/reports', async (importOriginal) => {
  const mod = await importOriginal<typeof import('../../../src/lib/reports')>();
  return {
    ...mod,
    loadAllUnitOrderLines: (...args: Parameters<typeof mod.loadAllUnitOrderLines>) => {
      if (walkControl.rejectWithNonError) {
        return Promise.reject('plain string failure');
      }
      if (walkControl.resolveLate) {
        return new Promise((resolve) => setTimeout(() => resolve([]), 100));
      }
      return mod.loadAllUnitOrderLines(...args);
    },
  };
});

import * as XLSX from 'xlsx';
import { UnitReportsSection } from '../../../src/components/units/UnitReportsSection';
import { UNIT_CAMPAIGN_DATASET, UNIT_CAMPAIGN_ORDER_LINES } from '../../../src/lib/reportingGraphql';
import type { GqlUnitFieldsFragment } from '../../../src/types';

// The xlsx mock above replaces writeFile; every XLSX export ends here.
const writeFileMock = vi.mocked(XLSX.writeFile);

const UNIT_ID = 'unit-1';
/** The composite database ids; the URL/param segments are the bare parts. */
const FALL_CAMPAIGN_DB_ID = `UC#${UNIT_ID}#camp-1`;
const WINTER_CAMPAIGN_DB_ID = `UC#${UNIT_ID}#camp-2`;

/** Loose fixture overrides: mock results are data, never type-checked shapes. */
type Overrides = Record<string, unknown>;

type UnitFixture = GqlUnitFieldsFragment;
type CampaignFixture = UnitFixture['campaigns'][number];

/** A unit campaign; overrides replace individual fields. */
const makeUnitCampaign = (overrides: Partial<CampaignFixture> = {}): CampaignFixture => ({
  __typename: 'UnitCampaign',
  unitCampaignId: FALL_CAMPAIGN_DB_ID,
  unitId: UNIT_ID,
  campaignName: 'Fall Fundraiser',
  campaignYear: 2025,
  catalogId: 'cat-1',
  catalogName: 'Fall Catalog',
  joinCode: 'JOIN1',
  isActive: true,
  version: 1,
  createdAt: '2025-09-01T00:00:00Z',
  updatedAt: '2025-09-01T00:00:00Z',
  memberships: [],
  ...overrides,
});

/** The unit's second campaign: same year, older createdAt (Fall wins the default pick). */
const makeWinterCampaign = (overrides: Partial<CampaignFixture> = {}): CampaignFixture =>
  makeUnitCampaign({
    unitCampaignId: WINTER_CAMPAIGN_DB_ID,
    campaignName: 'Winter Fundraiser',
    createdAt: '2025-08-01T00:00:00Z',
    ...overrides,
  });

/** A scout unit with the two default campaigns; overrides replace individual fields. */
const makeUnit = (overrides: Partial<UnitFixture> = {}): UnitFixture => ({
  __typename: 'Unit',
  unitId: UNIT_ID,
  unitType: 'Troop',
  unitNumber: 123,
  city: 'Springfield',
  state: 'IL',
  displayName: 'Springfield Troop 123',
  timezone: 'America/Chicago',
  splitDefault: 'EQUAL',
  councilNeedBasis: 'PHYSICAL_STOCK',
  adminCount: 2,
  activeInviteCount: 1,
  version: 3,
  createdAt: '2026-01-01T00:00:00.000Z',
  updatedAt: '2026-01-02T00:00:00.000Z',
  duplicateMetadataWarning: false,
  grants: [],
  invites: [],
  paymentMethods: [],
  campaigns: [makeUnitCampaign(), makeWinterCampaign()],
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
  unitCampaignId: FALL_CAMPAIGN_DB_ID,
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

/** A formula-triggering credit summary: fullwidth '＝1+1' seller on another profile. */
const makeCreditSummary = (overrides: Overrides = {}): Overrides => ({
  __typename: 'ScoutCampaignCreditSummary',
  approvedAmountCents: 500,
  campaignId: 'campaign-2',
  entries: [],
  profileId: 'profile-2',
  sellerName: '＝1+1',
  unitCampaignId: FALL_CAMPAIGN_DB_ID,
  updatedAt: '2025-10-01T00:00:00Z',
  ...overrides,
});

/** Every mock stays reusable: retries, Refresh, and campaign switches all refetch. */
const REUSABLE = 8;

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
  responseNextToken: string | null = null,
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

/** The default mock set: the Fall campaign (the default pick) with one order line. */
const defaultMocks = (orderItems: Overrides[] = [makeOrderLine()]): MockedResponse[] => [
  unitDatasetMock(FALL_CAMPAIGN_DB_ID, makeUnitDataset()),
  orderLinesMock(FALL_CAMPAIGN_DB_ID, null, orderItems),
];

/** The winter campaign's mock set (dataset + one order line page). */
const winterMocks = (): MockedResponse[] => [
  unitDatasetMock(
    WINTER_CAMPAIGN_DB_ID,
    makeUnitDataset({ unitCampaignId: WINTER_CAMPAIGN_DB_ID, campaignName: 'Winter Fundraiser' }),
  ),
  orderLinesMock(WINTER_CAMPAIGN_DB_ID, null, [makeOrderLine({ orderId: 'order-2', lineItemId: 'line-2' })]),
];

interface RenderOptions {
  unit?: UnitFixture;
  selectedCampaignParam?: string;
  onSelectCampaign?: (unitCampaignId: string) => void;
}

/** Renders the section over the given mocks (no router: the section is router-free). */
function renderSection(mocks: MockedResponse[], options: RenderOptions = {}) {
  const { unit = makeUnit(), selectedCampaignParam, onSelectCampaign } = options;
  return render(
    <MockedProvider mocks={mocks}>
      <UnitReportsSection unit={unit} selectedCampaignParam={selectedCampaignParam} onSelectCampaign={onSelectCampaign} />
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
  vi.stubGlobal('URL', Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() }));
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

/** Opens the campaign select and clicks the option whose accessible name matches. */
async function pickCampaignOption(user: ReturnType<typeof userEvent.setup>, optionName: string | RegExp) {
  fireEvent.mouseDown(screen.getByRole('combobox'));
  const option = await screen.findByRole('option', { name: optionName });
  await user.click(option);
}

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

/** The sanitization fixture set: formula-triggering seller, product, and credit names. */
const sanitizationMocks = (): MockedResponse[] => [
  unitDatasetMock(FALL_CAMPAIGN_DB_ID, makeUnitDataset({ creditSummaries: [makeCreditSummary()] })),
  orderLinesMock(FALL_CAMPAIGN_DB_ID, null, [makeOrderLine({ sellerName: '=SUM(A1)', productName: '+123' })]),
];

/** Every test starts with a clean slate: the xlsx write spy and the walk control reset. */
beforeEach(() => {
  writeFileMock.mockReset();
  writeFileMock.mockImplementation(() => undefined);
  walkControl.rejectWithNonError = false;
  walkControl.resolveLate = false;
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('UnitReportsSection', () => {
  test('renders the muted empty state when the unit has no campaigns', () => {
    renderSection([], { unit: makeUnit({ campaigns: [] }) });

    expect(
      screen.getByText('No campaigns yet for this unit. Create a campaign on the Campaigns tab to generate reports.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
    expect(screen.queryByTestId('unit-reports-campaign-select')).not.toBeInTheDocument();
  });

  test('defaults to the latest campaign: active beats a newer inactive one', async () => {
    // Only the active 2025 campaign carries mocks: any other pick fails loudly.
    const springInactive = makeUnitCampaign({
      unitCampaignId: `UC#${UNIT_ID}#camp-3`,
      campaignName: 'Spring Fundraiser',
      campaignYear: 2026,
      isActive: false,
      createdAt: '2026-01-01T00:00:00Z',
    });
    const summerOlder = makeUnitCampaign({
      unitCampaignId: `UC#${UNIT_ID}#camp-0`,
      campaignName: 'Summer Fundraiser',
      campaignYear: 2024,
      createdAt: '2024-06-01T00:00:00Z',
    });

    renderSection(defaultMocks(), {
      unit: makeUnit({ campaigns: [summerOlder, springInactive, makeUnitCampaign(), makeWinterCampaign()] }),
    });

    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: /^campaign$/i })).toHaveTextContent('Fall Fundraiser 2025');
  });

  test('pre-selects the bare-UUID campaign param and re-composes the composite database id', async () => {
    // Only Winter carries mocks: the composed UC#<unitId>#camp-2 id proves the
    // re-composition ran (a bare 'camp-2' query would find no mock).
    renderSection(winterMocks(), { selectedCampaignParam: 'camp-2' });

    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: /^campaign$/i })).toHaveTextContent('Winter Fundraiser 2025');
  });

  test('tolerates an already-composite UC# campaign param', async () => {
    renderSection(winterMocks(), { selectedCampaignParam: WINTER_CAMPAIGN_DB_ID });

    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: /^campaign$/i })).toHaveTextContent('Winter Fundraiser 2025');
  });

  test('matches a campaign entry whose id is the bare UUID (direct param fallback)', async () => {
    // The composed composite id matches nothing here; the just-in-case direct
    // raw-param match selects the bare-id entry.
    const bareEntry = makeUnitCampaign({ unitCampaignId: 'camp-2', campaignName: 'Winter Fundraiser' });
    renderSection(
      [
        unitDatasetMock('camp-2', makeUnitDataset({ unitCampaignId: 'camp-2', campaignName: 'Winter Fundraiser' })),
        orderLinesMock('camp-2', null, [makeOrderLine()]),
      ],
      { unit: makeUnit({ campaigns: [makeUnitCampaign(), bareEntry] }), selectedCampaignParam: 'camp-2' },
    );

    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: /^campaign$/i })).toHaveTextContent('Winter Fundraiser 2025');
  });

  test('a campaign param that matches nothing falls back to the latest campaign', async () => {
    renderSection(defaultMocks(), { selectedCampaignParam: 'no-such-campaign' });

    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: /^campaign$/i })).toHaveTextContent('Fall Fundraiser 2025');
  });

  test('picking a campaign from the dropdown updates the selection and notifies the page', async () => {
    const user = userEvent.setup();
    const onSelectCampaign = vi.fn();
    renderSection([...defaultMocks(), ...winterMocks()], { onSelectCampaign });

    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: /^campaign$/i })).toHaveTextContent('Fall Fundraiser 2025');

    await pickCampaignOption(user, 'Winter Fundraiser 2025');
    // The page receives the composite database id and republishes the bare-UUID URL.
    expect(onSelectCampaign).toHaveBeenCalledWith(WINTER_CAMPAIGN_DB_ID);
    await waitFor(() =>
      expect(screen.getByRole('combobox', { name: /^campaign$/i })).toHaveTextContent('Winter Fundraiser 2025'),
    );
    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();
  });

  test('an unchanged param never clobbers a dropdown pick; route-param transitions win', async () => {
    const user = userEvent.setup();
    const onSelectCampaign = vi.fn();
    const unit = makeUnit();
    const mocks = [...defaultMocks(), ...winterMocks()];
    const { rerender } = render(
      <MockedProvider mocks={mocks}>
        <UnitReportsSection unit={unit} selectedCampaignParam="camp-1" onSelectCampaign={onSelectCampaign} />
      </MockedProvider>,
    );

    // The param pre-selects Fall and the report renders.
    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: /^campaign$/i })).toHaveTextContent('Fall Fundraiser 2025');

    // A dropdown pick moves the selection to Winter; the URL has not changed
    // yet (the parent has not navigated) and must not clobber the pick.
    await pickCampaignOption(user, 'Winter Fundraiser 2025');
    expect(onSelectCampaign).toHaveBeenCalledWith(WINTER_CAMPAIGN_DB_ID);
    await waitFor(() =>
      expect(screen.getByRole('combobox', { name: /^campaign$/i })).toHaveTextContent('Winter Fundraiser 2025'),
    );

    // A re-render with the SAME param (the old URL a pick has not navigated
    // away from yet) and a refreshed unit object keep the pick.
    rerender(
      <MockedProvider mocks={mocks}>
        <UnitReportsSection unit={makeUnit()} selectedCampaignParam="camp-1" onSelectCampaign={onSelectCampaign} />
      </MockedProvider>,
    );
    expect(screen.getByRole('combobox', { name: /^campaign$/i })).toHaveTextContent('Winter Fundraiser 2025');

    // A Back/Forward transition landing on Winter's URL wins...
    rerender(
      <MockedProvider mocks={mocks}>
        <UnitReportsSection unit={unit} selectedCampaignParam="camp-2" onSelectCampaign={onSelectCampaign} />
      </MockedProvider>,
    );
    await waitFor(() =>
      expect(screen.getByRole('combobox', { name: /^campaign$/i })).toHaveTextContent('Winter Fundraiser 2025'),
    );

    // ...and Back to Fall's URL wins again.
    rerender(
      <MockedProvider mocks={mocks}>
        <UnitReportsSection unit={unit} selectedCampaignParam="camp-1" onSelectCampaign={onSelectCampaign} />
      </MockedProvider>,
    );
    await waitFor(() =>
      expect(screen.getByRole('combobox', { name: /^campaign$/i })).toHaveTextContent('Fall Fundraiser 2025'),
    );
  });

  test('a selected campaign that leaves the unit list falls back to the latest remaining', async () => {
    // One stable mocks array serves both renders (MockedProvider keeps its
    // cache while the unit prop changes under it).
    const mocks = [...defaultMocks(), ...winterMocks()];
    const { rerender } = render(
      <MockedProvider mocks={mocks}>
        <UnitReportsSection unit={makeUnit()} />
      </MockedProvider>,
    );
    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: /^campaign$/i })).toHaveTextContent('Fall Fundraiser 2025');

    // The refreshed unit no longer lists Fall: the selection falls back to the
    // deterministic latest pick (Winter) and its report loads.
    const winterOnly = makeUnit({ campaigns: [makeWinterCampaign()] });
    rerender(
      <MockedProvider mocks={mocks}>
        <UnitReportsSection unit={winterOnly} />
      </MockedProvider>,
    );
    await waitFor(() =>
      expect(screen.getByRole('combobox', { name: /^campaign$/i })).toHaveTextContent('Winter Fundraiser 2025'),
    );
    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();
  });

  test('holds the loading state until the dataset query resolves', async () => {
    // The order-line walk finishes first; the panel (and its stamp) wait for
    // the dataset instead of rendering against an undefined snapshot.
    renderSection([
      {
        request: { query: UNIT_CAMPAIGN_DATASET, variables: { unitCampaignId: FALL_CAMPAIGN_DB_ID } },
        delay: 100,
        result: () => ({ data: { __typename: 'Query', unitCampaignDataset: makeUnitDataset() } }),
      },
      orderLinesMock(FALL_CAMPAIGN_DB_ID, null, [makeOrderLine()]),
    ]);

    expect(screen.getByRole('progressbar')).toBeInTheDocument();
    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();
  });

  test('holds the panel until the order-line walk settles, even when the dataset resolved first', async () => {
    // The dataset mock resolves immediately while the order-line page is
    // delayed: the panel (and its generated-at stamp) must wait for the walk
    // instead of rendering against empty lines.
    const delayedWalk: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_ORDER_LINES, variables: { unitCampaignId: FALL_CAMPAIGN_DB_ID, nextToken: null } },
      maxUsageCount: REUSABLE,
      delay: 200,
      result: () => ({
        data: { __typename: 'Query', unitCampaignOrderLines: { items: [makeOrderLine()], nextToken: null } },
      }),
    };
    renderSection([unitDatasetMock(FALL_CAMPAIGN_DB_ID, makeUnitDataset()), delayedWalk]);

    await screen.findByTestId('unit-reports-campaign-select');
    // The dataset has resolved by now; the delayed walk (200ms) is still in
    // flight, so the panel must not have rendered yet.
    await new Promise((resolve) => setTimeout(resolve, 60));
    expect(screen.queryByTestId('report-generated-at')).not.toBeInTheDocument();
    expect(screen.getByRole('progressbar')).toBeInTheDocument();

    // Once the walk settles the panel renders with the walked lines.
    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();
  });

  test('walks every order-line page and renders products from all pages', async () => {
    const user = userEvent.setup();
    renderSection([
      unitDatasetMock(FALL_CAMPAIGN_DB_ID, makeUnitDataset()),
      orderLinesMock(FALL_CAMPAIGN_DB_ID, null, [makeOrderLine({ sellerName: null })], 'page-2'),
      orderLinesMock(
        FALL_CAMPAIGN_DB_ID,
        'page-2',
        [makeOrderLine({ lineItemId: 'line-2', productName: 'Popcorn', sellerName: 'Scout Alpha' })],
        null,
      ),
    ]);

    // The report tables fill in once the whole walk finished.
    await screen.findByTestId('report-generated-at');
    await user.click(screen.getByRole('tab', { name: 'Seller Report' }));

    expect(await screen.findByText(/Caramel Corn/i)).toBeInTheDocument();
    expect(screen.getByText(/Popcorn/i)).toBeInTheDocument();
  });

  test('fails loudly with an alert and Retry when the campaign dataset fails, and Retry recovers', async () => {
    const user = userEvent.setup();
    renderSection([
      {
        request: { query: UNIT_CAMPAIGN_DATASET, variables: { unitCampaignId: FALL_CAMPAIGN_DB_ID } },
        error: new Error('Dataset unavailable'),
        maxUsageCount: 1,
      } as MockedResponse,
      unitDatasetMock(FALL_CAMPAIGN_DB_ID, makeUnitDataset()),
      orderLinesMock(FALL_CAMPAIGN_DB_ID, null, [makeOrderLine()]),
    ]);

    expect(await screen.findByText('Dataset unavailable')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();
  });

  test('fails loudly with an alert and Retry when a later order-line page fails', async () => {
    const user = userEvent.setup();
    renderSection([
      unitDatasetMock(FALL_CAMPAIGN_DB_ID, makeUnitDataset()),
      orderLinesMock(FALL_CAMPAIGN_DB_ID, null, [makeOrderLine()], 'page-2'),
      {
        request: { query: UNIT_CAMPAIGN_ORDER_LINES, variables: { unitCampaignId: FALL_CAMPAIGN_DB_ID, nextToken: 'page-2' } },
        error: new Error('Order line fetch failed'),
        maxUsageCount: 1,
      } as MockedResponse,
      orderLinesMock(FALL_CAMPAIGN_DB_ID, 'page-2', [makeOrderLine({ lineItemId: 'line-2', productName: 'Popcorn' })], null),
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
    renderSection([unitDatasetMock(FALL_CAMPAIGN_DB_ID, makeUnitDataset()), orderLinesNoDataMock(FALL_CAMPAIGN_DB_ID, null)]);

    expect(await screen.findByText(/returned no data/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });

  test('fails loudly when the campaign dataset returns no data', async () => {
    renderSection([
      {
        request: { query: UNIT_CAMPAIGN_DATASET, variables: { unitCampaignId: FALL_CAMPAIGN_DB_ID } },
        result: { data: {} },
      },
      orderLinesMock(FALL_CAMPAIGN_DB_ID, null, [makeOrderLine()]),
    ]);

    expect(await screen.findByText(/dataset returned no data/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });

  test('fails loudly when an order-line page resolves with GraphQL errors instead of partial data', async () => {
    renderSection([
      unitDatasetMock(FALL_CAMPAIGN_DB_ID, makeUnitDataset()),
      {
        request: { query: UNIT_CAMPAIGN_ORDER_LINES, variables: { unitCampaignId: FALL_CAMPAIGN_DB_ID, nextToken: null } },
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

  test('normalizes a non-Error walk failure into the error alert', async () => {
    walkControl.rejectWithNonError = true;
    try {
      renderSection([unitDatasetMock(FALL_CAMPAIGN_DB_ID, makeUnitDataset())]);

      // The plain-string rejection becomes an Error carrying its string form.
      expect(await screen.findByText('plain string failure')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    } finally {
      walkControl.rejectWithNonError = false;
    }
  });

  test('swallows a walk resolution that lands after its campaign changed', async () => {
    // The mocked walk resolves 100ms after it starts; a param transition at
    // ~20ms aborts the in-flight Fall walk, so its late resolution must be
    // swallowed (no stale lines, no error) while Winter's own walk still
    // renders. The rerender (not a dropdown pick) keeps the timing
    // deterministic: no user-event latency to race the 100ms resolution.
    const unit = makeUnit();
    const mocks = [...defaultMocks(), ...winterMocks()];
    walkControl.resolveLate = true;
    try {
      const { rerender } = render(
        <MockedProvider mocks={mocks}>
          <UnitReportsSection unit={unit} selectedCampaignParam="camp-1" />
        </MockedProvider>,
      );
      await screen.findByTestId('unit-reports-campaign-select');
      await new Promise((resolve) => setTimeout(resolve, 20));

      // A Back/Forward transition to Winter aborts the in-flight Fall walk.
      rerender(
        <MockedProvider mocks={mocks}>
          <UnitReportsSection unit={unit} selectedCampaignParam="camp-2" />
        </MockedProvider>,
      );

      // Both late resolutions have landed by now: the report is up and the
      // aborted Fall resolution surfaced nothing.
      await new Promise((resolve) => setTimeout(resolve, 250));
      expect(screen.getByRole('combobox', { name: /^campaign$/i })).toHaveTextContent('Winter Fundraiser 2025');
      expect(screen.getByTestId('report-generated-at')).toBeInTheDocument();
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    } finally {
      walkControl.resolveLate = false;
    }
  });

  test('Refresh refetches the snapshot, re-walks the order lines, and keeps the active report tab', async () => {
    const user = userEvent.setup();
    let datasetCount = 0;
    let walkCount = 0;
    const datasetMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_DATASET, variables: { unitCampaignId: FALL_CAMPAIGN_DB_ID } },
      maxUsageCount: REUSABLE,
      result: () => {
        datasetCount += 1;
        return { data: { __typename: 'Query', unitCampaignDataset: makeUnitDataset() } };
      },
    };
    // The walk settles a beat after the dataset: the panel waits for the PAIR
    // (the loading state covers the window) instead of rendering a
    // half-refreshed snapshot.
    const walkMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_ORDER_LINES, variables: { unitCampaignId: FALL_CAMPAIGN_DB_ID, nextToken: null } },
      maxUsageCount: REUSABLE,
      delay: 150,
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
    renderSection([datasetMock, walkMock]);

    await screen.findByTestId('report-generated-at');
    await waitFor(() => expect(walkCount).toBe(1));
    expect(datasetCount).toBe(1);

    await user.click(screen.getByRole('tab', { name: 'Inventory & Council Needs' }));
    expect(screen.getByTestId('unit-report-tab-inventory')).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByTestId('council-need-basis-chip')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Refresh' }));
    // Mid-Refresh the atomic cycle replaces the panel with the loading state:
    // the re-fetched dataset never renders against the not-yet-re-walked lines.
    await waitFor(() => expect(screen.getByRole('progressbar')).toBeInTheDocument());
    expect(screen.queryByTestId('unit-report-tab-inventory')).not.toBeInTheDocument();

    // Once BOTH halves land, the panel returns on the preserved sub-tab —
    // never bounced back to show-sell.
    await waitFor(() =>
      expect(screen.getByTestId('unit-report-tab-inventory')).toHaveAttribute('aria-selected', 'true'),
    );
    expect(screen.getByTestId('council-need-basis-chip')).toBeInTheDocument();
    await waitFor(() => expect(datasetCount).toBe(2));
    await waitFor(() => expect(walkCount).toBe(2));

    // The re-walked lines reach the seller report.
    await user.click(screen.getByRole('tab', { name: 'Seller Report' }));
    expect(await screen.findByText(/Popcorn Refreshed/i)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(screen.getByTestId('unit-report-tab-seller')).toHaveAttribute('aria-selected', 'true'));
    expect(screen.getByRole('table', { name: 'Seller summaries' })).toBeInTheDocument();
  });

  test('a Refresh whose dataset lands before the re-walk never shows a mixed pre/post-refresh Seller Report', async () => {
    const user = userEvent.setup();
    // First cycle: an immediate pair. Refresh: the dataset refetch resolves at
    // once while the re-walked lines are delayed — the panel must stay in the
    // loading state for that whole window, never rendering the fresh dataset
    // against the stale lines (nor the stale panel against the fresh dataset).
    const initialWalk: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_ORDER_LINES, variables: { unitCampaignId: FALL_CAMPAIGN_DB_ID, nextToken: null } },
      maxUsageCount: 1,
      result: () => ({
        data: {
          __typename: 'Query',
          unitCampaignOrderLines: { items: [makeOrderLine({ productName: 'Caramel Corn' })], nextToken: null },
        },
      }),
    };
    const refreshWalk: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_ORDER_LINES, variables: { unitCampaignId: FALL_CAMPAIGN_DB_ID, nextToken: null } },
      maxUsageCount: 1,
      delay: 150,
      result: () => ({
        data: {
          __typename: 'Query',
          unitCampaignOrderLines: {
            items: [makeOrderLine({ productName: 'Popcorn Refreshed' })],
            nextToken: null,
          },
        },
      }),
    };
    renderSection([unitDatasetMock(FALL_CAMPAIGN_DB_ID, makeUnitDataset()), initialWalk, refreshWalk]);

    await screen.findByTestId('report-generated-at');
    await user.click(screen.getByRole('tab', { name: 'Seller Report' }));
    expect(await screen.findByText(/Caramel Corn/i)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Refresh' }));
    // The dataset has re-fetched by now; the delayed re-walk has not. The
    // panel stays in the loading state — no mixed pair, neither spelling.
    await waitFor(() => expect(screen.getByRole('progressbar')).toBeInTheDocument());
    expect(screen.queryByTestId('report-generated-at')).not.toBeInTheDocument();
    expect(screen.queryByText(/Caramel Corn/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Popcorn Refreshed/i)).not.toBeInTheDocument();

    // Both halves land: the panel restores on the preserved Seller Report
    // sub-tab, carrying ONLY the re-walked lines.
    expect(await screen.findByText(/Popcorn Refreshed/i)).toBeInTheDocument();
    expect(screen.getByTestId('unit-report-tab-seller')).toHaveAttribute('aria-selected', 'true');
    expect(screen.queryByText(/Caramel Corn/i)).not.toBeInTheDocument();
  });

  test('stamps a fresh generated-at time on every successful load', async () => {
    // Only the Date constructor is faked, so timers and userEvent stay real.
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-01-01T12:00:00Z'));
    const user = userEvent.setup();
    try {
      renderSection(defaultMocks());
      await waitFor(() => expect(screen.getByTestId('report-generated-at')).toHaveTextContent('Jan 1, 2026'));

      vi.setSystemTime(new Date('2026-06-01T12:00:00Z'));
      await user.click(screen.getByRole('button', { name: 'Refresh' }));
      await waitFor(() => expect(screen.getByTestId('report-generated-at')).toHaveTextContent('Jun 1, 2026'));
    } finally {
      vi.useRealTimers();
    }
  });

  test('a rejecting refetch on Refresh is caught cleanly (no unhandled rejection)', async () => {
    // Watchdog: a failed Refresh must not let the refetch rejection escape
    // the component (the explicit-counter pattern
    // ScoutManagementPage.invite-flow.test.tsx uses).
    const unhandledRejections: unknown[] = [];
    const onUnhandledRejection = (reason: unknown) => {
      unhandledRejections.push(reason);
    };
    process.on('unhandledRejection', onUnhandledRejection);
    try {
      const user = userEvent.setup();
      renderSection([
        {
          request: { query: UNIT_CAMPAIGN_DATASET, variables: { unitCampaignId: FALL_CAMPAIGN_DB_ID } },
          maxUsageCount: 1,
          result: () => ({ data: { __typename: 'Query', unitCampaignDataset: makeUnitDataset() } }),
        },
        orderLinesMock(FALL_CAMPAIGN_DB_ID, null, [makeOrderLine()]),
        {
          // The first dataset mock is exhausted, so the Refresh refetch lands
          // here and rejects.
          request: { query: UNIT_CAMPAIGN_DATASET, variables: { unitCampaignId: FALL_CAMPAIGN_DB_ID } },
          maxUsageCount: 1,
          error: new Error('Refresh unavailable'),
        } as MockedResponse,
      ]);

      await screen.findByTestId('report-generated-at');
      await user.click(screen.getByRole('button', { name: 'Refresh' }));

      // The failed refetch surfaces as the dataset error alert...
      expect(await screen.findByText('Refresh unavailable')).toBeInTheDocument();
      // ...and its rejection never escapes as an unhandled promise rejection.
      await new Promise((resolve) => setTimeout(resolve, 50));
      expect(unhandledRejections).toEqual([]);
    } finally {
      process.off('unhandledRejection', onUnhandledRejection);
    }
  });

  test('aborts an in-flight order-line walk when the campaign changes, without surfacing an error', async () => {
    const user = userEvent.setup();
    // Page one resolves slowly, so the campaign switch aborts it in flight.
    // The delay is long enough that the switch always lands mid-walk, even
    // under full-suite load; the test then waits for the aborted continuation
    // to run so the swallowed-error branch is exercised deterministically.
    const slowPage1: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_ORDER_LINES, variables: { unitCampaignId: FALL_CAMPAIGN_DB_ID, nextToken: null } },
      maxUsageCount: REUSABLE,
      delay: 2000,
      result: () => ({
        data: { __typename: 'Query', unitCampaignOrderLines: { items: [makeOrderLine()], nextToken: 'page-2' } },
      }),
    };
    renderSection([
      unitDatasetMock(FALL_CAMPAIGN_DB_ID, makeUnitDataset()),
      unitDatasetMock(
        WINTER_CAMPAIGN_DB_ID,
        makeUnitDataset({ unitCampaignId: WINTER_CAMPAIGN_DB_ID, campaignName: 'Winter Fundraiser' }),
      ),
      slowPage1,
      orderLinesMock(WINTER_CAMPAIGN_DB_ID, null, [makeOrderLine({ orderId: 'order-2', lineItemId: 'line-2' })]),
    ]);

    // Wait until the campaign selector renders and the slow walk is in flight.
    await screen.findByTestId('unit-reports-campaign-select');
    await new Promise((resolve) => setTimeout(resolve, 50));

    await pickCampaignOption(user, 'Winter Fundraiser 2025');

    // The aborted walk's error is swallowed; the new campaign's report renders.
    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();

    // Let the slow page-one resolve after the abort so the loader's
    // AbortError reaches the walk's catch and gets swallowed there.
    await new Promise((resolve) => setTimeout(resolve, 2100));
    expect(screen.getByTestId('report-generated-at')).toBeInTheDocument();
  });

  test('a campaign switch drops the previous campaign lines and waits for the new campaign walk', async () => {
    const user = userEvent.setup();
    // Winter's order-line page is delayed: the switch must show the loading
    // state (never Fall's lines) until Winter's own walk settles.
    const slowWinterWalk: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_ORDER_LINES, variables: { unitCampaignId: WINTER_CAMPAIGN_DB_ID, nextToken: null } },
      maxUsageCount: REUSABLE,
      delay: 300,
      result: () => ({
        data: {
          __typename: 'Query',
          unitCampaignOrderLines: {
            items: [makeOrderLine({ orderId: 'order-2', lineItemId: 'line-2', productName: 'Popcorn' })],
            nextToken: null,
          },
        },
      }),
    };
    const mocks = [
      ...defaultMocks(),
      unitDatasetMock(
        WINTER_CAMPAIGN_DB_ID,
        makeUnitDataset({ unitCampaignId: WINTER_CAMPAIGN_DB_ID, campaignName: 'Winter Fundraiser' }),
      ),
      slowWinterWalk,
    ];
    renderSection(mocks);

    // Fall's report is up, with Fall's product on the Seller Report tab.
    await screen.findByTestId('report-generated-at');
    await user.click(screen.getByRole('tab', { name: 'Seller Report' }));
    expect(await screen.findByText(/Caramel Corn/i)).toBeInTheDocument();

    // The dropdown pick moves the selection to Winter: the panel and Fall's
    // lines go away immediately, and nothing renders until Winter's delayed
    // walk settles.
    await pickCampaignOption(user, 'Winter Fundraiser 2025');
    await waitFor(() => expect(screen.queryByTestId('report-generated-at')).not.toBeInTheDocument());

    // Mid-walk: still loading, and no trace of Fall's lines.
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(screen.getByRole('progressbar')).toBeInTheDocument();
    expect(screen.queryByTestId('report-generated-at')).not.toBeInTheDocument();
    expect(screen.queryByText(/Caramel Corn/i)).not.toBeInTheDocument();

    // Winter's walk settles: the panel renders Winter's report — the active
    // Seller Report tab survived the loading state, and Fall's lines are gone.
    expect(await screen.findByTestId('report-generated-at')).toBeInTheDocument();
    expect(screen.getByTestId('unit-report-tab-seller')).toHaveAttribute('aria-selected', 'true');
    expect(await screen.findByText(/Popcorn/i)).toBeInTheDocument();
    expect(screen.queryByText(/Caramel Corn/i)).not.toBeInTheDocument();
  });

  test('CSV exports neutralize formula-triggering seller, product, and credit names', async () => {
    const user = userEvent.setup();
    const blobs = captureDownloads();
    renderSection(sanitizationMocks());

    await screen.findByTestId('report-generated-at');
    await user.click(screen.getByRole('tab', { name: 'Seller Report' }));
    // The walk's lines are in the tables (raw, unsanitized on screen) before the exports run.
    expect(await screen.findByText('+123')).toBeInTheDocument();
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
    renderSection(sanitizationMocks());

    await screen.findByTestId('report-generated-at');
    await user.click(screen.getByRole('tab', { name: 'Seller Report' }));
    // The walk's lines are in the tables (raw, unsanitized on screen) before the export runs.
    expect(await screen.findByText('+123')).toBeInTheDocument();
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
});
