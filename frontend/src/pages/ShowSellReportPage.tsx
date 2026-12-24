import React, { useCallback, useMemo, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useApolloClient, useQuery } from '@apollo/client/react';
import type { DocumentNode, OperationVariables } from '@apollo/client';
import { Box, Button, LinearProgress, MenuItem, Select, Stack, Typography } from '@mui/material';
import {
  GET_SHOW_AND_SELL,
  GET_SHOW_AND_SELL_FINALIZATION,
  GET_SHOW_AND_SELL_FINALIZATION_PREVIEW,
  LIST_EVENT_INVENTORY_ALLOCATION_WATERMARKS,
  LIST_EVENT_INVENTORY_ALLOCATIONS,
  LIST_FINALIZATION_CREDITS,
  LIST_FINALIZATION_RETURN_LINES,
  LIST_FINALIZATION_SALE_SNAPSHOTS,
  LIST_FINALIZATION_WORK_SNAPSHOTS,
  LIST_SHOW_AND_SELL_FINALIZATIONS,
  LIST_SHOW_AND_SELL_SALE_WATERMARKS,
  LIST_SHOW_AND_SELL_SALES,
  LIST_SHOW_AND_SELL_SIGNUP_WATERMARKS,
  LIST_SHOW_AND_SELL_SIGNUPS,
} from '../lib/graphql';
import { abortContext, loadReportDataset, reportPageFetcher } from '../lib/reportLoader';
import { useCompleteConnection } from '../hooks/useCompleteConnection';
import {
  reportRead,
  verifyVersionPicture,
  type LoadedRead,
  type ReportRead,
  type ReportWalkResult,
} from '../lib/reportScreen';
import {
  ReportValidationError,
  assertVersionMatch,
  validateFinalizationDataset,
  type FinalizationRecord,
  type ReportScope,
  type SnapshotCollection,
} from '../lib/reportValidation';
import type { ReportTable } from '../lib/reportModel';
import {
  assembleCurrentShowAndSellReport,
  assembleHistoricalShowAndSellReport,
  type CurrentSaleFact,
  type EventAllocationSummaryFact,
  type FinalizationCreditFact,
  type FinalizationFact,
  type FinalizationReturnFact,
  type FinalizationWorkFact,
  type FrozenSaleSnapshotFact,
  type RoundingDraftFact,
  type ShowAndSellEventFact,
  summaryTableOf,
  type ShowAndSellReportResult,
  type SignupFact,
} from '../lib/showSellReport';
import { useReportScreen } from '../hooks/useReportScreen';
import { ReportScreenView, type ReportScreenSection } from '../components/ReportScreenView';
import { ReportAccessGate } from '../components/ReportAccessGate';
import { useReportParams } from '../lib/reportScope';
import { ErrorAlert } from '../components/ErrorAlert';
import { finalizationStateLabel } from '../lib/finalization';
import { showAndSellStatusLabel } from '../lib/showSell';
import { SHOW_SELL_BASE } from '../lib/units';
import type {
  GqlFinalizationSaleSnapshot,
  GqlFinalizationWorkSnapshot,
  GqlReturnReconciliationLine,
  GqlScoutSalesAllocation,
  GqlShowAndSellAdminFieldsFragment,
  GqlShowAndSellAllocation,
  GqlShowAndSellFinalization,
  GqlShowAndSellSale,
  GqlShowAndSellSignup,
  GqlShowAndSellFinalizationSummary,
  GqlGetShowAndSellQuery,
  GqlListShowAndSellFinalizationsQuery,
} from '../types/graphql-generated';

const CURRENT = 'current';

const NO_PENDING_PICTURE: readonly string[] = ['FINALIZED', 'CANCELLED'];

function eventFact(event: GqlShowAndSellAdminFieldsFragment): ShowAndSellEventFact {
  return {
    showAndSellId: event.showAndSellId,
    unitCampaignId: event.unitCampaignId,
    locationName: event.locationName,
    address: event.address,
    startAt: event.startAt,
    endAt: event.endAt,
    status: event.status,
    splitMethod: event.splitMethod,
    weOweEnabled: event.weOweEnabled,
    version: event.version,
  };
}

