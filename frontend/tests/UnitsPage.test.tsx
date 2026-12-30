/**
 * Tests for UnitsPage (Show & Sell, slice 2).
 *
 * Covers the MY_UNITS query states (loading / error / empty / populated), the
 * unit rows' metadata and detail-page links, the header actions (Create Unit
 * dialog wiring, Redeem Unit Invite navigation), and the post-create refetch.
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { UnitsPage } from '../src/pages/UnitsPage';
import { MY_UNITS } from '../src/lib/unitGraphql';

// Mock navigate
const mockNavigate = vi.fn();
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom');
  return {
    ...actual,
    useNavigate: () => mockNavigate,
  };
});

// Mock the create dialog child so this test asserts the page's wiring (open
// state, close, refetch-on-create) without the dialog's form internals; the
// dialog itself has its own test file.
vi.mock('../src/components/units/CreateUnitDialog', () => ({
  CreateUnitDialog: ({
    open,
    onClose,
    onCreated,
  }: {
    open: boolean;
    onClose: () => void;
    onCreated: () => void;
  }) =>
    open ? (
      <div role="dialog">
        Create Unit Dialog
        <button data-testid="mock-dialog-close" onClick={onClose}>
          Close
        </button>
        <button data-testid="mock-dialog-created" onClick={onCreated}>
          Created
        </button>
      </div>
    ) : null,
}));

/** A full unit-fragment row; overrides replace individual fields. */
const makeUnit = (overrides: Record<string, unknown> = {}) => ({
  __typename: 'Unit',
  unitId: 'unit-1',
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
  version: 1,
  createdAt: '2026-01-01T00:00:00.000Z',
  updatedAt: '2026-01-02T00:00:00.000Z',
  duplicateMetadataWarning: false,
  grants: [],
  invites: [],
  paymentMethods: [],
  campaigns: [],
  ...overrides,
});

const unitsMock: MockedResponse = {
  request: { query: MY_UNITS },
  result: {
    data: {
      myUnits: [
        makeUnit(),
        makeUnit({
          unitId: 'unit-2',
          displayName: null,
          unitType: 'Pack',
          unitNumber: 7,
          city: 'Shelbyville',
          adminCount: 1,
        }),
      ],
    },
  },
};

const emptyMock: MockedResponse = {
  request: { query: MY_UNITS },
  result: { data: { myUnits: [] } },
};

/** A response that omits the myUnits list entirely; the page degrades to empty. */
const noListMock: MockedResponse = {
  request: { query: MY_UNITS },
  result: { data: {} },
};

const errorMock: MockedResponse = {
  request: { query: MY_UNITS },
  error: new Error('query failed'),
};

function renderPage(mocks: MockedResponse[]) {
  return render(
    <MockedProvider mocks={mocks}>
      <MemoryRouter initialEntries={['/units']}>
        <Routes>
          <Route path="/units" element={<UnitsPage />} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );
}

