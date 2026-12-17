/**
 * The Scout report screen (checklist §7.4.2, RPT-03, §7.2.6).
 *
 * A Scout — or a partner Scout holding READ — sees one Scout's sales, credit, pending
 * shares, and custody, grouped by the scope each one originated in. Three things make this
 * screen different from the administrative reports:
 *
 * - **It reads the participant projections only.** `scoutCampaignOrderLines`,
 *   `scoutCampaignCreditAllocations`, and `scoutCampaignPendingAllocations` answer without
 *   buyer contact, payment detail, actor accounts, or finalization identity. The assembler
 *   refuses a table that carries an administrative field, so a projection mistake ends the
 *   report instead of leaking a page.
 * - **Its scope comes from what the caller holds.** There is no read that lists a stranger's
 *   Scouts: the report walks one connection per Scout Campaign the caller's own profiles and
 *   shares name, and the assembler refuses any row for a Scout the caller cannot report on
 *   or under a scope outside the request. A grant that has been revoked excludes its Scout
 *   rather than printing a stale figure.
 * - **One report is about one Scout.** An account may hold several Scout profiles — its own
 *   and profiles shared to it — and the assembler counts rows for exactly one subject, so
 *   the screen asks which Scout before it walks anything. Folding several Scouts into one
 *   report would add up people who never agreed to be added together.
 *
 * Rows are never merged across Unit Campaigns: a sale is attributed to the Unit Campaign
 * captured on the Order at sale time, and a line whose origin was never captured gets its
 * own group and a count in the notes, because folding it into a Scout's total would credit
 * one campaign with another's sale.
 */

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useApolloClient, useQuery } from '@apollo/client/react';
import { Box, Button, LinearProgress, Stack, Typography } from '@mui/material';
import {
  LIST_CAMPAIGNS_BY_PROFILE,
  LIST_MY_PROFILES,
  LIST_MY_SHARES,
  LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS,
  LIST_SCOUT_CAMPAIGN_ORDER_LINES,
  LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATIONS,
  MY_SCOUT_CUSTODY,
} from '../lib/graphql';
import { reportRead, type ReportRead, type ReportWalkResult } from '../lib/reportScreen';
import {
  assembleScoutReport,
  type ScoutAccess,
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
import { SHOW_SELL_BASE } from '../lib/units';
import type {
  GqlCampaign,
  GqlListCampaignsByProfileQuery,
  GqlListMyProfilesQuery,
  GqlListMySharesQuery,
  GqlMyScoutCustodyQuery,
  GqlParticipantOrderLineFact,
  GqlParticipantPendingAllocation,
  GqlParticipantSalesCredit,
  GqlScoutCustodyBalance,
} from '../types/graphql-generated';

/** One (Scout, Scout Campaign) pair this account may report on. */
interface ScoutScope {
  campaignId: string;
  campaignName: string | null;
  profileId: string;
  scoutName: string;
  access: ScoutAccess;
}

export const ScoutReportPage: React.FC = () => {
  const params = useParams<{ unitCampaignId: string; profileId: string }>();
  const unitCampaignId = params.unitCampaignId || null;
  const profileId = params.profileId || null;
  return <ScoutScopeGate unitCampaignId={unitCampaignId} profileId={profileId} />;
};

/** What the screen must know before it can build a walk: the caller's own scopes. */
const ScoutScopeGate: React.FC<{ unitCampaignId: string | null; profileId: string | null }> = ({ unitCampaignId, profileId }) => {
  const client = useApolloClient();
  const profiles = useQuery<GqlListMyProfilesQuery>(LIST_MY_PROFILES, { variables: { limit: 100 } });
  const shares = useQuery<GqlListMySharesQuery>(LIST_MY_SHARES);
  const discovery = useScoutScopes(client, profiles, shares);

  if (profiles.loading || shares.loading || discovery === null) return <ScopeLoading />;
  if ('failure' in discovery) return <ErrorAlert message={`The scopes this account can report on could not be read. ${discovery.failure}`} />;
  return <ScopeDecision scopes={discovery.scopes} profileId={profileId} unitCampaignId={unitCampaignId} />;
};

/**
 * The scopes this account can report on, read once its two identity reads answer.
 *
 * Discovery composes three reads — own profiles, shared profiles, and the campaigns of
 * each profile — so it runs outside the report walk: the walk needs the scope list to
 * know which connections to open, and a walk built on a half-read scope list would be a
 * report that silently omits a campaign.
 */
function useScoutScopes(
  client: ReturnType<typeof useApolloClient>,
  profiles: { data?: GqlListMyProfilesQuery; loading: boolean },
  shares: { data?: GqlListMySharesQuery; loading: boolean },
): { scopes: ScoutScope[] } | { failure: string } | null {
  const [discovery, setDiscovery] = useState<{ scopes: ScoutScope[] } | { failure: string } | null>(null);
  useEffect(() => {
    if (profiles.loading || shares.loading) return undefined;
    let cancelled = false;
    discoverScopes(client, profiles.data, shares.data).then(
      (scopes) => {
        if (!cancelled) setDiscovery({ scopes });
      },
      (error: unknown) => {
        if (!cancelled) setDiscovery({ failure: error instanceof Error ? error.message : String(error) });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [client, profiles.data, profiles.loading, shares.data, shares.loading]);
  return discovery;
}

/**
 * Which Scout this report counts, or why the screen cannot answer yet.
 *
 * An account with no Scout scope at all is told so plainly; a URL naming a Scout this
 * account cannot report on is refused by name rather than answered with an empty report,
 * because an empty report reads like "no sales" when the truth is "not yours to ask"; and
 * several Scouts with none named is a question, not a guess.
 */
const ScopeDecision: React.FC<{ scopes: readonly ScoutScope[]; profileId: string | null; unitCampaignId: string | null }> = ({ scopes, profileId, unitCampaignId }) => {
  if (scopes.length === 0) {
    return <ErrorAlert message="This account holds no Scout profile and no shared Scout profile, so there is no Scout report to assemble." />;
  }
  const subjects = subjectsOf(scopes);
  if (profileId !== null && !subjects.includes(profileId)) return <UnknownSubject profileId={profileId} scopes={scopes} />;
  const subject = chosenSubject(scopes, profileId);
  if (subject === null) return <ScoutPicker scopes={scopes} subjects={subjects} unitCampaignId={unitCampaignId} />;
  return <ScoutReportBody unitCampaignId={unitCampaignId} profileId={subject} scopes={scopes} />;
};

const ScopeLoading: React.FC = () => (
  <Box sx={{ maxWidth: 480, mx: 'auto' }} data-testid="report-scopes-loading">
    <Typography gutterBottom>Finding the Scout scopes this account can report on…</Typography>
    <LinearProgress />
  </Box>
);

const UnknownSubject: React.FC<{ profileId: string | null; scopes: readonly ScoutScope[] }> = ({ profileId, scopes }) => (
  <ErrorAlert
    message={`This account cannot report on Scout ${profileId}. It holds ${subjectsOf(scopes).length} Scout profile(s): ${subjectsOf(scopes).join(', ')}.`}
    sx={{ mb: 3 }}
  />
);

/**
 * The Scout to count when the URL named none.
 *
 * One Scout on the account answers itself. Several is a question: a report that picked
 * one would publish a person's sales figure because of an iteration order.
 */
function chosenSubject(scopes: readonly ScoutScope[], profileId: string | null): string | null {
  if (profileId !== null) return profileId;
  const subjects = subjectsOf(scopes);
  return subjects.length === 1 ? subjects[0] : null;
}

function subjectsOf(scopes: readonly ScoutScope[]): string[] {
  return [...new Set(scopes.map((scope) => scope.profileId))];
}

/** Several Scouts, one report: the screen asks which, in the account's own terms. */
const ScoutPicker: React.FC<{ scopes: readonly ScoutScope[]; subjects: readonly string[]; unitCampaignId: string | null }> = ({ scopes, subjects, unitCampaignId }) => (
  <Stack spacing={1.5} sx={{ maxWidth: 520, mx: 'auto' }} data-testid="scout-report-picker">
    <Typography variant="h1" sx={{ fontSize: '1.3rem' }}>
      Which Scout?
    </Typography>
    <Typography variant="body2" color="text.secondary">
      This account holds more than one Scout profile, and a Scout report counts one Scout: its sales, its credit, its stock. Choose the one to report on.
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

/** Where the report for one Scout lives, scoped or not. */
function reportPath(unitCampaignId: string | null, profileId: string): string {
  const scope = unitCampaignId === null ? 'scout/report' : `campaigns/${unitCampaignId}/scout-report`;
  return `${SHOW_SELL_BASE}/${scope}/${encodeURIComponent(profileId)}`;
}

function labelOf(scopes: readonly ScoutScope[], profileId: string): string {
  const scope = scopes.find((candidate) => candidate.profileId === profileId);
  if (scope === undefined) return profileId;
  return `${scope.scoutName} — ${scope.campaignName ?? scope.campaignId} (${scope.access})`;
}

/**
 * Every (Scout, Scout Campaign) this account may report on.
 *
 * `listMyProfiles` answers own profiles and `listMyShares` the profiles shared to this
 * account; neither names more than the newest campaign, so each profile's campaigns are
 * read from `listCampaignsByProfile`. An access level this screen does not recognize is
 * treated as READ — the narrower of the two — because widening an unknown grant is how a
 * report comes to include a Scout nobody authorized it to show.
 */
async function discoverScopes(
  client: ReturnType<typeof useApolloClient>,
  profileData: GqlListMyProfilesQuery | undefined,
  shareData: GqlListMySharesQuery | undefined,
): Promise<ScoutScope[]> {
  const scopes: ScoutScope[] = [];
  for (const identity of scoutIdentities(profileData, shareData)) {
    scopes.push(...(await scopesForIdentity(client, identity)));
  }
  return dedupeScopes(scopes);
}

/** The Scout profiles this account holds: its own first, then the profiles shared to it. */
function scoutIdentities(profileData: GqlListMyProfilesQuery | undefined, shareData: GqlListMySharesQuery | undefined): ScoutIdentity[] {
  const own = (profileData?.listMyProfiles.profiles ?? []).map((profile) => ({
    profileId: profile.profileId,
    scoutName: profile.sellerName,
    access: profile.isOwner ? ('OWNER' as ScoutAccess) : shareAccess(profile.permissions),
    latestCampaignId: profile.latestCampaign?.campaignId ?? null,
  }));
  const shared = (shareData?.listMyShares ?? []).map((share) => ({
    profileId: share.profileId,
    scoutName: share.sellerName,
    access: shareAccess(share.permissions),
    latestCampaignId: share.latestCampaign?.campaignId ?? null,
  }));
  return [...own, ...shared];
}

/** The campaigns one profile sells in; a profile with no campaign list falls back to its newest. */
async function scopesForIdentity(client: ReturnType<typeof useApolloClient>, identity: ScoutIdentity): Promise<ScoutScope[]> {
  const campaigns = await readProfileCampaigns(client, identity.profileId);
  if (campaigns.length > 0) {
    return campaigns.map((campaign) => ({ campaignId: campaign.campaignId, campaignName: campaign.campaignName, ...identity }));
  }
  return identity.latestCampaignId === null ? [] : [{ campaignId: identity.latestCampaignId, campaignName: null, ...identity }];
}

/** One Scout profile as the identity reads answered it. */
interface ScoutIdentity {
  profileId: string;
  scoutName: string;
  access: ScoutAccess;
  latestCampaignId: string | null;
}

/** Every Scout Campaign one profile sells in, to the end of its pages. */
async function readProfileCampaigns(
  client: ReturnType<typeof useApolloClient>,
  profileId: string,
): Promise<Pick<GqlCampaign, 'campaignId' | 'campaignName'>[]> {
  const campaigns: Pick<GqlCampaign, 'campaignId' | 'campaignName'>[] = [];
  let nextToken: string | null = null;
  do {
    const answer: { data?: unknown } = await client.query({
      query: LIST_CAMPAIGNS_BY_PROFILE,
      variables: { profileId, limit: 100, nextToken },
      fetchPolicy: 'network-only',
    });
    const page = ((answer.data as GqlListCampaignsByProfileQuery | undefined)?.listCampaignsByProfile) ?? { campaigns: [], nextToken: null };
    campaigns.push(...page.campaigns.map((campaign) => ({ campaignId: campaign.campaignId, campaignName: campaign.campaignName })));
    nextToken = page.nextToken ?? null;
  } while (nextToken !== null);
  return campaigns;
}

function dedupeScopes(scopes: readonly ScoutScope[]): ScoutScope[] {
  const byIdentity = new Map<string, ScoutScope>();
  for (const scope of scopes) byIdentity.set(`${scope.profileId}:${scope.campaignId}`, scope);
  return [...byIdentity.values()];
}

function shareAccess(permissions: readonly string[] | null | undefined): ScoutAccess {
  return (permissions ?? []).includes('WRITE') ? 'WRITE' : 'READ';
}

/** The report itself, once the Scout it counts is known. */
const ScoutReportBody: React.FC<{ unitCampaignId: string | null; profileId: string; scopes: readonly ScoutScope[] }> = ({ unitCampaignId, profileId, scopes }) => {
  const client = useApolloClient();
  const own = useMemo(() => scopes.filter((scope) => scope.profileId === profileId), [scopes, profileId]);
  const reads = useMemo(() => readsFor(own, unitCampaignId), [own, unitCampaignId]);
  const walkKey = `${profileId}:${unitCampaignId ?? 'all'}:${own.map((scope) => scope.campaignId).join(',')}`;

  const assemble = useCallback(
    async (walk: ReportWalkResult, generatedAt: string, signal: AbortSignal): Promise<ScoutReportResult> => {
      const grouped = groupRows(walk.reads);
      const orderLines = grouped.lines.map(orderLineFact);
      const creditRows = grouped.credits.map(creditFact);
      const pendingAllocations = grouped.pending.map(pendingFact);
      const custody = await readCustody(client, profileId, orderLines, creditRows, unitCampaignId, signal);
      return assembleScoutReport(
        scoutInput(profileId, own, unitCampaignId, orderLines, creditRows, pendingAllocations, joinProductNames(custody, orderLines)),
        { filters: filterLabels(unitCampaignId, profileId), generatedAt, sourceVersions: walk.versions },
      );
    },
    [client, own, profileId, unitCampaignId],
  );

  const screen = useReportScreen<ScoutReportResult>({
    client,
    // The reads are addressed by Scout Campaign (and by Unit Campaign when one was asked
    // for), and the assembler is what refuses a row outside the grants or the request —
    // including a row for a Scout this report is not about.
    scope: unitCampaignId === null ? { profileId } : { profileId, unitCampaignId },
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
      onRetry={screen.reload}
      onCancel={screen.cancel}
      report={report}
      versions={screen.state.versions}
      headerOf={(value) => value.header}
      envelopeOf={(value) => ({ header: value.header, table: value.scouts })}
      sectionsOf={screenSections}
    />
  );
};

/**
 * The three connections per scope, in a fixed order.
 *
 * Each read names its Scout Campaign, so a cursor cannot walk into another campaign's
 * rows, and a row that answers the same identity twice is refused rather than counted
 * twice. The scope's own name is in the label, which is what a progress line and a failed
 * page say back: "Credit — CAMPAIGN#pack" tells a reader which connection stopped.
 */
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
        identity: (row) => `line:${row.orderId}:${row.lineItemId ?? row.productId}`,
      }),
      reportRead<GqlParticipantSalesCredit>({
        label: `Credit — ${scope.campaignId}`,
        query: LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS,
        field: 'scoutCampaignCreditAllocations',
        variables: { ...variables, creditState: undefined },
        identity: (row) => `credit:${row.showAndSellId}:${row.profileId}:${row.unitCampaignId}`,
      }),
      reportRead<GqlParticipantPendingAllocation>({
        label: `Pending — ${scope.campaignId}`,
        query: LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATIONS,
        field: 'scoutCampaignPendingAllocations',
        variables,
        identity: (row) => `pending:${row.showAndSellId}:${row.profileId}:${row.unitCampaignId}`,
      }),
    );
  }
  return reads;
}

/** The walked rows, by which kind of read answered them (the reads come in triples). */
function groupRows(reads: readonly { rows: readonly unknown[] }[]): { lines: readonly unknown[]; credits: readonly unknown[]; pending: readonly unknown[] } {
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

/**
 * The custody balances, one read per (Scout, Unit Campaign) the rows name.
 *
 * `myScoutCustody` is addressed by profile and Unit Campaign — no campaign-wide custody
 * connection is open to a participant — so the pairs come from the walked rows. A pair the
 * rows never name has no custody to report under, and reading one anyway would ask about a
 * Unit Campaign this Scout has nothing to do with.
 */
async function readCustody(
  client: ReturnType<typeof useApolloClient>,
  profileId: string,
  orderLines: readonly ScoutOrderLineFact[],
  creditRows: readonly ScoutCreditFact[],
  unitCampaignId: string | null,
  signal: AbortSignal,
): Promise<ScoutCustodyFact[]> {
  const balances: ScoutCustodyFact[] = [];
  for (const pair of custodyPairs(profileId, orderLines, creditRows, unitCampaignId)) {
    balances.push(...(await custodyOf(client, pair, signal)));
  }
  return balances;
}

async function custodyOf(client: ReturnType<typeof useApolloClient>, pair: { profileId: string; unitCampaignId: string }, signal: AbortSignal): Promise<ScoutCustodyFact[]> {
  if (signal.aborted) throw new Error('The report was cancelled.');
  const answer = await client.query({ query: MY_SCOUT_CUSTODY, variables: pair, fetchPolicy: 'network-only' });
  if (signal.aborted) throw new Error('The report was cancelled.');
  return (((answer.data as GqlMyScoutCustodyQuery | undefined)?.myScoutCustody) ?? []).map(custodyFact);
}

function custodyPairs(
  profileId: string,
  orderLines: readonly ScoutOrderLineFact[],
  creditRows: readonly ScoutCreditFact[],
  unitCampaignId: string | null,
): { profileId: string; unitCampaignId: string }[] {
  const pairs = new Map<string, { profileId: string; unitCampaignId: string }>();
  for (const unit of lineUnits(orderLines, unitCampaignId)) pairs.set(unit, { profileId, unitCampaignId: unit });
  for (const unit of creditUnits(creditRows, unitCampaignId)) pairs.set(unit, { profileId, unitCampaignId: unit });
  return [...pairs.values()];
}

/** The Unit Campaigns the lines name; a line whose origin was never captured names none. */
function lineUnits(orderLines: readonly ScoutOrderLineFact[], unitCampaignId: string | null): string[] {
  return [
    ...new Set(
      orderLines
        .map((row) => row.unitCampaignId ?? '')
        .filter((unit) => unit !== '' && (unitCampaignId === null || unit === unitCampaignId)),
    ),
  ];
}

function creditUnits(creditRows: readonly ScoutCreditFact[], unitCampaignId: string | null): string[] {
  return [...new Set(creditRows.filter((row) => unitCampaignId === null || row.unitCampaignId === unitCampaignId).map((row) => row.unitCampaignId))];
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

/** The participant custody read carries no product name; the sales rows in the same report do. */
function joinProductNames(custody: readonly ScoutCustodyFact[], orderLines: readonly ScoutOrderLineFact[]): ScoutCustodyFact[] {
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
    grants: scopes.map((scope) => ({ campaignId: scope.campaignId, profileId: scope.profileId, unitCampaignId: null, access: scope.access })),
    scopes: scopeRequests(scopes, unitCampaignId),
    orderLines,
    creditRows,
    pendingAllocations,
    custody,
    // A participant cannot read a Unit Campaign roster, so this report prints the names its
    // own rows carry and calls the membership state unknown rather than borrowing one.
    roster: [],
  };
}

function scopeRequests(scopes: readonly ScoutScope[], unitCampaignId: string | null): ScoutScopeRequest[] {
  const requests = new Map<string, ScoutScopeRequest>();
  for (const scope of scopes) {
    const request = unitCampaignId === null ? { campaignId: scope.campaignId } : { campaignId: scope.campaignId, unitCampaignId };
    requests.set(`${request.campaignId}:${request.unitCampaignId ?? ''}`, request);
  }
  return [...requests.values()];
}

function filterLabels(unitCampaignId: string | null, profileId: string): string[] {
  return unitCampaignId === null ? [`Scout ${profileId}`, 'all scopes this account holds'] : [`Scout ${profileId}`, `Unit Campaign ${unitCampaignId}`];
}

/** Where the reader came from: the campaign they are selling in, or the report hub. */
function backToOf(unitCampaignId: string | null): { to: string; label: string } {
  if (unitCampaignId === null) return { to: `${SHOW_SELL_BASE}/scout/report`, label: 'My Scout reports' };
  return { to: `${SHOW_SELL_BASE}/campaigns/${unitCampaignId}/opportunities`, label: 'My signups' };
}

/** Every table this report has, in screen, print, and sheet order. */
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

/**
 * What the identity, version, and origin checks removed or could not judge.
 *
 * A Scout reconciling this report against a raw export needs to know that a repeated row
 * was folded, that a line carrying no stable id was counted without folding, that a pending
 * share an approved version already retired was dropped rather than printed twice, and how
 * many lines name no originating Unit Campaign — because those lines are shown in their own
 * group, never merged into the Scout's total.
 */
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
