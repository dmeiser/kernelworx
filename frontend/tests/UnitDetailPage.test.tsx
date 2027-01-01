/**
 * Tests for UnitDetailPage (Show & Sell, slice 2; reports reorg Lane R1-A).
 *
 * Covers the GET_UNIT query states (loading / error / not-found), the page
 * header (display name with "Type Number" fallback, back navigation), the five
 * tab labels, tab switching, the clean path-segment tab persistence
 * (/units/:unitId/:tab — the initial tab from the path, invalid fallback,
 * legacy ?tab= redirect into the clean path, and tab clicks navigating to the
 * clean replace path with zero query strings), the Reports tab's campaign-scoped
 * route (/units/:unitId/reports/:unitCampaignId pre-selects the campaign and
 * canonicalizes a legacy UC%23 composite segment onto the bare UUID), and the
 * shared refresh callback every section receives. The five sections
 * are stubbed here; each has its own test file.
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

// Mock navigate — records every call AND performs the real navigation, so the
// tab-switch tests prove the clean path actually routes (and the Back button
// tests still assert the exact navigate arguments).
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

// The Reports section carries the campaign param and the selection callback;
// the stub echoes the param and exposes a pick that invokes the callback with
// a composite id, so the page's canonical-bare-UUID navigation is assertable.
vi.mock('../src/components/units/UnitReportsSection', () => ({
  UnitReportsSection: ({
    selectedCampaignParam,
    onSelectCampaign,
  }: {
    selectedCampaignParam?: string;
    onSelectCampaign?: (unitCampaignId: string) => void;
  }) => (
    <div data-testid="reports-section">
      {`reports-section: ${selectedCampaignParam ?? 'none'}`}
      <button data-testid="reports-section-pick" onClick={() => onSelectCampaign?.('UC#unit-1#camp-2')}>
        Pick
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

function renderPage(mocks: MockedResponse[], unitId = UNIT_ID, tabSegment = '', search = '') {
  return renderAtPath(mocks, `/units/${unitId}${tabSegment === '' ? '' : `/${tabSegment}`}${search}`);
}

/** Renders the page at an arbitrary path over the three unit routes the
 * pathless layout route in AuthedRoutes mounts (the reports route carries the
 * bare campaign UUID segment). */
