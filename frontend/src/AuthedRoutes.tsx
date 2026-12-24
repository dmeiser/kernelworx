import { Routes, Route, Navigate, Outlet, useLocation } from 'react-router-dom';
import { Suspense, useEffect } from 'react';
import { ApolloProvider } from '@apollo/client/react';
import { Box, CircularProgress } from '@mui/material';
import { AuthProvider } from './contexts/AuthContext';
import { ProtectedRoute } from './components/ProtectedRoute';
import { ErrorBoundary } from './components/ErrorBoundary';
import { DevFooter } from './components/DevFooter';
import { publicApolloClient } from './lib/publicApollo';
import './lib/amplify';
import { AppLayout } from './components/AppLayout';
import { lazyRoute } from './components/lazyRoute';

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
const SharedCampaignsPage = lazyRoute(() =>
  import('./pages/SharedCampaignsPage').then((m) => ({ default: m.SharedCampaignsPage })),
);
const CreateSharedCampaignPage = lazyRoute(() =>
  import('./pages/CreateSharedCampaignPage').then((m) => ({ default: m.CreateSharedCampaignPage })),
);
const PaymentMethodsPage = lazyRoute(() =>
  import('./pages/PaymentMethodsPage').then((m) => ({ default: m.PaymentMethodsPage })),
);
const HomePage = lazyRoute(() => import('./pages/HomePage').then((m) => ({ default: m.HomePage })));
const StoryPage = lazyRoute(() => import('./pages/StoryPage').then((m) => ({ default: m.StoryPage })));

const ShowSellRoutes = lazyRoute(() => import('./ShowSellRoutes').then((m) => ({ default: m.ShowSellRoutes })));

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

function ProtectedAppLayout({ requireAdmin = false }: { requireAdmin?: boolean }) {
  const { pathname } = useLocation();
  return (
    <ProtectedRoute requireAdmin={requireAdmin}>
      <AppLayout>
        <ErrorBoundary resetKey={pathname}>
          <Outlet />
        </ErrorBoundary>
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

          <Route element={<ProtectedAppLayout />}>
            <Route path="/c/:sharedCampaignCode" element={<CreateCampaignPage />} />
            <Route path="/create-campaign" element={<CreateCampaignPage />} />
            <Route path="/accept-invite" element={<AcceptInvitePage />} />
            <Route path="/home" element={<HomePage />} />
            <Route path="/show-sell/*" element={<ShowSellRoutes />} />
            <Route path="/scouts" element={<ScoutsPage />} />
            <Route path="/scouts/:profileId/campaigns" element={<ScoutCampaignsPage />} />
            <Route path="/scouts/:profileId/manage" element={<ScoutManagementPage />} />
            <Route path="/scouts/:profileId/campaigns/:campaignId/*" element={<CampaignLayout />} />
            <Route path="/settings" element={<SettingsPage />} />
            <Route path="/account/settings" element={<UserSettingsPage />} />
            <Route path="/catalogs/:catalogId/preview" element={<CatalogPreviewPage />} />
            <Route path="/catalogs" element={<CatalogsPage />} />
            <Route path="/campaign-reports" element={<CampaignReportsPage />} />
            <Route path="/shared-campaigns" element={<SharedCampaignsPage />} />
            <Route path="/shared-campaigns/create" element={<CreateSharedCampaignPage />} />
            <Route path="/payment-methods" element={<PaymentMethodsPage />} />
          </Route>
          <Route element={<ProtectedAppLayout requireAdmin />}>
            <Route path="/admin" element={<AdminPage />} />
            <Route path="/admin/user-data/:accountId" element={<UserDataPage />} />
          </Route>

          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </Suspense>
      <DevFooter />
    </AuthProvider>
  );
}

export default AuthedRoutes;
