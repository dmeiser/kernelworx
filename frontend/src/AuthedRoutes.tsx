/**
 * Main App component
 *
 * Sets up routing, authentication, Apollo Client, and theme.
 */

import { Routes, Route, Navigate, useLocation } from 'react-router-dom';
import { Suspense, lazy, useEffect } from 'react';
import { ApolloProvider } from '@apollo/client/react';
import { Box, CircularProgress } from '@mui/material';
import { AuthProvider } from './contexts/AuthContext';
import { ProtectedRoute } from './components/ProtectedRoute';
import { ErrorBoundary } from './components/ErrorBoundary';
import { DevFooter } from './components/DevFooter';
import { publicApolloClient } from './lib/publicApollo';
import './lib/amplify'; // Initialize Amplify configuration (loaded only for authenticated shell)
import { AppLayout } from './components/AppLayout';
import { RouteErrorBoundary } from './components/RouteErrorBoundary';

function lazyRoute(factory: () => Promise<{ default: React.ComponentType }>): React.FC {
  const LazyComponent = lazy(factory);
  return function LazyRouteWrapper() {
    return (
      <RouteErrorBoundary>
        <LazyComponent />
      </RouteErrorBoundary>
    );
  };
}

const LandingPage = lazyRoute(() => import('./pages/LandingPage').then((m) => ({ default: m.LandingPage })));
const LoginPage = lazyRoute(() => import('./pages/LoginPage').then((m) => ({ default: m.LoginPage })));
const ForgotPasswordPage = lazyRoute(() =>
  import('./pages/ForgotPasswordPage').then((m) => ({ default: m.ForgotPasswordPage })),
);
const SignupPage = lazyRoute(() => import('./pages/SignupPage').then((m) => ({ default: m.SignupPage })));
const PrivacyPolicyPage = lazyRoute(() =>
  import('./pages/PrivacyPolicyPage').then((m) => ({ default: m.PrivacyPolicyPage })),
);
const ScoutsPage = lazyRoute(() => import('./pages/ScoutsPage').then((m) => ({ default: m.ScoutsPage })));
const ScoutCampaignsPage = lazyRoute(() =>
  import('./pages/ScoutCampaignsPage').then((m) => ({ default: m.ScoutCampaignsPage })),
);
const ScoutManagementPage = lazyRoute(() =>
  import('./pages/ScoutManagementPage').then((m) => ({ default: m.ScoutManagementPage })),
);
const CampaignLayout = lazyRoute(() => import('./pages/CampaignLayout').then((m) => ({ default: m.CampaignLayout })));
const SettingsPage = lazyRoute(() => import('./pages/SettingsPage').then((m) => ({ default: m.SettingsPage })));
const UserSettingsPage = lazyRoute(() =>
  import('./pages/UserSettingsPage').then((m) => ({ default: m.UserSettingsPage })),
);
const AcceptInvitePage = lazyRoute(() =>
  import('./pages/AcceptInvitePage').then((m) => ({ default: m.AcceptInvitePage })),
);
const AdminPage = lazyRoute(() => import('./pages/AdminPage').then((m) => ({ default: m.AdminPage })));
const UserDataPage = lazyRoute(() => import('./pages/UserDataPage').then((m) => ({ default: m.UserDataPage })));
const CatalogsPage = lazyRoute(() => import('./pages/CatalogsPage').then((m) => ({ default: m.CatalogsPage })));
const CatalogPreviewPage = lazyRoute(() =>
  import('./pages/CatalogPreviewPage').then((m) => ({ default: m.CatalogPreviewPage })),
);
const CampaignReportsPage = lazyRoute(() =>
  import('./pages/CampaignReportsPage').then((m) => ({ default: m.CampaignReportsPage })),
);
const CreateCampaignPage = lazyRoute(() =>
  import('./pages/CreateCampaignPage').then((m) => ({ default: m.CreateCampaignPage })),
);
const PaymentMethodsPage = lazyRoute(() =>
  import('./pages/PaymentMethodsPage').then((m) => ({ default: m.PaymentMethodsPage })),
);
const UnitsPage = lazyRoute(() => import('./pages/UnitsPage').then((m) => ({ default: m.UnitsPage })));
const UnitDetailPage = lazyRoute(() => import('./pages/UnitDetailPage').then((m) => ({ default: m.UnitDetailPage })));
const UnitCampaignDetailPage = lazyRoute(() =>
  import('./pages/UnitCampaignDetailPage').then((m) => ({ default: m.UnitCampaignDetailPage })),
);
const JoinUnitCampaignPage = lazyRoute(() =>
  import('./pages/JoinUnitCampaignPage').then((m) => ({ default: m.JoinUnitCampaignPage })),
);
const ShowAndSellDetailPage = lazyRoute(() =>
  import('./pages/ShowAndSellDetailPage').then((m) => ({ default: m.ShowAndSellDetailPage })),
);
const ScoutOpportunitiesPage = lazyRoute(() =>
  import('./pages/ScoutOpportunitiesPage').then((m) => ({ default: m.ScoutOpportunitiesPage })),
);
const HomePage = lazyRoute(() => import('./pages/HomePage').then((m) => ({ default: m.HomePage })));
const StoryPage = lazyRoute(() => import('./pages/StoryPage').then((m) => ({ default: m.StoryPage })));