function renderAtPath(mocks: MockedResponse[], entry: string) {
  return render(
    <MockedProvider mocks={mocks}>
      <MemoryRouter initialEntries={[entry]}>
        <Routes>
          <Route path="/units/:unitId" element={<UnitDetailPage />} />
          <Route path="/units/:unitId/:tab" element={<UnitDetailPage />} />
          <Route path="/units/:unitId/reports/:unitCampaignId" element={<UnitDetailPage />} />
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

  test('renders the five section tabs', async () => {
    renderPage([getUnitMock]);

    await waitFor(() => {
      expect(screen.getByRole('tab', { name: /settings/i })).toBeInTheDocument();
    });

    expect(screen.getByRole('tab', { name: /unit admins & invites/i })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /payment methods/i })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /campaigns/i })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /^reports$/i })).toBeInTheDocument();
  });

  test('switching to the Reports tab navigates to the clean reports path', async () => {
    const user = userEvent.setup();
    renderPage([getUnitMock]);

    await waitFor(() => {
      expect(screen.getByTestId('settings-section')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('tab', { name: /^reports$/i }));

    // The clean path replaces the current entry — zero query strings.
    expect(mockNavigate).toHaveBeenCalledWith(`/units/${UNIT_ID}/reports`, { replace: true });
    expect(await screen.findByTestId('reports-section')).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /^reports$/i })).toHaveAttribute('aria-selected', 'true');
  });

  test('the /units/:unitId/reports/:unitCampaignId route opens Reports with the campaign pre-selected', async () => {
    renderAtPath([getUnitMock], `/units/${UNIT_ID}/reports/camp-2`);

    expect(await screen.findByTestId('reports-section')).toHaveTextContent('reports-section: camp-2');
    expect(screen.getByRole('tab', { name: /^reports$/i })).toHaveAttribute('aria-selected', 'true');
    expect(screen.queryByTestId('settings-section')).not.toBeInTheDocument();
  });

  test('a legacy UC%23 composite campaign segment canonicalizes to the bare UUID', async () => {
    // The composite segment would otherwise linger in the address bar; the
    // page replaces the entry with the bare-UUID path (replace, so Back does
    // not bounce between the two spellings).
    renderAtPath([getUnitMock], `/units/${UNIT_ID}/reports/UC%23${UNIT_ID}%23camp-2`);

    await waitFor(() => {
      expect(screen.getByTestId('location-path')).toHaveTextContent(`/units/${UNIT_ID}/reports/camp-2`);
    });
    expect(await screen.findByTestId('reports-section')).toHaveTextContent('reports-section: camp-2');
  });

  test('a ?tab= query on the reports route never drops the campaign segment (path wins)', async () => {
    // `/units/:unitId/reports/:unitCampaignId?tab=settings` is already
    // canonical: the path's campaign param implies the reports tab, so the
    // legacy ?tab= redirect must NOT fire and drop camp-2 onto settings.
    renderAtPath([getUnitMock], `/units/${UNIT_ID}/reports/camp-2?tab=settings`);

    expect(await screen.findByTestId('reports-section')).toHaveTextContent('reports-section: camp-2');
    expect(screen.getByRole('tab', { name: /^reports$/i })).toHaveAttribute('aria-selected', 'true');
    expect(screen.queryByTestId('settings-section')).not.toBeInTheDocument();
    // No redirect fired: the location still carries the original path + query.
    expect(screen.getByTestId('location-path')).toHaveTextContent(`/units/${UNIT_ID}/reports/camp-2?tab=settings`);
  });

  test('a Reports-section campaign pick navigates to the bare-UUID reports URL', async () => {
    const user = userEvent.setup();
    renderAtPath([getUnitMock], `/units/${UNIT_ID}/reports/camp-1`);

    expect(await screen.findByTestId('reports-section')).toBeInTheDocument();

    // The stub picks a composite id; the page strips it to the bare UUID.
    await user.click(screen.getByTestId('reports-section-pick'));
    expect(mockNavigate).toHaveBeenCalledWith(`/units/${UNIT_ID}/reports/camp-2`, { replace: true });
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

  test('the :tab path segment selects the initial tab', async () => {
    renderPage([getUnitMock], UNIT_ID, 'campaigns');

    await waitFor(() => {
      expect(screen.getByTestId('campaigns-section')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('settings-section')).not.toBeInTheDocument();
    expect(screen.queryByTestId('access-section')).not.toBeInTheDocument();
  });

  test('an invalid :tab path segment falls back to the Settings tab', async () => {
    renderPage([getUnitMock], UNIT_ID, 'bogus');

    await waitFor(() => {
      expect(screen.getByTestId('settings-section')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('campaigns-section')).not.toBeInTheDocument();
  });

  test('legacy ?tab= links redirect silently into the clean path', async () => {
    // Bookmarks and shared links minted before the clean-URL rollout carry
    // ?tab=; the page replaces the entry with the canonical path segment
    // (zero query strings) and lands on the same tab.
    renderPage([getUnitMock], UNIT_ID, '', '?tab=campaigns');

    await waitFor(() => {
      expect(screen.getByTestId('location-path')).toHaveTextContent(`/units/${UNIT_ID}/campaigns`);
    });
    expect(await screen.findByTestId('campaigns-section')).toBeInTheDocument();
    expect(screen.queryByTestId('settings-section')).not.toBeInTheDocument();
  });

  test('switching tabs navigates to the clean tab path with replace, zero query strings', async () => {
    const user = userEvent.setup();
    renderPage([getUnitMock]);

    await waitFor(() => {
      expect(screen.getByTestId('settings-section')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('tab', { name: /campaigns/i }));

    // The clean path replaces the current entry — no ?tab= query survives.
    expect(mockNavigate).toHaveBeenCalledWith(`/units/${UNIT_ID}/campaigns`, { replace: true });
    // And the clean path actually routes: the campaigns section renders.
    await waitFor(() => {
      expect(screen.getByTestId('campaigns-section')).toBeInTheDocument();
    });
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
