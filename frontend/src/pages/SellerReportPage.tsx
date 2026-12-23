import React, { useCallback, useMemo } from 'react';
import { useApolloClient } from '@apollo/client/react';
import { Typography } from '@mui/material';
import {
  LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATIONS,
  LIST_UNIT_CAMPAIGN_CREDIT_ALLOCATIONS,
  LIST_UNIT_CAMPAIGN_ORDER_LINES,
  LIST_UNIT_CAMPAIGN_ROSTER,
} from '../lib/graphql';
import { loadReportDataset, mapBounded, reportPageFetcher } from '../lib/reportLoader';
import {
  orderLineIdentity,
  reportRead,
  verifyVersionPicture,
  type ReportRead,
  type ReportWalkResult,
} from '../lib/reportScreen';
import {
  assertVersionPictureUnchanged,
  collectVersions,
  mergeVersionPictures,
  orderLineSource,
  participantPendingSource,
  sellerCreditSource,
  type VersionSource,
} from '../lib/reportValidation';
import {
  assembleSellerReport,
  type DeduplicationReport,
  type RosterFact,
  type SellerCreditFact,
  type SellerOrderLineFact,
  type SellerPendingFact,
  type SellerReportResult,
} from '../lib/sellerReport';
import { useReportScreen } from '../hooks/useReportScreen';
import { ReportScreenView, type ReportScreenSection } from '../components/ReportScreenView';
import { ReportAccessGate } from '../components/ReportAccessGate';
import { useReportParams } from '../lib/reportScope';
import { SHOW_SELL_BASE } from '../lib/units';
import type {
  GqlAdminOrderLineFact,
  GqlParticipantPendingAllocation,
  GqlScoutSalesAllocation,
  GqlUnitCampaignMembership,
} from '../types/graphql-generated';

const rosterSource: VersionSource<GqlUnitCampaignMembership> = {
  sourceId: (row) => `roster:${row.unitCampaignId}:${row.campaignId}:${row.profileId}`,
  version: (row) => row.version,
};

function sellerReads(unitCampaignId: string): ReportRead[] {
  return [
    reportRead<GqlUnitCampaignMembership>({
      label: 'Roster',
      query: LIST_UNIT_CAMPAIGN_ROSTER,
      field: 'unitCampaignRoster',
      variables: { unitCampaignId, status: undefined },
      identity: (row) => `roster:${row.unitCampaignId}:${row.campaignId}:${row.profileId}`,
      versions: rosterSource,
    }),
    reportRead<GqlAdminOrderLineFact>({
      label: 'Order lines',
      query: LIST_UNIT_CAMPAIGN_ORDER_LINES,
      field: 'unitCampaignOrderLines',
      variables: { unitCampaignId },
      createIdentity: () => orderLineIdentity('line:'),
      versions: orderLineSource,
    }),
    reportRead<GqlScoutSalesAllocation>({
      label: 'Show & Sell credit',
      query: LIST_UNIT_CAMPAIGN_CREDIT_ALLOCATIONS,
      field: 'unitCampaignCreditAllocations',
      variables: { unitCampaignId },
      identity: (row) => `credit:${row.allocationId}`,
      versions: sellerCreditSource,
    }),
  ];
}

function rosterFacts(rows: readonly unknown[]): RosterFact[] {
  return (rows as readonly GqlUnitCampaignMembership[]).map((row) => ({
    unitCampaignId: row.unitCampaignId,
    campaignId: row.campaignId,
    profileId: row.profileId,
    scoutName: row.scoutName,
    campaignName: row.campaignName,
    status: row.status,
    joinedAt: row.joinedAt,
    removedAt: row.removedAt,
  }));
}

function orderLineFacts(rows: readonly unknown[]): SellerOrderLineFact[] {
  return (rows as readonly GqlAdminOrderLineFact[]).map((row) => ({
    orderId: row.orderId,
    lineItemId: row.lineItemId,
    campaignId: row.campaignId,
    profileId: row.profileId,
    unitCampaignId: row.unitCampaignId,
    productId: row.productId,
    productName: row.productName,
    quantity: row.quantity,
    fulfilledQuantity: row.fulfilledQuantity,
    subtotalCents: row.subtotalCents,
    orderDate: row.orderDate,
  }));
}

function creditFacts(rows: readonly unknown[]): SellerCreditFact[] {
  return (rows as readonly GqlScoutSalesAllocation[]).map((row) => ({
    allocationId: row.allocationId,
    finalizationId: row.finalizationId,
    versionNumber: row.versionNumber,
    showAndSellId: row.showAndSellId,
    unitCampaignId: row.unitCampaignId,
    campaignId: row.campaignId,
    profileId: row.profileId,
    actualMinutes: row.actualMinutes,
    baseAmountCents: row.baseAmountCents,
    roundingCreditCents: row.roundingCreditCents,
    amountCents: row.amountCents,
    status: row.status,
  }));
}