function currentSaleFact(sale: GqlShowAndSellSale): CurrentSaleFact {
  return {
    saleId: sale.saleId,
    showAndSellId: sale.showAndSellId,
    saleAt: sale.saleAt,
    buyerName: sale.buyerName,
    paymentMethodSnapshot: sale.paymentMethodSnapshot,
    totalCents: sale.totalCents,
    status: sale.status,
    lineItems: sale.lineItems,
  };
}

function frozenSaleFact(sale: GqlFinalizationSaleSnapshot): FrozenSaleSnapshotFact {
  return {
    finalizationId: sale.finalizationId,
    saleId: sale.saleId,
    saleAt: sale.saleAt,
    buyerName: sale.buyerName,
    paymentMethodSnapshot: sale.paymentMethodSnapshot,
    totalCents: sale.totalCents,
    lineItems: sale.lineItems,
  };
}

function signupFact(signup: GqlShowAndSellSignup): SignupFact {
  return {
    showAndSellId: signup.showAndSellId,
    slotId: signup.slotId,
    profileId: signup.profileId,
    campaignId: signup.campaignId,
    status: signup.status,
    actualMinutes: signup.actualMinutes,
    confirmedByAccountId: signup.confirmedByAccountId,
  };
}

function allocationFact(allocation: GqlShowAndSellAllocation): EventAllocationSummaryFact {
  return {
    productId: allocation.productId,
    showAndSellId: allocation.showAndSellId,
    status: allocation.status,
    allocatedQty: allocation.allocatedQty,
    soldQty: allocation.soldQty,
    releasedQty: allocation.releasedQty,
    remainingQty: allocation.remainingQty,
  };
}

function finalizationFact(record: GqlShowAndSellFinalization): FinalizationFact {
  return {
    finalizationId: record.finalizationId,
    showAndSellId: record.showAndSellId,
    versionNumber: record.versionNumber,
    status: record.status,
    wholePoolCents: record.wholePoolCents,
    splitMethod: record.splitMethod,
    sourceEventVersion: record.sourceEventVersion,
    approvedAt: record.approvedAt,
    previousFinalizationId: record.previousFinalizationId,
    cash: {
      calculatedExpectedCents: record.cash.calculatedExpectedCents,
      manualAdjustmentCents: record.cash.manualAdjustmentCents,
      manualAdjustmentReason: record.cash.manualAdjustmentReason,
      adjustedExpectedCents: record.cash.adjustedExpectedCents,
      actualCashCents: record.cash.actualCashCents,
      discrepancyCents: record.cash.discrepancyCents,
      discrepancyExplanation: record.cash.discrepancyExplanation,
    },
  };
}

