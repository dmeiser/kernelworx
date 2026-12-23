import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useApolloClient, useQuery } from '@apollo/client/react';
import { Box, Button, LinearProgress, Stack, Typography } from '@mui/material';
import {
  LIST_MY_PROFILES,
  LIST_MY_SHARES,
  LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS,
  LIST_SCOUT_CAMPAIGN_ORDER_LINES,
  LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATIONS,
  MY_SCOUT_CUSTODY,
  MY_SCOUT_CUSTODY_SCOPES,
} from '../lib/graphql';
import { abortContext, mapBounded } from '../lib/reportLoader';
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
  custodyBalanceSource,
  mergeVersionPictures,
  orderLineSource,
  participantCreditSource,
  participantPendingSource,
} from '../lib/reportValidation';
import { discoverScopes, SCOUT_IDENTITY_PAGE_SIZE, type ScoutScope } from '../lib/scoutScopes';
import {
  assembleScoutReport,
  type ScoutCreditFact,
  type ScoutCustodyFact,
  type ScoutOrderLineFact,
  type ScoutPendingFact,
  type ScoutReportInput,
  type ScoutReportResult,
  type ScoutScopeRequest,
} from '../lib/scoutReport';
import { useReportScreen } from '../hooks/useReportScreen';
import { ReportScreenView, type ReportScreenSection } from '../components/ReportScreenView';
import { ErrorAlert } from '../components/ErrorAlert';
import { getErrorMessage } from '../lib/api-utils';
import { SHOW_SELL_BASE } from '../lib/units';
import type {
  GqlListMyProfilesQuery,
  GqlListMySharesQuery,
  GqlMyScoutCustodyQuery,
  GqlMyScoutCustodyScopesQuery,
  GqlParticipantOrderLineFact,
  GqlParticipantPendingAllocation,
  GqlParticipantSalesCredit,
  GqlScoutCustodyBalance,
  GqlScoutCustodyScope,
} from '../types/graphql-generated';

export const ScoutReportPage: React.FC = () => {
  const params = useParams<{ unitCampaignId: string; profileId: string }>();
  const unitCampaignId = params.unitCampaignId || null;
  const profileId = params.profileId || null;
  return <ScoutScopeGate unitCampaignId={unitCampaignId} profileId={profileId} />;
};

const ScoutScopeGate: React.FC<{ unitCampaignId: string | null; profileId: string | null }> = ({
  unitCampaignId,
  profileId,
}) => {
  const client = useApolloClient();
  const profiles = useQuery<GqlListMyProfilesQuery>(LIST_MY_PROFILES, {
    variables: { limit: SCOUT_IDENTITY_PAGE_SIZE },
    fetchPolicy: 'no-cache',
  });
  const shares = useQuery<GqlListMySharesQuery>(LIST_MY_SHARES, { fetchPolicy: 'no-cache' });
  const [awaitingPair, setAwaitingPair] = useState(false);
  const discovery = useScoutScopes(client, profiles, shares, awaitingPair);
  const pairsOpen = useRef(false);
  const retryScopes = () => {
    if (pairsOpen.current) return;
    pairsOpen.current = true;
    setAwaitingPair(true);
    void Promise.all([profiles.refetch().catch(() => undefined), shares.refetch().catch(() => undefined)]).then(() => {
      pairsOpen.current = false;
      setAwaitingPair(false);
    });
  };

  if (discovery === null) return <ScopeLoading />;
  if ('failure' in discovery)
    return (
      <Stack spacing={2}>
        <ErrorAlert message={`The scopes this account can report on could not be read. ${discovery.failure}`} />
        <Button
          onClick={retryScopes}
          disabled={awaitingPair}
          sx={{ alignSelf: 'flex-start', minHeight: 44 }}
          data-testid="scout-scopes-retry"
        >
          Read the Scout scopes again
        </Button>
      </Stack>
    );
  return (
    <ScopeDecision
      scopes={discovery.scopes}
      profileId={profileId}
      unitCampaignId={unitCampaignId}
      retryScopes={retryScopes}
    />
  );
};