const PublicOrderPage = lazyRoute(() =>
  import('./pages/PublicOrderPage').then((m) => ({ default: m.PublicOrderPage })),
);
const PublicReceiptPage = lazyRoute(() =>
  import('./pages/PublicReceiptPage').then((m) => ({ default: m.PublicReceiptPage })),
);

function ScrollToHash() {
  const { pathname, hash } = useLocation();

  useEffect(() => {
    const timeoutId = setTimeout(() => {
      const prefersReducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      const behavior = prefersReducedMotion ? ('auto' as const) : ('smooth' as const);
      if (hash) {
        const id = hash.replace('#', '');
        const element = document.getElementById(id);
        if (element) {
          element.scrollIntoView({ behavior });
        }
      } else {
        window.scrollTo({ top: 0, behavior });
      }
    }, 0);
    return () => clearTimeout(timeoutId);
  }, [pathname, hash]);

  return null;
}

function PageLoader() {
  return (
    <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', minHeight: '50vh' }}>
      <CircularProgress />
    </Box>
  );
}

function PublicOrderApollo({ children }: { children: React.ReactNode }) {
  return <ApolloProvider client={publicApolloClient}>{children}</ApolloProvider>;
}

function PublicRoute({ children }: { children: React.ReactNode }) {
  const { pathname } = useLocation();
  return <ErrorBoundary resetKey={pathname}>{children}</ErrorBoundary>;
}

function ProtectedAppRoute({ children, requireAdmin }: { children: React.ReactNode; requireAdmin?: boolean }) {
  const { pathname } = useLocation();
  return (
    <ProtectedRoute requireAdmin={requireAdmin}>
      <AppLayout>
        <ErrorBoundary resetKey={pathname}>{children}</ErrorBoundary>
      </AppLayout>
    </ProtectedRoute>
  );
}

