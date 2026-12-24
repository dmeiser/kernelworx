import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApolloClient, ApolloLink, InMemoryCache, Observable } from '@apollo/client';
import { ApolloProvider } from '@apollo/client/react';
import { MemoryRouter } from 'react-router-dom';
import AuthedRoutes from '../src/AuthedRoutes';
import type { Account } from '../src/types/auth';

const authState = vi.hoisted(() => ({
  isAuthenticated: true,
  isAdmin: true,
  loading: false,
}));

const mfaState = vi.hoisted(() => ({
  isMfaRequired: false,
}));

const pageBehavior = vi.hoisted(() => ({
  throwOnScouts: false,
}));

vi.mock('../src/lib/amplify', () => ({}));
vi.mock('../src/components/DevFooter', () => ({ DevFooter: () => null }));
vi.mock('../src/lib/publicApollo', () => ({
  publicApolloClient: new ApolloClient({
    link: new ApolloLink(() => new Observable<ApolloLink.Result>((observer) => observer.complete())),
    cache: new InMemoryCache(),
  }),
}));

vi.mock('../src/contexts/AuthContext', () => ({
  AuthProvider: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  useAuth: () => ({
    account: {
      accountId: 'ACCOUNT#avery',
      email: 'avery@example.com',
      givenName: 'Avery',
      familyName: 'Admin',
      isAdmin: authState.isAdmin,
    } as Account,
    logout: vi.fn(),
    isAuthenticated: authState.isAuthenticated,
    isAdmin: authState.isAdmin,
    loading: authState.loading,
  }),
}));

vi.mock('../src/hooks/useAdminMfa', () => ({
  useAdminMfa: () => ({
    isMfaRequired: mfaState.isMfaRequired,
  }),
}));

vi.mock('@mui/material', async () => {
  const actual = await vi.importActual('@mui/material');
  return {
    ...actual,
    useMediaQuery: () => true,
  };
});

vi.mock('../src/pages/HomePage', async () => {
  const { Link } = await import('react-router-dom');
  return {
    HomePage: () => (
      <div data-testid="home-page">
        Home page
        <Link to="/login" data-testid="home-to-login">
          Log in
        </Link>
      </div>
    ),
  };
});

vi.mock('../src/pages/ScoutsPage', () => ({
  ScoutsPage: () => {
    if (pageBehavior.throwOnScouts) {
      throw new Error('Scouts boom');
    }
    return <div data-testid="scouts-page">Scouts page</div>;
  },
}));

vi.mock('../src/pages/SettingsPage', () => ({
  SettingsPage: () => <div data-testid="settings-page">Settings page</div>,
}));

vi.mock('../src/pages/AdminPage', () => ({
  AdminPage: () => <div data-testid="admin-page">Admin page</div>,
}));

vi.mock('../src/pages/UserDataPage', () => ({
  UserDataPage: () => <div data-testid="user-data-page">User data page</div>,
}));

vi.mock('../src/pages/LoginPage', async () => {
  const { Link } = await import('react-router-dom');
  return {
    LoginPage: () => (
      <div data-testid="login-page">
        Login page
        <Link to="/home" data-testid="login-to-home">
          Go home
        </Link>
      </div>
    ),
  };
});