function useScoutScopes(
  client: ReturnType<typeof useApolloClient>,
  profiles: { data?: GqlListMyProfilesQuery; loading: boolean; error?: Error },
  shares: { data?: GqlListMySharesQuery; loading: boolean; error?: Error },
  awaitingPair: boolean,
): Discovery | null {
  const [discovery, setDiscovery] = useState<Discovery | null>(null);
  useEffect(() => {
    const reads = identityReadsOf(profiles.error, shares.error);
    if (reads.kind !== 'complete') {
      setDiscovery({ failure: reads.why });
      return undefined;
    }
    if (profiles.loading || shares.loading || awaitingPair) {
      setDiscovery((current) => (current !== null && 'failure' in current ? current : null));
      return undefined;
    }
    let cancelled = false;
    const controller = new AbortController();
    discoverScopes(client, profiles.data, shares.data, controller.signal).then(
      (scopes) => {
        if (cancelled) return;
        setDiscovery({ scopes });
      },
      (error: unknown) => {
        if (cancelled || controller.signal.aborted) return;
        setDiscovery({ failure: error instanceof Error ? error.message : String(error) });
      },
    );
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [
    client,
    profiles.data,
    profiles.loading,
    profiles.error,
    shares.data,
    shares.loading,
    shares.error,
    awaitingPair,
  ]);
  return discovery;
}

type Discovery = { scopes: ScoutScope[] } | { failure: string };

type IdentityReads = { kind: 'complete' } | { kind: 'failed'; why: string };

function identityReadsOf(profilesError: Error | undefined, sharesError: Error | undefined): IdentityReads {
  if (profilesError === undefined && sharesError === undefined) return { kind: 'complete' };
  const reasons = [
    profilesError === undefined
      ? null
      : `Own Scout profiles could not be read: ${getErrorMessage(profilesError, 'the profile service is not answering.')}.`,
    sharesError === undefined
      ? null
      : `Shared Scout profiles could not be read: ${getErrorMessage(sharesError, 'the sharing service is not answering.')}.`,
  ];
  return { kind: 'failed', why: reasons.filter((reason) => reason !== null).join(' ') };
}

function walkKeyOf(unitCampaignId: string | null, profileId: string, scopeKey: string): string {
  return `${profileId}:${unitCampaignId ?? 'all'}:${scopeKey}`;
}

function subjectsOf(scopes: readonly ScoutScope[]): string[] {
  return [...new Set(scopes.map((scope) => scope.profileId))];
}

function chosenSubject(scopes: readonly ScoutScope[], profileId: string | null): string | null {
  if (profileId !== null) return profileId;
  const subjects = subjectsOf(scopes);
  return subjects.length === 1 ? subjects[0] : null;
}

const ScopeDecision: React.FC<{
  scopes: readonly ScoutScope[];
  profileId: string | null;
  unitCampaignId: string | null;
  retryScopes: () => void;
}> = ({ scopes, profileId, unitCampaignId, retryScopes }) => {
  if (scopes.length === 0) {
    return (
      <ErrorAlert message="This account holds no Scout profile and no shared Scout profile, so there is no Scout report to assemble." />
    );
  }
  const subjects = subjectsOf(scopes);
  if (profileId !== null && !subjects.includes(profileId))
    return <UnknownSubject profileId={profileId} scopes={scopes} />;
  const subject = chosenSubject(scopes, profileId);
  if (subject === null) return <ScoutPicker scopes={scopes} subjects={subjects} unitCampaignId={unitCampaignId} />;
  return (
    <ScoutReportBody unitCampaignId={unitCampaignId} profileId={subject} scopes={scopes} retryScopes={retryScopes} />
  );
};

const ScopeLoading: React.FC = () => (
  <Box sx={{ maxWidth: 480, mx: 'auto' }} data-testid="report-scopes-loading">
    <Typography gutterBottom>Finding the Scout scopes this account can report on…</Typography>
    <LinearProgress />
  </Box>
);

const UnknownSubject: React.FC<{
  profileId: string | null;
  scopes: readonly ScoutScope[];
}> = ({ profileId, scopes }) => (
  <Typography role="alert" data-testid="scout-report-unknown-subject">
    {`This screen cannot report on Scout ${profileId}. The Scout scopes this account can report on are `}
    {heldScopesOf(scopes)}
    {'. Change the Scout in the link, or open the report from a page that already names one.'}
  </Typography>
);

function heldScopesOf(scopes: readonly ScoutScope[]): string {
  return scopes
    .map((scope) => `${scope.scoutName} (${scope.profileId}), ${scope.campaignName ?? scope.campaignId}`)
    .join('; ');
}

const ScoutPicker: React.FC<{
  scopes: readonly ScoutScope[];
  subjects: readonly string[];
  unitCampaignId: string | null;
}> = ({ scopes, subjects, unitCampaignId }) => (
  <Stack spacing={2} data-testid="scout-report-picker" sx={{ maxWidth: 620 }}>
    <Typography variant="h2" component="h1" sx={{ m: 0, fontSize: '1.3rem' }}>
      Which Scout?
    </Typography>
    <Typography variant="body2" color="text.secondary">
      This account holds more than one Scout profile, and a Scout report counts one Scout: its sales, its credit, its
      stock. Choose the one to report on.
    </Typography>
    {subjects.map((subject) => (
      <Button
        key={subject}
        component={Link}
        to={reportPath(unitCampaignId, subject)}
        variant="outlined"
        sx={{ minHeight: 44, justifyContent: 'flex-start' }}
        data-testid={`scout-report-choice-${subject}`}
      >
        {labelOf(scopes, subject)}
      </Button>
    ))}
  </Stack>
);

function reportPath(unitCampaignId: string | null, profileId: string): string {
  const scope = unitCampaignId === null ? 'scout/report' : `campaigns/${unitCampaignId}/scout-report`;
  return `${SHOW_SELL_BASE}/${scope}/${encodeURIComponent(profileId)}`;
}

function labelOf(scopes: readonly ScoutScope[], profileId: string): string {
  const scope = scopes.find((candidate) => candidate.profileId === profileId);
  if (scope === undefined) return profileId;
  return `${scope.scoutName} — ${scope.campaignName ?? scope.campaignId} (${scope.access})`;
}

const ScoutReportBody: React.FC<{
  unitCampaignId: string | null;
  profileId: string;
  scopes: readonly ScoutScope[];
  retryScopes: () => void;
}> = ({ unitCampaignId, profileId, scopes, retryScopes }) => {
  const client = useApolloClient();
  const own = useMemo(() => scopes.filter((scope) => scope.profileId === profileId), [scopes, profileId]);
  const reads = useMemo(() => readsFor(own, unitCampaignId), [own, unitCampaignId]);
  const scopeKey = own.map((scope) => `${scope.campaignId}:${scope.access}:${scope.unitCampaignId ?? ''}`).join(',');
  const walkKey = walkKeyOf(unitCampaignId, profileId, scopeKey);

  const scope = useMemo(
    () => (unitCampaignId === null ? { profileId } : { profileId, unitCampaignId }),
    [profileId, unitCampaignId],
  );
  const assemble = useCallback(
    async (walk: ReportWalkResult, generatedAt: string, signal: AbortSignal): Promise<ScoutReportResult> => {
      const grouped = groupRows(walk.reads);
      const orderLines = grouped.lines.map(orderLineFact);
      const creditRows = grouped.credits.map(creditFact);
      const pendingAllocations = grouped.pending.map(pendingFact);
      const custody = await readCustody(client, profileId, own, orderLines, creditRows, unitCampaignId, signal);
      const custodyVersions = await verifyCustodySnapshot(
        client,
        profileId,
        own,
        orderLines,
        creditRows,
        unitCampaignId,
        custody,
        signal,
      );
      await verifyVersionPicture(client, reads, walk.versions, { scope, signal });
      return assembleScoutReport(
        scoutInput(
          profileId,
          own,
          unitCampaignId,
          orderLines,
          creditRows,
          pendingAllocations,
          joinProductNames(custody, orderLines),
        ),
        {
          filters: filterLabels(unitCampaignId, profileId),
          generatedAt,
          sourceVersions: mergeVersionPictures([walk.versions, custodyVersions]),
        },
      );
    },
    [client, own, profileId, reads, scope, unitCampaignId],
  );

  const screen = useReportScreen<ScoutReportResult>({
    client,
    scope,
    reads,
    walkKey,
    assemble,
  });

  const report = screen.state.report;
  return (
    <ReportScreenView<ScoutReportResult>
      title="Scout report"
      subtitle={`One Scout: ${profileId} — ${unitCampaignId === null ? 'every Scout Campaign this account can report on' : unitCampaignId}`}
      backTo={backToOf(unitCampaignId)}
      offered={['csv', 'xlsx', 'print']}
      note={report === undefined ? undefined : <ScoutNotes report={report} />}
      load={screen.state}
      onRetry={retryScopes}
      onCancel={screen.cancel}
      report={report}
      versions={report?.header.sourceVersions}
      headerOf={(value) => value.header}
      envelopeOf={(value) => ({ header: value.header, table: value.scouts })}
      sectionsOf={screenSections}
    />
  );
};

function readsFor(scopes: readonly ScoutScope[], unitCampaignId: string | null): ReportRead[] {
  const reads: ReportRead[] = [];
  for (const scope of scopes) {
    const variables = { campaignId: scope.campaignId, unitCampaignId };
    reads.push(
      reportRead<GqlParticipantOrderLineFact>({
        label: `Order lines — ${scope.campaignId}`,
        query: LIST_SCOUT_CAMPAIGN_ORDER_LINES,
        field: 'scoutCampaignOrderLines',
        variables: { ...variables, productId: undefined, fulfilled: undefined },
        createIdentity: () => orderLineIdentity('line:'),
        versions: orderLineSource,
      }),
      reportRead<GqlParticipantSalesCredit>({
        label: `Credit — ${scope.campaignId}`,
        query: LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS,
        field: 'scoutCampaignCreditAllocations',
        variables: { ...variables, creditState: undefined },
        identity: (row) => `credit:${row.showAndSellId}:${row.profileId}:${row.unitCampaignId}`,
        versions: participantCreditSource,
      }),
      reportRead<GqlParticipantPendingAllocation>({
        label: `Pending — ${scope.campaignId}`,
        query: LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATIONS,
        field: 'scoutCampaignPendingAllocations',
        variables,
        identity: (row) => `pending:${row.showAndSellId}:${row.profileId}:${row.unitCampaignId}`,
        versions: participantPendingSource,
      }),
    );
  }
  return reads;
}

function groupRows(reads: readonly { rows: readonly unknown[] }[]): {
  lines: readonly unknown[];
  credits: readonly unknown[];
  pending: readonly unknown[];
} {
  const lines: unknown[] = [];
  const credits: unknown[] = [];
  const pending: unknown[] = [];
  reads.forEach((read, index) => {
    const bucket = index % 3 === 0 ? lines : index % 3 === 1 ? credits : pending;
    bucket.push(...read.rows);
  });
  return { lines, credits, pending };
}

function orderLineFact(row: unknown): ScoutOrderLineFact {
  const line = row as GqlParticipantOrderLineFact;
  return {
    orderId: line.orderId,
    lineItemId: line.lineItemId,
    campaignId: line.campaignId,
    profileId: line.profileId,
    unitCampaignId: line.unitCampaignId,
    productId: line.productId,
    productName: line.productName,
    quantity: line.quantity,
    fulfilledQuantity: line.fulfilledQuantity,
    pricePerUnitCents: line.pricePerUnitCents,
    subtotalCents: line.subtotalCents,
    orderDate: line.orderDate,
  };
}

function creditFact(row: unknown): ScoutCreditFact {
  const credit = row as GqlParticipantSalesCredit;
  return {
    showAndSellId: credit.showAndSellId,
    campaignId: credit.campaignId,
    profileId: credit.profileId,
    unitCampaignId: credit.unitCampaignId,
    amountCents: credit.amountCents,
    actualMinutes: credit.actualMinutes,
    creditState: credit.creditState,
    eventVersion: credit.eventVersion,
    updatedAt: credit.updatedAt,
  };
}

function pendingFact(row: unknown): ScoutPendingFact {
  const pending = row as GqlParticipantPendingAllocation;
  return {
    showAndSellId: pending.showAndSellId,
    campaignId: pending.campaignId,
    profileId: pending.profileId,
    unitCampaignId: pending.unitCampaignId,
    pendingAmountCents: pending.pendingAmountCents,
    eventVersion: pending.eventVersion,
    computedAt: pending.computedAt,
  };
}

async function verifyCustodySnapshot(
  client: ReturnType<typeof useApolloClient>,
  profileId: string,
  scopes: readonly ScoutScope[],
  orderLines: readonly ScoutOrderLineFact[],
  creditRows: readonly ScoutCreditFact[],
  unitCampaignId: string | null,
  custody: readonly ScoutCustodyFact[],
  signal: AbortSignal,
): Promise<Record<string, number>> {
  const rechecked = await readCustody(client, profileId, scopes, orderLines, creditRows, unitCampaignId, signal);
  const expected = collectVersions(custody, custodyBalanceSource);
  const actual = collectVersions(rechecked, custodyBalanceSource);
  assertVersionPictureUnchanged(expected, actual);
  return expected;
}

async function readCustody(
  client: ReturnType<typeof useApolloClient>,
  profileId: string,
  scopes: readonly ScoutScope[],
  orderLines: readonly ScoutOrderLineFact[],
  creditRows: readonly ScoutCreditFact[],
  unitCampaignId: string | null,
  signal: AbortSignal,
): Promise<ScoutCustodyFact[]> {
  if (unitCampaignId !== null) {
    return custodyOf(client, { profileId, unitCampaignId }, signal);
  }
  const custodyScopes = await custodyScopeRows(client, profileId, signal);
  const pairs = custodyPairs(profileId, custodyScopes, scopes, orderLines, creditRows);
  return mapBounded(pairs, (pair) => custodyOf(client, pair, signal), { signal });
}

async function custodyScopeRows(
  client: ReturnType<typeof useApolloClient>,
  profileId: string,
  signal: AbortSignal,
): Promise<GqlScoutCustodyScope[]> {
  if (signal.aborted) throw new Error('The report was cancelled.');
  const answer = await client.query({
    query: MY_SCOUT_CUSTODY_SCOPES,
    variables: { profileId },
    fetchPolicy: 'no-cache',
    errorPolicy: 'none',
    context: abortContext(signal),
  });
  if (signal.aborted) throw new Error('The report was cancelled.');
  return (answer.data as GqlMyScoutCustodyScopesQuery | undefined)?.myScoutCustodyScopes ?? [];
}

async function custodyOf(
  client: ReturnType<typeof useApolloClient>,
  pair: { profileId: string; unitCampaignId: string },
  signal: AbortSignal,
): Promise<ScoutCustodyFact[]> {
  if (signal.aborted) throw new Error('The report was cancelled.');
  const answer = await client.query({
    query: MY_SCOUT_CUSTODY,
    variables: pair,
    fetchPolicy: 'no-cache',
    errorPolicy: 'none',
    context: abortContext(signal),
  });
  if (signal.aborted) throw new Error('The report was cancelled.');
  return ((answer.data as GqlMyScoutCustodyQuery | undefined)?.myScoutCustody ?? []).map(custodyFact);
}

function custodyPairs(
  profileId: string,
  custodyScopes: readonly { unitCampaignId: string }[],
  scopes: readonly ScoutScope[],
  orderLines: readonly ScoutOrderLineFact[],
  creditRows: readonly ScoutCreditFact[],
): { profileId: string; unitCampaignId: string }[] {
  const pairs = new Map<string, { profileId: string; unitCampaignId: string }>();
  const sources: ReadonlyArray<ReadonlyArray<{ unitCampaignId?: string | null }>> = [
    custodyScopes,
    scopes,
    orderLines,
    creditRows,
  ];
  for (const rows of sources) {
    for (const unit of unitCampaignsOf(rows)) {
      pairs.set(unit, { profileId, unitCampaignId: unit });
    }
  }
  return [...pairs.values()];
}

function unitCampaignsOf(rows: ReadonlyArray<{ unitCampaignId?: string | null }>): string[] {
  return [...new Set(rows.map((row) => row.unitCampaignId ?? '').filter((unit) => unit !== ''))];
}

function custodyFact(balance: GqlScoutCustodyBalance): ScoutCustodyFact {
  return {
    productId: balance.productId,
    campaignId: balance.campaignId,
    profileId: balance.profileId,
    unitCampaignId: balance.unitCampaignId,
    withScoutQty: balance.withScoutQty,
    version: balance.version,
  };
}

function joinProductNames(
  custody: readonly ScoutCustodyFact[],
  orderLines: readonly ScoutOrderLineFact[],
): ScoutCustodyFact[] {
  const names = new Map(orderLines.map((line) => [line.productId, line.productName]));
  return custody.map((row) => ({ ...row, productName: names.get(row.productId) ?? null }));
}

function scoutInput(
  profileId: string,
  scopes: readonly ScoutScope[],
  unitCampaignId: string | null,
  orderLines: readonly ScoutOrderLineFact[],
  creditRows: readonly ScoutCreditFact[],
  pendingAllocations: readonly ScoutPendingFact[],
  custody: readonly ScoutCustodyFact[],
): ScoutReportInput {
  return {
    profileId,
    grants: scopes.map((scope) => ({
      campaignId: scope.campaignId,
      profileId: scope.profileId,
      unitCampaignId: null,
      access: scope.access,
    })),
    scopes: scopeRequests(scopes, unitCampaignId),
    orderLines,
    creditRows,
    pendingAllocations,
    custody,
    roster: [],
  };
}

function scopeRequests(scopes: readonly ScoutScope[], unitCampaignId: string | null): ScoutScopeRequest[] {
  const requests = new Map<string, ScoutScopeRequest>();
  for (const scope of scopes) {
    const request =
      unitCampaignId === null ? { campaignId: scope.campaignId } : { campaignId: scope.campaignId, unitCampaignId };
    requests.set(`${request.campaignId}:${request.unitCampaignId ?? ''}`, request);
  }
  return [...requests.values()];
}

function filterLabels(unitCampaignId: string | null, profileId: string): string[] {
  return unitCampaignId === null
    ? [`Scout ${profileId}`, 'all scopes this account holds']
    : [`Scout ${profileId}`, `Unit Campaign ${unitCampaignId}`];
}

function backToOf(unitCampaignId: string | null): { to: string; label: string } {
  if (unitCampaignId === null) return { to: `${SHOW_SELL_BASE}/scout/report`, label: 'My Scout reports' };
  return { to: `${SHOW_SELL_BASE}/campaigns/${unitCampaignId}/opportunities`, label: 'My signups' };
}

function screenSections(report: ScoutReportResult): readonly ReportScreenSection[] {
  return [
    { testId: 'scouts', caption: 'Scouts by scope', table: report.scouts },
    { testId: 'scopes', caption: 'Totals by Scout Campaign', table: report.scopes },
    { testId: 'orderLines', caption: 'Order lines', table: report.orderLines },
    { testId: 'credit', caption: 'Approved and suspended credit', table: report.credit },
    { testId: 'pending', caption: 'Pending shares', table: report.pending },
    { testId: 'custody', caption: 'Stock with Scout', table: report.custody },
  ];
}

const ScoutNotes: React.FC<{ report: ScoutReportResult }> = ({ report }) => {
  const notes = report.notes;
  return (
    <Typography variant="body2" color="text.secondary" data-testid="report-scout-notes">
      {`Folded ${String(notes.duplicateOrderLines)} repeated Order line(s), ${String(notes.duplicateCreditRows)} repeated credit row(s), and ${String(
        notes.duplicatePendingRows,
      )} repeated pending share(s). ${String(notes.retiredPendingRows)} pending share(s) were retired by an approved version. ${String(
        notes.unidentifiedOrderLines,
      )} Order line(s) carry no stable line id, and ${String(notes.unattributedOrderLines)} name no originating Unit Campaign.`}
    </Typography>
  );
};

/* eslint-disable react-refresh/only-export-components -- Helper functions exported for unit testing */
export {
  custodyScopeRows,
  custodyOf,
};
/* eslint-enable react-refresh/only-export-components */
