/**
 * Tests for ShowAndSellDetailPage (Show & Sell, slice 3).
 *
 * Covers the three query states (GET_UNIT, UNIT_CAMPAIGN_INVENTORY, and
 * SHOW_AND_SELL_DATASET: loading / error / not-found), the four not-found
 * branches (a missing unit, a campaign that is not in the unit's roster, a
 * missing inventory snapshot, and a missing dataset), the header (the event's
 * location name, the start-end window + timezone + optional-address subtitle,
 * the effective-status chip, the "Type Number" unit-name fallback, the
 * "Printable Sheets" action button, and back navigation), the breadcrumbs, the
 * five tabs and tab switching across every section, the clean path-segment
 * tab persistence (/units/:unitId/campaigns/:unitCampaignId/show-sells/
 * :showAndSellId/:tab — the initial tab from the path, invalid fallback,
 * legacy ?tab= redirect into the clean path, legacy UC%23 composite bookmark
 * canonicalization onto the bare-UUID path, and tab clicks navigating to the
 * clean replace path with zero query strings),
 * the ACTIVE-only roster
 * handed to the slots section, the printable-sheets dialog opened from both
 * the header button and the sales section, and the dataset + inventory refetch
 * triggered by a section's onChanged. The sections and the dialog are stubbed
 * here; each has its own test file.
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { MemoryRouter, Routes, Route, useLocation } from 'react-router-dom';
import { ShowAndSellDetailPage } from '../src/pages/ShowAndSellDetailPage';
import { GET_UNIT } from '../src/lib/unitGraphql';
import { UNIT_CAMPAIGN_INVENTORY } from '../src/lib/inventoryGraphql';
import { SHOW_AND_SELL_DATASET } from '../src/lib/showAndSellGraphql';
import type {
  GqlUnitCampaign,
  GqlUnitCampaignMembership,
  GqlUnitFieldsFragment,
  GqlUnitCampaignInventoryQuery,
  GqlShowAndSellDatasetQuery,
} from '../src/types';

const UNIT_ID = 'unit-1';
/** The bare campaign UUID — the clean URL path segment. */
const UNIT_CAMPAIGN_UUID = 'uc-1';
/** The UC#<unitId>#<campaignUuid> database composite the page reconstructs;
 * every GraphQL variable and the dataset route match carry this form. */
const UNIT_CAMPAIGN_ID = `UC#${UNIT_ID}#${UNIT_CAMPAIGN_UUID}`;
const SHOW_AND_SELL_ID = 'ss-1';

/** The campaign inventory snapshot, as fetched by UNIT_CAMPAIGN_INVENTORY. */
type InventorySnapshot = GqlUnitCampaignInventoryQuery['unitCampaignInventory'];
/** One row of the unit admin's dataset for a single Show & Sell event. */
type DatasetRow = GqlShowAndSellDatasetQuery['showAndSellDataset'];
/** The event itself, including its saved rounding draft. */
type EventRow = DatasetRow['event'];
/** One inventory position row. */
type PositionRow = InventorySnapshot['positions'][number];
/** One catalog product. */
type ProductRow = DatasetRow['catalogProducts'][number];
/** One of the unit's payment methods as the dataset summarizes it. */
type PaymentMethodRow = DatasetRow['unitPaymentMethods'][number];
/** One stock allocation. */
type AllocationRow = DatasetRow['allocations'][number];
/** One signup row. */
type SignupRow = DatasetRow['signups'][number];
/** One sale line. */
type SaleLineRow = DatasetRow['sales'][number]['lineItems'][number];
/** One recorded sale. */
type SaleRow = DatasetRow['sales'][number];
/** One recorded payment leg of a sale (split-tender aware). */
type SalePaymentRow = SaleRow['payments'][number];
/** The finalization dry-run preview. */
type PreviewRow = DatasetRow['finalizationPreview'];

// Mock navigate — records every call AND performs the real navigation, so the
// tab-switch tests prove the clean path actually routes (and the Back /
// breadcrumb tests still assert the exact navigate arguments).
const mockNavigate = vi.fn();
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom');
  return {
    ...actual,
    useNavigate: () => {
      const navigate = actual.useNavigate();
      return (to: unknown, options?: unknown) => {
        // Record the arguments exactly as the component passes them, so
        // one-arg calls stay one-arg and { replace: true } calls stay two-arg.
        if (options === undefined) {
          mockNavigate(to);
        } else {
          mockNavigate(to, options);
        }
        return navigate(to as string, options as { replace?: boolean } | undefined);
      };
    },
  };
});

// Stub the five Show & Sell sections and the printable-sheets dialog: each
// renders a testid; the allocations stub also renders the position count it is
// handed (so the inventory refetch is observable), the sales stub also renders
// the sale count and exposes onOpenPrintableSheets as a button, and every
// section stub exposes its onChanged callback as a "Changed" button. The stubs
// are inlined per factory because vi.mock factories are hoisted above the
// imports and cannot reference outer consts.
vi.mock('../src/components/showSell/EventAllocationsSection', () => ({
  EventAllocationsSection: ({
    positions,
    onChanged,
  }: {
    positions: Array<{ productId: string }>;
    onChanged: () => void;
  }) => (
    <div data-testid="allocations-section">
      <span data-testid="allocations-position-count">{positions.length}</span>
      <button data-testid="allocations-section-changed" onClick={onChanged}>
        Changed
      </button>
    </div>
  ),
}));

