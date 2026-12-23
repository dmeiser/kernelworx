import type { ApolloClient } from '@apollo/client';
import {
  loadSharedCampaigns,
  loadSharedCampaignOrders,
  sharedCampaignFetcher,
  sharedCampaignOrderFetcher,
  type SharedCampaignUnitScope,
} from './sharedCampaignReportLoader';
import { assertSharedCampaignsReadable, assertSharedCampaignScoutsReadable } from './sharedCampaignAccessRecheck';
import { discoverSharedCampaignScouts, sharedCampaignDiscoveryReads } from './sharedCampaignScoutDiscovery';
import { assembleSharedCampaignUnitSummary, type SharedCampaignUnitSummary } from './sharedCampaignUnitSummary';
import {
  sharedCampaignOrderDetailsTable,
  sharedCampaignSellerReportTable,
  type SharedCampaignReportTable,
} from './sharedCampaignReportTables';
import type { ReportProgress } from './reportLoader';

export interface SharedCampaignUnitReport {
  summary: SharedCampaignUnitSummary;
  sellerTable: SharedCampaignReportTable;
  orderTable: SharedCampaignReportTable;
}

export function sharedCampaignScopeOfCampaign(campaign: {
  unitType: string;
  unitNumber: number;
  city: string;
  state: string;
  campaignName: string;
  campaignYear: number;
  catalogId: string;
}): SharedCampaignUnitScope {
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

export async function loadSharedCampaignUnitReport(
  client: ApolloClient,
  scope: SharedCampaignUnitScope,
  options: { signal?: AbortSignal; onProgress?: (progress: ReportProgress) => void } = {},
): Promise<SharedCampaignUnitReport> {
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
  const discovery = await discoverSharedCampaignScouts(sharedCampaignDiscoveryReads(client, { signal }), { signal, onProgress: discoveryProgress });
  const revalidateAccess = async (profileIds: readonly string[], checkSignal?: AbortSignal) => {
    const rereadSignal = checkSignal ?? signal;
    // Internal validation only: keep its re-walk out of the dataset's progress total.
    const reread = await discoverSharedCampaignScouts(sharedCampaignDiscoveryReads(client, { signal: rereadSignal }), {
      signal: rereadSignal,
    });
    const readable = new Set(reread.scouts.filter((scout) => scout.canRead).map((scout) => scout.profileId));
    return new Set(profileIds.filter((profileId) => readable.has(profileId)));
  };
  const campaignDataset = await loadSharedCampaigns(
    discovery.scouts,
    (profileId) => sharedCampaignFetcher(client, profileId, signal),
    scope,
    {
      signal,
      onProgress: trackPhase(),
      // Nothing is published between campaign and order reads; the pre-publish
      // re-read in loadSharedCampaignOrders and consistent probes below verify access.
      revalidateAccess: async (profileIds) => new Set(profileIds),
    },
  );
  const orderDataset = await loadSharedCampaignOrders(
    campaignDataset.inScope,
    (campaignId) => sharedCampaignOrderFetcher(client, campaignId, signal),
    { signal, onProgress: trackPhase(), revalidateAccess },
  );
  // listMyShares is GSI-backed and listCampaignsByProfile returns empty on denial; getCampaign covers Scouts with
  // an in-scope campaign, so only uncovered Scouts still need a strongly consistent getProfile probe before publishing.
  const coveredProfileIds = new Set(campaignDataset.inScope.map((campaign) => campaign.profileId));
  const uncoveredProfileIds = discovery.scouts
    .filter((scout) => scout.canRead && !coveredProfileIds.has(scout.profileId))
    .map((scout) => scout.profileId);
  await assertSharedCampaignScoutsReadable(client, uncoveredProfileIds, signal);
  await assertSharedCampaignsReadable(client, campaignDataset.inScope, signal);
  const summary = assembleSharedCampaignUnitSummary({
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
    sellerTable: sharedCampaignSellerReportTable(summary),
    orderTable: sharedCampaignOrderDetailsTable(summary),
  };
}