function readsFor(unitCampaignId: string, showAndSellId: string, finalizationId: string | null): ReportRead[] {
  if (finalizationId === null) {
    return [
      reportRead<GqlShowAndSellSale>({
        label: 'Sales',
        query: LIST_SHOW_AND_SELL_SALES,
        watermarkQuery: LIST_SHOW_AND_SELL_SALE_WATERMARKS,
        field: 'showAndSellSales',
        variables: { showAndSellId, status: undefined },
        identity: (row) => `sale:${row.saleId}`,
        versions: { sourceId: (row) => `sale:${row.saleId}`, version: (row) => row.revision },
      }),
      reportRead<GqlShowAndSellSignup>({
        label: 'Signups',
        query: LIST_SHOW_AND_SELL_SIGNUPS,
        watermarkQuery: LIST_SHOW_AND_SELL_SIGNUP_WATERMARKS,
        field: 'showAndSellSignups',
        variables: { showAndSellId, status: undefined },
        identity: (row) => `signup:${row.showAndSellId}:${row.slotId}:${row.profileId}`,
        versions: {
          sourceId: (row) => `signup:${row.showAndSellId}:${row.slotId}:${row.profileId}`,
          version: (row) => row.version,
        },
      }),
      reportRead<GqlShowAndSellAllocation>({
        label: 'Allocations',
        query: LIST_EVENT_INVENTORY_ALLOCATIONS,
        watermarkQuery: LIST_EVENT_INVENTORY_ALLOCATION_WATERMARKS,
        field: 'eventInventoryAllocations',
        variables: { unitCampaignId, showAndSellId },
        identity: (row) => `allocation:${row.showAndSellId}:${row.productId}`,
        versions: {
          sourceId: (row) => `allocation:${row.showAndSellId}:${row.productId}`,
          version: (row) => row.version,
        },
      }),
    ];
  }
  const scoped = { showAndSellId, finalizationId };
  return [
    reportRead<GqlFinalizationSaleSnapshot>({
      label: 'Frozen sales',
      query: LIST_FINALIZATION_SALE_SNAPSHOTS,
      field: 'showAndSellFinalizationSaleSnapshots',
      variables: scoped,
      identity: (row) => `frozen-sale:${row.finalizationId}:${row.saleId}`,
    }),
    reportRead<GqlFinalizationWorkSnapshot>({
      label: 'Frozen work',
      query: LIST_FINALIZATION_WORK_SNAPSHOTS,
      field: 'showAndSellFinalizationWorkSnapshots',
      variables: scoped,
      identity: (row) => `frozen-work:${row.finalizationId}:${row.slotId}:${row.profileId}`,
    }),
    reportRead<GqlReturnReconciliationLine>({
      label: 'Return reconciliation',
      query: LIST_FINALIZATION_RETURN_LINES,
      field: 'showAndSellFinalizationReturnLines',
      variables: scoped,
      identity: (row) => `return:${row.finalizationId}:${row.productId}`,
    }),
    reportRead<GqlScoutSalesAllocation>({
      label: 'Credit rows',
      query: LIST_FINALIZATION_CREDITS,
      field: 'showAndSellFinalizationCredits',
      variables: scoped,
      identity: (row) => `credit:${row.allocationId}`,
    }),
  ];
}

const FINALIZATION_PAGE_SIZE = 100;

async function readRecord<T>(
  client: ReturnType<typeof useApolloClient>,
  query: DocumentNode,
  variables: Record<string, unknown>,
  field: string,
  signal: AbortSignal,
): Promise<T | null> {
  if (signal.aborted) throw new Error('The report was cancelled.');
  const answer = await client.query({
    query,
    variables: variables as OperationVariables,
    fetchPolicy: 'no-cache',
    errorPolicy: 'none',
    context: abortContext(signal),
  });
  if (signal.aborted) throw new Error('The report was cancelled.');
  return ((answer.data as Record<string, unknown> | undefined)?.[field] as T | undefined) ?? null;
}

function retryShowSellReport(
  finalizationId: string | null,
  refetchEvent: () => Promise<{ data?: GqlGetShowAndSellQuery }>,
  eventVersion: number,
  reload: () => void,
): void {
  if (finalizationId !== null) reload();
  else void recoverLiveReport(refetchEvent, eventVersion, reload).catch(() => undefined);
}

function walkKeyOfShowSell(finalizationId: string | null, selection: string, showAndSellId: string, eventVersion: number): string {
  return finalizationId === null ? `${showAndSellId}:current:${String(eventVersion)}` : `${showAndSellId}:${selection}`;
}

async function recoverLiveReport(
  refetchEvent: () => Promise<{ data?: GqlGetShowAndSellQuery }>,
  eventVersion: number,
  reload: () => void,
): Promise<void> {
  const result = await refetchEvent();
  if (result.data?.showAndSell?.version === eventVersion) reload();
}

