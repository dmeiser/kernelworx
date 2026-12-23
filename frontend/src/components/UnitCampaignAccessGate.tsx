import React, { useEffect, useState, type ReactNode } from 'react';
import { useApolloClient, useQuery } from '@apollo/client/react';
import { Button, Stack } from '@mui/material';
import { GET_UNIT_CAMPAIGN } from '../lib/graphql';
import { getErrorCode, getErrorMessage, isApolloLikeError } from '../lib/api-utils';
import { ErrorAlert } from './ErrorAlert';
import { LoadingState } from './LoadingState';
import type { GqlGetUnitCampaignQuery, GqlUnitCampaignAdmin } from '../types/graphql-generated';

export interface UnitCampaignAccessGateCopy {
  scopeMismatch: string;
  transportFailure: string;
  failureTestId: string;
  retryTestId: string;
}

const REFUSAL = 'This campaign is not yours, or it no longer exists.';

const REFUSAL_CODES: readonly string[] = ['NOT_FOUND', 'FORBIDDEN', 'UNAUTHORIZED'];

const DEFAULT_COPY: UnitCampaignAccessGateCopy = {
  scopeMismatch: 'This campaign is not part of that Unit.',
  transportFailure: 'This campaign could not be loaded.',
  failureTestId: 'unit-campaign-gate-failure',
  retryTestId: 'unit-campaign-gate-retry',
};

function failureMessageOf(error: Error, transportFailure: string): string {
  return isApolloLikeError(error) ? getErrorMessage(error, transportFailure) : transportFailure;
}

const LoadFailure: React.FC<{
  message: string;
  failureTestId: string;
  retryTestId: string;
  onRetry: () => void;
}> = ({ message, failureTestId, retryTestId, onRetry }) => (
  <Stack spacing={1.5} data-testid={failureTestId}>
    <ErrorAlert message={message} />
    <Button onClick={onRetry} data-testid={retryTestId} sx={{ minHeight: 44, alignSelf: 'flex-start' }}>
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
  unitId: string | undefined,
  transportFailure: string,
): Gate {
  if (isWaiting(loading, campaign, refusalStands)) return { kind: 'waiting' };
  if (error !== undefined) return failureGateOf(error, campaign, refusalStands, unitId, transportFailure);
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
  transportFailure: string,
): Gate {
  if (isGuardRefusal(error) || refusalStands) return { kind: 'refused' };
  if (campaign === null) return { kind: 'failed', message: failureMessageOf(error, transportFailure) };
  return namesAnotherUnit(campaign, unitId) ? { kind: 'mismatch' } : { kind: 'ready', campaign };
}

function namesAnotherUnit(campaign: GqlUnitCampaignAdmin, unitId: string | undefined): boolean {
  return unitId !== undefined && unitId !== '' && campaign.unitId !== unitId;
}

export const UnitCampaignGateView: React.FC<{
  gate: Gate;
  copy: UnitCampaignAccessGateCopy;
  onRetry: () => void;
  children: (campaign: GqlUnitCampaignAdmin) => ReactNode;
}> = ({ gate, copy, onRetry, children }) => {
  switch (gate.kind) {
    case 'waiting':
      return <LoadingState />;
    case 'refused':
      return <ErrorAlert message={REFUSAL} />;
    case 'failed':
      return (
        <LoadFailure
          message={gate.message}
          failureTestId={copy.failureTestId}
          retryTestId={copy.retryTestId}
          onRetry={onRetry}
        />
      );
    case 'mismatch':
      return <ErrorAlert message={copy.scopeMismatch} />;
    default:
      return <>{children(gate.campaign)}</>;
  }
};

export interface UnitCampaignAccessResult {
  gate: Gate;
  copy: UnitCampaignAccessGateCopy;
  retry: () => void;
}

/* eslint-disable react-refresh/only-export-components -- Hook shared by pages collapsing mount waterfalls */
export function useUnitCampaignAccess(
  unitCampaignId: string,
  unitId?: string,
  copy: UnitCampaignAccessGateCopy = DEFAULT_COPY,
): UnitCampaignAccessResult {
  const query = useQuery<GqlGetUnitCampaignQuery>(GET_UNIT_CAMPAIGN, { variables: { unitCampaignId } });
  const client = useApolloClient();
  useCampaignCacheEviction(client, unitCampaignId);
  const answered = query.data === undefined ? undefined : query.data.unitCampaign;
  const refusedByGuard = query.error !== undefined && isGuardRefusal(query.error);
  const held = useHeldAnswer(unitCampaignId, answered, refusedByGuard, query.loading);
  const answer = answerOfTheMoment(answered, held, query.loading);
  const gate = gateOfAnswer(answer, refusedByGuard, query.loading, query.error, unitId, copy.transportFailure);
  return { gate, copy, retry: () => void query.refetch() };
}
/* eslint-enable react-refresh/only-export-components */

