/**
 * Tests for UnitCampaignDetailPage (Show & Sell, slice 3).
 *
 * Covers the two query states (GET_UNIT and UNIT_CAMPAIGN_INVENTORY: loading /
 * error / not-found), the three not-found branches (a missing unit, a missing
 * inventory snapshot, and a campaign that is not in the unit's roster), the
 * header (campaign title, unit subtitle with the "Type Number" fallback, the
 * council-need basis chip, the Open Reports button leading to the clean
 * /campaign-reports/unit/:unitId/:unitCampaignId path, and back navigation),
 * the breadcrumbs, the tabs in workflow-priority order (Stock and Show & Sells
 * lead; Scout Custody is its own tab; We Owe shows only for opted-in
 * campaigns), tab switching, the clean kebab-case path-segment tab persistence
 * (/units/:unitId/campaigns/:unitCampaignId/:tab — the initial tab from the
 * path, the retired 'inventory'/'showSells'/'weOwe' legacy aliases, invalid
 * fallback, legacy ?tab= redirect into the clean canonical path, legacy
 * UC%23 composite bookmark canonicalization onto the bare-UUID path, and tab
 * clicks navigating to the clean replace path with zero query strings), the We Owe tab gating (hidden while no event has
 * opted in and inventory carries no We Owe activity, visible with an opted-in
 * event, an inventory position's We Owe activity — the backstop that holds
 * while the event list loads or fails — or a directly-opened /we-owe path
 * segment), the We Owe section's inventory refetch, the ACTIVE-only
 * roster and the per-product availableQty handed to the custody section,
 * the Show & Sells tab's unit/campaign
 * context props (the reconstructed UC# database id),
 * and the inventory refetch triggered by a section's onChanged. The sections
 * are stubbed here; each has its own test file.
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { MemoryRouter, Routes, Route, useLocation } from 'react-router-dom';
import { UnitCampaignDetailPage } from '../src/pages/UnitCampaignDetailPage';
import { GET_UNIT } from '../src/lib/unitGraphql';
import { UNIT_CAMPAIGN_INVENTORY } from '../src/lib/inventoryGraphql';
import { UNIT_CAMPAIGN_SHOW_AND_SELLS } from '../src/lib/showAndSellGraphql';
import type {
  GqlUnitCampaign,
  GqlUnitCampaignMembership,
  GqlUnitFieldsFragment,
  GqlUnitCampaignInventoryQuery,
  GqlShowAndSellFieldsFragment,
} from '../src/types';

const UNIT_ID = 'unit-1';
/** The bare campaign UUID — the clean URL path segment. */
const UNIT_CAMPAIGN_UUID = 'uc-1';
/** The UC#<unitId>#<campaignUuid> database composite the page reconstructs;
 * every GraphQL variable and roster match carries this form, never the bare UUID. */
const UNIT_CAMPAIGN_ID = `UC#${UNIT_ID}#${UNIT_CAMPAIGN_UUID}`;

/** The campaign inventory snapshot, as fetched by UNIT_CAMPAIGN_INVENTORY. */
type InventorySnapshot = GqlUnitCampaignInventoryQuery['unitCampaignInventory'];

// Mock navigate — records every call AND performs the real navigation, so the
// tab-switch tests prove the clean path actually routes (and the Back /
// breadcrumb / Open Reports tests still assert the exact navigate arguments).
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

// Stub the inventory and Show & Sell sections: each renders a testid; the
// ones that receive a refetch callback also expose it as a "Changed" button,
// and the custody stub renders the roster and products it is handed. The
// stubs are inlined per factory because vi.mock factories are hoisted above
// the imports and cannot reference outer consts.
vi.mock('../src/components/inventory/InventoryPositionsSection', () => ({
  InventoryPositionsSection: ({ onChanged }: { onChanged: () => void }) => (
    <div data-testid="positions-section">
      <button data-testid="positions-section-changed" onClick={onChanged}>
        Changed
      </button>
    </div>
  ),
}));

vi.mock('../src/components/inventory/ScoutCustodySection', () => ({
  ScoutCustodySection: ({
    roster,
    products,
    onChanged,
  }: {
    roster: Array<{ profileId: string; sellerName?: string | null }>;
    products: Array<{ productId: string; productName: string; availableQty?: number }>;
    onChanged: () => void;
  }) => (
    <div data-testid="custody-section">
      {roster.map((member) => (
        <span key={member.profileId}>{member.sellerName ?? member.profileId}</span>
      ))}
      {products.map((product) => (
        <span key={product.productId} data-testid={`custody-product-${product.productId}`}>
          {`${product.productName}:${product.availableQty ?? 'unknown'}`}
        </span>
      ))}
      <button data-testid="custody-section-changed" onClick={onChanged}>
        Changed
      </button>
    </div>
  ),
}));