async function verifyLiveEventUnchanged(
  client: ReturnType<typeof useApolloClient>,
  event: GqlShowAndSellAdminFieldsFragment,
  signal: AbortSignal,
): Promise<void> {
  const rechecked = await readRecord<GqlShowAndSellAdminFieldsFragment>(
    client,
    GET_SHOW_AND_SELL,
    { showAndSellId: event.showAndSellId },
    'showAndSell',
    signal,
  );
  // Only the version is compared: SCHEDULED/ACTIVE/ENDED are clock-derived in the backend, so a status flip at an
  // event boundary bumps no version and is not a data change. Stored transitions (FINALIZED/CANCELLED/REOPENED)
  // increment the version and are caught by assertVersionMatch.
  assertVersionMatch(`event:${event.showAndSellId}`, event.version, rechecked?.version);
}

async function roundingDrafts(
  client: ReturnType<typeof useApolloClient>,
  showAndSellId: string,
  expectedEventVersion: number,
  signal: AbortSignal,
): Promise<RoundingDraftFact[]> {
  const preview = await readRecord<{
    eventVersion?: number;
    baseAllocations: readonly { profileId: string; roundingCreditCents: number }[];
  }>(
    client,
    GET_SHOW_AND_SELL_FINALIZATION_PREVIEW,
    { showAndSellId },
    'showAndSellFinalizationPreview',
    signal,
  );
  if (preview === null) {
    throw new ReportValidationError(
      'version-mismatch',
      `event:${showAndSellId}`,
      `event:${showAndSellId} disappeared while this report was being read. Reload the report.`,
    );
  }
  assertVersionMatch(`event:${showAndSellId}`, expectedEventVersion, preview.eventVersion);
  return preview.baseAllocations.map((row) => ({
    profileId: row.profileId,
    roundingCreditCents: row.roundingCreditCents,
  }));
}

export const ShowSellReportPage: React.FC = () => {
  const { unitId, unitCampaignId } = useReportParams();
  const { showAndSellId = '' } = useParams<{ showAndSellId: string }>();
  return (
    <ReportAccessGate unitCampaignId={unitCampaignId} unitId={unitId}>
      {(campaign) => (
        <EventGate
          unitId={unitId}
          unitCampaignId={unitCampaignId}
          showAndSellId={showAndSellId}
          campaignName={campaign.campaignName}
        />
      )}
    </ReportAccessGate>
  );
};

const EventGate: React.FC<{ unitId: string; unitCampaignId: string; showAndSellId: string; campaignName: string }> = ({
  unitId,
  unitCampaignId,
  showAndSellId,
  campaignName,
}) => {
  const { data, loading, error, refetch } = useQuery<GqlGetShowAndSellQuery>(GET_SHOW_AND_SELL, {
    variables: { showAndSellId },
    fetchPolicy: 'no-cache',
  });
  const refetchEvent = useCallback(() => refetch(), [refetch]);
  return (
    <EventGateBody
      loading={loading}
      error={error}
      event={data?.showAndSell ?? null}
      unitId={unitId}
      unitCampaignId={unitCampaignId}
      showAndSellId={showAndSellId}
      campaignName={campaignName}
      refetchEvent={refetchEvent}
    />
  );
};

interface EventGateBodyProps {
  loading: boolean;
  error: Error | undefined;
  event: GqlShowAndSellAdminFieldsFragment | null;
  unitId: string;
  unitCampaignId: string;
  showAndSellId: string;
  campaignName: string;
  refetchEvent: () => Promise<{ data?: GqlGetShowAndSellQuery }>;
}

const EventGateBody: React.FC<EventGateBodyProps> = ({
  loading,
  error,
  event,
  unitId,
  unitCampaignId,
  showAndSellId,
  campaignName,
  refetchEvent,
}) => {
  const gate = gateStateOf(loading, error, event, unitCampaignId, showAndSellId);
  if (gate.kind === 'loading') return <EventLoading />;
  if (gate.kind === 'refused') return <ErrorAlert message={gate.message} />;
  return (
    <ShowSellReportBody
      key={gate.event.showAndSellId}
      unitId={unitId}
      campaignName={campaignName}
      event={gate.event}
      refetchEvent={refetchEvent}
    />
  );
};