interface EvictionEntry {
  refs: number;
  timer: ReturnType<typeof setTimeout> | undefined;
}

const evictionRegistry = new WeakMap<object, Map<string, EvictionEntry>>();

function evictionEntryFor(client: object, unitCampaignId: string): EvictionEntry {
  let byCampaign = evictionRegistry.get(client);
  if (byCampaign === undefined) {
    byCampaign = new Map();
    evictionRegistry.set(client, byCampaign);
  }
  let entry = byCampaign.get(unitCampaignId);
  if (entry === undefined) {
    entry = { refs: 0, timer: undefined };
    byCampaign.set(unitCampaignId, entry);
  }
  return entry;
}

function cancelEvictionTimer(entry: EvictionEntry): void {
  if (entry.timer !== undefined) {
    clearTimeout(entry.timer);
    entry.timer = undefined;
  }
}

function scheduleEviction(
  client: ReturnType<typeof useApolloClient>,
  unitCampaignId: string,
  entry: EvictionEntry,
): void {
  cancelEvictionTimer(entry);
  entry.timer = setTimeout(() => {
    entry.timer = undefined;
    if (entry.refs > 0) return;
    evictionRegistry.get(client)?.delete(unitCampaignId);
    client.cache.evict({ id: 'ROOT_QUERY', fieldName: 'unitCampaign', args: { unitCampaignId } });
    client.cache.gc();
  }, 0);
}

function useCampaignCacheEviction(client: ReturnType<typeof useApolloClient>, unitCampaignId: string): void {
  useEffect(() => {
    const entry = evictionEntryFor(client, unitCampaignId);
    entry.refs += 1;
    cancelEvictionTimer(entry);
    return () => {
      entry.refs = Math.max(0, entry.refs - 1);
      if (entry.refs === 0) scheduleEviction(client, unitCampaignId, entry);
    };
  }, [client, unitCampaignId]);
}

export const UnitCampaignAccessGate: React.FC<{
  unitCampaignId: string;
  unitId?: string;
  copy?: UnitCampaignAccessGateCopy;
  children: (campaign: GqlUnitCampaignAdmin) => ReactNode;
}> = (props) => <RouteGate key={props.unitCampaignId} {...props} copy={props.copy ?? DEFAULT_COPY} />;

const RouteGate: React.FC<{
  unitCampaignId: string;
  unitId?: string;
  copy: UnitCampaignAccessGateCopy;
  children: (campaign: GqlUnitCampaignAdmin) => ReactNode;
}> = ({ unitCampaignId, unitId, copy, children }) => {
  const { gate, retry } = useUnitCampaignAccess(unitCampaignId, unitId, copy);
  return (
    <UnitCampaignGateView gate={gate} copy={copy} onRetry={retry}>
      {children}
    </UnitCampaignGateView>
  );
};

function gateOfAnswer(
  answer: GqlUnitCampaignAdmin | null | undefined,
  refusedByGuard: boolean,
  loading: boolean,
  error: Error | undefined,
  unitId: string | undefined,
  transportFailure: string,
): Gate {
  const refusalStands = refusedByGuard || answer === null;
  return gateOf(refusalStands ? null : (answer ?? null), loading, error, refusalStands, unitId, transportFailure);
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

type HeldAnswer = { unitCampaignId: string; campaign: GqlUnitCampaignAdmin | null };

function scopedHeld(current: HeldAnswer | null, unitCampaignId: string): HeldAnswer | null {
  return current !== null && current.unitCampaignId === unitCampaignId ? current : null;
}

function useHeldAnswer(
  unitCampaignId: string,
  answered: GqlUnitCampaignAdmin | null | undefined,
  refusedByGuard: boolean,
  loading: boolean,
): HeldAnswer | null {
  const [held, setHeld] = useState<HeldAnswer | null>(null);
  useEffect(() => {
    setHeld((current) => nextHeldAnswer(unitCampaignId, answered, refusedByGuard, loading, current));
  }, [unitCampaignId, answered, refusedByGuard, loading]);
  return scopedHeld(held, unitCampaignId);
}

function nextHeldAnswer(
  unitCampaignId: string,
  answered: GqlUnitCampaignAdmin | null | undefined,
  refusedByGuard: boolean,
  loading: boolean,
  current: HeldAnswer | null,
): HeldAnswer | null {
  const scoped = scopedHeld(current, unitCampaignId);
  if (refusedByGuard) return { unitCampaignId, campaign: null };
  if (answered === undefined) return scoped;
  if (loading && scoped !== null) return scoped;
  return { unitCampaignId, campaign: answered };
}
