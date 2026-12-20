/**
 * One Show & Sell event's report (checklist §7.4.2, EVT-R-01, SPLIT-01…08, §5.16).
 *
 * The screen answers two different questions, and the reader picks which one:
 *
 * - **The operational picture.** Live sales, live signups, live allocations, and the
 *   share a finalization *preview* would compute — approved by nothing. This is what
 *   an admin reads while the event is still running.
 * - **One finalization version.** The frozen rows of a version the admin already
 *   approved: its sale snapshots, its minutes, its return reconciliation, its credit.
 *   Those rows are why a version's numbers cannot change under a reader, and a later
 *   correction or void of a live sale does not reach them.
 *
 * Mixing the two is the failure this screen is built to prevent. A report that read
 * live sales beside a version's credit rows would print totals no approval ever
 * stood behind, and a re-finalization would silently rewrite what the reader was
 * told was final. So a version's report reads only that version's four collections,
 * and the assembler refuses any row frozen at a different version.
 *
 * Both reports walk every page of every collection before a figure appears, and both
 * write the same tables the screen shows to CSV, spreadsheet, and print.
 */

import React, { useCallback, useMemo, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useApolloClient, useQuery } from '@apollo/client/react';
import type { DocumentNode, OperationVariables } from '@apollo/client';
import { Box, Button, LinearProgress, MenuItem, Select, Stack, Typography } from '@mui/material';
import {
  GET_SHOW_AND_SELL,
  GET_SHOW_AND_SELL_FINALIZATION,
  GET_SHOW_AND_SELL_FINALIZATION_PREVIEW,
  LIST_EVENT_INVENTORY_ALLOCATIONS,
  LIST_FINALIZATION_CREDITS,
  LIST_FINALIZATION_RETURN_LINES,
  LIST_FINALIZATION_SALE_SNAPSHOTS,
  LIST_FINALIZATION_WORK_SNAPSHOTS,
  LIST_SHOW_AND_SELL_FINALIZATIONS,
  LIST_SHOW_AND_SELL_SALES,
  LIST_SHOW_AND_SELL_SIGNUPS,
} from '../lib/graphql';
import { abortContext } from '../lib/reportLoader';
import { useCompleteConnection } from '../hooks/useCompleteConnection';
import { reportRead, type ReportRead, type ReportWalkResult } from '../lib/reportScreen';
import type { ReportScope } from '../lib/reportValidation';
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
import { SHOW_SELL_BASE } from '../lib/units';
import type {
  GqlFinalizationSaleSnapshot,
  GqlFinalizationWorkSnapshot,
  GqlReturnReconciliationLine,
  GqlScoutSalesAllocation,
  GqlShowAndSellAdmin,
  GqlShowAndSellAllocation,
  GqlShowAndSellFinalization,
  GqlShowAndSellSale,
  GqlShowAndSellSignup,
  GqlShowAndSellFinalizationSummary,
  GqlGetShowAndSellQuery,
  GqlListShowAndSellFinalizationsQuery,
} from '../types/graphql-generated';

/** The selector's value for the operational report rather than a frozen version. */
const CURRENT = 'current';

/**
 * The events whose pending picture the server will not compute.
 *
 * A finalized event's credit is approved and stands in its own version; a cancelled
 * event has no pool to split. Reading a preview from either would invent a pending
 * figure the server deliberately refuses, so the screen does not ask.
 */
const NO_PENDING_PICTURE: readonly string[] = ['FINALIZED', 'CANCELLED'];