function gateStateOf(
  loading: boolean,
  error: Error | undefined,
  event: GqlShowAndSellAdminFieldsFragment | null,
  unitCampaignId: string,
  showAndSellId: string,
): { kind: 'loading' } | { kind: 'refused'; message: string } | { kind: 'ready'; event: GqlShowAndSellAdminFieldsFragment } {
  if (loading && event === null) return { kind: 'loading' };
  if (event === null) return { kind: 'refused', message: 'This event is not readable.' };
  const refusal = eventRefusal(error, event, unitCampaignId, showAndSellId);
  if (refusal !== null) return { kind: 'refused', message: refusal };
  return { kind: 'ready', event };
}

const EventLoading: React.FC = () => (
  <Box sx={{ maxWidth: 480, mx: 'auto' }} data-testid="report-event-loading">
    <Typography gutterBottom>Loading the event…</Typography>
    <LinearProgress />
  </Box>
);

function eventRefusal(
  error: Error | undefined,
  event: GqlShowAndSellAdminFieldsFragment | null,
  unitCampaignId: string,
  showAndSellId: string,
): string | null {
  if (error !== undefined) return `This event is not readable. ${error.message}`;
  if (event === null) return 'This event is not readable. No Show & Sell event answers that address.';
  if (event.unitCampaignId !== unitCampaignId) {
    return `This event belongs to another campaign. Show & Sell ${showAndSellId} is held by ${event.unitCampaignId}, not ${unitCampaignId}.`;
  }
  return null;
}