vi.mock('../src/components/inventory/InventoryMovementsSection', () => ({
  InventoryMovementsSection: () => <div data-testid="movements-section" />,
}));

vi.mock('../src/components/inventory/OrderFulfillmentSection', () => ({
  OrderFulfillmentSection: ({ onInventoryChanged }: { onInventoryChanged?: () => void }) => (
    <div data-testid="orders-section">
      <button data-testid="orders-section-changed" onClick={onInventoryChanged}>
        Inventory Changed
      </button>
    </div>
  ),
}));

// Stub the Show & Sells section: it renders the unit/campaign context it is
// handed and exposes its inventory-refresh callback as a "Changed" button so
// the tab test can assert both the props and the refetch wiring.
vi.mock('../src/components/showSell/ShowAndSellsSection', () => ({
  ShowAndSellsSection: ({
    unitId,
    unitCampaignId,
    unitTimezone,
    defaultSplitMethod,
    onInventoryChanged,
  }: {
    unitId: string;
    unitCampaignId: string;
    unitTimezone: string;
    defaultSplitMethod: string;
    onInventoryChanged?: () => void;
  }) => (
    <div data-testid="show-sells-section">
      <span data-testid="show-sells-unit-id">{unitId}</span>
      <span data-testid="show-sells-campaign-id">{unitCampaignId}</span>
      <span data-testid="show-sells-timezone">{unitTimezone}</span>
      <span data-testid="show-sells-split-default">{defaultSplitMethod}</span>
      <button data-testid="show-sells-section-changed" onClick={onInventoryChanged}>
        Inventory Changed
      </button>
    </div>
  ),
}));

// Stub the We Owe section: it renders the campaign id it is handed and
// exposes its refetch callback as a "Changed" button so the tab test can
// fire the page's refetchInventory.
vi.mock('../src/components/showSell/WeOweSection', () => ({
  WeOweSection: ({
    unitCampaignId,
    onInventoryChanged,
  }: {
    unitCampaignId: string;
    onInventoryChanged: () => void;
  }) => (
    <div data-testid="we-owe-section">
      <span data-testid="we-owe-campaign-id">{unitCampaignId}</span>
      <button data-testid="we-owe-section-changed" onClick={onInventoryChanged}>
        Changed
      </button>
    </div>
  ),
}));