function pendingFact(row: GqlParticipantPendingAllocation): SellerPendingFact {
  return {
    showAndSellId: row.showAndSellId,
    unitCampaignId: row.unitCampaignId,
    campaignId: row.campaignId,
    profileId: row.profileId,
    pendingAmountCents: row.pendingAmountCents,
  };
}

function campaignIdsOf(roster: readonly RosterFact[]): string[] {
  return [...new Set(roster.map((row) => row.campaignId))].sort();
}

async function pendingFacts(
  client: ReturnType<typeof useApolloClient>,
  unitCampaignId: string,
  roster: readonly RosterFact[],
  signal: AbortSignal,
): Promise<{ rows: SellerPendingFact[]; versions: Record<string, number> }> {
  const pictures: Record<string, number>[] = [];
  const rows = await mapBounded(
    campaignIdsOf(roster),
    async (campaignId) => {
      const dataset = await loadReportDataset<GqlParticipantPendingAllocation>(
        reportPageFetcher<GqlParticipantPendingAllocation>({
          client,
          query: LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATIONS,
          field: 'scoutCampaignPendingAllocations',
          variables: { campaignId, unitCampaignId },
          signal,
        }),
        { signal },
      );
      pictures.push(collectVersions(dataset.rows, participantPendingSource));
      return dataset.rows.map(pendingFact);
    },
    { signal },
  );
  return { rows, versions: mergeVersionPictures(pictures) };
}

export const SellerReportPage: React.FC = () => {
  const { unitId, unitCampaignId } = useReportParams();
  return (
    <ReportAccessGate unitCampaignId={unitCampaignId} unitId={unitId}>
      {(campaign) => (
        <SellerReportBody unitId={unitId} unitCampaignId={unitCampaignId} campaignName={campaign.campaignName} />
      )}
    </ReportAccessGate>
  );
};

const SellerReportBody: React.FC<{ unitId: string; unitCampaignId: string; campaignName: string }> = ({
  unitId,
  unitCampaignId,
  campaignName,
}) => {
  const client = useApolloClient();
  const reads = useMemo(() => sellerReads(unitCampaignId), [unitCampaignId]);

  const assemble = useCallback(
    async (walk: ReportWalkResult, generatedAt: string, signal: AbortSignal): Promise<SellerReportResult> => {
      const [rosterRows, lineRows, creditRows] = walk.reads.map((read) => read.rows);
      const roster = rosterFacts(rosterRows);
      const pending = await pendingFacts(client, unitCampaignId, roster, signal);
      const recheckedPending = await pendingFacts(client, unitCampaignId, roster, signal);
      assertVersionPictureUnchanged(pending.versions, recheckedPending.versions);
      await verifyVersionPicture(client, reads, walk.versions, { scope: { unitCampaignId }, signal });
      return assembleSellerReport(
        {
          unitCampaignId,
          orderLines: orderLineFacts(lineRows),
          creditRows: creditFacts(creditRows),
          pendingAllocations: pending.rows,
          roster,
        },
        { filters: [], generatedAt, sourceVersions: mergeVersionPictures([walk.versions, pending.versions]) },
      );
    },
    [client, reads, unitCampaignId],
  );

  const screen = useReportScreen<SellerReportResult>({
    client,
    scope: { unitCampaignId },
    reads,
    walkKey: unitCampaignId,
    assemble,
  });

  const report = screen.state.report;
  return (
    <ReportScreenView<SellerReportResult>
      title="Unit sellers"
      subtitle={`${campaignName} — each Scout Campaign and Scout, with sales, credit by state, and the approved-only total`}
      backTo={{ to: `${SHOW_SELL_BASE}/units/${unitId}/campaigns/${unitCampaignId}?tab=reports`, label: 'Campaign' }}
      offered={['csv', 'xlsx', 'print']}
      note={report === undefined ? undefined : <DeduplicationNote deduplication={report.deduplication} />}
      load={screen.state}
      onRetry={screen.reload}
      onCancel={screen.cancel}
      report={report}
      versions={report?.header.sourceVersions}
      headerOf={(value) => value.header}
      envelopeOf={(value) => ({ header: value.header, table: value.sellers })}
      sectionsOf={screenSections}
    />
  );
};

function screenSections(report: SellerReportResult): readonly ReportScreenSection[] {
  return [
    { testId: 'sellers', caption: 'Sellers by Scout Campaign and Scout', table: report.sellers },
    { testId: 'lines', caption: 'Order lines behind the individual sales', table: report.orderLines },
  ];
}

const DeduplicationNote: React.FC<{ deduplication: DeduplicationReport }> = ({ deduplication }) => (
  <Typography variant="body2" color="text.secondary" data-testid="report-deduplication">
    {`Folded ${String(deduplication.duplicateOrderLines)} repeated Order line(s), ${String(deduplication.duplicateCreditRows)} repeated credit row(s), and ${String(
      deduplication.duplicatePendingRows,
    )} repeated pending share(s). ${String(deduplication.unidentifiedOrderLines)} Order line(s) carry no stable line id, so they are counted without being folded.`}
  </Typography>
);
