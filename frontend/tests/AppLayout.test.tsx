/**
 * Tests for AppLayout component
 *
 * Covers rendering, responsive navigation, mobile drawer behavior, and the
 * conditional Show & Sells sidebar entry: the item renders only when the
 * `MyShowAndSellAccess` query reports unit-admin access or a joined scout
 * campaign membership (a solo parent never sees it), and it stays hidden —
 * without breaking the sidebar — when the query errors or the caller is
 * unauthenticated (the query is skipped, never fired).
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { AppLayout } from '../src/components/AppLayout';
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

let isDesktop = true;
const mockUseMediaQuery = vi.fn((_query: unknown) => isDesktop);
vi.mock('@mui/material', async () => {
  const actual = await vi.importActual('@mui/material');
  return {
    ...actual,
    useMediaQuery: (query: unknown) => mockUseMediaQuery(query),
  };
});

const mockLogout = vi.fn();

/** One `MyShowAndSellAccess` fixture: the two sidebar-gate flags. */
interface AccessFixture {
  isUnitAdmin: boolean;
  hasJoinedScoutCampaign: boolean;
}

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

/** Default gate (unit admin) so the legacy nav assertions keep their item. */
const DEFAULT_ACCESS: AccessFixture = { isUnitAdmin: true, hasJoinedScoutCampaign: false };

/** MockedLink settles with a randomized 20-50ms delay, so absence assertions
 * flush past the maximum delay (plus margin) instead of racing the query. */
const settleMockedQueries = async () => {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 100));
  });
};

/** The mocked access-query response for a gate fixture, or its error variant. */
const mocksForAccess = (access: AccessFixture | 'error'): MockedResponse[] =>
  access === 'error' ? [accessErrorMock] : [accessMock(access)];

/** The default test account, or the caller's override (null = unauthenticated). */
const resolveAccount = (admin: boolean, override?: Account | null): Account | null => {
  if (override !== undefined) {
    return override;
  }
  return {
    accountId: 'ACCOUNT#123',
    email: 'test@example.com',
    givenName: 'Test',
    familyName: 'User',
    isAdmin: admin,
  } as Account;
};

const renderAppLayout = (
  desktop = true,
  admin = false,
  access: AccessFixture | 'error' = DEFAULT_ACCESS,
  accountOverride?: Account | null,
) => {
  isDesktop = desktop;
  const account = resolveAccount(admin, accountOverride);
  mockUseAuth.mockReturnValue({ account, logout: mockLogout, isAdmin: admin });

  return render(
    <BrowserRouter>
      <MockedProvider mocks={mocksForAccess(access)}>
        <AppLayout>
          <div data-testid="page-content">Page content</div>
        </AppLayout>
      </MockedProvider>
    </BrowserRouter>,
  );
};