// Stub the Scout Credits section: it renders the campaign id it is handed.
vi.mock('../src/components/showSell/ScoutCreditsSection', () => ({
  ScoutCreditsSection: ({ unitCampaignId }: { unitCampaignId: string }) => (
    <div data-testid="scout-credits-section">
      <span data-testid="scout-credits-campaign-id">{unitCampaignId}</span>
    </div>
  ),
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
type InventoryPositionRow = InventorySnapshot['positions'][number];

const makePosition = (overrides: Partial<InventoryPositionRow> = {}): InventoryPositionRow => ({
  __typename: 'InventoryPosition',
  productId: 'prod-1',
  productName: 'Popcorn',
  kernelPhysicalQty: 10,
  soldInPossessionQty: 0,
  sellableKernelQty: 10,
  assignedOpenQty: 0,
  unassignedKernelQty: 10,
  assignmentOverageQty: 0,
  withScoutQty: 0,
  totalUnitOwnedUndeliveredQty: 10,
  councilOnOrderQty: 0,
  unfulfilledIndividualQty: 0,
  uncoveredWeOweQty: 0,
  actualCouncilDemandQty: 10,
  physicalStockCouncilNeed: 10,
  afterAssignmentsCouncilNeed: 10,
  version: 1,
  ...overrides,
});

/** One Show & Sell event row; overrides replace individual fields. */
const makeShowAndSellEvent = (
  overrides: Partial<GqlShowAndSellFieldsFragment> = {},
): GqlShowAndSellFieldsFragment => ({
  __typename: 'ShowAndSell',
  showAndSellId: 'ss-1',
  unitId: UNIT_ID,
  unitCampaignId: UNIT_CAMPAIGN_ID,
  locationName: 'Springfield Armory',
  address: null,
  startAt: '2026-06-12T13:00:00.000Z',
  endAt: '2026-06-12T15:30:00.000Z',
  status: 'SCHEDULED',
  effectiveStatus: 'SCHEDULED',
  splitMethod: 'EQUAL',
  weOweEnabled: false,
  slots: [],
  productIds: ['prod-1'],
  approvedFinalizationId: null,
  latestFinalizationId: null,
  cancellationReason: null,
  version: 1,
  createdAt: '2026-01-01T00:00:00.000Z',
  updatedAt: '2026-01-02T00:00:00.000Z',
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

/** The event list with no events: the We Owe tab stays hidden. */
const getShowAndSellsEmptyMock: MockedResponse = {
  request: { query: UNIT_CAMPAIGN_SHOW_AND_SELLS, variables: { unitCampaignId: UNIT_CAMPAIGN_ID } },
  result: { data: { unitCampaignShowAndSells: [] } },
};

/** The event list with one We Owe-enabled event: the We Owe tab renders. */
const weOweEnabledShowAndSellsMock: MockedResponse = {
  request: { query: UNIT_CAMPAIGN_SHOW_AND_SELLS, variables: { unitCampaignId: UNIT_CAMPAIGN_ID } },
  result: { data: { unitCampaignShowAndSells: [makeShowAndSellEvent({ weOweEnabled: true })] } },
};

/**
 * Renders the page. Every render gets the UNIT_CAMPAIGN_SHOW_AND_SELLS mock
 * (an empty event list, so the We Owe tab stays hidden) appended unless the
 * test passes its own event-list mock first — MockLink matches mocks in
 * order, so a test-supplied mock wins. The URL carries the bare campaign UUID
 * segment; the optional tabSegment is the kebab-case :tab path segment, and
 * campaignSegment overrides the campaign segment (the legacy-composite
 * bookmark tests pass the UC%23 form).
 */
function renderPage(mocks: MockedResponse[], tabSegment = '', search = '', campaignSegment = UNIT_CAMPAIGN_UUID) {
  return render(
    <MockedProvider mocks={[...mocks, getShowAndSellsEmptyMock]}>
      <MemoryRouter initialEntries={[`/units/${UNIT_ID}/campaigns/${campaignSegment}${tabSegment === '' ? '' : `/${tabSegment}`}${search}`]}>
        <Routes>
          <Route path="/units/:unitId/campaigns/:unitCampaignId" element={<UnitCampaignDetailPage />} />
          <Route path="/units/:unitId/campaigns/:unitCampaignId/:tab" element={<UnitCampaignDetailPage />} />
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

describe('UnitCampaignDetailPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  test('renders a loading state while either query is in flight', () => {
    renderPage([getUnitMock, getInventoryMock]);
    expect(screen.getByRole('progressbar')).toBeInTheDocument();
  });

  test('renders the error alert when the unit query fails', async () => {
    renderPage([getUnitErrorMock, getInventoryMock]);
    await waitFor(() => {
      expect(
        screen.getByText(/Failed to load campaign inventory: unit query failed/),
      ).toBeInTheDocument();
    });
  });

  test('renders the error alert when the inventory query fails', async () => {
    renderPage([getUnitMock, getInventoryErrorMock]);
    await waitFor(() => {
      expect(
        screen.getByText(/Failed to load campaign inventory: inventory query failed/),
      ).toBeInTheDocument();
    });
  });

  test('renders the not-found state when the unit is null, and its action navigates back', async () => {
    const user = userEvent.setup();
    renderPage([getUnitNullMock, getInventoryMock]);

    await waitFor(() => {
      expect(screen.getByText('Campaign Inventory Not Found')).toBeInTheDocument();
    });
    expect(
      screen.getByText(`No unit with ID "${UNIT_ID}" exists, or you do not have access to it.`),
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /back to unit/i }));
    expect(mockNavigate).toHaveBeenCalledWith(`/units/${UNIT_ID}`);
  });

  test('renders the not-found state when the inventory snapshot is missing', async () => {
    renderPage([getUnitMock, getInventoryNullMock]);

    await waitFor(() => {
      expect(screen.getByText('Campaign Inventory Not Found')).toBeInTheDocument();
    });
    expect(
      screen.getByText(`No inventory snapshot is available for unit campaign "${UNIT_CAMPAIGN_ID}".`),
    ).toBeInTheDocument();
  });

  test('renders the not-found state when the campaign is not one of the unit campaigns', async () => {
    const otherCampaignUnitMock: MockedResponse = {
      request: { query: GET_UNIT, variables: { unitId: UNIT_ID } },
      result: { data: { unit: makeUnit({ campaigns: [makeCampaign({ unitCampaignId: 'UC#unit-1#uc-other' })] }) } },
    };
    renderPage([otherCampaignUnitMock, getInventoryMock]);

    await waitFor(() => {
      expect(screen.getByText('Campaign Inventory Not Found')).toBeInTheDocument();
    });
    expect(
      screen.getByText(`Campaign "${UNIT_CAMPAIGN_ID}" is not one of unit "${UNIT_ID}"'s campaigns.`),
    ).toBeInTheDocument();
  });

  test('the not-found state shows empty placeholders when the route carries no params', async () => {
    // Rendered outside a matching route, useParams has no ids; decodeUrlParam
    // falls back to the empty string in both messages instead of "undefined".
    render(
      <MockedProvider
        mocks={[
          { request: { query: GET_UNIT, variables: () => true }, result: { data: { unit: null } } },
          {
            request: { query: UNIT_CAMPAIGN_INVENTORY, variables: () => true },
            result: { data: { unitCampaignInventory: null } },
          },
        ]}
      >
        <MemoryRouter>
          <UnitCampaignDetailPage />
        </MemoryRouter>
      </MockedProvider>,
    );

    await waitFor(() => {
      expect(screen.getByText('Campaign Inventory Not Found')).toBeInTheDocument();
    });
    expect(
      screen.getByText('No unit with ID "" exists, or you do not have access to it.'),
    ).toBeInTheDocument();
  });

  test('renders the header, chip, tabs, breadcrumbs, and the stock section', async () => {
    renderPage([getUnitMock, getInventoryMock]);

    await waitFor(() => {
      expect(screen.getByTestId('positions-section')).toBeInTheDocument();
    });

    // Header: the campaign title, the unit subtitle, and the council-need chip.
    expect(screen.getByRole('heading', { name: 'Summer Campaign 2026' })).toBeInTheDocument();
    expect(screen.getAllByText('Springfield Troop 123')).toHaveLength(2); // breadcrumb + subtitle
    expect(screen.getByText('Physical Stock')).toBeInTheDocument();

    // Breadcrumbs: Units and the unit are links; the campaign is the current page.
    expect(screen.getByRole('button', { name: 'Units' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Springfield Troop 123' })).toBeInTheDocument();

    // The six tabs in workflow-priority order: Stock and Show & Sells lead.
    // We Owe is opt-in, so it stays hidden while no event has enabled it.
    expect(screen.getAllByRole('tab').map((tab) => tab.textContent?.trim())).toEqual([
      'Stock',
      'Show & Sells',
      'Scout Custody',
      'Order Fulfillment',
      'Scout Credits',
      'Movement History',
    ]);
    expect(screen.queryByRole('tab', { name: /we owe/i })).not.toBeInTheDocument();

    // The default Stock tab shows the positions section only: custody moved to
    // its own dedicated tab, and no other section renders underneath.
    expect(screen.getByTestId('positions-section')).toBeInTheDocument();
    expect(screen.queryByTestId('custody-section')).not.toBeInTheDocument();
    expect(screen.queryByTestId('movements-section')).not.toBeInTheDocument();
    expect(screen.queryByTestId('orders-section')).not.toBeInTheDocument();
    expect(screen.queryByTestId('show-sells-section')).not.toBeInTheDocument();
    expect(screen.queryByTestId('we-owe-section')).not.toBeInTheDocument();
    expect(screen.queryByTestId('scout-credits-section')).not.toBeInTheDocument();
  });

  test('the :tab path segment selects the initial tab', async () => {
    renderPage([getUnitMock, getInventoryMock], 'show-sells');

    await waitFor(() => {
      expect(screen.getByTestId('show-sells-section')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('positions-section')).not.toBeInTheDocument();
  });

  test('the retired inventory path segment is accepted as the Stock alias', async () => {
    renderPage([getUnitMock, getInventoryMock], 'inventory');

    await waitFor(() => {
      expect(screen.getByTestId('positions-section')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('custody-section')).not.toBeInTheDocument();
  });

  test('the retired camelCase showSells path segment is accepted as the show-sells alias', async () => {
    renderPage([getUnitMock, getInventoryMock], 'showSells');

    await waitFor(() => {
      expect(screen.getByTestId('show-sells-section')).toBeInTheDocument();
    });
  });

  test('the retired camelCase weOwe path segment is accepted as the we-owe alias', async () => {
    renderPage([getUnitMock, getInventoryMock], 'weOwe');

    await waitFor(() => {
      expect(screen.getByTestId('we-owe-section')).toBeInTheDocument();
    });
  });

  test('legacy ?tab= links redirect silently into the clean canonical path', async () => {
    // Bookmarks carrying ?tab= are replaced by the canonical segment — and the
    // retired 'inventory' spelling maps onto 'stock' on the way.
    renderPage([getUnitMock, getInventoryMock], '', '?tab=inventory');

    await waitFor(() => {
      expect(screen.getByTestId('location-path')).toHaveTextContent(
        `/units/${UNIT_ID}/campaigns/${UNIT_CAMPAIGN_UUID}/stock`,
      );
    });
    expect(await screen.findByTestId('positions-section')).toBeInTheDocument();
    expect(screen.queryByTestId('custody-section')).not.toBeInTheDocument();
  });

  test('legacy UC%23 composite bookmarks redirect to the bare-UUID path with no tab segment', async () => {
    // A legacy /units/:unitId/campaigns/UC%23<unitId>#<uuid> bookmark lands on
    // the canonical bare-UUID path immediately — no UC# lingers in the address
    // bar until a tab is clicked, and the canonical URL settles without a
    // redirect loop (the page renders behind it).
    renderPage([getUnitMock, getInventoryMock], '', '', `UC%23${UNIT_ID}%23${UNIT_CAMPAIGN_UUID}`);

    await waitFor(() => {
      expect(screen.getByTestId('location-path')).toHaveTextContent(
        new RegExp(`^/units/${UNIT_ID}/campaigns/${UNIT_CAMPAIGN_UUID}$`),
      );
    });
    expect(await screen.findByTestId('positions-section')).toBeInTheDocument();
  });

  test('legacy UC%23 composite bookmarks keep their :tab path segment', async () => {
    // The composite bookmark's tab segment survives canonicalization: the
    // redirect targets the bare-UUID path carrying the same :tab segment.
    renderPage([getUnitMock, getInventoryMock], 'orders', '', `UC%23${UNIT_ID}%23${UNIT_CAMPAIGN_UUID}`);

    await waitFor(() => {
      expect(screen.getByTestId('location-path')).toHaveTextContent(
        new RegExp(`^/units/${UNIT_ID}/campaigns/${UNIT_CAMPAIGN_UUID}/orders$`),
      );
    });
    expect(await screen.findByTestId('orders-section')).toBeInTheDocument();
  });

  test('an invalid :tab path segment falls back to the Stock tab', async () => {
    renderPage([getUnitMock, getInventoryMock], 'bogus');

    await waitFor(() => {
      expect(screen.getByTestId('positions-section')).toBeInTheDocument();
    });
  });

  test('switching tabs navigates to the clean kebab-case tab path with replace', async () => {
    const user = userEvent.setup();
    renderPage([getUnitMock, getInventoryMock]);

    await screen.findByTestId('positions-section');
    await user.click(screen.getByRole('tab', { name: /scout custody/i }));

    // The clean path segment replaces the current entry — no ?tab= query,
    // and the bare UUID segment (never the UC# composite).
    expect(mockNavigate).toHaveBeenCalledWith(`/units/${UNIT_ID}/campaigns/${UNIT_CAMPAIGN_UUID}/custody`, {
      replace: true,
    });
    // And the clean path actually routes: the custody section renders.
    await waitFor(() => {
      expect(screen.getByTestId('custody-section')).toBeInTheDocument();
    });
  });

  test('the Scout Custody tab renders the custody section independently of Stock', async () => {
    const user = userEvent.setup();
    renderPage([getUnitMock, getInventoryMock]);

    await screen.findByTestId('positions-section');
    expect(screen.queryByTestId('custody-section')).not.toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: /scout custody/i }));
    await waitFor(() => {
      expect(screen.getByTestId('custody-section')).toBeInTheDocument();
    });
    // The custody section receives each position's unassigned kernel stock as availableQty.
    expect(screen.getByTestId('custody-product-prod-1')).toHaveTextContent('Popcorn:10');
    expect(screen.queryByTestId('positions-section')).not.toBeInTheDocument();
  });

  test('the header unit name falls back to "Type Number" when displayName is null', async () => {
    const nullNameUnitMock: MockedResponse = {
      request: { query: GET_UNIT, variables: { unitId: UNIT_ID } },
      result: { data: { unit: makeUnit({ displayName: null }) } },
    };
    renderPage([nullNameUnitMock, getInventoryMock]);

    await waitFor(() => {
      expect(screen.getByTestId('positions-section')).toBeInTheDocument();
    });

    expect(screen.getByRole('heading', { name: 'Summer Campaign 2026' })).toBeInTheDocument();
    expect(screen.getAllByText('Troop 123')).toHaveLength(2); // breadcrumb + subtitle
  });

  test('the chip reads "After Assignments" for that council-need basis', async () => {
    const afterAssignmentsInventoryMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_INVENTORY, variables: { unitCampaignId: UNIT_CAMPAIGN_ID } },
      result: { data: { unitCampaignInventory: makeInventory({ councilNeedBasis: 'AFTER_ASSIGNMENTS' }) } },
    };
    renderPage([getUnitMock, afterAssignmentsInventoryMock]);

    await waitFor(() => {
      expect(screen.getByTestId('positions-section')).toBeInTheDocument();
    });
    expect(screen.getByText('After Assignments')).toBeInTheDocument();
  });

  // The Back button and the unit breadcrumb are separate tests: the real
  // navigation unmounts the page after the first click, so one test cannot
  // drive both.
  test('the Back button navigates to the unit page', async () => {
    const user = userEvent.setup();
    renderPage([getUnitMock, getInventoryMock]);

    await waitFor(() => {
      expect(screen.getByTestId('positions-section')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /back to unit/i }));
    expect(mockNavigate).toHaveBeenCalledWith(`/units/${UNIT_ID}`);
  });

  test('the unit breadcrumb navigates to the unit page', async () => {
    const user = userEvent.setup();
    renderPage([getUnitMock, getInventoryMock]);

    await waitFor(() => {
      expect(screen.getByTestId('positions-section')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: 'Springfield Troop 123' }));
    expect(mockNavigate).toHaveBeenCalledWith(`/units/${UNIT_ID}`);
  });

  test('the Units breadcrumb navigates to the units list', async () => {
    const user = userEvent.setup();
    renderPage([getUnitMock, getInventoryMock]);

    await waitFor(() => {
      expect(screen.getByTestId('positions-section')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: 'Units' }));
    expect(mockNavigate).toHaveBeenCalledWith('/units');
  });

  test('the Open Reports button renders and navigates to the clean campaign reports path', async () => {
    const user = userEvent.setup();
    renderPage([getUnitMock, getInventoryMock]);

    await waitFor(() => {
      expect(screen.getByTestId('open-unit-campaign-reports-button')).toBeInTheDocument();
    });
    expect(screen.getByTestId('open-unit-campaign-reports-button')).toHaveTextContent('Open Reports');

    await user.click(screen.getByTestId('open-unit-campaign-reports-button'));
    // Zero query params, zero UC# prefix: the bare UUID rides the path.
    expect(mockNavigate).toHaveBeenCalledWith(`/campaign-reports/unit/${UNIT_ID}/${UNIT_CAMPAIGN_UUID}`);
  });

  test('switching tabs renders the matching section', async () => {
    const user = userEvent.setup();
    renderPage([getUnitMock, getInventoryMock]);

    await waitFor(() => {
      expect(screen.getByTestId('positions-section')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('tab', { name: /movement history/i }));
    await waitFor(() => {
      expect(screen.getByTestId('movements-section')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('positions-section')).not.toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: /order fulfillment/i }));
    await waitFor(() => {
      expect(screen.getByTestId('orders-section')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('movements-section')).not.toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: /^stock$/i }));
    await waitFor(() => {
      expect(screen.getByTestId('positions-section')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('custody-section')).not.toBeInTheDocument();
  });

  test('the Show & Sells tab renders the section with the unit campaign context and refetches inventory on change', async () => {
    const user = userEvent.setup();
    const refetchInventoryMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_INVENTORY, variables: { unitCampaignId: UNIT_CAMPAIGN_ID } },
      result: { data: { unitCampaignInventory: makeInventory({ councilNeedBasis: 'AFTER_ASSIGNMENTS' }) } },
    };
    renderPage([getUnitMock, getInventoryMock, refetchInventoryMock]);

    await waitFor(() => {
      expect(screen.getByTestId('positions-section')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('show-sells-section')).not.toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: /show & sells/i }));
    await waitFor(() => {
      expect(screen.getByTestId('show-sells-section')).toBeInTheDocument();
    });
    expect(screen.getByTestId('show-sells-unit-id')).toHaveTextContent(UNIT_ID);
    // The section receives the RECONSTRUCTED database id, not the URL segment.
    expect(screen.getByTestId('show-sells-campaign-id')).toHaveTextContent(UNIT_CAMPAIGN_ID);
    expect(screen.getByTestId('show-sells-timezone')).toHaveTextContent('America/Chicago');
    expect(screen.getByTestId('show-sells-split-default')).toHaveTextContent('EQUAL');
    expect(screen.queryByTestId('positions-section')).not.toBeInTheDocument();

    await user.click(screen.getByTestId('show-sells-section-changed'));
    await waitFor(() => {
      expect(screen.getByText('After Assignments')).toBeInTheDocument();
    });
  });

  test('the We Owe tab appears once a campaign event has opted in', async () => {
    renderPage([getUnitMock, getInventoryMock, weOweEnabledShowAndSellsMock]);

    await screen.findByTestId('positions-section');
    await screen.findByRole('tab', { name: /we owe/i });

    // The full seven-tab order returns, with We Owe last.
    expect(screen.getAllByRole('tab').map((tab) => tab.textContent?.trim())).toEqual([
      'Stock',
      'Show & Sells',
      'Scout Custody',
      'Order Fulfillment',
      'Scout Credits',
      'Movement History',
      'We Owe',
    ]);
  });

  test('the We Owe tab appears from uncovered We Owe inventory even when the event list is empty', async () => {
    // Backstop: uncovered We Owe on a position reveals the tab immediately
    // from the inventory snapshot even though no event has opted in (the
    // event list stays the empty default mock).
    const uncoveredWeOweInventoryMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_INVENTORY, variables: { unitCampaignId: UNIT_CAMPAIGN_ID } },
      result: {
        data: { unitCampaignInventory: makeInventory({ positions: [makePosition({ uncoveredWeOweQty: 2 })] }) },
      },
    };
    renderPage([getUnitMock, uncoveredWeOweInventoryMock]);

    await screen.findByTestId('positions-section');
    expect(screen.getByRole('tab', { name: /we owe/i })).toBeInTheDocument();
    expect(screen.getAllByRole('tab').map((tab) => tab.textContent?.trim())).toEqual([
      'Stock',
      'Show & Sells',
      'Scout Custody',
      'Order Fulfillment',
      'Scout Credits',
      'Movement History',
      'We Owe',
    ]);
  });

  test('the We Owe tab appears from sold-in-possession inventory even when the event list query fails', async () => {
    // The backstop also covers the event-list failure: the query error never
    // blocks the page, and the position's sold-in-possession quantity alone
    // reveals the tab.
    const soldInPossessionInventoryMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_INVENTORY, variables: { unitCampaignId: UNIT_CAMPAIGN_ID } },
      result: {
        data: { unitCampaignInventory: makeInventory({ positions: [makePosition({ soldInPossessionQty: 1 })] }) },
      },
    };
    const showAndSellsErrorMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_SHOW_AND_SELLS, variables: { unitCampaignId: UNIT_CAMPAIGN_ID } },
      error: new Error('show and sells query failed'),
    };
    renderPage([getUnitMock, soldInPossessionInventoryMock, showAndSellsErrorMock]);

    await screen.findByTestId('positions-section');
    expect(screen.getByRole('tab', { name: /we owe/i })).toBeInTheDocument();
    expect(screen.queryByText(/Failed to load campaign inventory/)).not.toBeInTheDocument();
  });

  test('the We Owe tab appears when the /we-owe path segment is opened directly, even without an opted-in event', async () => {
    renderPage([getUnitMock, getInventoryMock], 'we-owe');

    await waitFor(() => {
      expect(screen.getByTestId('we-owe-section')).toBeInTheDocument();
    });
    expect(screen.getByRole('tab', { name: /we owe/i })).toBeInTheDocument();
  });

  test('the We Owe tab renders the section and its change refetches the inventory', async () => {
    const user = userEvent.setup();
    // MockLink consumes each mock once: the third serves the event list with
    // an opted-in event (so the We Owe tab renders), and the fourth serves the
    // refetch triggered by the section's onInventoryChanged.
    const refetchInventoryMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_INVENTORY, variables: { unitCampaignId: UNIT_CAMPAIGN_ID } },
      result: { data: { unitCampaignInventory: makeInventory({ councilNeedBasis: 'AFTER_ASSIGNMENTS' }) } },
    };

    renderPage([getUnitMock, getInventoryMock, weOweEnabledShowAndSellsMock, refetchInventoryMock]);

    await waitFor(() => {
      expect(screen.getByTestId('positions-section')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('we-owe-section')).not.toBeInTheDocument();

    await user.click(await screen.findByRole('tab', { name: /we owe/i }));
    await waitFor(() => {
      expect(screen.getByTestId('we-owe-section')).toBeInTheDocument();
    });
    expect(screen.getByTestId('we-owe-campaign-id')).toHaveTextContent(UNIT_CAMPAIGN_ID);
    expect(screen.queryByTestId('positions-section')).not.toBeInTheDocument();

    await user.click(screen.getByTestId('we-owe-section-changed'));

    await waitFor(() => {
      expect(screen.getByText('After Assignments')).toBeInTheDocument();
    });
  });

  test('a background inventory refetch never unmounts the active tab or shows full-page loading', async () => {
    const user = userEvent.setup();
    const delayedRefetchMock: MockedResponse = {
      ...getInventoryMock,
      delay: 300,
      result: { data: { unitCampaignInventory: makeInventory({ councilNeedBasis: 'AFTER_ASSIGNMENTS' }) } },
    };
    renderPage([getUnitMock, getInventoryMock, delayedRefetchMock]);

    await screen.findByTestId('positions-section');
    await user.click(screen.getByRole('tab', { name: /order fulfillment/i }));
    await screen.findByTestId('orders-section');

    await user.click(screen.getByTestId('orders-section-changed'));

    // While the refetch is in flight, the active tab stays mounted and no full-page spinner appears.
    expect(screen.getByTestId('orders-section')).toBeInTheDocument();
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Summer Campaign 2026' })).toBeInTheDocument();

    // Once it completes, the view updates in place without ever having unmounted the tab.
    await screen.findByText('After Assignments');
    expect(screen.getByTestId('orders-section')).toBeInTheDocument();
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
  });

  test('OrderFulfillmentSection onInventoryChanged refetches inventory and swallows refetch rejections', async () => {
    const user = userEvent.setup();
    const errorRefetchMock: MockedResponse = {
      ...getInventoryMock,
      error: new Error('inventory refetch refused'),
    };
    renderPage([getUnitMock, getInventoryMock, errorRefetchMock]);

    await screen.findByTestId('positions-section');
    await user.click(screen.getByRole('tab', { name: /order fulfillment/i }));
    await screen.findByTestId('orders-section');

    // A rejecting refetch must be caught (no unhandled rejection) and keep the tab mounted.
    await user.click(screen.getByTestId('orders-section-changed'));
    await new Promise((resolve) => setTimeout(resolve, 50));
    await waitFor(() => {
      expect(screen.getByTestId('orders-section')).toBeInTheDocument();
    });
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
  });

  test('the Scout Credits tab renders the section with the unit campaign id', async () => {
    const user = userEvent.setup();
    renderPage([getUnitMock, getInventoryMock]);

    await waitFor(() => {
      expect(screen.getByTestId('positions-section')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('scout-credits-section')).not.toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: /scout credits/i }));
    await waitFor(() => {
      expect(screen.getByTestId('scout-credits-section')).toBeInTheDocument();
    });
    expect(screen.getByTestId('scout-credits-campaign-id')).toHaveTextContent(UNIT_CAMPAIGN_ID);
    expect(screen.queryByTestId('positions-section')).not.toBeInTheDocument();
  });

  test('the custody roster only carries the campaign ACTIVE members', async () => {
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
    renderPage([rosterUnitMock, getInventoryMock]);

    await screen.findByTestId('positions-section');
    await user.click(screen.getByRole('tab', { name: /scout custody/i }));
    await waitFor(() => {
      expect(screen.getByTestId('custody-section')).toBeInTheDocument();
    });
    expect(screen.getByText('Alice Seller')).toBeInTheDocument();
    expect(screen.queryByText('Bob Seller')).not.toBeInTheDocument();
  });

  test('a section change refetches the inventory and updates the chip', async () => {
    const user = userEvent.setup();
    // MockLink consumes each mock once: the first serves the initial query,
    // the second serves the refetch triggered by the section's onChanged.
    const refetchInventoryMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_INVENTORY, variables: { unitCampaignId: UNIT_CAMPAIGN_ID } },
      result: { data: { unitCampaignInventory: makeInventory({ councilNeedBasis: 'AFTER_ASSIGNMENTS' }) } },
    };

    renderPage([getUnitMock, getInventoryMock, refetchInventoryMock]);

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Summer Campaign 2026' })).toBeInTheDocument();
    });
    expect(screen.getByText('Physical Stock')).toBeInTheDocument();

    await user.click(screen.getByTestId('positions-section-changed'));

    await waitFor(() => {
      expect(screen.getByText('After Assignments')).toBeInTheDocument();
    });
  });
});