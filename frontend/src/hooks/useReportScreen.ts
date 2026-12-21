import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { ApolloClient } from '@apollo/client';
import { ReportLoadError, type ReportProgress } from '../lib/reportLoader';
import { walkReportReads, type ReportRead, type ReportWalkResult } from '../lib/reportScreen';
import { ReportValidationError } from '../lib/reportValidation';
import type { ReportScope } from '../lib/reportValidation';

export type ReportScreenPhase = 'loading' | 'ready' | 'failed' | 'incomplete' | 'cancelled';

export interface ReportScreenState<R> {
  phase: ReportScreenPhase;
  progress?: ReportProgressState;
  message?: string;
  report?: R;
  versions?: Record<string, number>;
}

export interface ReportProgressState {
  label: string;
  pages: number;
  rows: number;
  nextCursor: string | null;
}

const LOADING: ReportScreenState<never> = { phase: 'loading' };

export interface UseReportScreenInput<R> {
  client: ApolloClient;
  scope: ReportScope;
  reads: readonly ReportRead[];
  walkKey: string;
  enabled?: boolean;
  verifyConsistency?: boolean;
  assemble: (walk: ReportWalkResult, generatedAt: string, signal: AbortSignal) => R | Promise<R>;
}

export function useReportScreen<R>(input: UseReportScreenInput<R>) {
  const [state, setState] = useState<ReportScreenState<R>>(LOADING as ReportScreenState<R>);
  const [walking, setWalking] = useState(false);
  const controller = useRef<AbortController | null>(null);
  const mounted = useRef(true);
  const current = useRef(input);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      controller.current?.abort();
      controller.current = null;
    };
  }, []);

  useEffect(() => {
    current.current = input;
  }, [input]);

  const run = useCallback(async () => {
    if (!mounted.current) return;
    controller.current?.abort();
    const abort = new AbortController();
    controller.current = abort;
    setWalking(true);
    setState({ phase: 'loading' });
    const onProgress = (label: string, progress: ReportProgress) => progressState(setState, mounted, label, progress);
    const { client, reads, scope, assemble, verifyConsistency } = current.current;
    const next = await attempt(client, reads, scope, assemble, abort.signal, onProgress, verifyConsistency);
    if (mounted.current && controller.current === abort) {
      setWalking(false);
      setState(next);
    }
  }, []);

  useEffect(() => {
    if (input.enabled === false) {
      controller.current?.abort();
      controller.current = null;
      setWalking(false);
      setState({ phase: 'loading' });
      return;
    }
    void run();
  }, [input.enabled, input.walkKey, input.verifyConsistency, run]);

  const reload = useCallback(() => void run(), [run]);

  const cancel = useCallback(() => controller.current?.abort(), []);

  return useMemo(() => ({ state, reload, cancel: walking ? cancel : undefined }), [state, reload, cancel, walking]);
}

async function attempt<R>(
  client: ApolloClient,
  reads: readonly ReportRead[],
  scope: ReportScope,
  assemble: UseReportScreenInput<R>['assemble'],
  signal: AbortSignal,
  onProgress: (label: string, progress: ReportProgress) => void,
  verifyConsistency?: boolean,
): Promise<ReportScreenState<R>> {
  try {
    const walk = await walkReportReads(client, reads, { scope, signal, onProgress, verifyConsistency });
    const report = await assemble(walk, new Date().toISOString(), signal);
    return { phase: 'ready', report, versions: walk.versions };
  } catch (error) {
    if (signal.aborted) return { phase: 'cancelled', message: 'The report was cancelled.' };
    return { phase: phaseOf(error), message: messageOf(error) };
  }
}

function progressState<R>(
  setState: (state: ReportScreenState<R>) => void,
  mounted: { current: boolean },
  label: string,
  progress: ReportProgress,
): void {
  if (mounted.current)
    setState({
      phase: 'loading',
      progress: { label, pages: progress.pages, rows: progress.rows, nextCursor: progress.nextCursor },
    });
}

function phaseOf(error: unknown): ReportScreenPhase {
  if (error instanceof ReportLoadError && error.failure === 'aborted') return 'cancelled';
  if (error instanceof ReportValidationError) return 'incomplete';
  return 'failed';
}

function messageOf(error: unknown): string {
  if (error instanceof ReportValidationError && error.failure === 'version-mismatch') {
    return `${error.message} Reload the report to read it against the current records.`;
  }
  if (error instanceof Error) return error.message;
  return String(error);
}