describe('AppLayout', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockLogout.mockClear();
    mockNavigate.mockClear();
  });

  it('renders the app bar with logo and page content', async () => {
    renderAppLayout();

    await waitFor(() => {
      expect(screen.getByAltText('KernelWorx mark')).toBeInTheDocument();
    });
    expect(screen.getByText('Kernel')).toBeInTheDocument();
    expect(screen.getByText('Worx')).toBeInTheDocument();
    expect(screen.getByTestId('page-content')).toBeInTheDocument();
  });

  it('renders desktop navigation items when on desktop', async () => {
    renderAppLayout(true);

    await waitFor(() => {
      expect(screen.getByText('Home')).toBeInTheDocument();
    });
    expect(screen.getByText('My Scouts')).toBeInTheDocument();
    // The gated Show & Sells item resolves with the access query (20-50ms).
    await screen.findByText('Show & Sells');
    expect(screen.getByText('Catalogs')).toBeInTheDocument();
    expect(screen.getByText('Payment Methods')).toBeInTheDocument();
    expect(screen.getByText('Units')).toBeInTheDocument();
    expect(screen.getByText('Settings')).toBeInTheDocument();
    expect(screen.queryByText('Campaign Reports')).not.toBeInTheDocument();
  });

  it('renders admin navigation item for admin users', async () => {
    renderAppLayout(true, true);

    await waitFor(() => {
      expect(screen.getByText('Admin Console')).toBeInTheDocument();
    });
  });

  it('does not render admin navigation item for non-admin users', async () => {
    renderAppLayout(true, false);

    await waitFor(() => {
      expect(screen.getByText('Home')).toBeInTheDocument();
    });
    expect(screen.queryByText('Admin Console')).not.toBeInTheDocument();
  });

  it('navigates to home when logo is clicked', async () => {
    const user = userEvent.setup();
    renderAppLayout();

    await waitFor(() => {
      expect(screen.getByAltText('KernelWorx mark')).toBeInTheDocument();
    });

    await user.click(screen.getByAltText('KernelWorx mark'));

    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith('/home');
    });
  });

  it('navigates when a desktop nav item is clicked', async () => {
    const user = userEvent.setup();
    renderAppLayout();

    await waitFor(() => {
      expect(screen.getByText('My Scouts')).toBeInTheDocument();
    });

    await user.click(screen.getByText('My Scouts'));

    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith('/scouts');
    });
  });

  it('calls logout when app bar sign out button is clicked', async () => {
    const user = userEvent.setup();
    renderAppLayout();

    await waitFor(() => {
      expect(screen.queryAllByRole('button', { name: /sign out/i }).length).toBeGreaterThan(0);
    });

    const signOutButtons = screen.getAllByRole('button', { name: /sign out/i });
    await user.click(signOutButtons[0]);

    await waitFor(() => {
      expect(mockLogout).toHaveBeenCalled();
    });
  });

  it('renders mobile menu button and opens drawer on mobile', async () => {
    const user = userEvent.setup();
    renderAppLayout(false);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /open drawer/i })).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /open drawer/i }));

    await waitFor(() => {
      expect(screen.getByText('Home')).toBeInTheDocument();
      expect(screen.getByText('My Scouts')).toBeInTheDocument();
    });
  });

  it('closes mobile drawer after navigation', async () => {
    const user = userEvent.setup();
    renderAppLayout(false);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /open drawer/i })).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /open drawer/i }));

    await waitFor(() => {
      expect(screen.getByText('My Scouts')).toBeInTheDocument();
    });

    await user.click(screen.getByText('My Scouts'));

    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith('/scouts');
      expect(screen.queryByRole('presentation')).not.toBeInTheDocument();
    });
  });

  it('navigates to home when pressing Enter or Space on logo', async () => {
    const user = userEvent.setup();
    renderAppLayout();

    await waitFor(() => {
      expect(screen.getByAltText('KernelWorx mark')).toBeInTheDocument();
    });

    const logoBtn = screen.getByAltText('KernelWorx mark').closest('button')!;
    logoBtn.focus();
    await user.keyboard('{Enter}');
    expect(mockNavigate).toHaveBeenCalledWith('/home');

    mockNavigate.mockClear();
    await user.keyboard(' ');
    expect(mockNavigate).toHaveBeenCalledWith('/home');

    mockNavigate.mockClear();
    await user.keyboard('{Escape}');
    expect(mockNavigate).not.toHaveBeenCalled();
  });

  it('renders givenName only or email if familyName is missing', async () => {
    renderAppLayout(true, false, DEFAULT_ACCESS, {
      accountId: 'ACCOUNT#123',
      email: 'test@example.com',
      givenName: 'Test',
      familyName: undefined,
      isAdmin: false,
    } as Account);

    expect(screen.getByText('Test')).toBeInTheDocument();
  });

  it('renders email when givenName and familyName are missing', async () => {
    renderAppLayout(true, false, DEFAULT_ACCESS, {
      accountId: 'ACCOUNT#123',
      email: 'onlyemail@example.com',
      givenName: '',
      familyName: undefined,
      isAdmin: false,
    } as Account);

    expect(screen.getByText('onlyemail@example.com')).toBeInTheDocument();
  });

  it('handles null account displayName gracefully', async () => {
    // Unauthenticated: the access query is skipped entirely, so Show & Sells
    // stays hidden and the layout renders without crashing.
    renderAppLayout(true, false, DEFAULT_ACCESS, null);

    await waitFor(() => {
      expect(screen.getByTestId('page-content')).toBeInTheDocument();
    });
    await settleMockedQueries();

    expect(screen.queryByText('Show & Sells')).not.toBeInTheDocument();
  });

  it('renders and navigates other mobile drawer items including admin', async () => {
    renderAppLayout(false, true, DEFAULT_ACCESS, {
      accountId: 'ACCOUNT#123',
      email: 'test@example.com',
      givenName: 'Test',
      familyName: 'Admin',
      isAdmin: true,
    } as Account);

    const user = userEvent.setup();
    const openBtn = screen.getByRole('button', { name: /open drawer/i });

    await user.click(openBtn);
    expect(screen.getByText('Admin Console')).toBeInTheDocument();
    // The gated Show & Sells item resolves with the access query before the
    // click sequence below reaches it.
    await screen.findByText('Show & Sells');

    await user.click(openBtn);
    await user.click(screen.getByText('Admin Console'));
    expect(mockNavigate).toHaveBeenCalledWith('/admin');

    await user.click(openBtn);
    await user.click(screen.getByText('Catalogs'));
    expect(mockNavigate).toHaveBeenCalledWith('/catalogs');

    await user.click(openBtn);
    await user.click(screen.getByText('Payment Methods'));
    expect(mockNavigate).toHaveBeenCalledWith('/payment-methods');

    await user.click(openBtn);
    await user.click(screen.getByText('Units'));
    expect(mockNavigate).toHaveBeenCalledWith('/units');

    await user.click(openBtn);
    await user.click(screen.getByText('Show & Sells'));
    expect(mockNavigate).toHaveBeenCalledWith('/show-sells');

    await user.click(openBtn);
    await user.click(screen.getByText('Accept Invite'));
    expect(mockNavigate).toHaveBeenCalledWith('/accept-invite');

    await user.click(openBtn);
    await user.click(screen.getByText('Settings'));
    expect(mockNavigate).toHaveBeenCalledWith('/settings');

    await user.click(openBtn);
    await user.click(screen.getByText('Home'));
    expect(mockNavigate).toHaveBeenCalledWith('/home');
  });
});

