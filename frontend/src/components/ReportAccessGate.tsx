/**
 * The two things every report screen needs before it can report (checklist §7.4.1).
 *
 * A report's scope is in its URL — the campaign it reports on, inside the Unit the
 * caller reached it from — and the first thing the screen does is ask the API whether
 * that campaign is the caller's. The answers belong to the same sentence, and there
 * are more shapes of them than one:
 *
 * - a campaign this caller may read;
 * - a resolver refusal, which arrives as a GraphQL `NOT_FOUND` (AppSync's guard raises
 *   it rather than returning null), and must not show the server's own wording: the
 *   server distinguishes "no such campaign" from "that Unit is not yours", which is
 *   exactly the distinction a tenant-isolating read exists to collapse;
 * - a transport failure, which is neither, says so, and offers the same read again;
 * - a campaign that exists, is the caller's, and belongs to a **different Unit** than
 *   the URL claims — the screens read `unitId` from the same URL, and one page assembles
 *   a figure basis from it, so a mismatched URL would report campaign A's numbers with
 *   Unit B's lead figure and links back into Unit B.
 *
 * There is no redirect here. A grant-less account reaches the screen and is refused by
 * the resolver, so what it sees is a refusal, not a detour that hides the feature from
 * accounts the resolver would have let through.
 */

import React, { useEffect, useRef, useState, type ReactNode } from 'react';
import { useApolloClient, useQuery } from '@apollo/client/react';
import { Button, Stack } from '@mui/material';
import { GET_UNIT_CAMPAIGN } from '../lib/graphql';
import { getErrorCode, getErrorMessage, isApolloLikeError } from '../lib/api-utils';
import { ErrorAlert } from './ErrorAlert';
import { LoadingState } from './LoadingState';
import type { GqlGetUnitCampaignQuery, GqlUnitCampaignAdmin } from '../types/graphql-generated';

/** What the caller asked for is not theirs to report on, whichever way that was answered. */
const REFUSAL = 'This campaign is not yours, or it no longer exists.';

/** A URL whose campaign lives under another Unit: the scope itself is inconsistent. */
const SCOPE_MISMATCH = 'This campaign is not part of that Unit, so there is nothing to report on for that pair.';

/** The codes AppSync's campaign guard answers a refusal with. */
const REFUSAL_CODES: readonly string[] = ['NOT_FOUND', 'FORBIDDEN', 'UNAUTHORIZED'];

/** A read that failed for a reason the reader can act on by asking again. */
const TRANSPORT_FAILURE = 'This campaign could not be loaded, so there is nothing to report on yet.';

/**
 * What a failed campaign read says.
 *
 * A GraphQL error from the resolver has its own sentence worth showing; a transport
 * failure arrives as a bare `TypeError('Failed to fetch')` whose text is not something
 * an operator can act on, so the gate says what it knows instead: the read did not
 * answer, and the report is waiting on it.
 */
function failureMessageOf(error: Error): string {
  return isApolloLikeError(error) ? getErrorMessage(error, TRANSPORT_FAILURE) : TRANSPORT_FAILURE;
}
const LoadFailure: React.FC<{ message: string; onRetry: () => void }> = ({ message, onRetry }) => (
  <Stack spacing={1.5} data-testid="report-gate-failure">
    <ErrorAlert message={message} />
    <Button onClick={onRetry} data-testid="report-gate-retry" sx={{ minHeight: 44, alignSelf: 'flex-start' }}>
      Load the campaign again
    </Button>
  </Stack>
);

/** Where the gate stands for one read of one campaign. */
type Gate =
  | { kind: 'waiting' }
  | { kind: 'refused' }
  | { kind: 'failed'; message: string }
  | { kind: 'mismatch' }
  | { kind: 'ready'; campaign: GqlUnitCampaignAdmin };

/** A GraphQL refusal from the campaign guard, whichever half of the tenant it names. */
function isGuardRefusal(error: Error): boolean {
  const code = getErrorCode(error);
  return code !== undefined && REFUSAL_CODES.includes(code);
}

/**
 * One read, five answers.
 *
 * The order is the point: a GraphQL error and a null campaign are the same refusal, a
 * transport failure is a different one and is recoverable, and a campaign that came back
 * under the wrong Unit is a third — a report whose lead figure and links belong to a
 * Unit the reader never asked about.
 */
function gateOf(
  campaign: GqlUnitCampaignAdmin | null,
  loading: boolean,
  error: Error | undefined,
  refusalStands: boolean,
  unitId?: string,
): Gate {
  if (isWaiting(loading, campaign, refusalStands)) return { kind: 'waiting' };
  if (error !== undefined) return failureGateOf(error, campaign, refusalStands, unitId);
  if (campaign === null) return { kind: 'refused' };
  return namesAnotherUnit(campaign, unitId) ? { kind: 'mismatch' } : { kind: 'ready', campaign };
}

