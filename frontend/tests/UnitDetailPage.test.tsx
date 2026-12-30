/**
 * Tests for UnitDetailPage (Show & Sell, slice 2).
 *
 * Covers the GET_UNIT query states (loading / error / not-found), the page
 * header (display name with "Type Number" fallback, back navigation), the four
 * tab labels, tab switching, the ?tab= URL persistence (initial tab from the
 * URL, invalid fallback, and tab clicks updating the query while preserving
 * other parameters), and the shared refresh callback every section receives.
 * The four sections are stubbed here; each has its own test file.
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { MemoryRouter, Routes, Route, useLocation } from 'react-router-dom';
import { UnitDetailPage } from '../src/pages/UnitDetailPage';
import { GET_UNIT } from '../src/lib/unitGraphql';

const UNIT_ID = 'unit-1';

// Mock navigate
const mockNavigate = vi.fn();
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom');
  return {
    ...actual,
    useNavigate: () => mockNavigate,
  };
});

// Stub the four sections: each renders its testid plus the unit's display
// name, and exposes the onUnitChanged refresh callback as a button. The stubs
// are inlined per factory because vi.mock factories are hoisted above the
// imports and cannot reference outer consts.
vi.mock('../src/components/units/UnitSettingsSection', () => ({
  UnitSettingsSection: ({
    unit,
    onUnitChanged,
  }: {
    unit: { displayName?: string | null };
    onUnitChanged: () => void;
  }) => (
    <div data-testid="settings-section">
      {`settings-section: ${unit.displayName ?? ''}`}
      <button data-testid="settings-section-changed" onClick={onUnitChanged}>
        Changed
      </button>
    </div>
  ),
}));

vi.mock('../src/components/units/UnitAccessSection', () => ({
  UnitAccessSection: ({
    unit,
    onUnitChanged,
  }: {
    unit: { displayName?: string | null };
    onUnitChanged: () => void;
  }) => (
    <div data-testid="access-section">
      {`access-section: ${unit.displayName ?? ''}`}
      <button data-testid="access-section-changed" onClick={onUnitChanged}>
        Changed
      </button>
    </div>
  ),
}));

vi.mock('../src/components/units/UnitPaymentMethodsSection', () => ({
  UnitPaymentMethodsSection: ({
    unit,
    onUnitChanged,
  }: {
    unit: { displayName?: string | null };
    onUnitChanged: () => void;
  }) => (
    <div data-testid="payments-section">
      {`payments-section: ${unit.displayName ?? ''}`}
      <button data-testid="payments-section-changed" onClick={onUnitChanged}>
        Changed
      </button>
    </div>
  ),
}));

vi.mock('../src/components/units/UnitCampaignsSection', () => ({
  UnitCampaignsSection: ({
    unit,
    onUnitChanged,
  }: {
    unit: { displayName?: string | null };
    onUnitChanged: () => void;
  }) => (
    <div data-testid="campaigns-section">
      {`campaigns-section: ${unit.displayName ?? ''}`}
      <button data-testid="campaigns-section-changed" onClick={onUnitChanged}>
        Changed
      </button>
    </div>
  ),
}));

/** A full unit-fragment record; overrides replace individual fields. */
const makeUnit = (overrides: Record<string, unknown> = {}) => ({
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
  campaigns: [],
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
  error: new Error('query failed'),
};

function renderPage(mocks: MockedResponse[], unitId = UNIT_ID, search = '') {
  return render(
    <MockedProvider mocks={mocks}>
      <MemoryRouter initialEntries={[`/units/${unitId}${search}`]}>
        <Routes>
          <Route path="/units/:unitId" element={<UnitDetailPage />} />
        </Routes>
        <LocationSearchProbe />
      </MemoryRouter>
    </MockedProvider>,
  );
}

/** Renders the current location's search string so ?tab= persistence is assertable. */
const LocationSearchProbe = () => {
  const location = useLocation();
  return <div data-testid="location-search">{location.search}</div>;
};

describe('UnitDetailPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  test('renders a loading state while the query is in flight', () => {
    renderPage([getUnitMock]);
    expect(screen.getByRole('progressbar')).toBeInTheDocument();
  });

  test('renders the query error as an alert', async () => {
    renderPage([getUnitErrorMock]);
    await waitFor(() => {
      expect(screen.getByText(/Failed to load unit: query failed/i)).toBeInTheDocument();
    });
  });

  test('renders the not-found state when the unit is null', async () => {
    const user = userEvent.setup();
    renderPage([getUnitNullMock]);

    await waitFor(() => {
      expect(screen.getByText('Unit Not Found')).toBeInTheDocument();
    });
    expect(screen.getByText(`No unit with ID "${UNIT_ID}" exists, or you do not have access to it.`)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /back to units/i }));
    expect(mockNavigate).toHaveBeenCalledWith('/units');
  });

  test('the not-found state shows the unknown placeholder when the route carries no unit id', async () => {
    // Rendered outside a :unitId route, useParams has no unitId; the message
    // falls back to the "(unknown)" placeholder instead of "undefined".
    render(
      <MockedProvider
        mocks={[{ request: { query: GET_UNIT, variables: () => true }, result: { data: { unit: null } } }]}
      >
        <MemoryRouter>
          <UnitDetailPage />
        </MemoryRouter>
      </MockedProvider>,
    );

    await waitFor(() => {
      expect(screen.getByText('Unit Not Found')).toBeInTheDocument();
    });
    expect(
      screen.getByText('No unit with ID "(unknown)" exists, or you do not have access to it.'),
    ).toBeInTheDocument();
  });

  test('renders the page header with the display name and metadata subtitle', async () => {
    renderPage([getUnitMock]);

    await waitFor(() => {
      expect(screen.getByTestId('settings-section')).toBeInTheDocument();
    });

    expect(screen.getByRole('heading', { name: 'Springfield Troop 123' })).toBeInTheDocument();
    expect(screen.getByText('Troop 123 · Springfield, IL')).toBeInTheDocument();
  });

  test('the header display name falls back to "Type Number"', async () => {
    renderPage([
      {
        request: { query: GET_UNIT, variables: { unitId: UNIT_ID } },
        result: { data: { unit: makeUnit({ displayName: null }) } },
      },
    ]);

    await waitFor(() => {
      expect(screen.getByTestId('settings-section')).toBeInTheDocument();
    });

    expect(screen.getByRole('heading', { name: 'Troop 123' })).toBeInTheDocument();
  });

  test('the Back button navigates to the units list', async () => {
    const user = userEvent.setup();
    renderPage([getUnitMock]);

    await waitFor(() => {
      expect(screen.getByTestId('settings-section')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /back to units/i }));
    expect(mockNavigate).toHaveBeenCalledWith('/units');
  });

  test('renders the four section tabs', async () => {
    renderPage([getUnitMock]);

    await waitFor(() => {
      expect(screen.getByRole('tab', { name: /settings/i })).toBeInTheDocument();
    });

    expect(screen.getByRole('tab', { name: /unit admins & invites/i })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /payment methods/i })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /campaigns/i })).toBeInTheDocument();
  });

  test('switching tabs renders the matching section', async () => {
    const user = userEvent.setup();
    renderPage([getUnitMock]);

    await waitFor(() => {
      expect(screen.getByTestId('settings-section')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('access-section')).not.toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: /unit admins & invites/i }));
    await waitFor(() => {
      expect(screen.getByTestId('access-section')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('tab', { name: /payment methods/i }));
    await waitFor(() => {
      expect(screen.getByTestId('payments-section')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('tab', { name: /campaigns/i }));
    await waitFor(() => {
      expect(screen.getByTestId('campaigns-section')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('tab', { name: /^settings$/i }));
    await waitFor(() => {
      expect(screen.getByTestId('settings-section')).toBeInTheDocument();
    });
  });

  test('the ?tab= URL parameter selects the initial tab', async () => {
    renderPage([getUnitMock], UNIT_ID, '?tab=campaigns');

    await waitFor(() => {
      expect(screen.getByTestId('campaigns-section')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('settings-section')).not.toBeInTheDocument();
    expect(screen.queryByTestId('access-section')).not.toBeInTheDocument();
  });

  test('an invalid ?tab= value falls back to the Settings tab', async () => {
    renderPage([getUnitMock], UNIT_ID, '?tab=bogus');

    await waitFor(() => {
      expect(screen.getByTestId('settings-section')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('campaigns-section')).not.toBeInTheDocument();
  });

  test('switching tabs persists the tab in the URL query, preserving other parameters', async () => {
    const user = userEvent.setup();
    renderPage([getUnitMock], UNIT_ID, '?keep=me');

    await waitFor(() => {
      expect(screen.getByTestId('settings-section')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('tab', { name: /campaigns/i }));

    await waitFor(() => {
      expect(screen.getByTestId('location-search')).toHaveTextContent('tab=campaigns');
    });
    expect(screen.getByTestId('location-search')).toHaveTextContent('keep=me');
  });

  test('a section refresh refetches the unit and updates the header', async () => {
    const user = userEvent.setup();
    // MockLink consumes each mock once: the first serves the initial query,
    // the second serves the refetch triggered by onUnitChanged.
    const refetchMock: MockedResponse = {
      request: { query: GET_UNIT, variables: { unitId: UNIT_ID } },
      result: {
        data: { unit: makeUnit({ displayName: 'Renamed Troop', version: 4 }) },
      },
    };

    renderPage([getUnitMock, refetchMock]);

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Springfield Troop 123' })).toBeInTheDocument();
    });

    await user.click(screen.getByTestId('settings-section-changed'));

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Renamed Troop' })).toBeInTheDocument();
    });
  });

  test('background refetch keeps active tab mounted while loading and surfaces refetch errors non-destructively', async () => {
    const user = userEvent.setup();
    const delayedRefetchErrorMock: MockedResponse = {
      request: { query: GET_UNIT, variables: { unitId: UNIT_ID } },
      error: new Error('refetch boom'),
      delay: 50,
    };

    renderPage([getUnitMock, delayedRefetchErrorMock]);

    await waitFor(() => {
      expect(screen.getByTestId('settings-section')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('tab', { name: /campaigns/i }));
    await waitFor(() => {
      expect(screen.getByTestId('campaigns-section')).toBeInTheDocument();
    });

    await user.click(screen.getByTestId('campaigns-section-changed'));

    // Active tab stays mounted even while refetch is in flight.
    expect(screen.getByTestId('campaigns-section')).toBeInTheDocument();
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText(/Failed to refresh unit: refetch boom/i)).toBeInTheDocument();
    });
    expect(screen.getByTestId('campaigns-section')).toBeInTheDocument();
  });
});