vi.mock('../src/pages/LandingPage', () => ({ LandingPage: () => <div data-testid="landing-page">Landing</div> }));
vi.mock('../src/pages/ForgotPasswordPage', () => ({
  ForgotPasswordPage: () => <div data-testid="forgot-password-page">Forgot</div>,
}));
vi.mock('../src/pages/SignupPage', () => ({ SignupPage: () => <div data-testid="signup-page">Signup</div> }));
vi.mock('../src/pages/PrivacyPolicyPage', () => ({
  PrivacyPolicyPage: () => <div data-testid="privacy-page">Privacy</div>,
}));
vi.mock('../src/pages/StoryPage', () => ({ StoryPage: () => <div data-testid="story-page">Story</div> }));
vi.mock('../src/pages/PublicOrderPage', () => ({
  PublicOrderPage: () => <div data-testid="public-order-page">Public order</div>,
}));
vi.mock('../src/pages/PublicReceiptPage', () => ({
  PublicReceiptPage: () => <div data-testid="public-receipt-page">Public receipt</div>,
}));
vi.mock('../src/pages/CreateCampaignPage', () => ({
  CreateCampaignPage: () => <div data-testid="create-campaign-page">Create campaign</div>,
}));
vi.mock('../src/pages/AcceptInvitePage', () => ({
  AcceptInvitePage: () => <div data-testid="accept-invite-page">Accept invite</div>,
}));
vi.mock('../src/ShowSellRoutes', () => ({
  ShowSellRoutes: () => <div data-testid="show-sell-routes">Show and sell</div>,
}));
vi.mock('../src/pages/ScoutCampaignsPage', () => ({
  ScoutCampaignsPage: () => <div data-testid="scout-campaigns-page">Scout campaigns</div>,
}));
vi.mock('../src/pages/ScoutManagementPage', () => ({
  ScoutManagementPage: () => <div data-testid="scout-management-page">Scout management</div>,
}));
vi.mock('../src/pages/CampaignLayout', () => ({
  CampaignLayout: () => <div data-testid="campaign-layout">Campaign layout</div>,
}));
vi.mock('../src/pages/UserSettingsPage', () => ({
  UserSettingsPage: () => <div data-testid="user-settings-page">User settings</div>,
}));
vi.mock('../src/pages/CatalogsPage', () => ({ CatalogsPage: () => <div data-testid="catalogs-page">Catalogs</div> }));
vi.mock('../src/pages/CatalogPreviewPage', () => ({
  CatalogPreviewPage: () => <div data-testid="catalog-preview-page">Catalog preview</div>,
}));
vi.mock('../src/pages/CampaignReportsPage', () => ({
  CampaignReportsPage: () => <div data-testid="campaign-reports-page">Campaign reports</div>,
}));
vi.mock('../src/pages/SharedCampaignsPage', () => ({
  SharedCampaignsPage: () => <div data-testid="shared-campaigns-page">Shared campaigns</div>,
}));
vi.mock('../src/pages/CreateSharedCampaignPage', () => ({
  CreateSharedCampaignPage: () => <div data-testid="create-shared-campaign-page">Create shared campaign</div>,
}));
vi.mock('../src/pages/PaymentMethodsPage', () => ({
  PaymentMethodsPage: () => <div data-testid="payment-methods-page">Payment methods</div>,
}));

const mockResponses: Record<string, Record<string, unknown>> = {
  ListMySharedCampaigns: { listMySharedCampaigns: [] },
  ListMyProfiles: {
    listMyProfiles: {
      __typename: 'ProfileConnection',
      profiles: [
        {
          __typename: 'SellerProfile',
          profileId: 'PROFILE#devon',
          ownerAccountId: 'ACCOUNT#avery',
          sellerName: 'Devon Scout',
          unitType: 'Pack',
          unitNumber: 3149,
          createdAt: '2026-01-01T00:00:00Z',
          updatedAt: '2026-01-01T00:00:00Z',
          isOwner: true,
          permissions: null,
          latestCampaign: null,
        },
      ],
      nextToken: null,
    },
  },
  ListMySharesSummary: { listMyShares: [] },
  ListScoutCampaignJoins: {
    listCampaignsByProfile: {
      __typename: 'CampaignConnection',
      campaigns: [
        {
          __typename: 'Campaign',
          campaignId: 'CAMPAIGN#devon',
          campaignName: 'Devon 2026',
          campaignYear: 2026,
          isActive: true,
          unitCampaignId: 'UNITCAMP#pack-3149-fall',
        },
      ],
      nextToken: null,
    },
  },
};

function makeClient() {
  const counts = new Map<string, number>();
  const countingLink = new ApolloLink((operation) => {
    const name = operation.operationName ?? 'unnamed';
    counts.set(name, (counts.get(name) ?? 0) + 1);
    return new Observable<ApolloLink.Result>((observer) => {
      observer.next({ data: mockResponses[name] ?? {} });
      observer.complete();
    });
  });

  const client = new ApolloClient({
    link: countingLink,
    cache: new InMemoryCache(),
    defaultOptions: {
      watchQuery: { fetchPolicy: 'cache-and-network' },
      query: { fetchPolicy: 'cache-first' },
    },
  });

  return { client, counts };
}

function renderRoutes(initialEntry: string) {
  const { client, counts } = makeClient();
  const result = render(
    <ApolloProvider client={client}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <AuthedRoutes />
      </MemoryRouter>
    </ApolloProvider>,
  );
  return { ...result, counts };
}