/**
 * True while the read has not answered and nothing is held: this app's default
 * `cache-and-network` reports `loading` during a background revalidation of data the
 * gate already has, and unmounting the report then would drop the reader's filters and
 * any walk in flight.
 */
function isWaiting(loading: boolean, campaign: GqlUnitCampaignAdmin | null, refusalStands: boolean): boolean {
  return loading && campaign === null && !refusalStands;
}

/**
 * How a failed read is answered, given what the gate already holds.
 *
 * The guard's refusal is a refusal whichever way it arrives, and it replaces the report.
 * A transport blip does not: `watchQuery` defaults to `cache-and-network` with
 * `errorPolicy: 'all'`, so a failed background revalidation arrives beside the campaign
 * already on screen, and replacing a rendered report with an alert would drop its
 * filters and any walk in flight — the same reason `isWaiting` exists. Only a failure
 * with nothing held behind it is a failure the reader sees. And a held campaign is still
 * checked against the Unit the URL names: a wire that blipped says nothing about whether
 * the scope the reader asked for is a consistent one, and a report of campaign A printed
 * with Unit B's lead figure is the failure `SCOPE_MISMATCH` exists to stop.
 */
function failureGateOf(
  error: Error,
  campaign: GqlUnitCampaignAdmin | null,
  refusalStands: boolean,
  unitId: string | undefined,
): Gate {
  // A refusal the read already gave is not undone by the read that failed after it.
  if (isGuardRefusal(error) || refusalStands) return { kind: 'refused' };
  if (campaign === null) return { kind: 'failed', message: failureMessageOf(error) };
  return namesAnotherUnit(campaign, unitId) ? { kind: 'mismatch' } : { kind: 'ready', campaign };
}

/**
 * True when the URL's Unit and the campaign's own Unit are not the same place.
 *
 * An empty `unitId` means the route named no Unit (`useParams` answers `''`), which is
 * not a claim about which Unit the campaign belongs to.
 */
function namesAnotherUnit(campaign: GqlUnitCampaignAdmin, unitId: string | undefined): boolean {
  return unitId !== undefined && unitId !== '' && campaign.unitId !== unitId;
}

const GateView: React.FC<{
  gate: Gate;
  onRetry: () => void;
  children: (campaign: GqlUnitCampaignAdmin) => ReactNode;
}> = ({ gate, onRetry, children }) => {
  switch (gate.kind) {
    case 'waiting':
      return <LoadingState />;
    case 'refused':
      return <ErrorAlert message={REFUSAL} />;
    case 'failed':
      return <LoadFailure message={gate.message} onRetry={onRetry} />;
    case 'mismatch':
      return <ErrorAlert message={SCOPE_MISMATCH} />;
    default:
      return <>{children(gate.campaign)}</>;
  }
};

export const ReportAccessGate: React.FC<{
  unitCampaignId: string;
  /** The Unit the URL names, when the route carries one. */
  unitId?: string;
  /** Rendered only once the API answered with a campaign this caller may read. */
  children: (campaign: GqlUnitCampaignAdmin) => ReactNode;
}> = (props) => <RouteGate key={props.unitCampaignId} {...props} />;

/**
 * The gate for one campaign route — mounted per route, by the key above.
 *
 * Ownership is settled by remounting rather than by inspecting the result, because the
 * result cannot say who it belongs to: on the render that changes the route, `useQuery`
 * still answers with the campaign — or the refusal — of the route the reader has just left,
 * and speaking that under the new route is what this key prevents.
 */
const RouteGate: React.FC<{
  unitCampaignId: string;
  unitId?: string;
  children: (campaign: GqlUnitCampaignAdmin) => ReactNode;
}> = ({ unitCampaignId, unitId, children }) => {
  // The gate reads through the cache on purpose. Another component may already hold this
  // campaign, and a gate that will not speak until its own read lands spins over data the
  // app has — including a cached refusal, which is the answer this route should give at
  // once. What a report session must not do is leave that entry behind when it ends, which
  // the effect below is for (§7.5.6).
  const query = useQuery<GqlGetUnitCampaignQuery>(GET_UNIT_CAMPAIGN, { variables: { unitCampaignId } });
  const client = useApolloClient();
  // Cleanup, not policy: the campaign this gate settled on is part of the report's
  // scenario, and it is removed for exactly the arguments this gate read — this campaign,
  // not another screen's key — when the report's route goes away. Leaving a report leaves
  // no scenario metadata in the shared store, and the next reader pays one refetch.
  // Deferred on purpose: React's StrictMode tears an effect down and sets it up again right
  // after mount, and an eviction that fired in that throwaway cleanup would take away the
  // cached answer this gate reads through, and send a second request out on every report
  // route. The next setup cancels a pending eviction, so only a route that really went away
  // cleans the store.
  const pendingEviction = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => {
    if (pendingEviction.current !== undefined) clearTimeout(pendingEviction.current);
    return () => {
      pendingEviction.current = setTimeout(() => {
        client.cache.evict({ id: 'ROOT_QUERY', fieldName: 'unitCampaign', args: { unitCampaignId } });
        client.cache.gc();
      }, 0);
    };
  }, [client, unitCampaignId]);
  // `data: undefined` is a read that has not answered (or lost its answer to a failed
  // revalidation); `data.unitCampaign: null` is that read answering "no such campaign".
  const answered = query.data === undefined ? undefined : query.data.unitCampaign;
  // The campaign guard refuses as a GraphQL error (`NOT_FOUND` and friends), not as a null
  // field, so a refusal can arrive on either half of the answer — and both have to be kept.
  const refusedByGuard = query.error !== undefined && isGuardRefusal(query.error);
  const held = useHeldAnswer(answered, refusedByGuard, query.loading);
  const answer = answerOfTheMoment(answered, held, query.loading);
  const gate = gateOfAnswer(answer, refusedByGuard, query.loading, query.error, unitId);
  return (
    <GateView gate={gate} onRetry={() => void query.refetch()}>
      {children}
    </GateView>
  );
};