function AuthedRoutes() {
  return (
    <AuthProvider>
            <Suspense fallback={<PageLoader />}>
              <ScrollToHash />
              <Routes>
                {/* Public routes */}
                <Route
                  path="/"
                  element={
                    <PublicRoute>
                      <LandingPage />
                    </PublicRoute>
                  }
                />
                <Route
                  path="/login"
                  element={
                    <PublicRoute>
                      <LoginPage />
                    </PublicRoute>
                  }
                />
                <Route
                  path="/forgot-password"
                  element={
                    <PublicRoute>
                      <ForgotPasswordPage />
                    </PublicRoute>
                  }
                />
                <Route
                  path="/signup"
                  element={
                    <PublicRoute>
                      <SignupPage />
                    </PublicRoute>
                  }
                />
                <Route
                  path="/privacy"
                  element={
                    <PublicRoute>
                      <PrivacyPolicyPage />
                    </PublicRoute>
                  }
                />
                <Route
                  path="/story"
                  element={
                    <PublicRoute>
                      <StoryPage />
                    </PublicRoute>
                  }
                />

                {/* Manual create campaign route */}
                <Route
                  path="/create-campaign"
                  element={
                    <ProtectedAppRoute>
                      <CreateCampaignPage />
                    </ProtectedAppRoute>
                  }
                />

                {/* Accept Invite: the invite mode and code are clean path
                    segments (/accept-invite, /accept-invite/:mode,
                    /accept-invite/:mode/:code); the page redirects legacy
                    ?mode=/?code= links into the canonical path. No route may
                    start with lowercase "/l" — CloudFront's /l* behavior
                    proxies those paths to the Cognito host. */}
                <Route
                  path="/accept-invite"
                  element={
                    <ProtectedAppRoute>
                      <AcceptInvitePage />
                    </ProtectedAppRoute>
                  }
                />
                <Route
                  path="/accept-invite/:mode"
                  element={
                    <ProtectedAppRoute>
                      <AcceptInvitePage />
                    </ProtectedAppRoute>
                  }
                />
                <Route
                  path="/accept-invite/:mode/:code"
                  element={
                    <ProtectedAppRoute>
                      <AcceptInvitePage />
                    </ProtectedAppRoute>
                  }
                />

                {/* Public order pages (API-key auth mode; the URL token is the authorization) */}
                <Route
                  path="/o/:campaignId/:token"
                  element={
                    <PublicRoute>
                      <PublicOrderApollo>
                        <PublicOrderPage />
                      </PublicOrderApollo>
                    </PublicRoute>
                  }
                />
                <Route
                  path="/r/:campaignId/:orderSuffix/:receiptToken"
                  element={
                    <PublicRoute>
                      <PublicOrderApollo>
                        <PublicReceiptPage />
                      </PublicOrderApollo>
                    </PublicRoute>
                  }
                />

                {/* Protected routes */}
                <Route
                  path="/home"
                  element={
                    <ProtectedAppRoute>
                      <HomePage />
                    </ProtectedAppRoute>
                  }
                />

                <Route
                  path="/scouts"
                  element={
                    <ProtectedAppRoute>
                      <ScoutsPage />
                    </ProtectedAppRoute>
                  }
                />

                <Route
                  path="/scouts/:profileId/campaigns"
                  element={
                    <ProtectedAppRoute>
                      <ScoutCampaignsPage />
                    </ProtectedAppRoute>
                  }
                />

                <Route
                  path="/scouts/:profileId/manage"
                  element={
                    <ProtectedAppRoute>
                      <ScoutManagementPage />
                    </ProtectedAppRoute>
                  }
                />

                <Route
                  path="/scouts/:profileId/campaigns/:campaignId/*"
                  element={
                    <ProtectedAppRoute>
                      <CampaignLayout />
                    </ProtectedAppRoute>
                  }
                />

                <Route
                  path="/settings"
                  element={
                    <ProtectedAppRoute>
                      <SettingsPage />
                    </ProtectedAppRoute>
                  }
                />

                <Route
                  path="/account/settings"
                  element={
                    <ProtectedAppRoute>
                      <UserSettingsPage />
                    </ProtectedAppRoute>
                  }
                />

                <Route
                  path="/catalogs/:catalogId/preview"
                  element={
                    <ProtectedAppRoute>
                      <CatalogPreviewPage />
                    </ProtectedAppRoute>
                  }
                />

                <Route
                  path="/catalogs"
                  element={
                    <ProtectedAppRoute>
                      <CatalogsPage />
                    </ProtectedAppRoute>
                  }
                />

                {/* Campaign Reports: the report mode and the unit/campaign
                    selection are clean path segments, zero query strings.
                    /campaign-reports/unit/:unitId/:unitCampaignId carries the
                    bare campaign UUID (never the UC# composite). */}
                <Route
                  path="/campaign-reports"
                  element={
                    <ProtectedAppRoute>
                      <CampaignReportsPage />
                    </ProtectedAppRoute>
                  }
                />
                <Route
                  path="/campaign-reports/:mode"
                  element={
                    <ProtectedAppRoute>
                      <CampaignReportsPage />
                    </ProtectedAppRoute>
                  }
                />
                <Route
                  path="/campaign-reports/unit/:unitId/:unitCampaignId"
                  element={
                    <ProtectedAppRoute>
                      <CampaignReportsPage />
                    </ProtectedAppRoute>
                  }
                />

                <Route
                  path="/payment-methods"
                  element={
                    <ProtectedAppRoute>
                      <PaymentMethodsPage />
                    </ProtectedAppRoute>
                  }
                />

                {/* Show & Sell unit pages (slice 2). NOTE: no route may start with
                    lowercase "/l" — CloudFront's /l* behavior proxies those paths
                    to the Cognito host, so /units, /units/:unitId, and /join are
                    the unit routes by design. Every route below is a clean
                    slash-based path: tabs are path segments (never ?tab=), the
                    unit-campaign segment carries the bare campaign UUID (never
                    the UC# composite), and each page reconstructs the database
                    IDs from the path segments. */}
                <Route
                  path="/units"
                  element={
                    <ProtectedAppRoute>
                      <UnitsPage />
                    </ProtectedAppRoute>
                  }
                />

                <Route
                  path="/units/:unitId"
                  element={
                    <ProtectedAppRoute>
                      <UnitDetailPage />
                    </ProtectedAppRoute>
                  }
                />

                <Route
                  path="/units/:unitId/:tab"
                  element={
                    <ProtectedAppRoute>
                      <UnitDetailPage />
                    </ProtectedAppRoute>
                  }
                />

                <Route
                  path="/units/:unitId/campaigns/:unitCampaignId"
                  element={
                    <ProtectedAppRoute>
                      <UnitCampaignDetailPage />
                    </ProtectedAppRoute>
                  }
                />

                <Route
                  path="/units/:unitId/campaigns/:unitCampaignId/:tab"
                  element={
                    <ProtectedAppRoute>
                      <UnitCampaignDetailPage />
                    </ProtectedAppRoute>
                  }
                />

                <Route
                  path="/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId"
                  element={
                    <ProtectedAppRoute>
                      <ShowAndSellDetailPage />
                    </ProtectedAppRoute>
                  }
                />

                <Route
                  path="/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId/:tab"
                  element={
                    <ProtectedAppRoute>
                      <ShowAndSellDetailPage />
                    </ProtectedAppRoute>
                  }
                />

                {/* Parent Show & Sells hub: the parent-level opportunities list
                    (replaces the old /campaigns/:campaignId/opportunities route). */}
                <Route
                  path="/show-sells"
                  element={
                    <ProtectedAppRoute>
                      <ScoutOpportunitiesPage />
                    </ProtectedAppRoute>
                  }
                />
                <Route
                  path="/show-sells/:showAndSellId"
                  element={
                    <ProtectedAppRoute>
                      <ScoutOpportunitiesPage />
                    </ProtectedAppRoute>
                  }
                />

                {/* Join: the join code is a clean path segment (/join/:code);
                    the page redirects legacy ?code= links (printed QRs) into
                    the canonical path. */}
                <Route
                  path="/join"
                  element={
                    <ProtectedAppRoute>
                      <JoinUnitCampaignPage />
                    </ProtectedAppRoute>
                  }
                />
                <Route
                  path="/join/:code"
                  element={
                    <ProtectedAppRoute>
                      <JoinUnitCampaignPage />
                    </ProtectedAppRoute>
                  }
                />

                <Route
                  path="/admin"
                  element={
                    <ProtectedAppRoute requireAdmin>
                      <AdminPage />
                    </ProtectedAppRoute>
                  }
                />

                <Route
                  path="/admin/user-data/:accountId"
                  element={
                    <ProtectedAppRoute requireAdmin>
                      <UserDataPage />
                    </ProtectedAppRoute>
                  }
                />

                {/* 404 catch-all */}
                <Route path="*" element={<Navigate to="/" replace />} />
              </Routes>
            </Suspense>
            <DevFooter />
          </AuthProvider>
  );
}

export default AuthedRoutes;