const ShowSellReportBody: React.FC<{
  unitId: string;
  campaignName: string;
  event: GqlShowAndSellAdminFieldsFragment;
  refetchEvent: () => Promise<{ data?: GqlGetShowAndSellQuery }>;
}> = ({ unitId, campaignName, event, refetchEvent }) => {
  const client = useApolloClient();
  const [selection, setSelection] = useState(CURRENT);
  const finalizationId = finalizationOf(selection);
  const showAndSellId = event.showAndSellId;

  const versionsQuery = useQuery<GqlListShowAndSellFinalizationsQuery>(LIST_SHOW_AND_SELL_FINALIZATIONS, {
    variables: { showAndSellId, page: { limit: FINALIZATION_PAGE_SIZE } },
    fetchPolicy: 'no-cache',
  });
  const versionPages = useCompleteConnection<GqlShowAndSellFinalizationSummary>(
    versionsQuery.data?.showAndSellFinalizations,
    {
      query: LIST_SHOW_AND_SELL_FINALIZATIONS,
      field: 'showAndSellFinalizations',
      limit: FINALIZATION_PAGE_SIZE,
      variables: { showAndSellId },
      fetchPolicy: 'no-cache',
    },
  );
  const versionState = versionStateOf(versionsQuery, {
    loadingRest: versionPages.loadingRest,
    failedRest: versionPages.failedRest,
  });
  const retryVersions = () => {
    void versionsQuery.refetch().catch(() => undefined);
    versionPages.retry();
  };
  const reads = useMemo(
    () => readsFor(event.unitCampaignId, showAndSellId, finalizationId),
    [event.unitCampaignId, showAndSellId, finalizationId],
  );

  const assemble = useCallback(
    async (walk: ReportWalkResult, generatedAt: string, signal: AbortSignal): Promise<ShowAndSellReportResult> => {
      const [first, second, third] = walk.reads.map((read) => read.rows);
      const header = { filters: [filterLabel(finalizationId)], generatedAt, sourceVersions: walk.versions };
      if (finalizationId === null) {
        const freshEvent = await readRecord<GqlShowAndSellAdminFieldsFragment>(
          client,
          GET_SHOW_AND_SELL,
          { showAndSellId },
          'showAndSell',
          signal,
        );
        if (freshEvent === null) {
          throw new ReportValidationError(
            'version-mismatch',
            `event:${showAndSellId}`,
            `event:${showAndSellId} disappeared while this report was being read. Reload the report.`,
          );
        }
        assertVersionMatch(`event:${showAndSellId}`, event.version, freshEvent.version);
        const roundingCredits = NO_PENDING_PICTURE.includes(freshEvent.status)
          ? []
          : await roundingDrafts(client, showAndSellId, freshEvent.version, signal);
        await verifyVersionPicture(client, reads, walk.versions, {
          scope: { unitCampaignId: freshEvent.unitCampaignId, showAndSellId },
          signal,
        });
        await verifyLiveEventUnchanged(client, freshEvent, signal);
        return assembleCurrentShowAndSellReport(
          {
            event: eventFact(freshEvent),
            sales: (first as readonly GqlShowAndSellSale[]).map(currentSaleFact),
            signups: (second as readonly GqlShowAndSellSignup[]).map(signupFact),
            allocations: (third as readonly GqlShowAndSellAllocation[]).map(allocationFact),
            roundingCredits,
          },
          { ...header, sourceVersions: { ...header.sourceVersions, [`event:${showAndSellId}`]: freshEvent.version } },
        );
      }
      return assembleHistorical(finalizationId, walk.reads, event, client, signal, header);
    },
    [client, event, finalizationId, reads, showAndSellId],
  );

  const screen = useReportScreen<ShowAndSellReportResult>({
    client,
    scope: walkScopeOf(finalizationId, event.unitCampaignId, showAndSellId),
    reads,
    walkKey: walkKeyOfShowSell(finalizationId, selection, showAndSellId, event.version),
    assemble,
  });
  // A version refusal is usually the gate event snapshot going stale. In live mode, refetch the event first:
  // if its version moved, the updated `event` prop changes walkKey and the hook re-walks cleanly on its own;
  // only reload explicitly when the version is unchanged (row-level mismatch). A failed refetch surfaces via
  // the gate query's error state instead of retrying against the stale snapshot. Historical reports read
  // frozen rows, so they only need a reload.
  const reloadReport = screen.reload;
  const retryReport = useCallback(
    () => retryShowSellReport(finalizationId, refetchEvent, event.version, reloadReport),
    [event.version, finalizationId, refetchEvent, reloadReport],
  );

  const report = screen.state.report;
  return (
    <ReportScreenView<ShowAndSellReportResult>
      title={`Show & Sell — ${event.locationName}`}
      subtitle={`${campaignName} — ${selection === CURRENT ? 'the operational picture, from live records' : 'one approved finalization version, from its frozen rows'}`}
      backTo={{
        to: `${SHOW_SELL_BASE}/units/${unitId}/campaigns/${event.unitCampaignId}?tab=show-sell`,
        label: 'Campaign',
      }}
      offered={['csv', 'xlsx', 'print']}
      filters={
        <VersionPicker
          selection={selection}
          versions={versionPages.items}
          loading={versionState.loading}
          incomplete={versionState.incomplete}
          onRetry={retryVersions}
          onSelect={setSelection}
        />
      }
      note={
        report === undefined ? undefined : <ReportNote event={event} finalizationId={finalizationId} report={report} />
      }
      load={screen.state}
      onRetry={retryReport}
      onCancel={screen.cancel}
      report={report}
      versions={report?.header.sourceVersions}
      headerOf={(value) => value.header}
      envelopeOf={(value) => ({ header: value.header, table: value.sales })}
      sectionsOf={screenSections}
    />
  );
};

function snapshotCollection(read: LoadedRead<unknown>): SnapshotCollection {
  return {
    rows: read.rows as { finalizationId: string }[],
    pages: read.pages,
    limit: FINALIZATION_PAGE_SIZE,
    complete: true,
  };
}

async function readFinalizationChain(
  client: ReturnType<typeof useApolloClient>,
  showAndSellId: string,
  signal: AbortSignal,
): Promise<FinalizationRecord[]> {
  const dataset = await loadReportDataset<GqlShowAndSellFinalizationSummary>(
    reportPageFetcher<GqlShowAndSellFinalizationSummary>({
      client,
      query: LIST_SHOW_AND_SELL_FINALIZATIONS,
      field: 'showAndSellFinalizations',
      variables: { showAndSellId },
      signal,
    }),
    { limit: FINALIZATION_PAGE_SIZE, signal },
  );
  return dataset.rows;
}

