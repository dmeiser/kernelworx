/**
 * Tests for ShowAndSellDetailPage (Show & Sell, slice 3).
 *
 * Covers the three query states (GET_UNIT, UNIT_CAMPAIGN_INVENTORY, and
 * SHOW_AND_SELL_SCHEDULE: loading / error / not-found), the four not-found
 * branches (a missing unit, a campaign that is not in the unit's roster, a
 * missing inventory snapshot, and a missing schedule), the header (the event's
 * location name, the start-end window + timezone + optional-address subtitle,
 * the effective-status chip, the "Type Number" unit-name fallback, and back
 * navigation), the breadcrumbs, the three tabs and tab switching, the
 * ACTIVE-only roster handed to the slots section, and the schedule + inventory
 * refetch triggered by a section's onChanged. The sections are stubbed here;
 * each has its own test file.
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { ShowAndSellDetailPage } from '../src/pages/ShowAndSellDetailPage';
import { GET_UNIT } from '../src/lib/unitGraphql';
import { UNIT_CAMPAIGN_INVENTORY } from '../src/lib/inventoryGraphql';
import { SHOW_AND_SELL_SCHEDULE } from '../src/lib/showAndSellGraphql';
import type {
  GqlUnitCampaign,
  GqlUnitCampaignMembership,
  GqlUnitFieldsFragment,
  GqlUnitCampaignInventoryQuery,
  GqlShowAndSellFieldsFragment,
  GqlShowAndSellScheduleQuery,
} from '../src/types';

const UNIT_ID = 'unit-1';
const UNIT_CAMPAIGN_ID = 'uc-1';
const SHOW_AND_SELL_ID = 'ss-1';

/** The campaign inventory snapshot, as fetched by UNIT_CAMPAIGN_INVENTORY. */
type InventorySnapshot = GqlUnitCampaignInventoryQuery['unitCampaignInventory'];
/** The schedule snapshot, as fetched by SHOW_AND_SELL_SCHEDULE. */
type ScheduleSnapshot = GqlShowAndSellScheduleQuery['showAndSellSchedule'];
/** One inventory position row. */
type PositionRow = InventorySnapshot['positions'][number];

// Mock navigate
const mockNavigate = vi.fn();
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom');
  return {
    ...actual,
    useNavigate: () => mockNavigate,
  };
});

