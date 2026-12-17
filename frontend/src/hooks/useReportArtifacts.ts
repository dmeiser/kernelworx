/**
 * The generation state behind every reporting control (checklist §7.4.3).
 *
 * A screen says what its report is; this says what happened when the reader asked
 * for a file. It exists so the controls on six reporting screens cannot each invent
 * their own idea of "writing", "written" and "failed", and so an in-flight
 * generation is stopped when the screen goes away: a reader who navigated out of a
 * report should not find a spreadsheet in their downloads a second later, and a
 * state update into an unmounted tree is how that race stays invisible.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  artifactErrorMessage,
  artifactErrorRetryable,
  writeReportArtifact,
  type ReportArtifactKind,
  type ReportArtifactSource,
} from '../lib/reportArtifacts';
import type { ReportHeader } from '../lib/reportModel';

/** What the controls currently say about the last generation. */
export interface ReportArtifactState {
  /** `idle` until asked; `written`/`failed` describe the last request. */
  phase: 'idle' | 'writing' | 'written' | 'failed';
  /** Which control is speaking, so a spinner sits on the button that earned it. */
  kind: ReportArtifactKind | null;
  /** The reader-facing sentence in the status region. Empty while `idle`. */
  message: string;
  /** The local name the file went out under, when one was written. */
  fileName: string | null;
  /** False when the same click would fail the same way and the reader must narrow instead. */
  retryable: boolean;
}

const IDLE: ReportArtifactState = { phase: 'idle', kind: null, message: '', fileName: null, retryable: true };

/** What a completed generation says, file name included when there is one. */
function writtenState(kind: ReportArtifactKind, label: string, fileName: string | null): ReportArtifactState {
  const message = fileName === null ? 'Sent to the browser print dialog.' : `${label} ready.`;
  return { phase: 'written', kind, message, fileName, retryable: true };
}

/** What a failed one says, and whether the same click could ever work. */
function failureState(kind: ReportArtifactKind, error: unknown): ReportArtifactState {
  return {
    phase: 'failed',
    kind,
    message: artifactErrorMessage(error),
    fileName: null,
    retryable: artifactErrorRetryable(error),
  };
}

export interface UseReportArtifactsInput {
  /** The report's own claim about scope and generation instant; absent until one assembles. */
  header?: ReportHeader;
  /** What this screen can build, per control. */
  source?: ReportArtifactSource;
}

/**
 * One generation: write, then report what happened — only if the run still owns the
 * controller, which is what stops a cancelled or superseded generation from speaking
 * over the state the reader is acting on.
 */
async function writeAndPublish(
  kind: ReportArtifactKind,
  header: ReportHeader,
  source: ReportArtifactSource,
  abort: AbortController,
  publishIfOwner: (abort: AbortController, next: () => ReportArtifactState) => void,
): Promise<void> {
  try {
    const receipt = await writeReportArtifact({ kind, header, source, signal: abort.signal });
    publishIfOwner(abort, () => writtenState(kind, receipt.label, receipt.fileName));
  } catch (error) {
    publishIfOwner(abort, () => failureState(kind, error));
  }
}

/**
 * Write an artifact on request, and report what happened.
 *
 * One generation runs at a time: a second click while a workbook is building would
 * queue a second copy of the same dataset, so the controls are held disabled for the
 * duration and a request that arrives mid-run is ignored. `cancel` stops the run in
 * flight, and unmounting the screen stops it too.
 */
export function useReportArtifacts(input: UseReportArtifactsInput) {
  const { header, source } = input;
  const [state, setState] = useState<ReportArtifactState>(IDLE);
  /** The generation in flight, so the screen leaving can stop it. */
  const controller = useRef<AbortController | null>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      controller.current?.abort();
      controller.current = null;
    };
  }, []);

  // A new report is a new answer, so the sentence about the last one goes with it --
  // and a file still being built from the previous dataset is stopped with it, rather
  // than arriving under the name of a report the reader is no longer looking at.
  const reportId = `${header?.report ?? ''}:${header?.generatedAt ?? ''}`;
  useEffect(() => {
    controller.current?.abort();
    controller.current = null;
    setState(IDLE);
  }, [reportId]);

  /** A state change a navigation may have made pointless. */
  const publish = useCallback((next: ReportArtifactState) => {
    if (mounted.current) setState(next);
  }, []);

  /**
   * A state change only the generation in flight may make.
   *
   * A cancelled or superseded run reporting here would overwrite the state the reader
   * is acting on — the message under a button they are about to press again.
   */
  const publishIfOwner = useCallback(
    (abort: AbortController, next: () => ReportArtifactState) => {
      if (controller.current === abort) publish(next());
    },
    [publish],
  );

  const generate = useCallback(
    async (kind: ReportArtifactKind): Promise<void> => {
      if (header === undefined || source === undefined) return;
      if (controller.current !== null) return;
      const abort = new AbortController();
      controller.current = abort;
      publishIfOwner(abort, () => ({ phase: 'writing', kind, message: '', fileName: null, retryable: true }));
      await writeAndPublish(kind, header, source, abort, publishIfOwner);
      // Released only by the run that still owns it; a cancelled generation released
      // the controller when the reader pressed Stop, and this must not touch the new one.
      if (controller.current === abort) controller.current = null;
    },
    [header, source, publishIfOwner],
  );

  /**
   * Stop the generation in flight before its file exists.
   *
   * The controller is released here, not when the aborted run settles: the xlsx build
   * and the print dialog do not observe the signal until after their awaits, so a lock
   * held until then leaves the controls enabled (this published a state) while every
   * click is silently dropped by the single-flight guard.
   */
  const cancel = useCallback(() => {
    if (controller.current === null) return;
    controller.current.abort();
    controller.current = null;
    // Retryable: the control is enabled again and the same click is exactly what the
    // reader usually wants next. The advice beside a non-retryable failure ("narrow the
    // selection") is for a failure the same click cannot fix, which a cancel is not.
    publish({ ...IDLE, phase: 'failed', message: 'The download was cancelled.', retryable: true });
  }, [publish]);

  return useMemo(() => ({ state, generate, cancel }), [state, generate, cancel]);
}
