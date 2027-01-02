/**
 * Tests for HomePage
 *
 * The Quick Actions grid gates its Show & Sells tile on the shared
 * `useShowAndSellAccess` hook (unit admin OR joined scout campaign member):
 * solo parents never see the tile, an unauthenticated caller skips the access
 * query entirely, and a failed access query leaves the tile hidden without
 * breaking the page.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { HomePage } from '../src/pages/HomePage';
import { BrowserRouter } from 'react-router-dom';
import type { Account } from '../src/types/auth';
import { MY_SHOW_AND_SELL_ACCESS } from '../src/lib/unitGraphql';

const mockNavigate = vi.fn();
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom');
  return {
    ...actual,
    useNavigate: () => mockNavigate,
  };
});

const mockUseAuth = vi.fn();
vi.mock('../src/contexts/AuthContext', () => ({
  useAuth: () => mockUseAuth(),
}));

/** One `MyShowAndSellAccess` fixture: the two access-gate flags. */
interface AccessFixture {
  isUnitAdmin: boolean;
  hasJoinedScoutCampaign: boolean;
}

/** The solo-parent default: no unit admin, no joined scout campaign. */
const SOLO_PARENT: AccessFixture = { isUnitAdmin: false, hasJoinedScoutCampaign: false };

/** The default authenticated test account. */
const TEST_ACCOUNT = {
  accountId: 'account-123',
  email: 'alex@example.com',
  givenName: 'Alex',
  familyName: 'Kernel',
  isAdmin: false,
} as Account;

const accessMock = ({ isUnitAdmin, hasJoinedScoutCampaign }: AccessFixture): MockedResponse => ({
  request: { query: MY_SHOW_AND_SELL_ACCESS },
  result: {
    data: {
      myShowAndSellAccess: { __typename: 'ShowAndSellAccess', isUnitAdmin, hasJoinedScoutCampaign },
    },
  },
});

const accessErrorMock: MockedResponse = {
  request: { query: MY_SHOW_AND_SELL_ACCESS },
  error: new Error('access query unavailable'),
};

/** MockedLink settles with a randomized 20-50ms delay, so absence assertions
 * flush past the maximum delay (plus margin) instead of racing the query. */
const settleMockedQueries = async () => {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 100));
  });
};

const renderWithAuth = (
  account: Account | null = null,
  access: AccessFixture | 'error' = SOLO_PARENT,
) => {
  mockUseAuth.mockReturnValue({ account });

  const mocks = access === 'error' ? [accessErrorMock] : [accessMock(access)];

  return render(
    <BrowserRouter>
      <MockedProvider mocks={mocks}>
        <HomePage />
      </MockedProvider>
    </BrowserRouter>,
  );
};

