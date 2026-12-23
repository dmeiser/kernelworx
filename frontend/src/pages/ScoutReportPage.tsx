import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useApolloClient, useQuery } from '@apollo/client/react';
import { Box, Button, LinearProgress, Stack, Typography } from '@mui/material';
import {
  LIST_MY_PROFILES,
  LIST_MY_SHARES,
  LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATION_WATERMARKS,
  LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS,
  LIST_SCOUT_CAMPAIGN_ORDER_LINE_WATERMARKS,
  LIST_SCOUT_CAMPAIGN_ORDER_LINES,
  LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATION_WATERMARKS,
  LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATIONS,
  GET_UNIT_CAMPAIGN_SCOPE_NAME,
  MY_SCOUT_CUSTODY,
  MY_SCOUT_CUSTODY_SCOPES,
} from '../lib/graphql';
import { abortContext, mapBounded } from '../lib/reportLoader';
import {
  orderLineIdentity,
  reportRead,
  verifyVersionPicture,
  type LoadedRead,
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
  filterLabels,
  scopeLabelOf,
  scoutAccessLabel,
  scoutScopeLabelOf,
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
import { ensureProfileId } from '../lib/ids';
import { scoutReportPath, scoutSignupsPath } from '../lib/units';
import type {
  GqlGetUnitCampaignScopeNameQuery,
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
  const profileId = ensureProfileId(params.profileId?.trim() || null);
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
        <ErrorAlert
          message={`The Scout campaigns this account can report on could not be read. ${discovery.failure}`}
        />
        <Button
          onClick={retryScopes}
          disabled={awaitingPair}
          sx={{ alignSelf: 'flex-start', minHeight: 44 }}
          data-testid="scout-scopes-retry"
        >
          Reload Scout campaigns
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
    <Typography gutterBottom>Finding the Scout campaigns this account can report on…</Typography>
    <LinearProgress />
  </Box>
);

const UnknownSubject: React.FC<{
  profileId: string | null;
  scopes: readonly ScoutScope[];
}> = ({ profileId, scopes }) => (
  <Typography role="alert" data-testid="scout-report-unknown-subject">
    {`This screen cannot report on Scout ${profileId}. The Scout campaigns this account can report on are `}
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
      This account holds more than one Scout profile, and each report covers one Scout — their sales, credit, and
      stock. Choose the Scout to report on.
    </Typography>
    {subjects.map((subject) => (
      <Button
        key={subject}
        component={Link}
        to={scoutReportPath({ unitCampaignId, profileId: subject })}
        variant="outlined"
        sx={{ minHeight: 44, justifyContent: 'flex-start' }}
        data-testid={`scout-report-choice-${subject}`}
      >
        {labelOf(scopes, subject)}
      </Button>
    ))}
  </Stack>
);

function labelOf(scopes: readonly ScoutScope[], profileId: string): string {
  const scope = scopes.find((candidate) => candidate.profileId === profileId);
  if (scope === undefined) return profileId;
  return `${scope.scoutName} — ${scope.campaignName ?? scope.campaignId} (${scoutAccessLabel(scope.access)})`;
}

const ScoutReportBody: React.FC<{
  unitCampaignId: string | null;
  profileId: string;
  scopes: readonly ScoutScope[];
  retryScopes: () => void;
}> = ({ unitCampaignId, profileId, scopes, retryScopes }) => {
  const client = useApolloClient();
  const own = useMemo(() => scopes.filter((scope) => scope.profileId === profileId), [scopes, profileId]);
  const { name: unitCampaignName, loading: scopeNameLoading } = useUnitCampaignName(unitCampaignId, profileId);
  const reads = useMemo(() => readsFor(own, unitCampaignId), [own, unitCampaignId]);
  const scopeKey = own.map((scope) => `${scope.campaignId}:${scope.access}:${scope.unitCampaignId ?? ''}`).join(',');
  const walkKey = walkKeyOf(unitCampaignId, profileId, scopeKey);

  const scope = useMemo(
    () => (unitCampaignId === null ? { profileId } : { profileId, unitCampaignId }),
    [profileId, unitCampaignId],
  );
  const assemble = useCallback(
    async (walk: ReportWalkResult, generatedAt: string, signal: AbortSignal): Promise<ScoutReportResult> => {
      const { lines: orderLines, credits: creditRows, pending: pendingAllocations } = groupRows(walk.reads);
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
          filters: filterLabels(own, unitCampaignId, profileId, unitCampaignName),
          generatedAt,
          sourceVersions: mergeVersionPictures([walk.versions, custodyVersions]),
        },
      );
    },
    [client, own, profileId, reads, scope, unitCampaignId, unitCampaignName],
  );

  const screen = useReportScreen<ScoutReportResult>({
    client,
    scope,
    reads,
    walkKey,
    enabled: unitCampaignId === null || !scopeNameLoading,
    assemble,
  });

  const report = screen.state.report;
  return (
    <ReportScreenView<ScoutReportResult>
      title="Scout report"
      subtitle={`One Scout: ${scoutLabelOf(own, profileId)} — ${scopeLabelOf(unitCampaignName, unitCampaignId)}`}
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

type ScoutReadKind = 'orderLines' | 'credits' | 'pending';

function readsFor(scopes: readonly ScoutScope[], unitCampaignId: string | null): ReportRead<ScoutReadKind>[] {
  const reads: ReportRead<ScoutReadKind>[] = [];
  for (const scope of scopes) {
    const variables = { campaignId: scope.campaignId, unitCampaignId };
    reads.push(
      reportRead<GqlParticipantOrderLineFact, ScoutReadKind>({
        kind: 'orderLines',
        label: `Order lines — ${scope.campaignId}`,
        query: LIST_SCOUT_CAMPAIGN_ORDER_LINES,
        watermarkQuery: LIST_SCOUT_CAMPAIGN_ORDER_LINE_WATERMARKS,
        field: 'scoutCampaignOrderLines',
        variables: { ...variables, productId: undefined, fulfilled: undefined },
        createIdentity: () => orderLineIdentity('line:'),
        versions: orderLineSource,
      }),
      reportRead<GqlParticipantSalesCredit, ScoutReadKind>({
        kind: 'credits',
        label: `Credit — ${scope.campaignId}`,
        query: LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS,
        watermarkQuery: LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATION_WATERMARKS,
        field: 'scoutCampaignCreditAllocations',
        variables: { ...variables, creditState: undefined },
        identity: (row) => `credit:${row.showAndSellId}:${row.profileId}:${row.unitCampaignId}`,
        versions: participantCreditSource,
      }),
      reportRead<GqlParticipantPendingAllocation, ScoutReadKind>({
        kind: 'pending',
        label: `Pending — ${scope.campaignId}`,
        query: LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATIONS,
        watermarkQuery: LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATION_WATERMARKS,
        field: 'scoutCampaignPendingAllocations',
        variables,
        identity: (row) => `pending:${row.showAndSellId}:${row.profileId}:${row.unitCampaignId}`,
        versions: participantPendingSource,
      }),
    );
  }
  return reads;
}

interface GroupedScoutRows {
  lines: ScoutOrderLineFact[];
  credits: ScoutCreditFact[];
  pending: ScoutPendingFact[];
}

function appendReadRows(read: LoadedRead<unknown>, grouped: GroupedScoutRows): void {
  switch (read.kind) {
    case 'orderLines':
      grouped.lines.push(...read.rows.map((row) => orderLineFact(row, read.label)));
      return;
    case 'credits':
      grouped.credits.push(...read.rows.map((row) => creditFact(row, read.label)));
      return;
    case 'pending':
      grouped.pending.push(...read.rows.map((row) => pendingFact(row, read.label)));
      return;
    default:
      throw new Error(`Unexpected Scout report read kind "${String(read.kind)}" for "${read.label}".`);
  }
}

function groupRows(reads: readonly LoadedRead<unknown>[]): GroupedScoutRows {
  const grouped: GroupedScoutRows = { lines: [], credits: [], pending: [] };
  for (const read of reads) {
    appendReadRows(read, grouped);
  }
  return grouped;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

function readRow(row: unknown, label: string): Record<string, unknown> {
  if (!isRecord(row)) {
    throw new Error(`Invalid row in "${label}": expected an object.`);
  }
  return row;
}

function requireString(record: Record<string, unknown>, field: string, label: string): string {
  const value = record[field];
  if (typeof value !== 'string') {
    throw new Error(`Invalid row in "${label}": expected string "${field}".`);
  }
  return value;
}

function optionalString(record: Record<string, unknown>, field: string, label: string): string | null | undefined {
  const value = record[field];
  if (value === undefined || value === null) return value;
  if (typeof value !== 'string') {
    throw new Error(`Invalid row in "${label}": expected string or null "${field}".`);
  }
  return value;
}

function requireNumber(record: Record<string, unknown>, field: string, label: string): number {
  const value = record[field];
  if (typeof value !== 'number') {
    throw new Error(`Invalid row in "${label}": expected number "${field}".`);
  }
  return value;
}

function orderLineFact(row: unknown, label: string): ScoutOrderLineFact {
  const line = readRow(row, label);
  return {
    orderId: requireString(line, 'orderId', label),
    lineItemId: optionalString(line, 'lineItemId', label),
    campaignId: requireString(line, 'campaignId', label),
    profileId: requireString(line, 'profileId', label),
    unitCampaignId: optionalString(line, 'unitCampaignId', label),
    productId: requireString(line, 'productId', label),
    productName: requireString(line, 'productName', label),
    quantity: requireNumber(line, 'quantity', label),
    fulfilledQuantity: requireNumber(line, 'fulfilledQuantity', label),
    pricePerUnitCents: requireNumber(line, 'pricePerUnitCents', label),
    subtotalCents: requireNumber(line, 'subtotalCents', label),
    orderDate: requireString(line, 'orderDate', label),
  };
}

function creditFact(row: unknown, label: string): ScoutCreditFact {
  const credit = readRow(row, label);
  return {
    showAndSellId: requireString(credit, 'showAndSellId', label),
    campaignId: requireString(credit, 'campaignId', label),
    profileId: requireString(credit, 'profileId', label),
    unitCampaignId: requireString(credit, 'unitCampaignId', label),
    amountCents: requireNumber(credit, 'amountCents', label),
    actualMinutes: requireNumber(credit, 'actualMinutes', label),
    creditState: requireString(credit, 'creditState', label),
    eventVersion: requireNumber(credit, 'eventVersion', label),
    updatedAt: requireString(credit, 'updatedAt', label),
  };
}

function pendingFact(row: unknown, label: string): ScoutPendingFact {
  const pending = readRow(row, label);
  return {
    showAndSellId: requireString(pending, 'showAndSellId', label),
    campaignId: requireString(pending, 'campaignId', label),
    profileId: requireString(pending, 'profileId', label),
    unitCampaignId: requireString(pending, 'unitCampaignId', label),
    pendingAmountCents: requireNumber(pending, 'pendingAmountCents', label),
    eventVersion: requireNumber(pending, 'eventVersion', label),
    computedAt: requireString(pending, 'computedAt', label),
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

function useUnitCampaignName(
  unitCampaignId: string | null,
  profileId: string,
): { name: string | null; loading: boolean } {
  const read = useQuery<GqlGetUnitCampaignScopeNameQuery>(GET_UNIT_CAMPAIGN_SCOPE_NAME, {
    variables: { unitCampaignId, profileId },
    skip: unitCampaignId === null,
    fetchPolicy: 'no-cache',
  });
  const name = (read.data?.unitCampaignScopeName ?? '').trim() || null;
  return { name, loading: unitCampaignId !== null && read.loading };
}

function scoutLabelOf(scopes: readonly ScoutScope[], profileId: string): string {
  return scoutScopeLabelOf(scopes, profileId);
}

function backToOf(unitCampaignId: string | null): { to: string; label: string } {
  const signups = scoutSignupsPath({ unitCampaignId });
  return signups === null
    ? { to: scoutReportPath(), label: 'My Scout reports' }
    : { to: signups, label: 'My signups' };
}

function screenSections(report: ScoutReportResult): readonly ReportScreenSection[] {
  return [
    { testId: 'scouts', caption: 'Scouts by campaign', table: report.scouts },
    { testId: 'scopes', caption: 'Totals by Scout Campaign', table: report.scopes },
    { testId: 'orderLines', caption: 'Order lines', table: report.orderLines },
    { testId: 'credit', caption: 'Approved and suspended credit', table: report.credit },
    { testId: 'pending', caption: 'Pending shares', table: report.pending },
    { testId: 'custody', caption: 'Stock with Scout', table: report.custody },
  ];
}

function scoutNotesText(notes: ScoutReportResult['notes']): string | null {
  const duplicates = notes.duplicateOrderLines + notes.duplicateCreditRows + notes.duplicatePendingRows;
  const entries: readonly (readonly [number, string])[] = [
    [duplicates, `Set aside ${String(duplicates)} duplicate row(s) when combining records.`],
    [
      notes.retiredPendingRows,
      `${String(notes.retiredPendingRows)} pending share(s) were retired by an approved version.`,
    ],
    [notes.unidentifiedOrderLines, `${String(notes.unidentifiedOrderLines)} Order line(s) carry no stable line id.`],
    [
      notes.unattributedOrderLines,
      `${String(notes.unattributedOrderLines)} Order line(s) name no originating Unit Campaign.`,
    ],
  ];
  const parts = entries.filter(([count]) => count > 0).map(([, text]) => text);
  return parts.length === 0 ? null : parts.join(' ');
}

const ScoutNotes: React.FC<{ report: ScoutReportResult }> = ({ report }) => {
  const text = scoutNotesText(report.notes);
  if (text === null) return null;
  return (
    <Typography variant="body2" color="text.secondary" data-testid="report-scout-notes">
      {text}
    </Typography>
  );
};

/* eslint-disable react-refresh/only-export-components -- Helper functions exported for unit testing */
export {
  custodyScopeRows,
  custodyOf,
  readsFor,
  groupRows,
};
/* eslint-enable react-refresh/only-export-components */