describe('UnitsPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  test('renders a loading state while the query is in flight', () => {
    renderPage([unitsMock]);
    expect(screen.getByRole('progressbar')).toBeInTheDocument();
  });

  test('renders the query error as an alert', async () => {
    renderPage([errorMock]);
    await waitFor(() => {
      expect(screen.getByText(/Failed to load units: query failed/i)).toBeInTheDocument();
    });
  });

  test('renders the empty state with a create action that opens the dialog', async () => {
    const user = userEvent.setup();
    renderPage([emptyMock]);

    await waitFor(() => {
      expect(screen.getByText('No Units Yet')).toBeInTheDocument();
    });
    expect(screen.getByText(/Create your first unit, or redeem a unit invite/i)).toBeInTheDocument();

    // The EmptyState action button (the header's Create Unit is index 0).
    const createButtons = screen.getAllByRole('button', { name: /^create unit$/i });
    await user.click(createButtons[createButtons.length - 1]);

    expect(screen.getByTestId('mock-dialog-close')).toBeInTheDocument();
  });

  test('degrades to the empty state when the response omits the myUnits list', async () => {
    // A partial response without myUnits falls through to the empty list
    // instead of crashing the page.
    renderPage([noListMock]);

    await waitFor(() => {
      expect(screen.getByText('No Units Yet')).toBeInTheDocument();
    });
  });

  test('lists units with display name, type/number, city/state, and admin count', async () => {
    renderPage([unitsMock]);

    await waitFor(() => {
      expect(screen.getByText('Springfield Troop 123')).toBeInTheDocument();
    });

    expect(screen.getByText('Troop 123 · Springfield, IL')).toBeInTheDocument();
    expect(screen.getByText('2 admins')).toBeInTheDocument();

    // The displayName-less unit falls back to "Type Number".
    expect(screen.getByText('Pack 7')).toBeInTheDocument();
    expect(screen.getByText('Pack 7 · Shelbyville, IL')).toBeInTheDocument();
    expect(screen.getByText('1 admin')).toBeInTheDocument();
  });

  test('links each unit row to its detail page', async () => {
    const user = userEvent.setup();
    renderPage([unitsMock]);

    await waitFor(() => {
      expect(screen.getByText('Springfield Troop 123')).toBeInTheDocument();
    });

    const viewButtons = screen.getAllByRole('button', { name: /^view$/i });
    await user.click(viewButtons[0]);
    expect(mockNavigate).toHaveBeenCalledWith('/units/unit-1');

    await user.click(viewButtons[1]);
    expect(mockNavigate).toHaveBeenCalledWith('/units/unit-2');
  });

  test('the header Create Unit button opens the dialog and Cancel closes it', async () => {
    const user = userEvent.setup();
    renderPage([unitsMock]);

    await waitFor(() => {
      expect(screen.getByText('Springfield Troop 123')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /^create unit$/i }));
    expect(screen.getByTestId('mock-dialog-close')).toBeInTheDocument();

    await user.click(screen.getByTestId('mock-dialog-close'));
    expect(screen.queryByTestId('mock-dialog-close')).not.toBeInTheDocument();
  });

  test('Redeem Unit Invite navigates to the canonical unit-mode accept-invite path', async () => {
    const user = userEvent.setup();
    renderPage([unitsMock]);

    await waitFor(() => {
      expect(screen.getByText('Springfield Troop 123')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /redeem unit invite/i }));
    // The clean slash path selects the mode; the legacy ?mode=unit query
    // spelling must never come back.
    expect(mockNavigate).toHaveBeenCalledWith('/accept-invite/unit');
    expect(mockNavigate).not.toHaveBeenCalledWith('/accept-invite?mode=unit');
  });

  test('a successful create refetches the unit list', async () => {
    const user = userEvent.setup();
    // MockLink consumes each mock once: the first MY_UNITS mock serves the
    // initial query, the second serves the post-create refetch.
    const refetchMock: MockedResponse = {
      request: { query: MY_UNITS },
      result: {
        data: {
          myUnits: [
            makeUnit(),
            makeUnit({ unitId: 'unit-3', displayName: 'Newly Created Unit' }),
          ],
        },
      },
    };

    renderPage([unitsMock, refetchMock]);

    await waitFor(() => {
      expect(screen.getByText('Springfield Troop 123')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /^create unit$/i }));
    await user.click(screen.getByTestId('mock-dialog-created'));

    await waitFor(() => {
      expect(screen.getByText('Newly Created Unit')).toBeInTheDocument();
    });
  });

  test('catches post-create refetch rejections and keeps the unit list visible', async () => {
    const user = userEvent.setup();
    const refetchErrorMock: MockedResponse = {
      request: { query: MY_UNITS },
      error: new Error('refresh boom'),
    };

    renderPage([unitsMock, refetchErrorMock]);

    await waitFor(() => {
      expect(screen.getByText('Springfield Troop 123')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /^create unit$/i }));
    await user.click(screen.getByTestId('mock-dialog-created'));

    await waitFor(() => {
      expect(screen.getByText(/Failed to refresh units: refresh boom/i)).toBeInTheDocument();
    });
    expect(screen.getByText('Springfield Troop 123')).toBeInTheDocument();
  });
});
