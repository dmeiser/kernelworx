/**
 * Show & Sell routes, open to every signed-in account (the wave-7 reveal).
 *
 * Nothing here reads a group claim any more. What decides whether a screen has
 * anything to show is the Unit grant behind the resolver it calls, so an account
 * with no grant reaches the screen and gets the API's tenant-isolating refusal —
 * the screen's error/empty state, not a redirect to the app root. Hiding the
 * route behind a Cognito group was presentation only, and it hid the feature
 * from accounts whose grants already entitled them to it.
 *
 * A grant is per Unit: an account that administers one Unit is refused every
 * other Unit exactly as before.
 */

import React, { Suspense } from 'react';
import { Navigate, Route, Routes } from 'react-router-dom';
import { Box, CircularProgress } from '@mui/material';

function lazyRoute(factory: () => Promise<{ default: React.ComponentType }>): React.FC {
  const Component = React.lazy(factory);
  return () => (
    <Suspense
      fallback={
        <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', minHeight: '50vh' }}>
          <CircularProgress />
        </Box>
      }
    >
      <Component />
    </Suspense>
  );
}

const UnitsPage = lazyRoute(() => import('./pages/UnitsPage').then((m) => ({ default: m.UnitsPage })));
const UnitWorkspacePage = lazyRoute(() =>
  import('./pages/UnitWorkspacePage').then((m) => ({ default: m.UnitWorkspacePage })),
);
const UnitCampaignWorkspacePage = lazyRoute(() =>
  import('./pages/UnitCampaignWorkspacePage').then((m) => ({ default: m.UnitCampaignWorkspacePage })),
);
const UnitCampaignJoinPage = lazyRoute(() =>
  import('./pages/UnitCampaignJoinPage').then((m) => ({ default: m.UnitCampaignJoinPage })),
);
const ShowSellEventListPage = lazyRoute(() =>
  import('./pages/ShowSellEventListPage').then((m) => ({ default: m.ShowSellEventListPage })),
);
const ShowSellEventDetailPage = lazyRoute(() =>
  import('./pages/ShowSellEventDetailPage').then((m) => ({ default: m.ShowSellEventDetailPage })),
);
const ShowSellOpportunitiesPage = lazyRoute(() =>
  import('./pages/ShowSellOpportunitiesPage').then((m) => ({ default: m.ShowSellOpportunitiesPage })),
);
const InventoryReportPage = lazyRoute(() =>
  import('./pages/InventoryReportPage').then((m) => ({ default: m.InventoryReportPage })),
);
const WeOweReportPage = lazyRoute(() =>
  import('./pages/WeOweReportPage').then((m) => ({ default: m.WeOweReportPage })),
);
const SellerReportPage = lazyRoute(() =>
  import('./pages/SellerReportPage').then((m) => ({ default: m.SellerReportPage })),
);
const ShowSellReportPage = lazyRoute(() =>
  import('./pages/ShowSellReportPage').then((m) => ({ default: m.ShowSellReportPage })),
);
const ScoutReportPage = lazyRoute(() =>
  import('./pages/ScoutReportPage').then((m) => ({ default: m.ScoutReportPage })),
);

export const ShowSellRoutes: React.FC = () => {
  return (
    <Routes>
      <Route path="units" element={<UnitsPage />} />
      <Route path="units/:unitId" element={<UnitWorkspacePage />} />
      <Route path="units/:unitId/campaigns/:unitCampaignId" element={<UnitCampaignWorkspacePage />} />
      {/* Stage 3: the admin event surfaces sit under the campaign they belong to,
          and the participant surface is its own tree because a joined Scout is
          not a Unit Admin and reaches the campaign through a join code or link. */}
      <Route path="units/:unitId/campaigns/:unitCampaignId/show-sell" element={<ShowSellEventListPage />} />
      <Route
        path="units/:unitId/campaigns/:unitCampaignId/show-sell/:showAndSellId"
        element={<ShowSellEventDetailPage />}
      />
      {/* The reports hang off the campaign they report on: the scope is in the URL,
          so a report link can be handed to another admin of the same campaign. */}
      <Route path="units/:unitId/campaigns/:unitCampaignId/reports/inventory" element={<InventoryReportPage />} />
      <Route path="units/:unitId/campaigns/:unitCampaignId/reports/we-owe" element={<WeOweReportPage />} />
      <Route path="units/:unitId/campaigns/:unitCampaignId/reports/sellers" element={<SellerReportPage />} />
      {/* One event's report sits beside the event it reports on: the current picture
          and any approved finalization version are both answers about this event. */}
      <Route
        path="units/:unitId/campaigns/:unitCampaignId/show-sell/:showAndSellId/report"
        element={<ShowSellReportPage />}
      />
      <Route path="campaigns/:unitCampaignId/opportunities" element={<ShowSellOpportunitiesPage />} />
      {/* A Scout's own report is addressed by the Scout it counts, because the assembler
          counts exactly one Scout: an account holding several is asked which. */}
      <Route path="scout/report" element={<ScoutReportPage />} />
      <Route path="scout/report/:profileId" element={<ScoutReportPage />} />
      <Route path="campaigns/:unitCampaignId/scout-report" element={<ScoutReportPage />} />
      <Route path="campaigns/:unitCampaignId/scout-report/:profileId" element={<ScoutReportPage />} />
      <Route path="join" element={<UnitCampaignJoinPage />} />
      <Route path="*" element={<Navigate to="units" replace />} />
    </Routes>
  );
};
