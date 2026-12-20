/**
 * The browser unit report: what `getUnitReport` answered, assembled from the
 * caller's own authorized reads (delivery checklist §8.2.6, `WEB-MIG-01`).
 *
 * `CampaignReportsPage` used to call `getUnitReport`, and the server walked
 * `listMyProfiles` / `listMyShares`, then every Campaign page of each Scout, then
 * every Order page of each Campaign in scope. The browser now walks the exact
 * same path through the shared loader: discovery (`legacyScoutDiscovery`), scoped
 * Campaigns (`loadLegacyCampaigns`), their Orders (`loadLegacyOrders`), and one
 * assembly (`assembleLegacyUnitSummary`), with a re-read of who the caller can
 * still see before the rows are published.
 *
 * Nothing is added to the API: the caller sees the same Scouts, Campaigns and
 * Orders the resolvers already authorize, and a revoked or cross-tenant Scout
 * contributes nothing because its Campaign read is never granted.
 */

import type { ApolloClient } from '@apollo/client';
import {
  loadLegacyCampaigns,
  loadLegacyOrders,
  legacyCampaignFetcher,
  legacyOrderFetcher,
  type LegacyUnitScope,
} from './legacyReportLoader';
import { assertLegacyCampaignsReadable, assertLegacyScoutsReadable } from './legacyCampaignRecheck';
import { discoverLegacyScouts, legacyDiscoveryReads } from './legacyScoutDiscovery';
import { assembleLegacyUnitSummary, type LegacyUnitSummary } from './legacyUnitSummary';
import {
  legacyOrderDetailsTable,
  legacySellerReportTable,
  type LegacyReportTable,
} from './legacyReportTables';
import type { ReportProgress } from './reportLoader';

/** What the page renders and exports from: the assembled facts and both workbooks. */
export interface LegacyUnitReport {
  summary: LegacyUnitSummary;
  sellerTable: LegacyReportTable;
  orderTable: LegacyReportTable;
}

/** The unit a shared campaign selects, as its fields read on `GqlSharedCampaign`. */
export function legacyScopeOfCampaign(campaign: {
  unitType: string;
  unitNumber: number;
  city: string;
  state: string;
  campaignName: string;
  campaignYear: number;
  catalogId: string;
}): LegacyUnitScope {
  return {
    unitType: campaign.unitType,
    unitNumber: campaign.unitNumber,
    city: campaign.city,
    state: campaign.state,
    campaignName: campaign.campaignName,
    campaignYear: campaign.campaignYear,
    catalogId: campaign.catalogId,
  };
}

/**
 * Load every readable Scout, every Campaign of each, and every Order of every
 * Campaign in the unit's scope, then assemble the report.
 *
 * Any failed page, an incomplete row, or a revocation mid-walk throws; no partial
 * summary is returned. The caller's signal cancels both the walk and the HTTP
 * requests it has not yet answered.
 */
export async function loadLegacyUnitReport(
  client: ApolloClient,
  scope: LegacyUnitScope,
  options: { signal?: AbortSignal; onProgress?: (progress: ReportProgress) => void } = {},
): Promise<LegacyUnitReport> {
  const { signal } = options;
  // Each phase walks with its own counter starting at zero; report one running
  // total so a progress line never falls back at a phase boundary.
  let reported: ReportProgress = { pages: 0, rows: 0, nextCursor: null };
  const trackPhase = (): ((next: ReportProgress) => void) | undefined => {
    const base = reported;
    return options.onProgress
      ? (next: ReportProgress) => {
          reported = { pages: base.pages + next.pages, rows: base.rows + next.rows, nextCursor: null };
          options.onProgress?.(reported);
        }
      : undefined;
  };
  const discoveryProgress = trackPhase();
  const discovery = await discoverLegacyScouts(legacyDiscoveryReads(client, { signal }), { signal, onProgress: discoveryProgress });
  const revalidateAccess = async (profileIds: readonly string[], checkSignal?: AbortSignal) => {
    const rereadSignal = checkSignal ?? signal;
    // Internal validation only: keep its re-walk out of the dataset's progress total.
    const reread = await discoverLegacyScouts(legacyDiscoveryReads(client, { signal: rereadSignal }), {
      signal: rereadSignal,
    });
    const readable = new Set(reread.scouts.filter((scout) => scout.canRead).map((scout) => scout.profileId));
    return new Set(profileIds.filter((profileId) => readable.has(profileId)));
  };
  const campaignDataset = await loadLegacyCampaigns(
    discovery.scouts,
    (profileId) => legacyCampaignFetcher(client, profileId, signal),
    scope,
    { signal, onProgress: trackPhase(), revalidateAccess },
  );
  const orderDataset = await loadLegacyOrders(
    campaignDataset.inScope,
    (campaignId) => legacyOrderFetcher(client, campaignId, signal),
    { signal, onProgress: trackPhase(), revalidateAccess },
  );
  // listMyShares reads an eventually consistent GSI; re-read every attempted
  // Scout through getProfile's consistent share check (even one whose campaign
  // read answered an empty page), plus each in-scope campaign, before publishing.
  await assertLegacyScoutsReadable(
    client,
    discovery.scouts.filter((scout) => scout.canRead).map((scout) => scout.profileId),
    signal,
  );
  await assertLegacyCampaignsReadable(client, campaignDataset.inScope, signal);
  const summary = assembleLegacyUnitSummary({
    scope,
    scouts: discovery.scouts,
    campaigns: campaignDataset.inScope,
    orders: orderDataset.orders,
    source: {
      scouts: discovery.scouts.length,
      campaigns: campaignDataset.inScope.length,
      orders: orderDataset.source.orderRows,
    },
  });
  return {
    summary,
    sellerTable: legacySellerReportTable(summary),
    orderTable: legacyOrderDetailsTable(summary),
  };
}
