import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  artifactErrorMessage,
  artifactErrorRetryable,
  isOversizeError,
  writeReportArtifact,
  type ReportArtifactKind,
  type ReportArtifactSource,
} from '../lib/reportArtifacts';
import type { ReportHeader } from '../lib/reportModel';

export interface ReportArtifactState {
  phase: 'idle' | 'writing' | 'written' | 'failed';
  kind: ReportArtifactKind | null;
  message: string;
  fileName: string | null;
  retryable: boolean;
  oversize: boolean;
}

const IDLE: ReportArtifactState = {
  phase: 'idle',
  kind: null,
  message: '',
  fileName: null,
  retryable: true,
  oversize: false,
};

function writtenState(kind: ReportArtifactKind, label: string, fileName: string | null): ReportArtifactState {
  const message = fileName === null ? 'Sent to the browser print dialog.' : `${label} ready.`;
  return { phase: 'written', kind, message, fileName, retryable: true, oversize: false };
}

function failureState(kind: ReportArtifactKind, error: unknown): ReportArtifactState {
  return {
    phase: 'failed',
    kind,
    message: artifactErrorMessage(error),
    fileName: null,
    retryable: artifactErrorRetryable(error),
    oversize: isOversizeError(error),
  };
}

export interface UseReportArtifactsInput {
  header?: ReportHeader;
  source?: ReportArtifactSource;
}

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

export function useReportArtifacts(input: UseReportArtifactsInput) {
  const { header, source } = input;
  const [state, setState] = useState<ReportArtifactState>(IDLE);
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

  const reportId = `${header?.report ?? ''}:${header?.generatedAt ?? ''}`;
  useEffect(() => {
    controller.current?.abort();
    controller.current = null;
    setState(IDLE);
  }, [reportId]);

  const publish = useCallback((next: ReportArtifactState) => {
    if (mounted.current) setState(next);
  }, []);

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
      publishIfOwner(abort, () => ({ phase: 'writing', kind, message: '', fileName: null, retryable: true, oversize: false }));
      await writeAndPublish(kind, header, source, abort, publishIfOwner);
      if (controller.current === abort) controller.current = null;
    },
    [header, source, publishIfOwner],
  );

  const cancel = useCallback(() => {
    if (controller.current === null) return;
    controller.current.abort();
    controller.current = null;
    publish({ ...IDLE, phase: 'failed', message: 'The download was cancelled.', retryable: true });
  }, [publish]);

  return useMemo(() => ({ state, generate, cancel }), [state, generate, cancel]);
}