async function assembleHistorical(
  finalizationId: string,
  reads: readonly LoadedRead<unknown>[],
  event: GqlShowAndSellAdminFieldsFragment,
  client: ReturnType<typeof useApolloClient>,
  signal: AbortSignal,
  header: { filters: string[]; generatedAt: string; sourceVersions: Record<string, number> },
): Promise<ShowAndSellReportResult> {
  const record = await readRecord<GqlShowAndSellFinalization>(
    client,
    GET_SHOW_AND_SELL_FINALIZATION,
    { showAndSellId: event.showAndSellId, finalizationId },
    'showAndSellFinalization',
    signal,
  );
  if (record === null) throw new Error(`Finalization ${finalizationId} does not exist on this event.`);
  const chain = await readFinalizationChain(client, event.showAndSellId, signal);
  const [sales, work, returns, credits] = reads;
  const finalization = finalizationFact(record);
  const sourceVersions = validateFinalizationDataset({
    finalizationId,
    showAndSellId: event.showAndSellId,
    finalization,
    chain,
    children: {
      sales: snapshotCollection(sales),
      work: snapshotCollection(work),
      returns: snapshotCollection(returns),
      credits: snapshotCollection(credits),
    },
  });
  return assembleHistoricalShowAndSellReport(
    {
      event: eventFact(event),
      finalization,
      saleSnapshots: (sales.rows as readonly GqlFinalizationSaleSnapshot[]).map(frozenSaleFact),
      workSnapshots: (work.rows as readonly GqlFinalizationWorkSnapshot[]).map(workFact),
      returnLines: (returns.rows as readonly GqlReturnReconciliationLine[]).map(returnFact),
      creditRows: (credits.rows as readonly GqlScoutSalesAllocation[]).map(creditFact),
    },
    { ...header, sourceVersions: { ...header.sourceVersions, ...sourceVersions } },
  );
}

function workFact(row: GqlFinalizationWorkSnapshot): FinalizationWorkFact {
  return {
    finalizationId: row.finalizationId,
    slotId: row.slotId,
    profileId: row.profileId,
    actualMinutes: row.actualMinutes,
  };
}

function returnFact(row: GqlReturnReconciliationLine): FinalizationReturnFact {
  return {
    finalizationId: row.finalizationId,
    productId: row.productId,
    allocatedQty: row.allocatedQty,
    expectedQty: row.expectedQty,
    actualQty: row.actualQty,
    varianceQty: row.varianceQty,
    netStockEffectQty: row.netStockEffectQty,
    reason: row.reason,
  };
}

function creditFact(row: GqlScoutSalesAllocation): FinalizationCreditFact {
  return {
    allocationId: row.allocationId,
    finalizationId: row.finalizationId,
    profileId: row.profileId,
    actualMinutes: row.actualMinutes,
    baseAmountCents: row.baseAmountCents,
    roundingCreditCents: row.roundingCreditCents,
    amountCents: row.amountCents,
    status: row.status,
  };
}

function versionStateOf(
  query: { loading: boolean; data?: GqlListShowAndSellFinalizationsQuery; error?: Error },
  rest: { loadingRest: boolean; failedRest: boolean },
): { loading: boolean; incomplete: boolean } {
  return {
    loading: (query.loading && query.data === undefined) || rest.loadingRest,
    incomplete: rest.failedRest || query.error !== undefined,
  };
}

