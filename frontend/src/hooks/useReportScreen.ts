/**
 * The report screen's own state: walk, validate, assemble, and never show less
 * than a complete answer (checklist §7.4.1).
 *
 * The screens differ only in what they read and what they assemble, so the running
 * of a report — loading, progress, cancel, retry, the refusal over an incomplete or
 * two-version dataset — lives here once. A page hands in its reads and its
 * assembler and renders what comes back.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { ApolloClient } from '@apollo/client';
import { ReportLoadError, type ReportProgress } from '../lib/reportLoader';
import { walkReportReads, type ReportRead, type ReportWalkResult } from '../lib/reportScreen';
import { ReportValidationError } from '../lib/reportValidation';
import type { ReportScope } from '../lib/reportValidation';

/** Where the report behind a screen stands. */
export type ReportScreenPhase = 'loading' | 'ready' | 'failed' | 'incomplete' | 'cancelled';

export interface ReportScreenState<R> {
  phase: ReportScreenPhase;
  /** Which read is being walked, and how far that walk came. */
  progress?: ReportProgressState;
  /** What stopped the report, in the reader's words. */
  message?: string;
  /** The assembled report, present only when the walk and the validation both passed. */
  report?: R;
  /** The source records the figures were assembled from, at the version each answered. */
  versions?: Record<string, number>;
}

/** The walk's own progress, plus the read it is walking. */
export interface ReportProgressState {
  label: string;
  pages: number;
  rows: number;
  nextCursor: string | null;
}

const LOADING: ReportScreenState<never> = { phase: 'loading' };

export interface UseReportScreenInput<R> {
  client: ApolloClient;
  /** The scope every row must answer for; it is also what a stale read is checked against. */
  scope: ReportScope;
  /** The connections this report walks. Rebuild this when the filters change. */
  reads: readonly ReportRead[];
  /** Filter/scope identity: changing it re-walks. */
  walkKey: string;
  /**
   * Whether the screen can walk yet (default: yes).
   *
   * A report whose rows name products by id is not the report anyone wanted, so a
   * screen that reads display names first holds the walk until those reads settle.
   */
  enabled?: boolean;
  /**
   * Builds the report out of the walked rows, once every read passed.
   *
   * A report may read one more time here — the We Owe report reads each obligation's
   * fulfillment history after walking the obligations — and it is handed the walk's
   * signal so a cancel lands inside those reads too. An assembly that reads returns
   * a promise, which is awaited before the screen shows anything.
   */
  assemble: (walk: ReportWalkResult, generatedAt: string, signal: AbortSignal) => R | Promise<R>;
}

/**
 * Walk the reads on mount and whenever `walkKey` changes.
 *
 * A cancel is not a failure the reader has to be warned about twice: it returns the
 * screen to a neutral state with the same walk offered again. A validation refusal
 * is `incomplete`, which is the state the download controls are built to refuse.
 */
export function useReportScreen<R>(input: UseReportScreenInput<R>) {
  const [state, setState] = useState<ReportScreenState<R>>(LOADING as ReportScreenState<R>);
  // Whether a walk is actually owned right now, which is what says whether a Stop control
  // has anything to stop. `phase === 'loading'` does not: a screen that stopped a walk, or
  // whose gate went back into flight, shows `loading` over a walk nobody owns.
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

  // A page rebuilds its reads, its scope, and its assembler on every render, and a
  // walk must not restart because of a re-render. The question being walked is
  // `walkKey`; everything else is read from here when a walk actually runs.
  useEffect(() => {
    current.current = input;
  }, [input]);

  const run = useCallback(async () => {
    controller.current?.abort();
    const abort = new AbortController();
    controller.current = abort;
    setWalking(true);
    setState({ phase: 'loading' });
    const onProgress = (label: string, progress: ReportProgress) => progressState(setState, mounted, label, progress);
    const { client, reads, scope, assemble } = current.current;
    const next = await attempt(client, reads, scope, assemble, abort.signal, onProgress);
    // A walk this one replaced may end in `cancelled`; writing its answer over the
    // screen would be the old run speaking after being superseded, so only the walk
    // that still owns the controller may report.
    if (mounted.current && controller.current === abort) {
      setWalking(false);
      setState(next);
    }
  }, []);

  useEffect(() => {
    if (input.enabled === false) {
      // The screen no longer considers its question answerable (a gate is still
      // resolving display names, say). A walk already running would otherwise finish
      // over a dataset the page has decided is not ready to show, and the controls
      // would be showing "Stop loading" for a walk nobody owns.
      controller.current?.abort();
      controller.current = null;
      // And the screen's own account of it: the walk's progress and its Stop control both
      // belong to a walk nobody owns now, so both go — a button that cancels nothing is
      // worse than no button, because it says the screen is still working.
      setWalking(false);
      setState({ phase: 'loading' });
      return;
    }
    void run();
    // `walkKey` is the page's own identity for "the same question": a filter change
    // changes it and re-walks; a re-render does not.
  }, [input.enabled, input.walkKey, run]);

  const reload = useCallback(() => void run(), [run]);

  const cancel = useCallback(() => controller.current?.abort(), []);

  // `cancel` is offered only while a walk is owned, which is what lets the controls hide
  // "Stop loading" instead of showing an action that does nothing.
  return useMemo(() => ({ state, reload, cancel: walking ? cancel : undefined }), [state, reload, cancel, walking]);
}

/**
 * Walk every read, then assemble, and report where a stopped walk left the screen.
 *
 * Kept out of the hook so the hook's job — telling a screen where the walk stands —
 * stays readable. The signal reaches both halves: a cancel that lands between the
 * last page and an assembler's own follow-up reads stops the report before it shows
 * anything. Nothing here throws: a stopped walk is an answer with a reason.
 */
async function attempt<R>(
  client: ApolloClient,
  reads: readonly ReportRead[],
  scope: ReportScope,
  assemble: UseReportScreenInput<R>['assemble'],
  signal: AbortSignal,
  onProgress: (label: string, progress: ReportProgress) => void,
): Promise<ReportScreenState<R>> {
  try {
    const walk = await walkReportReads(client, reads, { scope, signal, onProgress });
    const report = await assemble(walk, new Date().toISOString(), signal);
    return { phase: 'ready', report, versions: walk.versions };
  } catch (error) {
    // A cancel can arrive in several shapes: the walk's own ReportLoadError, an
    // assembler's follow-up read rejecting with an abort, or a page's own "the report
    // was cancelled" Error. The signal is the one fact all of them share, and a cancel
    // is the neutral state the hook promises -- not a failure carrying "This operation
    // was aborted".
    if (signal.aborted) return { phase: 'cancelled', message: 'The report was cancelled.' };
    return { phase: phaseOf(error), message: messageOf(error) };
  }
}

/** Where a page of a walk leaves the screen. */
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

/** Which state a stopped walk left the screen in. */
function phaseOf(error: unknown): ReportScreenPhase {
  if (error instanceof ReportLoadError && error.failure === 'aborted') return 'cancelled';
  if (error instanceof ReportValidationError) return 'incomplete';
  return 'failed';
}

/** The sentence the screen shows for a stopped walk. */
function messageOf(error: unknown): string {
  if (error instanceof ReportValidationError && error.failure === 'version-mismatch') {
    return `${error.message} Reload the report to read it against the current records.`;
  }
  if (error instanceof Error) return error.message;
  return String(error);
}