describe('HomePage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockNavigate.mockClear();
    mockUseAuth.mockReturnValue({ account: null });
  });

  it('renders welcome heading without a name when account is missing', async () => {
    renderWithAuth();

    await waitFor(() => {
      expect(screen.getByText('Welcome back')).toBeInTheDocument();
    });
  });

  it('renders welcome heading with first name when givenName is available', async () => {
    renderWithAuth({
      accountId: 'account-123',
      email: 'alex@example.com',
      givenName: 'Alex',
      familyName: 'Kernel',
      isAdmin: false,
    } as Account);

    await waitFor(() => {
      expect(screen.getByText('Welcome back, Alex')).toBeInTheDocument();
    });
  });

  it('renders welcome heading with givenName when familyName is missing', async () => {
    renderWithAuth({
      accountId: 'account-123',
      email: 'alex@example.com',
      givenName: 'Alex',
      isAdmin: false,
    } as Account);

    await waitFor(() => {
      expect(screen.getByText('Welcome back, Alex')).toBeInTheDocument();
    });
  });

  it('falls back to email when name fields are missing', async () => {
    renderWithAuth({
      accountId: 'account-123',
      email: 'alex@example.com',
      isAdmin: false,
    } as Account);

    await waitFor(() => {
      expect(screen.getByText('Welcome back, alex@example.com')).toBeInTheDocument();
    });
  });

  it('renders news and updates section', async () => {
    renderWithAuth();

    await waitFor(() => {
      expect(screen.getByText('News & Updates')).toBeInTheDocument();
    });
  });

  it('renders quick action tiles', async () => {
    renderWithAuth(TEST_ACCOUNT, { isUnitAdmin: true, hasJoinedScoutCampaign: false });

    await waitFor(() => {
      expect(screen.getByText('My Scouts')).toBeInTheDocument();
      expect(screen.getByText('Payment Methods')).toBeInTheDocument();
      expect(screen.getByText('Catalogs')).toBeInTheDocument();
      expect(screen.getByText('Units')).toBeInTheDocument();
      expect(screen.getByText('Show & Sells')).toBeInTheDocument();
      expect(screen.queryByText('Shared Campaigns')).not.toBeInTheDocument();
    });
  });

  it('hides the Show & Sells tile and skips the access query when unauthenticated', async () => {
    // The mock would grant access; the tile staying hidden proves the query
    // was skipped entirely (no account, no eligibility read).
    renderWithAuth(null, { isUnitAdmin: true, hasJoinedScoutCampaign: true });

    await waitFor(() => {
      expect(screen.getByText('Welcome back')).toBeInTheDocument();
    });
    await settleMockedQueries();

    expect(screen.queryByText('Show & Sells')).not.toBeInTheDocument();
    expect(screen.getByText('My Scouts')).toBeInTheDocument();
  });

  it('hides the Show & Sells tile for a solo parent but renders the other tiles', async () => {
    renderWithAuth(TEST_ACCOUNT);

    await waitFor(() => {
      expect(screen.getByText('My Scouts')).toBeInTheDocument();
    });
    await settleMockedQueries();

    expect(screen.queryByText('Show & Sells')).not.toBeInTheDocument();
    expect(screen.getByText('Payment Methods')).toBeInTheDocument();
    expect(screen.getByText('Catalogs')).toBeInTheDocument();
    expect(screen.getByText('Units')).toBeInTheDocument();
  });

  it('keeps the Show & Sells tile hidden when the access query errors', async () => {
    renderWithAuth(TEST_ACCOUNT, 'error');

    await waitFor(() => {
      expect(screen.getByText('Welcome back, Alex')).toBeInTheDocument();
    });
    await settleMockedQueries();

    expect(screen.queryByText('Show & Sells')).not.toBeInTheDocument();
    expect(screen.getByText('My Scouts')).toBeInTheDocument();
  });

  it('navigates to /scouts when My Scouts tile clicked', async () => {
    const user = userEvent.setup();
    renderWithAuth();

    await waitFor(() => {
      expect(screen.getByText('My Scouts')).toBeInTheDocument();
    });

    await user.click(screen.getByText('My Scouts'));

    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith('/scouts');
    });
  });

  it('navigates to /payment-methods when Payment Methods tile clicked', async () => {
    const user = userEvent.setup();
    renderWithAuth();

    await waitFor(() => {
      expect(screen.getByText('Payment Methods')).toBeInTheDocument();
    });

    await user.click(screen.getByText('Payment Methods'));

    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith('/payment-methods');
    });
  });

  it('navigates to /catalogs when Catalogs tile clicked', async () => {
    const user = userEvent.setup();
    renderWithAuth();

    await waitFor(() => {
      expect(screen.getByText('Catalogs')).toBeInTheDocument();
    });

    await user.click(screen.getByText('Catalogs'));

    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith('/catalogs');
    });
  });

  it('navigates to /units when Units tile clicked', async () => {
    const user = userEvent.setup();
    renderWithAuth();

    await waitFor(() => {
      expect(screen.getByText('Units')).toBeInTheDocument();
    });

    await user.click(screen.getByText('Units'));

    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith('/units');
    });
  });

  it('navigates to /show-sells when a unit admin clicks the Show & Sells tile', async () => {
    const user = userEvent.setup();
    renderWithAuth(TEST_ACCOUNT, { isUnitAdmin: true, hasJoinedScoutCampaign: false });

    await screen.findByText('Show & Sells');

    await user.click(screen.getByText('Show & Sells'));

    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith('/show-sells');
    });
  });

  it('navigates to /show-sells when a joined scout parent clicks the Show & Sells tile', async () => {
    const user = userEvent.setup();
    renderWithAuth(TEST_ACCOUNT, { isUnitAdmin: false, hasJoinedScoutCampaign: true });

    await screen.findByText('Show & Sells');

    await user.click(screen.getByText('Show & Sells'));

    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith('/show-sells');
    });
  });
});