const VersionPicker: React.FC<{
  selection: string;
  versions: readonly GqlShowAndSellFinalizationSummary[];
  loading: boolean;
  incomplete: boolean;
  onRetry: () => void;
  onSelect: (selection: string) => void;
}> = ({ selection, versions, loading, incomplete, onRetry, onSelect }) => (
  <Stack direction="row" spacing={1} alignItems="center" data-testid="report-finalization-picker">
    <Select
      value={selection}
      onChange={(choice) => onSelect(choice.target.value)}
      inputProps={{ 'aria-label': 'Which report to show' }}
      data-testid="report-finalization-select"
      sx={{ minWidth: 280 }}
    >
      <MenuItem value={CURRENT}>Current operational facts</MenuItem>
      {versions.map((version) => (
        <MenuItem key={version.finalizationId} value={version.finalizationId}>
          {`Version ${String(version.versionNumber)} — ${finalizationStateLabel(version.status)}, approved ${version.approvedAt}`}
        </MenuItem>
      ))}
      {loading && (
        <MenuItem value="__loading__" disabled data-testid="report-finalizations-loading">
          {loadingLabel(versions.length)}
        </MenuItem>
      )}
      {incomplete && (
        <MenuItem value="__unavailable__" disabled data-testid="report-finalizations-incomplete">
          {incompleteLabel(versions.length)}
        </MenuItem>
      )}
    </Select>
    {incomplete && (
      <Button size="small" variant="outlined" onClick={onRetry} data-testid="report-finalizations-retry">
        Load the version history again
      </Button>
    )}
  </Stack>
);

function loadingLabel(count: number): string {
  return count === 0 ? 'Loading version history…' : 'Loading more versions…';
}

function incompleteLabel(count: number): string {
  return count === 0 ? 'The version history could not be loaded' : 'More versions could not be loaded';
}

function finalizationOf(selection: string): string | null {
  return selection === CURRENT ? null : selection;
}

function walkScopeOf(finalizationId: string | null, unitCampaignId: string, showAndSellId: string): ReportScope {
  return finalizationId === null ? { unitCampaignId, showAndSellId } : {};
}

function filterLabel(finalizationId: string | null): string {
  return finalizationId === null ? 'current operational facts' : `finalization ${finalizationId} only`;
}

function screenSections(report: ShowAndSellReportResult): readonly ReportScreenSection[] {
  const sections: ReportScreenSection[] = [
    { testId: 'summary', caption: 'Event summary', table: summaryTable(report) },
    { testId: 'sales', caption: 'Sales', table: report.sales },
    { testId: 'allocations', caption: 'Inventory allocations', table: report.allocations },
    { testId: 'participation', caption: 'Participation', table: report.participation },
    { testId: 'shares', caption: 'Shares', table: report.shares },
    { testId: 'payments', caption: 'Payments', table: report.payments },
  ];
  if (report.returns !== null)
    sections.push({ testId: 'returns', caption: 'Return reconciliation', table: report.returns });
  return sections;
}

function summaryTable(report: ShowAndSellReportResult): ReportTable {
  return summaryTableOf(report.header, report.summary, report.header.report === 'show-and-sell-historical');
}

const ReportNote: React.FC<{
  event: GqlShowAndSellAdminFieldsFragment;
  finalizationId: string | null;
  report: ShowAndSellReportResult;
}> = ({ event, finalizationId, report }) => (
  <Typography variant="body2" color="text.secondary" data-testid="report-mode-note">
    {modeNote(event, finalizationId, report)}
  </Typography>
);

function modeNote(event: GqlShowAndSellAdminFieldsFragment, finalizationId: string | null, report: ShowAndSellReportResult): string {
  if (finalizationId !== null) {
    return `Assembled only from the rows frozen at version ${String(report.summary.versionNumber ?? '')} (${finalizationStateLabel(typeof report.summary.state === 'string' ? report.summary.state : null)}). Live corrections and voids are not part of this report.`;
  }
  if (NO_PENDING_PICTURE.includes(event.status)) {
    return `This event is ${showAndSellStatusLabel(event.status).toLowerCase()}, so no pending share is computed; its approved figures live in a finalization version below.`;
  }
  return 'The shares below are what a finalization would compute. None of them is approved credit.';
}

/* eslint-disable react-refresh/only-export-components -- Helper functions exported for unit testing */
export {
  readRecord,
};
/* eslint-enable react-refresh/only-export-components */