vi.mock('../src/components/showSell/EventSlotsAndSignupsSection', () => ({
  EventSlotsAndSignupsSection: ({
    roster,
    unitTimezone,
    onChanged,
  }: {
    roster: Array<{ profileId: string; sellerName?: string | null }>;
    unitTimezone: string;
    onChanged: () => void;
  }) => (
    <div data-testid="slots-section">
      <span data-testid="slots-timezone">{unitTimezone}</span>
      {roster.map((member) => (
        <span key={member.profileId}>{member.sellerName ?? member.profileId}</span>
      ))}
      <button data-testid="slots-section-changed" onClick={onChanged}>
        Changed
      </button>
    </div>
  ),
}));

vi.mock('../src/components/showSell/EventWorkSection', () => ({
  EventWorkSection: ({ unitTimezone, onChanged }: { unitTimezone: string; onChanged: () => void }) => (
    <div data-testid="work-section">
      <span data-testid="work-section-timezone">{unitTimezone}</span>
      <button data-testid="work-section-changed" onClick={onChanged}>
        Changed
      </button>
    </div>
  ),
}));

vi.mock('../src/components/showSell/EventSalesSection', () => ({
  EventSalesSection: ({
    sales,
    onChanged,
    onOpenPrintableSheets,
  }: {
    sales: Array<{ saleId: string }>;
    onChanged: () => void;
    onOpenPrintableSheets: () => void;
  }) => (
    <div data-testid="sales-section">
      <span data-testid="sales-section-count">{sales.length}</span>
      <button data-testid="sales-section-changed" onClick={onChanged}>
        Changed
      </button>
      <button data-testid="sales-section-open-sheets" onClick={onOpenPrintableSheets}>
        Open Sheets
      </button>
    </div>
  ),
}));

vi.mock('../src/components/showSell/EventFinalizationSection', () => ({
  EventFinalizationSection: ({ onChanged }: { onChanged: () => void }) => (
    <div data-testid="finalization-section">
      <button data-testid="finalization-section-changed" onClick={onChanged}>
        Changed
      </button>
    </div>
  ),
}));

vi.mock('../src/components/showSell/PrintableSheetsDialog', () => ({
  PrintableSheetsDialog: ({ open, onClose }: { open: boolean; onClose: () => void }) =>
    open ? (
      <div data-testid="printable-sheets-dialog">
        <button data-testid="printable-sheets-close" onClick={onClose}>
          Close
        </button>
      </div>
    ) : null,
}));

/** One seller membership; overrides replace individual fields. */
const makeMembership = (
  overrides: Partial<GqlUnitCampaignMembership> = {},
): GqlUnitCampaignMembership => ({
  __typename: 'UnitCampaignMembership',
  unitCampaignId: UNIT_CAMPAIGN_ID,
  unitId: UNIT_ID,
  profileId: 'profile-1',
  campaignId: 'campaign-1',
  sellerName: 'Alice Seller',
  campaignName: 'Summer Campaign',
  status: 'ACTIVE',
  joinedByAccountId: 'acct-2',
  joinedAt: '2026-01-01T00:00:00.000Z',
  removedByAccountId: null,
  removedAt: null,
  version: 3,
  ...overrides,
});

/** One inventory position; overrides replace individual fields. */
const makePosition = (overrides: Partial<PositionRow> = {}): PositionRow => ({
  __typename: 'InventoryPosition',
  productId: 'prod-1',
  productName: 'Popcorn',
  kernelPhysicalQty: 10,
  sellableKernelQty: 10,
  assignedOpenQty: 0,
  unassignedKernelQty: 10,
  assignmentOverageQty: 0,
  withScoutQty: 0,
  totalUnitOwnedUndeliveredQty: 10,
  councilOnOrderQty: 0,
  unfulfilledIndividualQty: 0,
  actualCouncilDemandQty: 10,
  physicalStockCouncilNeed: 10,
  afterAssignmentsCouncilNeed: 10,
  version: 1,
  ...overrides,
});

/** One unit campaign; overrides replace individual fields. */
const makeCampaign = (overrides: Partial<GqlUnitCampaign> = {}): GqlUnitCampaign => ({
  __typename: 'UnitCampaign',
  unitCampaignId: UNIT_CAMPAIGN_ID,
  unitId: UNIT_ID,
  campaignName: 'Summer Campaign',
  campaignYear: 2026,
  catalogId: 'cat-1',
  catalogName: 'Catalog A',
  joinCode: 'JOIN123',
  isActive: true,
  version: 5,
  createdAt: '2026-01-01T00:00:00.000Z',
  updatedAt: '2026-01-02T00:00:00.000Z',
  memberships: [makeMembership()],
  ...overrides,
});

/** A full unit-fragment record; overrides replace individual fields. */
const makeUnit = (overrides: Partial<GqlUnitFieldsFragment> = {}): GqlUnitFieldsFragment => ({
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
  activeInviteCount: 0,
  version: 7,
  createdAt: '2026-01-01T00:00:00.000Z',
  updatedAt: '2026-01-02T00:00:00.000Z',
  duplicateMetadataWarning: false,
  grants: [],
  invites: [],
  paymentMethods: [],
  campaigns: [makeCampaign()],
  ...overrides,
});

