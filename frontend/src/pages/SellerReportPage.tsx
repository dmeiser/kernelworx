import React, { useCallback, useMemo } from 'react';
import { useApolloClient } from '@apollo/client/react';
import { Typography } from '@mui/material';
import {
  LIST_UNIT_CAMPAIGN_CREDIT_ALLOCATION_WATERMARKS,
  LIST_UNIT_CAMPAIGN_CREDIT_ALLOCATIONS,
  LIST_UNIT_CAMPAIGN_ORDER_LINE_WATERMARKS,
  LIST_UNIT_CAMPAIGN_ORDER_LINES,
  LIST_UNIT_CAMPAIGN_PENDING_ALLOCATION_WATERMARKS,
  LIST_UNIT_CAMPAIGN_PENDING_ALLOCATIONS,
  LIST_UNIT_CAMPAIGN_ROSTER,
  LIST_UNIT_CAMPAIGN_ROSTER_WATERMARKS,
} from '../lib/graphql';
import {
  orderLineIdentity,
  reportRead,
  type ReportRead,
  type ReportWalkResult,
} from '../lib/reportScreen';
import {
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
      watermarkQuery: LIST_UNIT_CAMPAIGN_ROSTER_WATERMARKS,
      field: 'unitCampaignRoster',
      variables: { unitCampaignId, status: undefined },
      identity: (row) => `roster:${row.unitCampaignId}:${row.campaignId}:${row.profileId}`,
      versions: rosterSource,
    }),
    reportRead<GqlAdminOrderLineFact>({
      label: 'Order lines',
      query: LIST_UNIT_CAMPAIGN_ORDER_LINES,
      watermarkQuery: LIST_UNIT_CAMPAIGN_ORDER_LINE_WATERMARKS,
      field: 'unitCampaignOrderLines',
      variables: { unitCampaignId },
      createIdentity: () => orderLineIdentity('line:'),
      versions: orderLineSource,
    }),
    reportRead<GqlScoutSalesAllocation>({
      label: 'Show & Sell credit',
      query: LIST_UNIT_CAMPAIGN_CREDIT_ALLOCATIONS,
      watermarkQuery: LIST_UNIT_CAMPAIGN_CREDIT_ALLOCATION_WATERMARKS,
      field: 'unitCampaignCreditAllocations',
      variables: { unitCampaignId },
      identity: (row) => `credit:${row.allocationId}`,
      versions: sellerCreditSource,
    }),
    reportRead<GqlParticipantPendingAllocation>({
      label: 'Pending Show & Sell shares',
      query: LIST_UNIT_CAMPAIGN_PENDING_ALLOCATIONS,
      watermarkQuery: LIST_UNIT_CAMPAIGN_PENDING_ALLOCATION_WATERMARKS,
      field: 'unitCampaignPendingAllocations',
      variables: { unitCampaignId },
      identity: (row) => `pending:${row.showAndSellId}:${row.profileId}:${row.campaignId}`,
      versions: participantPendingSource,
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

function pendingFacts(rows: readonly unknown[]): SellerPendingFact[] {
  return (rows as readonly GqlParticipantPendingAllocation[]).map((row) => ({
    showAndSellId: row.showAndSellId,
    unitCampaignId: row.unitCampaignId,
    campaignId: row.campaignId,
    profileId: row.profileId,
    pendingAmountCents: row.pendingAmountCents,
  }));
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
    (walk: ReportWalkResult, generatedAt: string): SellerReportResult => {
      const [rosterRows, lineRows, creditRows, pendingRows] = walk.reads.map((read) => read.rows);
      return assembleSellerReport(
        {
          unitCampaignId,
          orderLines: orderLineFacts(lineRows),
          creditRows: creditFacts(creditRows),
          pendingAllocations: pendingFacts(pendingRows),
          roster: rosterFacts(rosterRows),
        },
        { filters: [], generatedAt, sourceVersions: walk.versions },
      );
    },
    [unitCampaignId],
  );

  const screen = useReportScreen<SellerReportResult>({
    client,
    scope: { unitCampaignId },
    reads,
    walkKey: unitCampaignId,
    verifyConsistency: true,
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

const DeduplicationNote: React.FC<{ deduplication: DeduplicationReport }> = ({ deduplication }) => {
  const duplicates =
    deduplication.duplicateOrderLines + deduplication.duplicateCreditRows + deduplication.duplicatePendingRows;
  const entries: readonly (readonly [number, string])[] = [
    [duplicates, `Set aside ${String(duplicates)} duplicate row(s) when combining records.`],
    [
      deduplication.unidentifiedOrderLines,
      `${String(deduplication.unidentifiedOrderLines)} Order line(s) carry no stable line id and are counted without being combined.`,
    ],
  ];
  const parts = entries.filter(([count]) => count > 0).map(([, text]) => text);
  if (parts.length === 0) return null;
  return (
    <Typography variant="body2" color="text.secondary" data-testid="report-deduplication">
      {parts.join(' ')}
    </Typography>
  );
};