/**
 * The gate this answer puts on screen.
 *
 * The guard's refusal outranks every half of the result it arrives with, and a settled
 * `unitCampaign: null` is that same verdict in the other shape: neither leaves a campaign to
 * render, whatever a later read is loading or failing around it.
 */
function gateOfAnswer(
  answer: GqlUnitCampaignAdmin | null | undefined,
  refusedByGuard: boolean,
  loading: boolean,
  error: Error | undefined,
  unitId: string | undefined,
): Gate {
  const refusalStands = refusedByGuard || answer === null;
  return gateOf(refusalStands ? null : (answer ?? null), loading, error, refusalStands, unitId);
}

/**
 * The answer this gate speaks with.
 *
 * A read that has settled and answered speaks for itself — a campaign it names outranks any
 * refusal remembered from before it. While a read is open, the answer of record speaks: its
 * data is the cache copy under `cache-and-network`, and letting that copy speak is how a
 * withdrawn campaign walks back in. And on a mount whose cache is already warm, nothing is
 * held yet, so the cached answer the read started from is what this route knows — throwing
 * it away would show a spinner over data the app already has, and lose it to a first read
 * that fails on the wire.
 */
function answerOfTheMoment(
  answered: GqlUnitCampaignAdmin | null | undefined,
  held: HeldAnswer | null,
  loading: boolean,
): GqlUnitCampaignAdmin | null | undefined {
  if (!loading && answered !== undefined) return answered;
  if (held !== null) return held.campaign;
  return answered;
}

/**
 * The last answer this route's read gave: a campaign, or the refusal.
 *
 * Which route the answer belongs to is the mount's business — the gate is keyed by its
 * campaign, so the record cannot outlive the route that learned it.
 */
type HeldAnswer = { campaign: GqlUnitCampaignAdmin | null };

/**
 * The last answer this route's read gave, kept across the reads that follow it.
 *
 * Apollo does not keep the data for a revalidation that failed: the observable answers
 * `data: undefined` beside the error, so a screen reading only `query.data` loses the
 * campaign it rendered. That is the moment a background refresh (another component's
 * `refetchQueries`, a window regaining focus) silently drops a report the reader is
 * working in — their filters, their walk in flight, the figures they were reading — and
 * says "could not be loaded" instead. The gate keeps the answer it already had.
 */
function useHeldAnswer(
  answered: GqlUnitCampaignAdmin | null | undefined,
  refusedByGuard: boolean,
  loading: boolean,
): HeldAnswer | null {
  const [held, setHeld] = useState<HeldAnswer | null>(null);
  useEffect(() => {
    // The updater form, because `held` cannot be a dependency: a record written from a
    // settled answer would otherwise re-run this effect and write it again forever.
    setHeld((current) => nextHeldAnswer(answered, refusedByGuard, loading, current));
  }, [answered, refusedByGuard, loading]);
  return held;
}

/**
 * What the answer of record becomes after this result.
 *
 * The guard's refusal is the answer whichever half of the result carries it: with
 * `errorPolicy: 'all'` the cached campaign sits beside that error, and writing the campaign
 * into the record there is what lets the next wire failure restore a report the caller has
 * just been refused. A read still open carries the cache copy — which may not replace an
 * answer already held, but is worth recording when nothing is held yet, because it is what
 * this route already knows.
 */
function nextHeldAnswer(
  answered: GqlUnitCampaignAdmin | null | undefined,
  refusedByGuard: boolean,
  loading: boolean,
  current: HeldAnswer | null,
): HeldAnswer | null {
  if (refusedByGuard) return { campaign: null };
  if (answered === undefined) return current;
  if (loading && current !== null) return current;
  return { campaign: answered };
}
