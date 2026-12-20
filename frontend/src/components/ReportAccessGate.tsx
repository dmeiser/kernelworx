import React, { useEffect, useRef, useState, type ReactNode } from 'react';
import { useApolloClient, useQuery } from '@apollo/client/react';
import { Button, Stack } from '@mui/material';
import { GET_UNIT_CAMPAIGN } from '../lib/graphql';
import { getErrorCode, getErrorMessage, isApolloLikeError } from '../lib/api-utils';
import { ErrorAlert } from './ErrorAlert';
import { LoadingState } from './LoadingState';
import type { GqlGetUnitCampaignQuery, GqlUnitCampaignAdmin } from '../types/graphql-generated';

const REFUSAL = 'This campaign is not yours, or it no longer exists.';

const SCOPE_MISMATCH = 'This campaign is not part of that Unit, so there is nothing to report on for that pair.';

const REFUSAL_CODES: readonly string[] = ['NOT_FOUND', 'FORBIDDEN', 'UNAUTHORIZED'];

const TRANSPORT_FAILURE = 'This campaign could not be loaded, so there is nothing to report on yet.';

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

type Gate =
  | { kind: 'waiting' }
  | { kind: 'refused' }
  | { kind: 'failed'; message: string }
  | { kind: 'mismatch' }
  | { kind: 'ready'; campaign: GqlUnitCampaignAdmin };

function isGuardRefusal(error: Error): boolean {
  const code = getErrorCode(error);
  return code !== undefined && REFUSAL_CODES.includes(code.trim().toUpperCase());
}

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

function isWaiting(loading: boolean, campaign: GqlUnitCampaignAdmin | null, refusalStands: boolean): boolean {
  return loading && campaign === null && !refusalStands;
}

function failureGateOf(
  error: Error,
  campaign: GqlUnitCampaignAdmin | null,
  refusalStands: boolean,
  unitId: string | undefined,
): Gate {
  if (isGuardRefusal(error) || refusalStands) return { kind: 'refused' };
  if (campaign === null) return { kind: 'failed', message: failureMessageOf(error) };
  return namesAnotherUnit(campaign, unitId) ? { kind: 'mismatch' } : { kind: 'ready', campaign };
}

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
  unitId?: string;
  children: (campaign: GqlUnitCampaignAdmin) => ReactNode;
}> = (props) => <RouteGate key={props.unitCampaignId} {...props} />;

const RouteGate: React.FC<{
  unitCampaignId: string;
  unitId?: string;
  children: (campaign: GqlUnitCampaignAdmin) => ReactNode;
}> = ({ unitCampaignId, unitId, children }) => {
  const query = useQuery<GqlGetUnitCampaignQuery>(GET_UNIT_CAMPAIGN, { variables: { unitCampaignId } });
  const client = useApolloClient();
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
  const answered = query.data === undefined ? undefined : query.data.unitCampaign;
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

function answerOfTheMoment(
  answered: GqlUnitCampaignAdmin | null | undefined,
  held: HeldAnswer | null,
  loading: boolean,
): GqlUnitCampaignAdmin | null | undefined {
  if (!loading && answered !== undefined) return answered;
  if (held !== null) return held.campaign;
  return answered;
}

type HeldAnswer = { campaign: GqlUnitCampaignAdmin | null };

function useHeldAnswer(
  answered: GqlUnitCampaignAdmin | null | undefined,
  refusedByGuard: boolean,
  loading: boolean,
): HeldAnswer | null {
  const [held, setHeld] = useState<HeldAnswer | null>(null);
  useEffect(() => {
    setHeld((current) => nextHeldAnswer(answered, refusedByGuard, loading, current));
  }, [answered, refusedByGuard, loading]);
  return held;
}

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
