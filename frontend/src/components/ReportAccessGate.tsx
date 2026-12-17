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
import { useQuery } from '@apollo/client/react';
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
}> = ({ unitCampaignId, unitId, children }) => {
  const query = useQuery<GqlGetUnitCampaignQuery>(GET_UNIT_CAMPAIGN, { variables: { unitCampaignId } });
  // `data: undefined` is a read that has not answered (or lost its answer to a failed
  // revalidation); `data.unitCampaign: null` is that read answering "no such campaign".
  const answered = query.data === undefined ? undefined : query.data.unitCampaign;
  // The campaign guard refuses as a GraphQL error (`NOT_FOUND` and friends), not as a null
  // field, so a refusal can arrive on either half of the answer — and both have to be kept.
  const refusedByGuard = query.error !== undefined && isGuardRefusal(query.error);
  const held = useHeldAnswer(answered, refusedByGuard, query.loading, unitCampaignId);
  // `undefined` and `null` are different answers, and `??` cannot tell them apart: a read
  // that has not answered may stand on what this gate already saw, but a read that answered
  // "no such campaign" may not — whatever later reads are loading or failing around it. The
  // held record keeps that answer, so a refusal outlives the revalidation that starts from
  // cache and the wire failure that follows it; and a read that settles with a campaign in
  // hand outranks any refusal remembered before it.
  const refusalStands = refusalStandsFor(answered, held, unitCampaignId, query.loading);
  const campaign = currentCampaignOf(answered, held, unitCampaignId, query.loading);
  const gate = gateOf(campaign, query.loading, query.error, refusalStands, unitId);
  return (
    <GateView gate={gate} onRetry={() => void query.refetch()}>
      {children}
    </GateView>
  );
};

/**
 * What the gate renders with: the settled read's own answer, or the answer this route
 * already learned when the read has none to give. A read still open answers nothing — its
 * data is the cache copy under `cache-and-network` — and a read that failed with nothing
 * beside it says nothing either.
 */
function currentCampaignOf(
  answered: GqlUnitCampaignAdmin | null | undefined,
  held: HeldAnswer | null,
  unitCampaignId: string,
  loading: boolean,
): GqlUnitCampaignAdmin | null {
  if (!loading && answered !== undefined) return answered;
  return heldCampaign(held, unitCampaignId);
}

/**
 * Whether a refusal is what this route is answering.
 *
 * A settled read that named a campaign answers that campaign: a refusal learned earlier is
 * history, not a verdict still in force. Anything else — a read still open, one that failed
 * and lost its data — stands on the answer of record, which is how a refusal outlives both
 * the revalidation that starts from cache and the wire failure that follows it.
 */
function refusalStandsFor(
  answered: GqlUnitCampaignAdmin | null | undefined,
  held: HeldAnswer | null,
  unitCampaignId: string,
  loading: boolean,
): boolean {
  if (!loading && answered !== undefined) return answered === null;
  return heldRefusal(held, unitCampaignId);
}

/** The campaign the held answer named, and only for the route that answer belongs to. */
function heldCampaign(held: HeldAnswer | null, unitCampaignId: string): GqlUnitCampaignAdmin | null {
  return held !== null && held.routeId === unitCampaignId ? held.campaign : null;
}

/** True when the held answer for this route was a refusal rather than a campaign. */
function heldRefusal(held: HeldAnswer | null, unitCampaignId: string): boolean {
  return held !== null && held.routeId === unitCampaignId && held.campaign === null;
}

/**
 * The last answer this route's read gave: a campaign, or the refusal.
 *
 * A campaign answers under its own id; a refusal — which carries no campaign to name —
 * answers under the route it was asked for. That is what keeps an answer arriving during a
 * route transition from being stamped onto the route that follows it.
 */
type HeldAnswer = { routeId: string; campaign: GqlUnitCampaignAdmin | null };

/**
 * The last answer this route's read gave, kept across the reads that follow it.
 *
 * Apollo does not keep the data for a revalidation that failed: the observable answers
 * `data: undefined` beside the error, so a screen reading only `query.data` loses the
 * campaign it rendered. That is the moment a background refresh (another component's
 * `refetchQueries`, a window regaining focus) silently drops a report the reader is
 * working in — their filters, their walk in flight, the figures they were reading — and
 * says "could not be loaded" instead. The gate keeps the answer it already had; the
 * campaign's own id, not the route parameter, says which route it belongs to, so a
 * transition to a different campaign never carries the previous one's scope.
 */
function useHeldAnswer(
  answered: GqlUnitCampaignAdmin | null | undefined,
  refusedByGuard: boolean,
  loading: boolean,
  unitCampaignId: string,
): HeldAnswer | null {
  const [held, setHeld] = useState<HeldAnswer | null>(null);
  const route = useRef(unitCampaignId);
  useEffect(() => {
    // On the render that changed the route, the result on screen still belongs to the
    // variables before it — its error names the campaign the reader has just left. Nothing
    // produced by that render is an answer for the route that follows.
    if (route.current !== unitCampaignId) {
      route.current = unitCampaignId;
      return;
    }
    // The guard's refusal is the answer whichever half of the result carries it. With
    // `errorPolicy: 'all'` the cached campaign sits beside that error, and writing the
    // campaign into the record there is what lets the next wire failure restore a report
    // the caller has just been refused.
    const next = nextHeldAnswer(answered, refusedByGuard, loading, unitCampaignId);
    if (next !== null) setHeld(next);
  }, [answered, refusedByGuard, loading, unitCampaignId]);
  return held;
}

/**
 * What the answer of record becomes after this result, or `null` when it changes nothing.
 *
 * The guard's refusal is the answer whichever half of the result carries it. With
 * `errorPolicy: 'all'` the cached campaign sits beside that error, and writing the campaign
 * into the record there is what lets the next wire failure restore a report the caller has
 * just been refused. A read still open answers nothing either: its data is the cache copy,
 * and a cached campaign would overwrite the refusal this route already learned while the
 * network confirms it.
 */
function nextHeldAnswer(
  answered: GqlUnitCampaignAdmin | null | undefined,
  refusedByGuard: boolean,
  loading: boolean,
  unitCampaignId: string,
): HeldAnswer | null {
  if (refusedByGuard) return { routeId: unitCampaignId, campaign: null };
  if (loading || answered === undefined) return null;
  return { routeId: answered === null ? unitCampaignId : answered.unitCampaignId, campaign: answered };
}