/** A campaign inventory snapshot; overrides replace individual fields. */
const makeInventory = (overrides: Partial<InventorySnapshot> = {}): InventorySnapshot => ({
  __typename: 'UnitCampaignInventorySnapshot',
  unitCampaignId: UNIT_CAMPAIGN_ID,
  unitId: UNIT_ID,
  councilNeedBasis: 'PHYSICAL_STOCK',
  positions: [makePosition()],
  scoutCustody: [],
  ...overrides,
});

/** One catalog product; overrides replace individual fields. */
const makeProduct = (overrides: Partial<ProductRow> = {}): ProductRow => ({
  __typename: 'Product',
  productId: 'prod-1',
  productName: 'Popcorn',
  description: null,
  priceCents: 500,
  sortOrder: 1,
  ...overrides,
});

/** One payment-method summary; overrides replace individual fields. */
const makePaymentMethod = (overrides: Partial<PaymentMethodRow> = {}): PaymentMethodRow => ({
  __typename: 'UnitPaymentMethodSummary',
  paymentMethodId: 'BUILTIN#CASH',
  displayName: 'Cash',
  isBuiltIn: true,
  isActive: true,
  hasQrCode: false,
  ...overrides,
});

/** One stock allocation; overrides replace individual fields. */
const makeAllocation = (overrides: Partial<AllocationRow> = {}): AllocationRow => ({
  __typename: 'EventInventoryAllocation',
  unitCampaignId: UNIT_CAMPAIGN_ID,
  showAndSellId: SHOW_AND_SELL_ID,
  productId: 'prod-1',
  productName: 'Popcorn',
  startAt: '2026-06-12T13:00:00.000Z',
  endAt: '2026-06-12T15:30:00.000Z',
  status: 'OPEN',
  allocatedQty: 10,
  soldQty: 0,
  releasedQty: 0,
  remainingQty: 10,
  version: 1,
  updatedAt: null,
  ...overrides,
});

/** One signup row; overrides replace individual fields. */
const makeSignup = (overrides: Partial<SignupRow> = {}): SignupRow => ({
  __typename: 'ShowAndSellSignup',
  showAndSellId: SHOW_AND_SELL_ID,
  slotId: 'slot-1',
  unitCampaignId: UNIT_CAMPAIGN_ID,
  profileId: 'profile-1',
  sellerName: 'Alice Seller',
  campaignId: 'campaign-1',
  status: 'ACTIVE',
  actualMinutes: 60,
  confirmedByAccountId: null,
  confirmedAt: null,
  version: 1,
  createdAt: '2026-01-01T00:00:00.000Z',
  updatedAt: '2026-01-02T00:00:00.000Z',
  ...overrides,
});

/** One sale line; overrides replace individual fields. */
const makeSaleLine = (overrides: Partial<SaleLineRow> = {}): SaleLineRow => ({
  __typename: 'ShowAndSellSaleLine',
  lineItemId: 'line-1',
  productId: 'prod-1',
  productNameSnapshot: 'Popcorn',
  unitPriceCentsSnapshot: 500,
  immediateQty: 2,
  subtotalCents: 1000,
  ...overrides,
});

/** One recorded sale's payment leg; overrides replace individual fields. */
const makeSalePayment = (overrides: Partial<SalePaymentRow> = {}): SalePaymentRow => ({
  __typename: 'SalePaymentSnapshot',
  methodCode: 'CASH',
  displayName: 'Cash',
  otherDetails: null,
  amountCents: 1000,
  ...overrides,
});

/** One recorded sale; overrides replace individual fields. */
const makeSale = (overrides: Partial<SaleRow> = {}): SaleRow => ({
  __typename: 'ShowAndSellSale',
  saleId: 'sale-1',
  showAndSellId: SHOW_AND_SELL_ID,
  unitCampaignId: UNIT_CAMPAIGN_ID,
  saleAt: '2026-06-12T13:30:00.000Z',
  status: 'ACTIVE',
  revision: 0,
  buyerName: 'Ada Buyer',
  buyerPhone: null,
  buyerEmail: null,
  totalCents: 1000,
  enteredByAccountId: 'acct-1',
  voidedByAccountId: null,
  voidedAt: null,
  voidReason: null,
  version: 1,
  createdAt: '2026-06-12T13:30:00.000Z',
  updatedAt: '2026-06-12T13:30:00.000Z',
  paymentMethodSnapshot: {
    __typename: 'PaymentMethodSnapshot',
    methodCode: 'CASH',
    displayName: 'Cash',
    otherDetails: null,
  },
  payments: [makeSalePayment()],
  lineItems: [makeSaleLine()],
  priorRevisions: [],
  ...overrides,
});

/** The finalization dry-run preview; overrides replace individual fields. */
const makePreview = (overrides: Partial<PreviewRow> = {}): PreviewRow => ({
  __typename: 'ShowAndSellFinalizationPreview',
  wholePoolCents: 10000,
  calculatedExpectedCashCents: 10000,
  splitMethod: 'EQUAL',
  totalConfirmedMinutes: 180,
  unassignedCents: 0,
  canFinalize: true,
  blockingReasons: [],
  expectedReturns: [],
  scoutPreviews: [],
  ...overrides,
});