// Stub the three Show & Sell sections: each renders a testid; the allocations
// stub also renders the position count it is handed (so the inventory refetch
// is observable) and every stub exposes its onChanged callback as a "Changed"
// button. The stubs are inlined per factory because vi.mock factories are
// hoisted above the imports and cannot reference outer consts.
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
  EventWorkSection: ({ onChanged }: { onChanged: () => void }) => (
    <div data-testid="work-section">
      <button data-testid="work-section-changed" onClick={onChanged}>
        Changed
      </button>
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
const makePosition = (overrides: Partial<PositionRow> = {}): PositionRow => ({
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

/** One Show & Sell event; overrides replace individual fields. */
const makeEvent = (overrides: Partial<GqlShowAndSellFieldsFragment> = {}): GqlShowAndSellFieldsFragment => ({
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
  weOweEnabled: false,
  productIds: ['prod-1'],
  approvedFinalizationId: null,
  latestFinalizationId: null,
  cancellationReason: null,
  version: 1,
  createdAt: '2026-01-01T00:00:00.000Z',
  updatedAt: '2026-01-02T00:00:00.000Z',
  slots: [],
  ...overrides,
});

/** A schedule snapshot; overrides replace individual fields. */
const makeSchedule = (overrides: Partial<ScheduleSnapshot> = {}): ScheduleSnapshot => ({
  __typename: 'ShowAndSellScheduleDetail',
  unitTimezone: 'America/Chicago',
  event: makeEvent(),
  allocations: [],
  signups: [],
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

const getScheduleMock: MockedResponse = {
  request: { query: SHOW_AND_SELL_SCHEDULE, variables: { showAndSellId: SHOW_AND_SELL_ID } },
  result: { data: { showAndSellSchedule: makeSchedule() } },
};

const getScheduleNullMock: MockedResponse = {
  request: { query: SHOW_AND_SELL_SCHEDULE, variables: { showAndSellId: SHOW_AND_SELL_ID } },
  result: { data: { showAndSellSchedule: null } },
};

const getScheduleErrorMock: MockedResponse = {
  request: { query: SHOW_AND_SELL_SCHEDULE, variables: { showAndSellId: SHOW_AND_SELL_ID } },
  error: new Error('schedule query failed'),
};

function renderPage(mocks: MockedResponse[]) {
  return render(
    <MockedProvider mocks={mocks}>
      <MemoryRouter initialEntries={[`/units/${UNIT_ID}/campaigns/${UNIT_CAMPAIGN_ID}/show-sells/${SHOW_AND_SELL_ID}`]}>
        <Routes>
          <Route
            path="/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId"
            element={<ShowAndSellDetailPage />}
          />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );
}

describe('ShowAndSellDetailPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  test('renders a loading state while any query is in flight', () => {
    renderPage([getUnitMock, getInventoryMock, getScheduleMock]);
    expect(screen.getByRole('progressbar')).toBeInTheDocument();
  });

  test('renders the error alert when the unit query fails', async () => {
    renderPage([getUnitErrorMock, getInventoryMock, getScheduleMock]);
    await waitFor(() => {
      expect(
        screen.getByText(/Failed to load Show & Sell schedule: unit query failed/),
      ).toBeInTheDocument();
    });
  });

  test('renders the error alert when the inventory query fails', async () => {
    renderPage([getUnitMock, getInventoryErrorMock, getScheduleMock]);
    await waitFor(() => {
      expect(
        screen.getByText(/Failed to load Show & Sell schedule: inventory query failed/),
      ).toBeInTheDocument();
    });
  });

  test('renders the error alert when the schedule query fails', async () => {
    renderPage([getUnitMock, getInventoryMock, getScheduleErrorMock]);
    await waitFor(() => {
      expect(
        screen.getByText(/Failed to load Show & Sell schedule: schedule query failed/),
      ).toBeInTheDocument();
    });
  });

  test('renders the not-found state when the unit is null, and its action navigates back', async () => {
    const user = userEvent.setup();
    renderPage([getUnitNullMock, getInventoryMock, getScheduleMock]);

    await waitFor(() => {
      expect(screen.getByText('Show & Sell Not Found')).toBeInTheDocument();
    });
    expect(
      screen.getByText(`No unit with ID "${UNIT_ID}" exists, or you do not have access to it.`),
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /back to campaign/i }));
    expect(mockNavigate).toHaveBeenCalledWith(`/units/${UNIT_ID}/campaigns/${UNIT_CAMPAIGN_ID}`);
  });

  test('renders the not-found state when the campaign is not one of the unit campaigns', async () => {
    const otherCampaignUnitMock: MockedResponse = {
      request: { query: GET_UNIT, variables: { unitId: UNIT_ID } },
      result: { data: { unit: makeUnit({ campaigns: [makeCampaign({ unitCampaignId: 'uc-other' })] }) } },
    };
    renderPage([otherCampaignUnitMock, getInventoryMock, getScheduleMock]);

    await waitFor(() => {
      expect(screen.getByText('Show & Sell Not Found')).toBeInTheDocument();
    });
    expect(
      screen.getByText(`Campaign "${UNIT_CAMPAIGN_ID}" is not one of unit "${UNIT_ID}"'s campaigns.`),
    ).toBeInTheDocument();
  });

  test('renders the not-found state when the inventory snapshot is missing', async () => {
    renderPage([getUnitMock, getInventoryNullMock, getScheduleMock]);

    await waitFor(() => {
      expect(screen.getByText('Show & Sell Not Found')).toBeInTheDocument();
    });
    expect(
      screen.getByText(`No inventory snapshot is available for unit campaign "${UNIT_CAMPAIGN_ID}".`),
    ).toBeInTheDocument();
  });

  test('renders the not-found state when the schedule is missing', async () => {
    renderPage([getUnitMock, getInventoryMock, getScheduleNullMock]);

    await waitFor(() => {
      expect(screen.getByText('Show & Sell Not Found')).toBeInTheDocument();
    });
    expect(
      screen.getByText(`No Show & Sell schedule is available for event "${SHOW_AND_SELL_ID}".`),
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
            request: { query: SHOW_AND_SELL_SCHEDULE, variables: () => true },
            result: { data: { showAndSellSchedule: null } },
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

  test('renders the header, chip, tabs, breadcrumbs, and the allocations section', async () => {
    renderPage([getUnitMock, getInventoryMock, getScheduleMock]);

    await waitFor(() => {
      expect(screen.getByTestId('allocations-section')).toBeInTheDocument();
    });

    // Header: the event location name, the effective-status chip, and the
    // subtitle carrying the unit timezone and the event address.
    expect(screen.getByRole('heading', { name: 'Springfield Armory' })).toBeInTheDocument();
    expect(screen.getByText('SCHEDULED')).toBeInTheDocument();
    const subtitle = screen.getByText(/America\/Chicago/);
    expect(subtitle).toHaveTextContent('123 Main St');

    // Breadcrumbs: Units, the unit, and the campaign are links; the event is the
    // current page (plain text).
    expect(screen.getByRole('button', { name: 'Units' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Springfield Troop 123' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Summer Campaign 2026' })).toBeInTheDocument();

    // The three tabs, with the allocations tab active by default.
    expect(screen.getByRole('tab', { name: /allocations/i })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /slots & signups/i })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /work confirmation/i })).toBeInTheDocument();

    // The allocations tab shows the allocations section only.
    expect(screen.queryByTestId('slots-section')).not.toBeInTheDocument();
    expect(screen.queryByTestId('work-section')).not.toBeInTheDocument();
  });

  test('the header unit name falls back to "Type Number" when displayName is null', async () => {
    const nullNameUnitMock: MockedResponse = {
      request: { query: GET_UNIT, variables: { unitId: UNIT_ID } },
      result: { data: { unit: makeUnit({ displayName: null }) } },
    };
    renderPage([nullNameUnitMock, getInventoryMock, getScheduleMock]);

    await waitFor(() => {
      expect(screen.getByTestId('allocations-section')).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: 'Troop 123' })).toBeInTheDocument();
  });

  test('the subtitle omits the address when the event has none', async () => {
    const noAddressScheduleMock: MockedResponse = {
      request: { query: SHOW_AND_SELL_SCHEDULE, variables: { showAndSellId: SHOW_AND_SELL_ID } },
      result: { data: { showAndSellSchedule: makeSchedule({ event: makeEvent({ address: null }) }) } },
    };
    renderPage([getUnitMock, getInventoryMock, noAddressScheduleMock]);

    await waitFor(() => {
      expect(screen.getByTestId('allocations-section')).toBeInTheDocument();
    });
    const subtitle = screen.getByText(/America\/Chicago/);
    expect(subtitle).toHaveTextContent('America/Chicago');
    expect(subtitle).not.toHaveTextContent('123 Main St');
  });

  test('the breadcrumbs and the Back button navigate to the units, unit, and campaign pages', async () => {
    const user = userEvent.setup();
    renderPage([getUnitMock, getInventoryMock, getScheduleMock]);

    await waitFor(() => {
      expect(screen.getByTestId('allocations-section')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: 'Units' }));
    expect(mockNavigate).toHaveBeenCalledWith('/units');

    await user.click(screen.getByRole('button', { name: 'Springfield Troop 123' }));
    expect(mockNavigate).toHaveBeenCalledWith(`/units/${UNIT_ID}`);

    await user.click(screen.getByRole('button', { name: 'Summer Campaign 2026' }));
    expect(mockNavigate).toHaveBeenCalledWith(`/units/${UNIT_ID}/campaigns/${UNIT_CAMPAIGN_ID}`);

    await user.click(screen.getByRole('button', { name: /back to campaign/i }));
    expect(mockNavigate).toHaveBeenCalledWith(`/units/${UNIT_ID}/campaigns/${UNIT_CAMPAIGN_ID}`);
  });

  test('switching tabs renders the matching section', async () => {
    const user = userEvent.setup();
    renderPage([getUnitMock, getInventoryMock, getScheduleMock]);

    await waitFor(() => {
      expect(screen.getByTestId('allocations-section')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('tab', { name: /slots & signups/i }));
    await waitFor(() => {
      expect(screen.getByTestId('slots-section')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('allocations-section')).not.toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: /work confirmation/i }));
    await waitFor(() => {
      expect(screen.getByTestId('work-section')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('slots-section')).not.toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: /allocations/i }));
    await waitFor(() => {
      expect(screen.getByTestId('allocations-section')).toBeInTheDocument();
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
    renderPage([rosterUnitMock, getInventoryMock, getScheduleMock]);

    await waitFor(() => {
      expect(screen.getByTestId('allocations-section')).toBeInTheDocument();
    });
    await user.click(screen.getByRole('tab', { name: /slots & signups/i }));

    await waitFor(() => {
      expect(screen.getByTestId('slots-section')).toBeInTheDocument();
    });
    expect(screen.getByTestId('slots-timezone')).toHaveTextContent('America/Chicago');
    expect(screen.getByText('Alice Seller')).toBeInTheDocument();
    expect(screen.queryByText('Bob Seller')).not.toBeInTheDocument();
  });

  test('a section change refetches the schedule and inventory', async () => {
    const user = userEvent.setup();
    // MockLink consumes each mock once: the schedule and inventory refetch
    // mocks serve the second fetch triggered by the section's onChanged.
    const scheduleRefetchMock: MockedResponse = {
      request: { query: SHOW_AND_SELL_SCHEDULE, variables: { showAndSellId: SHOW_AND_SELL_ID } },
      result: { data: { showAndSellSchedule: makeSchedule({ event: makeEvent({ locationName: 'Riverside Community Center' }) }) } },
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

    renderPage([getUnitMock, getInventoryMock, getScheduleMock, scheduleRefetchMock, inventoryRefetchMock]);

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
});
