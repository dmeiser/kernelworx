/**
 * The Unit seller report (checklist §7.4.2, RPT-02, SPLIT-07, SPLIT-08).
 *
 * One row per roster identity — Unit Campaign, Scout Campaign, Scout — with that
 * identity's money kept apart by what it is: individual Order sales, approved Show &
 * Sell credit, suspended credit (its event was reopened), superseded credit (a
 * re-finalization replaced it), and the pending share a finalization preview computes
 * and nothing has approved. SPLIT-08's total is individual sales plus **approved**
 * credit only; the other columns exist so a Scout's total can be audited without
 * opening four screens.
 *
 * Every row is grouped by the scope it originated in. A sale is attributed to the Unit
 * Campaign captured on the Order at sale time, so a Scout selling for another Unit
 * under a shared Scout Campaign does not appear here at all — and a line that names
 * no origin, or another campaign's, ends the report instead of being guessed at. That
 * is the one error a seller report cannot survive: inflating a Scout with someone
 * else's sale.
 *
 * The roster state is printed as the roster holds it now. A rejoin reactivates the same
 * membership record, so a Scout who left and came back is one seller with both
 * intervals' sales, not two; the report does not claim to know which roster state a
 * past sale was taken under, because nothing retains that.
 */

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
import { reportRead, type ReportRead, type ReportWalkResult } from '../lib/reportScreen';
import type { VersionSource } from '../lib/reportValidation';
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

/** One membership's own record identity, so a roster read across a write is refused. */
const rosterSource: VersionSource<GqlUnitCampaignMembership> = {
  sourceId: (row) => `roster:${row.unitCampaignId}:${row.campaignId}:${row.profileId}`,
  version: (row) => row.version,
};

/** The three connections this report walks, in the order its follow-up reads need. */
function sellerReads(unitCampaignId: string): ReportRead[] {
  return [
    // The roster first: its Scout Campaigns are the addresses the pending read takes.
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
      // A pre-Wave-3 line carries no lineItemId; its walk position keeps two lines for the same product distinct.
      identity: (row, position) => (row.lineItemId ? `line:${row.orderId}:${row.lineItemId}` : `legacy:${row.orderId}:${row.productId}:${position}`),
    }),
    reportRead<GqlScoutSalesAllocation>({
      label: 'Show & Sell credit',
      query: LIST_UNIT_CAMPAIGN_CREDIT_ALLOCATIONS,
      field: 'unitCampaignCreditAllocations',
      variables: { unitCampaignId },
      identity: (row) => `credit:${row.allocationId}`,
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

/** The Scout Campaigns this campaign's roster names, in a stable order. */
function campaignIdsOf(roster: readonly RosterFact[]): string[] {
  return [...new Set(roster.map((row) => row.campaignId))].sort();
}

/**
 * The pending shares, one read per Scout Campaign the roster names.
 *
 * `scoutCampaignPendingAllocations` is addressed by Scout Campaign — the pending
 * picture is computed per event and per Scout Campaign, not stored per Unit Campaign
 * — so a report over a whole campaign reads one per campaign. Each is walked to its
 * end like any other connection, and the walk's signal stops the fan-out mid-list.
 */
async function pendingFacts(
  client: ReturnType<typeof useApolloClient>,
  unitCampaignId: string,
  roster: readonly RosterFact[],
  signal: AbortSignal,
): Promise<SellerPendingFact[]> {
  return mapBounded(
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
      return dataset.rows.map(pendingFact);
    },
    { signal },
  );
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

/** The report itself, once the campaign behind it is known to be the caller's. */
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
      const pendingAllocations = await pendingFacts(client, unitCampaignId, roster, signal);
      return assembleSellerReport(
        {
          unitCampaignId,
          orderLines: orderLineFacts(lineRows),
          creditRows: creditFacts(creditRows),
          pendingAllocations,
          roster,
        },
        { filters: [], generatedAt, sourceVersions: walk.versions },
      );
    },
    [client, unitCampaignId],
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
      subtitle={`${campaignName} — each Scout Campaign and Scout, with sales, credit by state, and the SPLIT-08 total`}
      backTo={{ to: `${SHOW_SELL_BASE}/units/${unitId}/campaigns/${unitCampaignId}`, label: 'Campaign' }}
      offered={['csv', 'xlsx', 'print']}
      note={report === undefined ? undefined : <DeduplicationNote deduplication={report.deduplication} />}
      load={screen.state}
      onRetry={screen.reload}
      onCancel={screen.cancel}
      report={report}
      versions={screen.state.versions}
      headerOf={(value) => value.header}
      envelopeOf={(value) => ({ header: value.header, table: value.sellers })}
      sectionsOf={screenSections}
    />
  );
};

/** The report's tables: the seller rows, then the Order lines they are made of. */
function screenSections(report: SellerReportResult): readonly ReportScreenSection[] {
  return [
    { testId: 'sellers', caption: 'Sellers by Scout Campaign and Scout', table: report.sellers },
    { testId: 'lines', caption: 'Order lines behind the individual sales', table: report.orderLines },
  ];
}

/**
 * How many rows the identity check folded, and how many it could not judge.
 *
 * A page answered twice is not the same as a Scout selling twice: the report dedupes
 * by each row's own stable identity, and a line written before stable line ids carries
 * no identity to fold by — so it is counted, never merged. Saying which happened is
 * what lets a reader reconcile this report against a raw export.
 */
const DeduplicationNote: React.FC<{ deduplication: DeduplicationReport }> = ({ deduplication }) => (
  <Typography variant="body2" color="text.secondary" data-testid="report-deduplication">
    {`Folded ${String(deduplication.duplicateOrderLines)} repeated Order line(s), ${String(deduplication.duplicateCreditRows)} repeated credit row(s), and ${String(
      deduplication.duplicatePendingRows,
    )} repeated pending share(s). ${String(deduplication.unidentifiedOrderLines)} Order line(s) carry no stable line id, so they are counted without being folded.`}
  </Typography>
);