/** One Show & Sell event; overrides replace individual fields. */
const makeEvent = (overrides: Partial<EventRow> = {}): EventRow => ({
  __typename: 'ShowAndSell',
  showAndSellId: SHOW_AND_SELL_ID,
  unitId: UNIT_ID,
  unitCampaignId: UNIT_CAMPAIGN_ID,
  locationName: 'Springfield Armory',
  address: '123 Main St',
  startAt: '2026-06-12T13:00:00.000Z',
  endAt: '2026-06-12T15:30:00.000Z',
  status: 'SCHEDULED',
  effectiveStatus: 'SCHEDULED',
  splitMethod: 'EQUAL',
  productIds: ['prod-1'],
  approvedFinalizationId: null,
  latestFinalizationId: null,
  cancellationReason: null,
  version: 1,
  createdAt: '2026-01-01T00:00:00.000Z',
  updatedAt: '2026-01-02T00:00:00.000Z',
  roundingDraft: [],
  slots: [],
  ...overrides,
});

/** The full dataset row; overrides replace individual fields. */
const makeDataset = (overrides: Partial<DatasetRow> = {}): DatasetRow => ({
  __typename: 'ShowAndSellDataset',
  unitId: UNIT_ID,
  unitDisplayName: 'Springfield Troop 123',
  unitTimezone: 'America/Chicago',
  unitCampaignId: UNIT_CAMPAIGN_ID,
  campaignName: 'Summer Campaign',
  campaignYear: 2026,
  catalogId: 'cat-1',
  catalogProducts: [makeProduct()],
  unitPaymentMethods: [makePaymentMethod()],
  event: makeEvent(),
  allocations: [makeAllocation()],
  signups: [makeSignup()],
  sales: [makeSale()],
  finalizationPreview: makePreview(),
  finalizations: [],
  selectedFinalization: null,
  ...overrides,
});

const getUnitMock: MockedResponse = {
  request: { query: GET_UNIT, variables: { unitId: UNIT_ID } },
  result: { data: { unit: makeUnit() } },
};

const getUnitNullMock: MockedResponse = {
  request: { query: GET_UNIT, variables: { unitId: UNIT_ID } },
  result: { data: { unit: null } },
};

const getUnitErrorMock: MockedResponse = {
  request: { query: GET_UNIT, variables: { unitId: UNIT_ID } },
  error: new Error('unit query failed'),
};

const getInventoryMock: MockedResponse = {
  request: { query: UNIT_CAMPAIGN_INVENTORY, variables: { unitCampaignId: UNIT_CAMPAIGN_ID } },
  result: { data: { unitCampaignInventory: makeInventory() } },
};

const getInventoryNullMock: MockedResponse = {
  request: { query: UNIT_CAMPAIGN_INVENTORY, variables: { unitCampaignId: UNIT_CAMPAIGN_ID } },
  result: { data: { unitCampaignInventory: null } },
};

const getInventoryErrorMock: MockedResponse = {
  request: { query: UNIT_CAMPAIGN_INVENTORY, variables: { unitCampaignId: UNIT_CAMPAIGN_ID } },
  error: new Error('inventory query failed'),
};

const getDatasetMock: MockedResponse = {
  request: { query: SHOW_AND_SELL_DATASET, variables: { showAndSellId: SHOW_AND_SELL_ID } },
  result: { data: { showAndSellDataset: makeDataset() } },
};

const getDatasetNullMock: MockedResponse = {
  request: { query: SHOW_AND_SELL_DATASET, variables: { showAndSellId: SHOW_AND_SELL_ID } },
  result: { data: { showAndSellDataset: null } },
};

const getDatasetErrorMock: MockedResponse = {
  request: { query: SHOW_AND_SELL_DATASET, variables: { showAndSellId: SHOW_AND_SELL_ID } },
  error: new Error('dataset query failed'),
};

function renderPage(mocks: MockedResponse[], tabSegment = '', search = '', campaignSegment = UNIT_CAMPAIGN_UUID) {
  return render(
    <MockedProvider mocks={mocks}>
      <MemoryRouter
        initialEntries={[
          `/units/${UNIT_ID}/campaigns/${campaignSegment}/show-sells/${SHOW_AND_SELL_ID}${tabSegment === '' ? '' : `/${tabSegment}`}${search}`,
        ]}
      >
        <Routes>
          <Route
            path="/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId"
            element={<ShowAndSellDetailPage />}
          />
          <Route
            path="/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId/:tab"
            element={<ShowAndSellDetailPage />}
          />
        </Routes>
        <LocationProbe />
      </MemoryRouter>
    </MockedProvider>,
  );
}

/** Renders the current path+search so the legacy ?tab= redirect is assertable. */
const LocationProbe = () => {
  const location = useLocation();
  return <div data-testid="location-path">{`${location.pathname}${location.search}`}</div>;
};

/** Waits for the resolved page (the allocations section on the default tab). */
const waitForLoaded = async () => {
  await waitFor(() => {
    expect(screen.getByTestId('allocations-section')).toBeInTheDocument();
  });
};