function eventFact(event: GqlShowAndSellAdmin): ShowAndSellEventFact {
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

/**
 * The connections of each report, named by what they answer for.
 *
 * The four frozen collections are all addressed by event *and* version, so their
 * cursors cannot walk into another version; the live reads are addressed by event
 * alone. An identity for each row lets a page that answered the same row twice be
 * refused rather than counted twice.
 */
function readsFor(unitCampaignId: string, showAndSellId: string, finalizationId: string | null): ReportRead[] {
  if (finalizationId === null) {
    return [
      reportRead<GqlShowAndSellSale>({
        label: 'Sales',
        query: LIST_SHOW_AND_SELL_SALES,
        field: 'showAndSellSales',
        variables: { showAndSellId, status: undefined },
        identity: (row) => `sale:${row.saleId}`,
        versions: { sourceId: (row) => `sale:${row.saleId}`, version: (row) => row.revision },
      }),
      reportRead<GqlShowAndSellSignup>({
        label: 'Signups',
        query: LIST_SHOW_AND_SELL_SIGNUPS,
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

/** How many finalization versions one page answers; the history is walked past it. */
const FINALIZATION_PAGE_SIZE = 50;

/** One read of a single record, stopped by the same signal the walk carries. */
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
    context: abortContext(signal),
  });
  if (signal.aborted) throw new Error('The report was cancelled.');
  return ((answer.data as Record<string, unknown> | undefined)?.[field] as T | undefined) ?? null;
}

/** The Kernel's rounding draft, as the preview carries it — or nothing, when the server refuses a preview. */
async function roundingDrafts(
  client: ReturnType<typeof useApolloClient>,
  showAndSellId: string,
  signal: AbortSignal,
): Promise<RoundingDraftFact[]> {
  const preview = await readRecord<{ baseAllocations: readonly { profileId: string; roundingCreditCents: number }[] }>(
    client,
    GET_SHOW_AND_SELL_FINALIZATION_PREVIEW,
    { showAndSellId },
    'showAndSellFinalizationPreview',
    signal,
  );
  return (preview?.baseAllocations ?? []).map((row) => ({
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

/**
 * The event behind the URL, read before the walk starts.
 *
 * Its status decides whether a pending picture exists at all, and a Show & Sell the
 * caller cannot read answers an error, not an empty report. An event that belongs to
 * another campaign in this URL is refused: the walk would report one campaign's event
 * under another campaign's name.
 */
const EventGate: React.FC<{ unitId: string; unitCampaignId: string; showAndSellId: string; campaignName: string }> = ({
  unitId,
  unitCampaignId,
  showAndSellId,
  campaignName,
}) => {
  const { data, loading, error } = useQuery<GqlGetShowAndSellQuery>(GET_SHOW_AND_SELL, {
    variables: { showAndSellId },
    fetchPolicy: 'no-cache',
  });
  return (
    <EventGateBody
      loading={loading}
      error={error}
      event={data?.showAndSell ?? null}
      unitId={unitId}
      unitCampaignId={unitCampaignId}
      showAndSellId={showAndSellId}
      campaignName={campaignName}
    />
  );
};

/** What the event read answered, and what to make of it. */
interface EventGateBodyProps {
  loading: boolean;
  error: Error | undefined;
  event: GqlShowAndSellAdmin | null;
  unitId: string;
  unitCampaignId: string;
  showAndSellId: string;
  campaignName: string;
}

const EventGateBody: React.FC<EventGateBodyProps> = ({
  loading,
  error,
  event,
  unitId,
  unitCampaignId,
  showAndSellId,
  campaignName,
}) => {
  if (loading) return <EventLoading />;
  const refusal = eventRefusal(error, event, unitCampaignId, showAndSellId);
  if (event === null || refusal !== null) return <ErrorAlert message={refusal ?? 'This event is not readable.'} />;
  // Keyed by the event, so navigating from one event's report to another's starts a new
  // body instead of carrying the previous event's version selection into it.
  return <ShowSellReportBody key={event.showAndSellId} unitId={unitId} campaignName={campaignName} event={event} />;
};

/** The event is loading: a report of an unknown event would be a report of nothing. */
const EventLoading: React.FC = () => (
  <Box sx={{ maxWidth: 480, mx: 'auto' }} data-testid="report-event-loading">
    <Typography gutterBottom>Loading the event…</Typography>
    <LinearProgress />
  </Box>
);

/**
 * Why this event cannot be reported on, in the reader's terms, or nothing when it can.
 *
 * Three different answers, and they must not be blurred: the server refused, nothing
 * answers this address, and the event belongs to a different campaign than the URL
 * claims. The third is the one worth its own sentence — reporting another campaign's
 * event inside this campaign's page would attach the wrong grants to the figures.
 */
function eventRefusal(
  error: Error | undefined,
  event: GqlShowAndSellAdmin | null,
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

/** The report itself, once the event it describes is known to be the caller's. */
const ShowSellReportBody: React.FC<{ unitId: string; campaignName: string; event: GqlShowAndSellAdmin }> = ({
  unitId,
  campaignName,
  event,
}) => {
  const client = useApolloClient();
  const [selection, setSelection] = useState(CURRENT);
  const finalizationId = finalizationOf(selection);
  const showAndSellId = event.showAndSellId;

  // What the version select knows about the history it lists: not yet answered, or
  // answered short. The first page failing is as incomplete as the pages after it, and a
  // select showing only "Current operational facts" cannot tell the two apart on its own.
  const versionsQuery = useQuery<GqlListShowAndSellFinalizationsQuery>(LIST_SHOW_AND_SELL_FINALIZATIONS, {
    variables: { showAndSellId, page: { limit: FINALIZATION_PAGE_SIZE } },
    fetchPolicy: 'no-cache',
  });
  // An event can have more finalization versions than one page, and the select is the
  // reader's only way to ask for one: the walk continues past the first page rather than
  // offering a truncated history as if it were the whole one.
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
  // The picker's own way back, because `onRetry` on the screen re-walks the report reads
  // and never touches this list: a short history would stay short until the reader
  // reloaded the whole page.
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
      const [first, second, third, fourth] = walk.reads.map((read) => read.rows);
      const header = { filters: [filterLabel(finalizationId)], generatedAt, sourceVersions: walk.versions };
      if (finalizationId === null) {
        return assembleCurrentShowAndSellReport(
          {
            event: eventFact(event),
            sales: (first as readonly GqlShowAndSellSale[]).map(currentSaleFact),
            signups: (second as readonly GqlShowAndSellSignup[]).map(signupFact),
            allocations: (third as readonly GqlShowAndSellAllocation[]).map(allocationFact),
            roundingCredits: NO_PENDING_PICTURE.includes(event.status)
              ? []
              : await roundingDrafts(client, showAndSellId, signal),
          },
          header,
        );
      }
      return assembleHistorical(finalizationId, first, second, third, fourth, event, client, signal, header);
    },
    [client, event, finalizationId, showAndSellId],
  );

  const screen = useReportScreen<ShowAndSellReportResult>({
    client,
    scope: walkScopeOf(finalizationId, event.unitCampaignId, showAndSellId),
    reads,
    walkKey: `${showAndSellId}:${selection}`,
    assemble,
  });

  const report = screen.state.report;
  return (
    <ReportScreenView<ShowAndSellReportResult>
      title={`Show & Sell — ${event.locationName}`}
      subtitle={`${campaignName} — ${selection === CURRENT ? 'the operational picture, from live records' : 'one approved finalization version, from its frozen rows'}`}
      backTo={{ to: `${SHOW_SELL_BASE}/units/${unitId}/campaigns/${event.unitCampaignId}?tab=show-sell`, label: 'Campaign' }}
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
      onRetry={screen.reload}
      onCancel={screen.cancel}
      report={report}
      versions={screen.state.versions}
      headerOf={(value) => value.header}
      envelopeOf={(value) => ({ header: value.header, table: value.sales })}
      sectionsOf={screenSections}
    />
  );
};

/** The frozen report for one version: its record, then its four collections. */
async function assembleHistorical(
  finalizationId: string,
  saleRows: readonly unknown[],
  workRows: readonly unknown[],
  returnRows: readonly unknown[],
  creditRows: readonly unknown[],
  event: GqlShowAndSellAdmin,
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
  return assembleHistoricalShowAndSellReport(
    {
      event: eventFact(event),
      finalization: finalizationFact(record),
      saleSnapshots: (saleRows as readonly GqlFinalizationSaleSnapshot[]).map(frozenSaleFact),
      workSnapshots: (workRows as readonly GqlFinalizationWorkSnapshot[]).map(workFact),
      returnLines: (returnRows as readonly GqlReturnReconciliationLine[]).map(returnFact),
      creditRows: (creditRows as readonly GqlScoutSalesAllocation[]).map(creditFact),
    },
    header,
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

/** Whether the version list is still loading, and whether it is short of the whole history. */
function versionStateOf(
  query: { loading: boolean; data?: GqlListShowAndSellFinalizationsQuery; error?: Error },
  rest: { loadingRest: boolean; failedRest: boolean },
): { loading: boolean; incomplete: boolean } {
  return {
    // Either half can still be open: the first page, or the pages behind it. A select
    // that shows the first page while the drain runs offers a short history as if it
    // were the whole one, which is the thing this hook exists to prevent.
    loading: (query.loading && query.data === undefined) || rest.loadingRest,
    incomplete: rest.failedRest || query.error !== undefined,
  };
}

/**
 * Which report the reader is asking for: the live picture, or one approved version.
 *
 * The version list is a connection the screen drained. When the drain failed, the list
 * says so inside the picker rather than offering the prefix as the whole history — a
 * version that exists but cannot be named is a report the reader cannot ask for.
 */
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
          {`Version ${String(version.versionNumber)} — ${version.status}, approved ${version.approvedAt}`}
        </MenuItem>
      ))}
      {/* A select that has not answered yet must not read as a history of none, and one
          that has answered its first page must not say the whole list is loading. */}
      {loading && (
        <MenuItem value="__loading__" disabled data-testid="report-finalizations-loading">
          {loadingLabel(versions.length)}
        </MenuItem>
      )}
      {/* Either half can be missing: the first page itself, or the pages after it. Both
          say so in the control the list would have appeared in, because that is where the
          reader is looking for a version that is not there. */}
      {incomplete && (
        <MenuItem value="__unavailable__" disabled data-testid="report-finalizations-incomplete">
          {incompleteLabel(versions.length)}
        </MenuItem>
      )}
    </Select>
    {/* The report's retry re-walks the report reads; this list is a separate read, and a
        reader who is told a version is missing needs the way to ask for it again. */}
    {incomplete && (
      <Button size="small" variant="outlined" onClick={onRetry} data-testid="report-finalizations-retry">
        Load the version history again
      </Button>
    )}
  </Stack>
);

/** What the list says while it is still open, and what it says when it came back short. */
function loadingLabel(count: number): string {
  return count === 0 ? 'Loading version history…' : 'Loading more versions…';
}

function incompleteLabel(count: number): string {
  return count === 0 ? 'The version history could not be loaded' : 'More versions could not be loaded';
}

/** Which version the reader chose: nothing means the live picture. */
function finalizationOf(selection: string): string | null {
  return selection === CURRENT ? null : selection;
}

/**
 * What the walk proves its rows inside of.
 *
 * The live rows all name this event and this campaign. A version's frozen rows name only
 * the version — that is what a frozen row is — and the binding that matters is stronger
 * than a scope key: the assembler refuses any row not frozen at the version asked for.
 */
function walkScopeOf(finalizationId: string | null, unitCampaignId: string, showAndSellId: string): ReportScope {
  return finalizationId === null ? { unitCampaignId, showAndSellId } : {};
}

/** What the header's filter line says about the selection. */
function filterLabel(finalizationId: string | null): string {
  return finalizationId === null ? 'current operational facts' : `finalization ${finalizationId} only`;
}

/**
 * Every table this report has, in the order the screen shows and prints them.
 *
 * The summary is a table too, so the pool, the expected cash, and the allocated
 * credit reach the CSV, the workbook, and the printed sheet rather than living only
 * on the screen someone was looking at.
 */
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

/** The summary row as a two-column table: field, value. */
function summaryTable(report: ShowAndSellReportResult): ReportTable {
  return summaryTableOf(report.header, report.summary, report.header.report === 'show-and-sell-historical');
}

/** The line that tells a reader which world the figures came from. */
const ReportNote: React.FC<{
  event: GqlShowAndSellAdmin;
  finalizationId: string | null;
  report: ShowAndSellReportResult;
}> = ({ event, finalizationId, report }) => (
  <Typography variant="body2" color="text.secondary" data-testid="report-mode-note">
    {modeNote(event, finalizationId, report)}
  </Typography>
);

/** Which world the figures came from, in one sentence. */
function modeNote(event: GqlShowAndSellAdmin, finalizationId: string | null, report: ShowAndSellReportResult): string {
  if (finalizationId !== null) {
    return `Assembled only from the rows frozen at version ${String(report.summary.versionNumber ?? '')} (${report.summary.state}). Live corrections and voids are not part of this report.`;
  }
  if (NO_PENDING_PICTURE.includes(event.status)) {
    return `This event is ${event.status}, so no pending share is computed; its approved figures live in a finalization version below.`;
  }
  return 'The shares below are what a finalization would compute. None of them is approved credit.';
}