beforeEach(() => {
  authState.isAuthenticated = true;
  authState.isAdmin = true;
  authState.loading = false;
  mfaState.isMfaRequired = false;
  pageBehavior.throwOnScouts = false;
  vi.spyOn(window, 'scrollTo').mockImplementation(() => {});
});

describe('AuthedRoutes shared layout route', () => {
  it('keeps AppLayout mounted and avoids re-firing navigation queries across protected routes including admin', async () => {
    const user = userEvent.setup();
    const { counts } = renderRoutes('/home');

    expect(await screen.findAllByTestId('home-page')).toHaveLength(1);
    expect(await screen.findByTestId('nav-scout-signups')).toBeInTheDocument();
    const initialBanner = screen.getByRole('banner');

    expect(counts.get('ListMyProfiles')).toBe(1);
    expect(counts.get('ListMySharesSummary')).toBe(1);
    expect(counts.get('ListMySharedCampaigns')).toBe(1);
    expect(counts.get('ListScoutCampaignJoins')).toBe(1);

    await user.click(screen.getByText('My Scouts'));
    expect(await screen.findAllByTestId('scouts-page')).toHaveLength(1);
    expect(screen.getByRole('banner')).toBe(initialBanner);

    await user.click(screen.getByText('Settings'));
    expect(await screen.findAllByTestId('settings-page')).toHaveLength(1);
    expect(screen.getByRole('banner')).toBe(initialBanner);

    await user.click(screen.getByText('Admin Console'));
    expect(await screen.findAllByTestId('admin-page')).toHaveLength(1);
    expect(screen.getByRole('banner')).toBe(initialBanner);

    expect(counts.get('ListMyProfiles')).toBe(1);
    expect(counts.get('ListMySharesSummary')).toBe(1);
    expect(counts.get('ListMySharedCampaigns')).toBe(1);
    expect(counts.get('ListScoutCampaignJoins')).toBe(1);
  });

  it('does not re-fire cache-first layout queries across a full unmount/remount cycle (protected -> public -> protected)', async () => {
    const user = userEvent.setup();
    const { counts } = renderRoutes('/home');

    expect(await screen.findAllByTestId('home-page')).toHaveLength(1);
    expect(await screen.findByTestId('nav-scout-signups')).toBeInTheDocument();
    const initialBanner = screen.getByRole('banner');

    expect(counts.get('ListMyProfiles')).toBe(1);
    expect(counts.get('ListMySharesSummary')).toBe(1);
    expect(counts.get('ListMySharedCampaigns')).toBe(1);
    expect(counts.get('ListScoutCampaignJoins')).toBe(1);

    await user.click(screen.getByTestId('home-to-login'));
    expect(await screen.findByTestId('login-page')).toBeInTheDocument();
    expect(screen.queryByRole('banner')).not.toBeInTheDocument();

    await user.click(screen.getByTestId('login-to-home'));
    expect(await screen.findAllByTestId('home-page')).toHaveLength(1);
    expect(await screen.findByTestId('nav-scout-signups')).toBeInTheDocument();
    expect(screen.getByRole('banner')).not.toBe(initialBanner);

    expect(counts.get('ListMyProfiles')).toBe(1);
    expect(counts.get('ListMySharesSummary')).toBe(1);
    expect(counts.get('ListMySharedCampaigns')).toBe(1);
    // WORK-729 intentionally uses no-cache inside fetchProfileJoins so watchJoinCaches
    // does not self-trigger; keeping AppLayout mounted avoids re-firing on navigation.
    expect(counts.get('ListScoutCampaignJoins')).toBe(2);
  });

  it('preserves requireAdmin gating on /admin and /admin/user-data/:accountId including percent-encoded paths', async () => {
    authState.isAdmin = false;
    for (const blockedPath of [
      '/admin',
      // cspell:disable-next-line -- percent-encoded "/admin"
      '/%61dmin',
      '/admin/user-data/ACCOUNT%23123',
      '/admin/%75ser-data/ACCOUNT%23123',
    ]) {
      const view = renderRoutes(blockedPath);
      expect(await screen.findByText('Access Denied')).toBeInTheDocument();
      expect(screen.queryByTestId('admin-page')).not.toBeInTheDocument();
      expect(screen.queryByTestId('user-data-page')).not.toBeInTheDocument();
      expect(screen.queryByRole('banner')).not.toBeInTheDocument();
      expect(view.counts.size).toBe(0);
      view.unmount();
    }

    authState.isAdmin = true;
    renderRoutes('/admin/user-data/ACCOUNT%23123');
    expect(await screen.findAllByTestId('user-data-page')).toHaveLength(1);
  });

  it('resets the per-route ErrorBoundary on pathname change without unmounting AppLayout', async () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
    try {
      const user = userEvent.setup();
      pageBehavior.throwOnScouts = true;
      const { counts } = renderRoutes('/home');

      expect(await screen.findAllByTestId('home-page')).toHaveLength(1);
      expect(await screen.findByTestId('nav-scout-signups')).toBeInTheDocument();
      const initialBanner = screen.getByRole('banner');

      await user.click(screen.getByText('My Scouts'));
      expect(await screen.findByText('Something went wrong')).toBeInTheDocument();
      expect(screen.getByRole('banner')).toBe(initialBanner);

      await user.click(screen.getByText('Home'));
      expect(await screen.findAllByTestId('home-page')).toHaveLength(1);
      expect(screen.queryByText('Something went wrong')).not.toBeInTheDocument();
      expect(screen.getByRole('banner')).toBe(initialBanner);

      expect(counts.get('ListMyProfiles')).toBe(1);
      expect(counts.get('ListMySharesSummary')).toBe(1);
      expect(counts.get('ListMySharedCampaigns')).toBe(1);
      expect(counts.get('ListScoutCampaignJoins')).toBe(1);
    } finally {
      consoleError.mockRestore();
    }
  });

  it('mounts public and remaining protected routes without error', async () => {
    const cases: Array<[string, string]> = [
      ['/', 'landing-page'],
      ['/login', 'login-page'],
      ['/forgot-password', 'forgot-password-page'],
      ['/signup', 'signup-page'],
      ['/privacy', 'privacy-page'],
      ['/story', 'story-page'],
      ['/o/c1/t1', 'public-order-page'],
      ['/r/c1/s1/r1', 'public-receipt-page'],
      ['/c/CODE123', 'create-campaign-page'],
      ['/create-campaign', 'create-campaign-page'],
      ['/accept-invite', 'accept-invite-page'],
      ['/show-sell/units', 'show-sell-routes'],
      ['/scouts/p1/campaigns', 'scout-campaigns-page'],
      ['/scouts/p1/manage', 'scout-management-page'],
      ['/scouts/p1/campaigns/c1', 'campaign-layout'],
      ['/account/settings', 'user-settings-page'],
      ['/catalogs', 'catalogs-page'],
      ['/catalogs/cat1/preview', 'catalog-preview-page'],
      ['/campaign-reports', 'campaign-reports-page'],
      ['/shared-campaigns', 'shared-campaigns-page'],
      ['/shared-campaigns/create', 'create-shared-campaign-page'],
      ['/payment-methods', 'payment-methods-page'],
    ];

    for (const [path, testId] of cases) {
      const view = renderRoutes(path);
      expect(await screen.findByTestId(testId)).toBeInTheDocument();
      view.unmount();
    }
  });

  it('handles hash scrolling with reduced-motion and smooth behavior plus missing targets', async () => {
    const scrollTo = vi.spyOn(window, 'scrollTo').mockImplementation(() => {});
    const target = document.createElement('div');
    target.id = 'target-section';
    const scrollIntoView = vi.fn();
    target.scrollIntoView = scrollIntoView;
    document.body.appendChild(target);

    try {
      const origMatchMedia = window.matchMedia;
      window.matchMedia = vi.fn(() => ({ matches: true }) as MediaQueryList);
      try {
        const hashView = renderRoutes('/#target-section');
        await waitFor(() => expect(scrollIntoView).toHaveBeenCalledWith({ behavior: 'auto' }));
        hashView.unmount();
      } finally {
        window.matchMedia = origMatchMedia;
      }

      const missingView = renderRoutes('/#does-not-exist');
      await screen.findByTestId('landing-page');
      await new Promise((resolve) => setTimeout(resolve, 10));
      missingView.unmount();

      scrollTo.mockClear();
      const topView = renderRoutes('/login');
      await waitFor(() => expect(scrollTo).toHaveBeenCalledWith({ top: 0, behavior: 'smooth' }));
      topView.unmount();
    } finally {
      target.remove();
    }
  });
});