describe('ShowAndSellDetailPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  test('renders a loading state while any query is in flight', () => {
    renderPage([getUnitMock, getInventoryMock, getDatasetMock]);
    expect(screen.getByRole('progressbar')).toBeInTheDocument();
  });

  test('renders the error alert when the unit query fails', async () => {
    renderPage([getUnitErrorMock, getInventoryMock, getDatasetMock]);
    await waitFor(() => {
      expect(
        screen.getByText(/Failed to load Show & Sell schedule: unit query failed/),
      ).toBeInTheDocument();
    });
  });

  test('renders the error alert when the inventory query fails', async () => {
    renderPage([getUnitMock, getInventoryErrorMock, getDatasetMock]);
    await waitFor(() => {
      expect(
        screen.getByText(/Failed to load Show & Sell schedule: inventory query failed/),
      ).toBeInTheDocument();
    });
  });

  test('renders the error alert when the dataset query fails', async () => {
    renderPage([getUnitMock, getInventoryMock, getDatasetErrorMock]);
    await waitFor(() => {
      expect(
        screen.getByText(/Failed to load Show & Sell schedule: dataset query failed/),
      ).toBeInTheDocument();
    });
  });

  test('renders the not-found state when the unit is null, and its action navigates back', async () => {
    const user = userEvent.setup();
    renderPage([getUnitNullMock, getInventoryMock, getDatasetMock]);

    await waitFor(() => {
      expect(screen.getByText('Show & Sell Not Found')).toBeInTheDocument();
    });
    expect(
      screen.getByText(`No unit with ID "${UNIT_ID}" exists, or you do not have access to it.`),
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /back to campaign/i }));
    // campaignPath leads to the bare-UUID campaign segment (never the UC# form).
    expect(mockNavigate).toHaveBeenCalledWith(`/units/${UNIT_ID}/campaigns/${UNIT_CAMPAIGN_UUID}`);
  });

  test('renders the not-found state when the campaign is not one of the unit campaigns', async () => {
    const otherCampaignUnitMock: MockedResponse = {
      request: { query: GET_UNIT, variables: { unitId: UNIT_ID } },
      result: { data: { unit: makeUnit({ campaigns: [makeCampaign({ unitCampaignId: 'UC#unit-1#uc-other' })] }) } },
    };
    renderPage([otherCampaignUnitMock, getInventoryMock, getDatasetMock]);

    await waitFor(() => {
      expect(screen.getByText('Show & Sell Not Found')).toBeInTheDocument();
    });
    expect(
      screen.getByText(`Campaign "${UNIT_CAMPAIGN_ID}" is not one of unit "${UNIT_ID}"'s campaigns.`),
    ).toBeInTheDocument();
  });

  test('renders the not-found state when the inventory snapshot is missing', async () => {
    renderPage([getUnitMock, getInventoryNullMock, getDatasetMock]);

    await waitFor(() => {
      expect(screen.getByText('Show & Sell Not Found')).toBeInTheDocument();
    });
    expect(
      screen.getByText(`No inventory snapshot is available for unit campaign "${UNIT_CAMPAIGN_ID}".`),
    ).toBeInTheDocument();
  });

  test('renders the not-found state when the dataset is missing', async () => {
    renderPage([getUnitMock, getInventoryMock, getDatasetNullMock]);

    await waitFor(() => {
      expect(screen.getByText('Show & Sell Not Found')).toBeInTheDocument();
    });
    expect(
      screen.getByText(`No Show & Sell dataset is available for event "${SHOW_AND_SELL_ID}".`),
    ).toBeInTheDocument();
  });

  test('the not-found state shows empty placeholders when the route carries no params', async () => {
    // Rendered outside a matching route, useParams has no ids; decodeUrlParam
    // falls back to the empty string in the message instead of "undefined".
    render(
      <MockedProvider
        mocks={[
          { request: { query: GET_UNIT, variables: () => true }, result: { data: { unit: null } } },
          {
            request: { query: UNIT_CAMPAIGN_INVENTORY, variables: () => true },
            result: { data: { unitCampaignInventory: null } },
          },
          {
            request: { query: SHOW_AND_SELL_DATASET, variables: () => true },
            result: { data: { showAndSellDataset: null } },
          },
        ]}
      >
        <MemoryRouter>
          <ShowAndSellDetailPage />
        </MemoryRouter>
      </MockedProvider>,
    );

    await waitFor(() => {
      expect(screen.getByText('Show & Sell Not Found')).toBeInTheDocument();
    });
    expect(
      screen.getByText('No unit with ID "" exists, or you do not have access to it.'),
    ).toBeInTheDocument();
  });

  test('renders the header, chip, the five tabs, breadcrumbs, and the allocations section', async () => {
    renderPage([getUnitMock, getInventoryMock, getDatasetMock]);
    await waitForLoaded();

    // Header: the event location name, the effective-status chip, the
    // Printable Sheets action button, and the subtitle carrying the unit
    // timezone and the event address.
    expect(screen.getByRole('heading', { name: 'Springfield Armory' })).toBeInTheDocument();
    expect(screen.getByText('Scheduled')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Printable Sheets' })).toBeInTheDocument();
    const subtitle = screen.getByText(/America\/Chicago/);
    expect(subtitle).toHaveTextContent('123 Main St');

    // Breadcrumbs: Units, the unit, and the campaign are links; the event is the
    // current page (plain text).
    expect(screen.getByRole('button', { name: 'Units' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Springfield Troop 123' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Summer Campaign 2026' })).toBeInTheDocument();

    // The five tabs, with the allocations tab active by default.
    expect(screen.getByRole('tab', { name: /allocations/i })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /slots & signups/i })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /work confirmation/i })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /sales desk/i })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /finalization & reopen/i })).toBeInTheDocument();

    // The allocations tab shows the allocations section only.
    expect(screen.queryByTestId('slots-section')).not.toBeInTheDocument();
    expect(screen.queryByTestId('work-section')).not.toBeInTheDocument();
    expect(screen.queryByTestId('sales-section')).not.toBeInTheDocument();
    expect(screen.queryByTestId('finalization-section')).not.toBeInTheDocument();
  });

  test('the header unit name falls back to "Type Number" when displayName is null', async () => {
    const nullNameUnitMock: MockedResponse = {
      request: { query: GET_UNIT, variables: { unitId: UNIT_ID } },
      result: { data: { unit: makeUnit({ displayName: null }) } },
    };
    renderPage([nullNameUnitMock, getInventoryMock, getDatasetMock]);
    await waitForLoaded();
    expect(screen.getByRole('button', { name: 'Troop 123' })).toBeInTheDocument();
  });

  test('the subtitle omits the address when the event has none', async () => {
    const noAddressDatasetMock: MockedResponse = {
      request: { query: SHOW_AND_SELL_DATASET, variables: { showAndSellId: SHOW_AND_SELL_ID } },
      result: { data: { showAndSellDataset: makeDataset({ event: makeEvent({ address: null }) }) } },
    };
    renderPage([getUnitMock, getInventoryMock, noAddressDatasetMock]);
    await waitForLoaded();
    const subtitle = screen.getByText(/America\/Chicago/);
    expect(subtitle).toHaveTextContent('America/Chicago');
    expect(subtitle).not.toHaveTextContent('123 Main St');
  });

  // The breadcrumb and Back-button navigations are separate tests: the real
  // navigation unmounts the page after the first click, so one test cannot
  // drive all four destinations.
  test('the Units breadcrumb navigates to the units list', async () => {
    const user = userEvent.setup();
    renderPage([getUnitMock, getInventoryMock, getDatasetMock]);
    await waitForLoaded();

    await user.click(screen.getByRole('button', { name: 'Units' }));
    expect(mockNavigate).toHaveBeenCalledWith('/units');
  });

  test('the unit breadcrumb navigates to the unit page', async () => {
    const user = userEvent.setup();
    renderPage([getUnitMock, getInventoryMock, getDatasetMock]);
    await waitForLoaded();

    await user.click(screen.getByRole('button', { name: 'Springfield Troop 123' }));
    expect(mockNavigate).toHaveBeenCalledWith(`/units/${UNIT_ID}`);
  });

  test('the campaign breadcrumb navigates to the clean campaign page', async () => {
    const user = userEvent.setup();
    renderPage([getUnitMock, getInventoryMock, getDatasetMock]);
    await waitForLoaded();

    await user.click(screen.getByRole('button', { name: 'Summer Campaign 2026' }));
    // The bare-UUID campaign segment (never the UC# composite).
    expect(mockNavigate).toHaveBeenCalledWith(`/units/${UNIT_ID}/campaigns/${UNIT_CAMPAIGN_UUID}`);
  });

  test('the Back button navigates to the clean campaign page', async () => {
    const user = userEvent.setup();
    renderPage([getUnitMock, getInventoryMock, getDatasetMock]);
    await waitForLoaded();

    await user.click(screen.getByRole('button', { name: /back to campaign/i }));
    expect(mockNavigate).toHaveBeenCalledWith(`/units/${UNIT_ID}/campaigns/${UNIT_CAMPAIGN_UUID}`);
  });

  test('switching through the five tabs renders each matching section', async () => {
    const user = userEvent.setup();
    renderPage([getUnitMock, getInventoryMock, getDatasetMock]);
    await waitForLoaded();

    // Allocations is the default tab.
    expect(screen.getByTestId('allocations-section')).toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: /slots & signups/i }));
    await waitFor(() => {
      expect(screen.getByTestId('slots-section')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('allocations-section')).not.toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: /work confirmation/i }));
    await waitFor(() => {
      expect(screen.getByTestId('work-section')).toBeInTheDocument();
    });
    // The work section receives the dataset's timezone so an unlabeled slot
    // renders its formatted window instead of a raw slot id.
    expect(screen.getByTestId('work-section-timezone')).toHaveTextContent('America/Chicago');
    expect(screen.queryByTestId('slots-section')).not.toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: /sales desk/i }));
    await waitFor(() => {
      expect(screen.getByTestId('sales-section')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('work-section')).not.toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: /finalization & reopen/i }));
    await waitFor(() => {
      expect(screen.getByTestId('finalization-section')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('sales-section')).not.toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: /allocations/i }));
    await waitFor(() => {
      expect(screen.getByTestId('allocations-section')).toBeInTheDocument();
    });
  });

  test('the :tab path segment selects the initial tab', async () => {
    renderPage([getUnitMock, getInventoryMock, getDatasetMock], 'sales');

    await waitFor(() => {
      expect(screen.getByTestId('sales-section')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('allocations-section')).not.toBeInTheDocument();
  });

  test('an invalid :tab path segment falls back to the Allocations tab', async () => {
    renderPage([getUnitMock, getInventoryMock, getDatasetMock], 'bogus');
    await waitForLoaded();
    expect(screen.queryByTestId('sales-section')).not.toBeInTheDocument();
  });

  test('legacy ?tab= links redirect silently into the clean path', async () => {
    // Bookmarks carrying ?tab= are replaced by the canonical segment
    // (zero query strings) and land on the same tab.
    renderPage([getUnitMock, getInventoryMock, getDatasetMock], '', '?tab=sales');

    await waitFor(() => {
      expect(screen.getByTestId('location-path')).toHaveTextContent(
        `/units/${UNIT_ID}/campaigns/${UNIT_CAMPAIGN_UUID}/show-sells/${SHOW_AND_SELL_ID}/sales`,
      );
    });
    expect(await screen.findByTestId('sales-section')).toBeInTheDocument();
    expect(screen.queryByTestId('allocations-section')).not.toBeInTheDocument();
  });

  test('legacy UC%23 composite bookmarks redirect to the bare-UUID path with no tab segment', async () => {
    // A legacy UC%23<unitId>#<uuid> campaign segment lands on the canonical
    // bare-UUID event path immediately — no UC# lingers in the address bar
    // until a tab is clicked — and the canonical URL settles without a
    // redirect loop (the page renders behind it).
    renderPage([getUnitMock, getInventoryMock, getDatasetMock], '', '', `UC%23${UNIT_ID}%23${UNIT_CAMPAIGN_UUID}`);

    await waitFor(() => {
      expect(screen.getByTestId('location-path')).toHaveTextContent(
        new RegExp(`^/units/${UNIT_ID}/campaigns/${UNIT_CAMPAIGN_UUID}/show-sells/${SHOW_AND_SELL_ID}$`),
      );
    });
    await waitForLoaded();
  });

  test('legacy UC%23 composite bookmarks keep their :tab path segment', async () => {
    // The composite bookmark's tab segment survives canonicalization: the
    // redirect targets the bare-UUID event path carrying the same :tab segment.
    renderPage([getUnitMock, getInventoryMock, getDatasetMock], 'sales', '', `UC%23${UNIT_ID}%23${UNIT_CAMPAIGN_UUID}`);

    await waitFor(() => {
      expect(screen.getByTestId('location-path')).toHaveTextContent(
        new RegExp(`^/units/${UNIT_ID}/campaigns/${UNIT_CAMPAIGN_UUID}/show-sells/${SHOW_AND_SELL_ID}/sales$`),
      );
    });
    expect(await screen.findByTestId('sales-section')).toBeInTheDocument();
  });

  test('switching tabs navigates to the clean tab path with replace, zero query strings', async () => {
    const user = userEvent.setup();
    renderPage([getUnitMock, getInventoryMock, getDatasetMock]);
    await waitForLoaded();

    await user.click(screen.getByRole('tab', { name: /sales desk/i }));

    // The clean path segment replaces the current entry — no ?tab= query,
    // and the bare-UUID campaign segment (never the UC# composite).
    expect(mockNavigate).toHaveBeenCalledWith(
      `/units/${UNIT_ID}/campaigns/${UNIT_CAMPAIGN_UUID}/show-sells/${SHOW_AND_SELL_ID}/sales`,
      { replace: true },
    );
    // And the clean path actually routes: the sales section renders.
    await waitFor(() => {
      expect(screen.getByTestId('sales-section')).toBeInTheDocument();
    });
  });

  test('the sales desk section receives the dataset sales and can open the sheets', async () => {
    const user = userEvent.setup();
    renderPage([getUnitMock, getInventoryMock, getDatasetMock]);
    await waitForLoaded();

    await user.click(screen.getByRole('tab', { name: /sales desk/i }));
    await waitFor(() => {
      expect(screen.getByTestId('sales-section')).toBeInTheDocument();
    });
    // The one dataset sale is handed through to the section.
    expect(screen.getByTestId('sales-section-count')).toHaveTextContent('1');
  });

  test('the header Printable Sheets button opens the dialog and Close dismisses it', async () => {
    const user = userEvent.setup();
    renderPage([getUnitMock, getInventoryMock, getDatasetMock]);
    await waitForLoaded();

    expect(screen.queryByTestId('printable-sheets-dialog')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Printable Sheets' }));
    await waitFor(() => {
      expect(screen.getByTestId('printable-sheets-dialog')).toBeInTheDocument();
    });

    await user.click(screen.getByTestId('printable-sheets-close'));
    await waitFor(() => {
      expect(screen.queryByTestId('printable-sheets-dialog')).not.toBeInTheDocument();
    });
  });

  test('the sales section onOpenPrintableSheets opens the dialog', async () => {
    const user = userEvent.setup();
    renderPage([getUnitMock, getInventoryMock, getDatasetMock]);
    await waitForLoaded();

    await user.click(screen.getByRole('tab', { name: /sales desk/i }));
    await waitFor(() => {
      expect(screen.getByTestId('sales-section')).toBeInTheDocument();
    });

    expect(screen.queryByTestId('printable-sheets-dialog')).not.toBeInTheDocument();
    await user.click(screen.getByTestId('sales-section-open-sheets'));
    await waitFor(() => {
      expect(screen.getByTestId('printable-sheets-dialog')).toBeInTheDocument();
    });
  });

  test('the slots roster only carries the campaign ACTIVE members', async () => {
    const user = userEvent.setup();
    const rosterUnitMock: MockedResponse = {
      request: { query: GET_UNIT, variables: { unitId: UNIT_ID } },
      result: {
        data: {
          unit: makeUnit({
            campaigns: [
              makeCampaign({
                memberships: [
                  makeMembership({ profileId: 'profile-1', sellerName: 'Alice Seller', status: 'ACTIVE' }),
                  makeMembership({ profileId: 'profile-2', sellerName: 'Bob Seller', status: 'REMOVED' }),
                ],
              }),
            ],
          }),
        },
      },
    };
    renderPage([rosterUnitMock, getInventoryMock, getDatasetMock]);
    await waitForLoaded();

    await user.click(screen.getByRole('tab', { name: /slots & signups/i }));
    await waitFor(() => {
      expect(screen.getByTestId('slots-section')).toBeInTheDocument();
    });
    expect(screen.getByTestId('slots-timezone')).toHaveTextContent('America/Chicago');
    expect(screen.getByText('Alice Seller')).toBeInTheDocument();
    expect(screen.queryByText('Bob Seller')).not.toBeInTheDocument();
  });

  test('a section change refetches the dataset and inventory', async () => {
    const user = userEvent.setup();
    // MockLink consumes each mock once: the dataset and inventory refetch
    // mocks serve the second fetch triggered by the section's onChanged.
    const datasetRefetchMock: MockedResponse = {
      request: { query: SHOW_AND_SELL_DATASET, variables: { showAndSellId: SHOW_AND_SELL_ID } },
      result: {
        data: {
          showAndSellDataset: makeDataset({
            event: makeEvent({ locationName: 'Riverside Community Center' }),
          }),
        },
      },
    };
    const inventoryRefetchMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_INVENTORY, variables: { unitCampaignId: UNIT_CAMPAIGN_ID } },
      result: {
        data: {
          unitCampaignInventory: makeInventory({
            positions: [makePosition(), makePosition({ productId: 'prod-2', productName: 'Candy' })],
          }),
        },
      },
    };

    renderPage([getUnitMock, getInventoryMock, getDatasetMock, datasetRefetchMock, inventoryRefetchMock]);
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Springfield Armory' })).toBeInTheDocument();
    });
    expect(screen.getByTestId('allocations-position-count')).toHaveTextContent('1');

    await user.click(screen.getByTestId('allocations-section-changed'));

    // The two refetches resolve in either order; wait for both to land.
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Riverside Community Center' })).toBeInTheDocument();
      expect(screen.getByTestId('allocations-position-count')).toHaveTextContent('2');
    });
  });

  test('renders not-found when dataset unitId or unitCampaignId does not match the route', async () => {
    const mismatchedDatasetMock: MockedResponse = {
      request: { query: SHOW_AND_SELL_DATASET, variables: { showAndSellId: SHOW_AND_SELL_ID } },
      result: {
        data: {
          showAndSellDataset: makeDataset({ unitCampaignId: 'uc-other' }),
        },
      },
    };
    renderPage([getUnitMock, getInventoryMock, mismatchedDatasetMock]);

    await waitFor(() => {
      expect(screen.getByText('Show & Sell Not Found')).toBeInTheDocument();
    });
    expect(
      screen.getByText(
        `Show & Sell "${SHOW_AND_SELL_ID}" does not belong to unit "${UNIT_ID}" and campaign "${UNIT_CAMPAIGN_ID}".`,
      ),
    ).toBeInTheDocument();
  });

  test('refetchAll keeps the active tab and dialog mounted even when a refetch fails', async () => {
    const user = userEvent.setup();
    const datasetRefetchErrorMock: MockedResponse = {
      request: { query: SHOW_AND_SELL_DATASET, variables: { showAndSellId: SHOW_AND_SELL_ID } },
      error: new Error('refetch failed'),
    };
    const inventoryRefetchMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_INVENTORY, variables: { unitCampaignId: UNIT_CAMPAIGN_ID } },
      result: { data: { unitCampaignInventory: makeInventory() } },
      delay: 100,
    };

    renderPage([getUnitMock, getInventoryMock, getDatasetMock, datasetRefetchErrorMock, inventoryRefetchMock]);
    await waitForLoaded();

    await user.click(screen.getByRole('tab', { name: /sales desk/i }));
    await waitFor(() => {
      expect(screen.getByTestId('sales-section')).toBeInTheDocument();
    });

    await user.click(screen.getByTestId('sales-section-changed'));

    // Never unmounts to the loading spinner or error alert; active tab stays mounted.
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByTestId('sales-section')).toBeInTheDocument();
    });
    expect(screen.queryByText(/Failed to load Show & Sell schedule/)).not.toBeInTheDocument();
  });
});