describe('AppLayout Show & Sells navigation gate', () => {
  it('hides Show & Sells for a solo parent with no unit access', async () => {
    renderAppLayout(true, false, { isUnitAdmin: false, hasJoinedScoutCampaign: false });

    await waitFor(() => {
      expect(screen.getByText('Home')).toBeInTheDocument();
    });
    await settleMockedQueries();

    expect(screen.queryByText('Show & Sells')).not.toBeInTheDocument();
    expect(screen.getByText('My Scouts')).toBeInTheDocument();
  });

  it('shows Show & Sells and navigates to /show-sells for a unit admin', async () => {
    const user = userEvent.setup();
    renderAppLayout(true, false, { isUnitAdmin: true, hasJoinedScoutCampaign: false });

    await screen.findByText('Show & Sells');

    await user.click(screen.getByText('Show & Sells'));

    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith('/show-sells');
    });
  });

  it('shows Show & Sells and navigates to /show-sells for a joined scout campaign member', async () => {
    const user = userEvent.setup();
    renderAppLayout(true, false, { isUnitAdmin: false, hasJoinedScoutCampaign: true });

    await screen.findByText('Show & Sells');

    await user.click(screen.getByText('Show & Sells'));

    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith('/show-sells');
    });
  });

  it('shows Show & Sells when the caller is both a unit admin and a campaign member', async () => {
    renderAppLayout(true, false, { isUnitAdmin: true, hasJoinedScoutCampaign: true });

    await screen.findByText('Show & Sells');
  });

  it('keeps Show & Sells hidden and the sidebar intact when the access query errors', async () => {
    renderAppLayout(true, false, 'error');

    await waitFor(() => {
      expect(screen.getByText('Home')).toBeInTheDocument();
    });
    await settleMockedQueries();

    expect(screen.queryByText('Show & Sells')).not.toBeInTheDocument();
    expect(screen.getByText('Catalogs')).toBeInTheDocument();
  });
});
