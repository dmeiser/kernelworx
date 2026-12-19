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

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useApolloClient, useQuery } from '@apollo/client/react';
import { Alert, Box, Button, LinearProgress, Stack, Typography } from '@mui/material';
import {
  LIST_MY_PROFILES,
  LIST_MY_SHARES,
  LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS,
  LIST_SCOUT_CAMPAIGN_ORDER_LINES,
  LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATIONS,
  MY_SCOUT_CUSTODY,
} from '../lib/graphql';
import { reportRead, type ReportRead, type ReportWalkResult } from '../lib/reportScreen';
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
  GqlParticipantOrderLineFact,
  GqlParticipantPendingAllocation,
  GqlParticipantSalesCredit,
  GqlScoutCustodyBalance,
} from '../types/graphql-generated';

export const ScoutReportPage: React.FC = () => {
  const params = useParams<{ unitCampaignId: string; profileId: string }>();
  const unitCampaignId = params.unitCampaignId || null;
  const profileId = params.profileId || null;
  return <ScoutScopeGate unitCampaignId={unitCampaignId} profileId={profileId} />;
};

/** What the screen must know before it can build a walk: the caller's own scopes. */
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
  // Asking for the scope list again is a request, not a walk: the walk follows the answer.
  // A failed refetch is already said out loud by the query's own error state, which is what
  // discovery reads.
  //
  // One pair at a time. Discovery reads both halves together, and a second pair opened while
  // the first is still open would let the first answering declare the pair settled with the
  // second still half-applied — which is the race this flag exists to keep out.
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

  // The first load waits for both identity reads. A retry does not blank the screen: the
  // scopes are being re-read, and the report the reader was working in is still the report
  // of the picture discovery already answered with.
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
      partialFailure={discovery.partialFailure}
      retryScopes={retryScopes}
      retrying={awaitingPair}
    />
  );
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
  profiles: { data?: GqlListMyProfilesQuery; loading: boolean; error?: Error },
  shares: { data?: GqlListMySharesQuery; loading: boolean; error?: Error },
  awaitingPair: boolean,
): Discovery | null {
  const [discovery, setDiscovery] = useState<Discovery | null>(null);
  useEffect(() => {
    if (profiles.loading || shares.loading) return undefined;
    // A retry asks for both identity reads. Apollo reports each half's answer on its own,
    // so one half landing before the other would answer discovery with a half-updated pair:
    // the report would walk over the old picture and then walk again over the new one.
    // Waiting for the pair means discovery answers once, with both halves from the retry.
    if (awaitingPair) return undefined;
    // Neither identity read answered: nothing is known about who this account is, and
    // that is a failure, not an empty scope list. One read answering is not: its scopes
    // are reportable, and what the other one cost is carried forward as a caveat.
    const reads = identityReadsOf(profiles.error, shares.error);
    if (reads.kind === 'failed') {
      setDiscovery({ failure: reads.why });
      return undefined;
    }
    let cancelled = false;
    // The campaign lists are paged reads, and a screen unmounted or re-keyed mid-drain
    // has no reader for the answer. The cursor walk checks this signal between pages, so
    // the calls stop rather than running to the end of a list nobody is waiting on.
    const controller = new AbortController();
    discoverScopes(client, profiles.data, shares.data, controller.signal).then(
      (scopes) => {
        if (cancelled) return;
        // A read that never answered must not answer "this account holds no Scout
        // profile": that sentence is only true when both reads said so.
        if (scopes.length === 0 && reads.kind === 'partial') {
          setDiscovery({
            failure: `${reads.why} Until it answers, this screen cannot say whether the account holds a Scout profile at all.`,
          });
          return;
        }
        setDiscovery({ scopes, partialFailure: reads.kind === 'partial' ? reads.why : null });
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
  }, [client, profiles.data, profiles.loading, profiles.error, shares.data, shares.loading, shares.error, awaitingPair]);
  return discovery;
}

/** What discovery learned: the scopes, or why there are none to build a walk from. */
type Discovery = { scopes: ScoutScope[]; partialFailure: string | null } | { failure: string };

/**
 * What the account's two identity reads say.
 *
 * One classifier, because the two cases are one question asked three ways — and a
 * separate `identityFailure` and `partialFailure` probe disagreeing about which read
 * answered would decide what this screen says about who the account is.
 */
type IdentityReads = { kind: 'complete' } | { kind: 'partial'; why: string } | { kind: 'failed'; why: string };

function identityReadsOf(profilesError: Error | undefined, sharesError: Error | undefined): IdentityReads {
  if (profilesError === undefined && sharesError === undefined) return { kind: 'complete' };
  const why = oneReadFailed(profilesError, sharesError);
  if (profilesError === undefined || sharesError === undefined) return { kind: 'partial', why };
  return { kind: 'failed', why: `${why} Neither own nor shared Scout profiles could be read.` };
}

/** Why the account's identity could not be read at all, or nothing when one read answered. */
function oneReadFailed(profilesError: Error | undefined, sharesError: Error | undefined): string {
  return profilesError !== undefined
    ? `Own Scout profiles could not be read: ${getErrorMessage(profilesError, 'the profile service is not answering.')}.`
    : `Shared Scout profiles could not be read: ${getErrorMessage(sharesError, 'the sharing service is not answering.')}.`;
}

/**
 * The caveat the report header carries when a scope read did not answer.
 *
 * The warning above the report is seen by whoever is standing at the screen; the CSV,
 * workbook and printout go to someone else, and a report of one Scout's sales that
 * quietly left out a campaign they also sells in has to say so on the sheet itself.
 */
function scopeCaveatsOf(partialFailure: string | null): string[] {
  return partialFailure === null ? [] : [`Scout scopes: incomplete — ${partialFailure}`];
}

/** What this report was counted over: the Scout, the campaign, the scopes, their completeness. */
function walkKeyOf(
  unitCampaignId: string | null,
  profileId: string,
  scopeKey: string,
  partialFailure: string | null,
): string {
  return `${profileId}:${unitCampaignId ?? 'all'}:${scopeKey}:${partialFailure ?? 'complete'}`;
}

/** The Scouts this account can report on, in the order their scopes were read. */
function subjectsOf(scopes: readonly ScoutScope[]): string[] {
  return [...new Set(scopes.map((scope) => scope.profileId))];
}

/**
 * The Scout this report is about.
 *
 * A URL naming one is that choice; with no name in the URL and exactly one Scout in the
 * account, that Scout is the only answer there is. Several Scouts and no name is a
 * question the screen asks rather than a guess it makes.
 */
function chosenSubject(scopes: readonly ScoutScope[], profileId: string | null): string | null {
  if (profileId !== null) return profileId;
  const subjects = subjectsOf(scopes);
  return subjects.length === 1 ? subjects[0] : null;
}

/**
 * Which Scout this report counts, or why the screen cannot answer yet.
 *
 * An account with no Scout scope at all is told so plainly; a URL naming a Scout this
 * account cannot report on is refused by name rather than answered with an empty report,
 * because an empty report reads like "no sales" when the truth is "not yours to ask"; and
 * several Scouts with none named is a question, not a guess.
 */
const ScopeDecision: React.FC<{
  scopes: readonly ScoutScope[];
  profileId: string | null;
  unitCampaignId: string | null;
  partialFailure: string | null;
  retryScopes: () => void;
  retrying: boolean;
}> = ({ scopes, profileId, unitCampaignId, partialFailure, retryScopes, retrying }) => {
  // An empty list beside a failed identity read never reaches this sentence: discovery
  // answers that case itself, because "the account holds no Scout profile" would state as
  // fact the very possibility the failure raised.
  if (scopes.length === 0) {
    return (
      <ErrorAlert message="This account holds no Scout profile and no shared Scout profile, so there is no Scout report to assemble." />
    );
  }
  const subjects = subjectsOf(scopes);
  if (profileId !== null && !subjects.includes(profileId))
    return (
      <UnknownSubject
        profileId={profileId}
        scopes={scopes}
        partialFailure={partialFailure}
        onRetry={retryScopes}
        retrying={retrying}
      />
    );
  const subject = chosenSubject(scopes, profileId);
  if (subject === null)
    return (
      <ScoutPicker
        scopes={scopes}
        subjects={subjects}
        unitCampaignId={unitCampaignId}
        partialFailure={partialFailure}
        onRetry={retryScopes}
        retrying={retrying}
      />
    );
  return (
    <ScoutReportBody
      unitCampaignId={unitCampaignId}
      profileId={subject}
      scopes={scopes}
      partialFailure={partialFailure}
      retryScopes={retryScopes}
      retrying={retrying}
    />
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
  partialFailure: string | null;
  onRetry: () => void;
  retrying: boolean;
}> = ({ profileId, scopes, partialFailure, onRetry, retrying }) => (
  <Stack spacing={2}>
    {/* The reason first, in prose: "I cannot report on that Scout, and here is why" is a
        sentence the reader can act on, where a lone Alert icon is not. */}
    <Typography role="alert" data-testid="scout-report-unknown-subject">
      {`This screen cannot report on Scout ${profileId}. The Scout scopes this account can report on are `}
      {/* Every scope, named. Listing one profile once hides a Scout's other campaigns
          behind its first, and this sentence is how the reader finds a link that works;
          the name is what they recognize, the id is what the link has to carry. */}
      {heldScopesOf(scopes)}
      {'. Change the Scout in the link, or open the report from a page that already names one.'}
    </Typography>
    <ScopePartialAlert failure={partialFailure} onRetry={onRetry} retrying={retrying} />
  </Stack>
);

/**
 * Every scope the account can report on, each named.
 *
 * Not deduplicated by profile: a Scout who sells in three campaigns holds three scopes,
 * and a refusal that lists one of them sends the reader to a link that will be refused too.
 */
function heldScopesOf(scopes: readonly ScoutScope[]): string {
  return scopes
    .map((scope) => `${scope.scoutName} (${scope.profileId}), ${scope.campaignName ?? scope.campaignId}`)
    .join('; ');
}

const ScoutPicker: React.FC<{
  scopes: readonly ScoutScope[];
  subjects: readonly string[];
  unitCampaignId: string | null;
  partialFailure: string | null;
  onRetry: () => void;
  retrying: boolean;
}> = ({ scopes, subjects, unitCampaignId, partialFailure, onRetry, retrying }) => (
  <Stack spacing={2} data-testid="scout-report-picker" sx={{ maxWidth: 620 }}>
    <ScopePartialAlert failure={partialFailure} onRetry={onRetry} retrying={retrying} />
    {/* The picker is this screen's only heading when it shows: the report chrome, which
        carries the page's level-one heading, is not on screen. Level one keeps the
        document's heading order whole; the size stays the one this screen has. */}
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
 * The caveat that a scope read did not answer, beside the one action that widens it.
 *
 * The action travels with the sentence: on the picker and on the refusal there is no
 * report control to press, and a warning the reader cannot act on is a dead end. It is
 * disabled while a pair of reads is already open rather than queued behind it.
 */
const ScopePartialAlert: React.FC<{ failure: string | null; onRetry: () => void; retrying: boolean }> = ({
  failure,
  onRetry,
  retrying,
}) =>
  failure === null ? null : (
    <Alert
      severity="warning"
      sx={{ mb: 2 }}
      data-testid="scout-scopes-partial"
      action={
        <Button
          size="small"
          color="inherit"
          onClick={onRetry}
          disabled={retrying}
          sx={{ minHeight: 44 }}
          data-testid="scout-scopes-retry"
        >
          Read again
        </Button>
      }
    >
      {`${failure} This report covers the Scout campaigns that did answer, and may not cover every one this account can report on.`}
    </Alert>
  );

/** The report itself, once the Scout it counts is known. */
const ScoutReportBody: React.FC<{
  unitCampaignId: string | null;
  profileId: string;
  scopes: readonly ScoutScope[];
  partialFailure: string | null;
  retryScopes: () => void;
  retrying: boolean;
}> = ({ unitCampaignId, profileId, scopes, partialFailure, retryScopes, retrying }) => {
  const client = useApolloClient();
  const own = useMemo(() => scopes.filter((scope) => scope.profileId === profileId), [scopes, profileId]);
  const reads = useMemo(() => readsFor(own, unitCampaignId), [own, unitCampaignId]);
  // What the report was counted over, including how complete the scope set behind it is.
  // The scope list and its completeness are both in the figure: a list that grew from
  // partial to complete has to re-walk, or the screen would reprint the old short list
  // with the old caveat beside it while `own` already names another campaign.
  const scopeKey = own.map((scope) => `${scope.campaignId}:${scope.access}:${scope.unitCampaignId ?? ''}`).join(',');
  const walkKey = walkKeyOf(unitCampaignId, profileId, scopeKey, partialFailure);

  const assemble = useCallback(
    async (walk: ReportWalkResult, generatedAt: string, signal: AbortSignal): Promise<ScoutReportResult> => {
      const grouped = groupRows(walk.reads);
      const orderLines = grouped.lines.map(orderLineFact);
      const creditRows = grouped.credits.map(creditFact);
      const pendingAllocations = grouped.pending.map(pendingFact);
      const custody = await readCustody(client, profileId, own, orderLines, creditRows, unitCampaignId, signal);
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
          filters: filterLabels(unitCampaignId, profileId).concat(scopeCaveatsOf(partialFailure)),
          generatedAt,
          sourceVersions: walk.versions,
        },
      );
    },
    [client, own, profileId, unitCampaignId, partialFailure],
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

  // What a retry asks depends on what is in question. With no caveat, the report reads
  // themselves are what the reader wants again. With one, it is the scope list: the answer
  // re-keys the walk when the list comes back wider or complete, and the walk starts over
  // on that answer. Walking the old list as well would read a whole report the answer then
  // discards, and a list that answers the same says so in the caveat it keeps.
  const retryReport = () => {
    // The identity reads belong to every retry: the report is only ever as wide as the scope
    // list, so a Scout shared or a campaign opened since this screen mounted stays invisible
    // until they are asked again.
    retryScopes();
    // Only a report that answered *under a caveat* may leave the walking to that answer:
    // there the walk would read the very scope list this retry exists to replace, and the
    // wider answer would discard it. Every other state re-walks on the spot — a complete
    // report whose figures have to be read again, a failure or a cancel with nothing to
    // preserve, and the validation refusal whose own sentence says to reload and read the
    // current records.
    if (screen.state.phase === 'ready' && partialFailure !== null) return;
    screen.reload();
  };

  const report = screen.state.report;
  return (
    <>
      <ScopePartialAlert failure={partialFailure} onRetry={retryScopes} retrying={retrying} />
      <ReportScreenView<ScoutReportResult>
        title="Scout report"
        subtitle={`One Scout: ${profileId} — ${unitCampaignId === null ? 'every Scout Campaign this account can report on' : unitCampaignId}`}
        backTo={backToOf(unitCampaignId)}
        offered={['csv', 'xlsx', 'print']}
        note={report === undefined ? undefined : <ScoutNotes report={report} />}
        load={screen.state}
        onRetry={retryReport}
        onCancel={screen.cancel}
        report={report}
        versions={screen.state.versions}
        headerOf={(value) => value.header}
        envelopeOf={(value) => ({ header: value.header, table: value.scouts })}
        sectionsOf={screenSections}
      />
    </>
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

/**
 * The custody balances, one read per (Scout, Unit Campaign) the scopes and rows name.
 *
 * `myScoutCustody` is addressed by profile and Unit Campaign — no campaign-wide custody
 * connection is open to a participant — so the pairs start from the Unit Campaigns the
 * Scout's joined campaigns name (which cover stock issued before the first sale or held
 * without credit activity) and add any Unit Campaigns the walked rows name. A Unit
 * Campaign neither source names is never queried.
 */
async function readCustody(
  client: ReturnType<typeof useApolloClient>,
  profileId: string,
  scopes: readonly ScoutScope[],
  orderLines: readonly ScoutOrderLineFact[],
  creditRows: readonly ScoutCreditFact[],
  unitCampaignId: string | null,
  signal: AbortSignal,
): Promise<ScoutCustodyFact[]> {
  const balances: ScoutCustodyFact[] = [];
  for (const pair of custodyPairs(profileId, scopes, orderLines, creditRows, unitCampaignId)) {
    balances.push(...(await custodyOf(client, pair, signal)));
  }
  return balances;
}

async function custodyOf(
  client: ReturnType<typeof useApolloClient>,
  pair: { profileId: string; unitCampaignId: string },
  signal: AbortSignal,
): Promise<ScoutCustodyFact[]> {
  if (signal.aborted) throw new Error('The report was cancelled.');
  const answer = await client.query({ query: MY_SCOUT_CUSTODY, variables: pair, fetchPolicy: 'no-cache' });
  if (signal.aborted) throw new Error('The report was cancelled.');
  return ((answer.data as GqlMyScoutCustodyQuery | undefined)?.myScoutCustody ?? []).map(custodyFact);
}

function custodyPairs(
  profileId: string,
  scopes: readonly ScoutScope[],
  orderLines: readonly ScoutOrderLineFact[],
  creditRows: readonly ScoutCreditFact[],
  unitCampaignId: string | null,
): { profileId: string; unitCampaignId: string }[] {
  const pairs = new Map<string, { profileId: string; unitCampaignId: string }>();
  for (const unit of scopeUnits(scopes, unitCampaignId)) pairs.set(unit, { profileId, unitCampaignId: unit });
  for (const unit of lineUnits(orderLines, unitCampaignId)) pairs.set(unit, { profileId, unitCampaignId: unit });
  for (const unit of creditUnits(creditRows, unitCampaignId)) pairs.set(unit, { profileId, unitCampaignId: unit });
  return [...pairs.values()];
}

/** The Unit Campaigns the Scout's joined campaigns name, honouring a scoped report's filter. */
function scopeUnits(scopes: readonly ScoutScope[], unitCampaignId: string | null): string[] {
  return [
    ...new Set(
      scopes
        .map((scope) => scope.unitCampaignId ?? '')
        .filter((unit) => unit !== '' && (unitCampaignId === null || unit === unitCampaignId)),
    ),
  ];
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
  return [
    ...new Set(
      creditRows
        .filter((row) => unitCampaignId === null || row.unitCampaignId === unitCampaignId)
        .map((row) => row.unitCampaignId),
    ),
  ];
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
    // A participant cannot read a Unit Campaign roster, so this report prints the names its
    // own rows carry and calls the membership state unknown rather than borrowing one.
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
