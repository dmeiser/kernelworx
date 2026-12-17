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

import React, { type ReactNode } from 'react';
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
function failureMessageOf(error: Error | undefined): string {
  if (error === undefined) return TRANSPORT_FAILURE;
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
function isGuardRefusal(error: Error | undefined): boolean {
  const code = error === undefined ? undefined : getErrorCode(error);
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
  unitId?: string,
): Gate {
  if (isWaiting(loading, campaign)) return { kind: 'waiting' };
  if (error !== undefined) return failureGateOf(error);
  if (campaign === null) return { kind: 'refused' };
  return namesAnotherUnit(campaign, unitId) ? { kind: 'mismatch' } : { kind: 'ready', campaign };
}

/**
 * True while the read has not answered and nothing is held: this app's default
 * `cache-and-network` reports `loading` during a background revalidation of data the
 * gate already has, and unmounting the report then would drop the reader's filters and
 * any walk in flight.
 */
function isWaiting(loading: boolean, campaign: GqlUnitCampaignAdmin | null): boolean {
  return loading && campaign === null;
}

/** A failed read: the guard's refusal, or a failure worth asking about again. */
function failureGateOf(error: Error): Gate {
  return isGuardRefusal(error) ? { kind: 'refused' } : { kind: 'failed', message: failureMessageOf(error) };
}

/** True when the URL's Unit and the campaign's own Unit are not the same place. */
function namesAnotherUnit(campaign: GqlUnitCampaignAdmin, unitId: string | undefined): boolean {
  return unitId !== undefined && campaign.unitId !== unitId;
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
  const gate = gateOf(query.data?.unitCampaign ?? null, query.loading, query.error, unitId);
  return (
    <GateView gate={gate} onRetry={() => void query.refetch()}>
      {children}
    </GateView>
  );
};
