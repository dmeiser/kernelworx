import React from 'react';
import { Alert, Box, Button, CircularProgress, Stack, Typography } from '@mui/material';
import DownloadIcon from '@mui/icons-material/Download';
import EventIcon from '@mui/icons-material/Event';
import PrintIcon from '@mui/icons-material/Print';
import TableChartIcon from '@mui/icons-material/TableChart';
import {
  artifactAvailable,
  artifactFileName,
  artifactLabel,
  REPORT_ARTIFACT_ORDER,
  type ReportArtifactKind,
  type ReportArtifactSource,
} from '../lib/reportArtifacts';
import type { ReportProgress } from '../lib/reportLoader';
import { REPORT_NARROWING_GUIDANCE } from '../lib/reportModel';
import type { ReportHeader } from '../lib/reportModel';
import { useReportArtifacts, type ReportArtifactState } from '../hooks/useReportArtifacts';

export interface ReportLoadState {
  phase: 'loading' | 'ready' | 'failed' | 'incomplete' | 'cancelled';
  progress?: ReportProgress | null;
  message?: string;
}

const ICONS: Readonly<Record<ReportArtifactKind, typeof DownloadIcon>> = {
  csv: DownloadIcon,
  xlsx: TableChartIcon,
  print: PrintIcon,
  ics: EventIcon,
};

const WAITING_DEFAULTS: Readonly<Record<ReportLoadState['phase'], string>> = {
  loading: 'Loading the report data…',
  failed: 'The report data could not be loaded.',
  incomplete: 'The data did not check out, so there is nothing to download yet.',
  cancelled: 'The report was cancelled.',
  ready: 'Data checked. Choose a format.',
};

function walkMessage(progress: ReportProgress | null | undefined): string {
  if (progress === null || progress === undefined) return WAITING_DEFAULTS.loading;
  return `Reading page ${String(progress.pages)} — ${String(progress.rows)} rows so far.`;
}

function waitingMessage(load: ReportLoadState): string {
  if (load.phase === 'loading') return walkMessage(load.progress);
  return load.message ?? WAITING_DEFAULTS[load.phase];
}

function controlName(kind: ReportArtifactKind, header?: ReportHeader, source?: ReportArtifactSource): string {
  const label = artifactLabel(kind);
  const fileName = header !== undefined && source !== undefined ? artifactFileName(kind, header, source) : undefined;
  return fileName === undefined ? `${label} this report` : `Download ${label} as ${fileName}`;
}

const ArtifactButton: React.FC<{
  kind: ReportArtifactKind;
  header?: ReportHeader;
  source?: ReportArtifactSource;
  enabled: boolean;
  busy: boolean;
  onGenerate: (kind: ReportArtifactKind) => void;
}> = ({ kind, header, source, enabled, busy, onGenerate }) => {
  const named = controlName(kind, header, source);
  const Icon = ICONS[kind];
  return (
    <Button
      variant="outlined"
      startIcon={busy ? <CircularProgress size={16} /> : <Icon />}
      onClick={() => onGenerate(kind)}
      disabled={!enabled || !artifactAvailable(kind, source)}
      aria-label={named}
      title={named}
      data-testid={`report-${kind}`}
      sx={{ minHeight: 44, justifyContent: 'flex-start' }}
    >
      {artifactLabel(kind)}
    </Button>
  );
};

function severityOf(phase: ReportLoadState['phase']): 'info' | 'error' | 'warning' {
  if (phase === 'loading') return 'info';
  return phase === 'cancelled' ? 'warning' : 'error';
}

function waitingRole(phase: ReportLoadState['phase']): 'alert' | 'none' {
  return phase === 'failed' || phase === 'incomplete' ? 'alert' : 'none';
}

const WaitingStatus: React.FC<{ load: ReportLoadState }> = ({ load }) => (
  <Alert severity={severityOf(load.phase)} role={waitingRole(load.phase)} data-testid="report-waiting">
    <Typography variant="body2">{waitingMessage(load)}</Typography>
  </Alert>
);

const GENERATION_STATUS: Readonly<
  Record<ReportArtifactState['phase'], (state: ReportArtifactState) => React.ReactNode>
> = {
  idle: () => (
    <Typography variant="body2" data-testid="report-ready">
      {WAITING_DEFAULTS.ready}
    </Typography>
  ),
  writing: (state) => (
    <Typography variant="body2" data-testid="report-writing">
      Writing {artifactLabel(state.kind ?? 'csv')}…
    </Typography>
  ),
  written: (state) => (
    <Typography variant="body2" data-testid="report-written">
      {state.message}
    </Typography>
  ),
  failed: (state) => {
    const showSuffix = !state.oversize && !state.message.includes(REPORT_NARROWING_GUIDANCE);
    return (
      <Alert severity="error" role="none" data-testid="report-error">
        <Typography variant="body2">{state.message}</Typography>
        {showSuffix && (
          <Typography variant="body2">
            {state.retryable ? 'Try the same control again.' : REPORT_NARROWING_GUIDANCE}
          </Typography>
        )}
      </Alert>
    );
  },
};

const ReportStatusLine: React.FC<{ load: ReportLoadState; state: ReportArtifactState }> = ({ load, state }) =>
  load.phase === 'ready' ? <>{GENERATION_STATUS[state.phase](state)}</> : <WaitingStatus load={load} />;

interface ControlAction {
  testId: string;
  label: string;
  onClick: () => void;
}

function reportAssembled(load: ReportLoadState, header?: ReportHeader, source?: ReportArtifactSource): boolean {
  return load.phase === 'ready' && header !== undefined && source !== undefined;
}

function walkStopAction(load: ReportLoadState, onCancel?: () => void): ControlAction[] {
  if (load.phase !== 'loading' || onCancel === undefined) return [];
  return [{ testId: 'report-cancel-load', label: 'Stop loading', onClick: onCancel }];
}

function walkRetryAction(load: ReportLoadState, onRetry?: () => void): ControlAction[] {
  const refused = load.phase !== 'loading' && load.phase !== 'ready';
  if (!refused || onRetry === undefined) return [];
  return [{ testId: 'report-retry', label: 'Load the report again', onClick: onRetry }];
}

export interface ReportControlsProps {
  load: ReportLoadState;
  header?: ReportHeader;
  source?: ReportArtifactSource;
  offered?: readonly ReportArtifactKind[];
  onRetry?: () => void;
  onCancel?: () => void;
}

export const ReportControls: React.FC<ReportControlsProps> = ({
  load,
  header,
  source,
  offered = REPORT_ARTIFACT_ORDER,
  onRetry,
  onCancel,
}) => {
  const artifacts = useReportArtifacts({ header, source });
  const { state } = artifacts;
  const ready = reportAssembled(load, header, source);
  const writing = state.phase === 'writing';
  const actions = [
    ...walkStopAction(load, onCancel),
    ...walkRetryAction(load, onRetry),
    ...(writing ? [{ testId: 'report-cancel', label: 'Cancel download', onClick: artifacts.cancel }] : []),
  ];

  return (
    <Stack spacing={1.5} data-testid="report-controls">
      <Box
        role="status"
        aria-live="polite"
        aria-atomic="true"
        data-testid="report-status"
        aria-busy={load.phase === 'loading' || writing}
      >
        <ReportStatusLine load={load} state={state} />
      </Box>

      <Box
        sx={{ display: 'grid', gap: 1, gridTemplateColumns: { xs: '1fr', sm: 'repeat(auto-fit, minmax(11rem, 1fr))' } }}
        data-testid="report-control-buttons"
      >
        {offered.map((kind) => (
          <ArtifactButton
            key={kind}
            kind={kind}
            header={header}
            source={source}
            enabled={ready && !writing}
            busy={writing && state.kind === kind}
            onGenerate={(kindOfClick) => void artifacts.generate(kindOfClick)}
          />
        ))}
      </Box>

      <Stack direction="row" spacing={1} data-testid="report-control-actions">
        {actions.map((action) => (
          <Button key={action.testId} onClick={action.onClick} data-testid={action.testId} sx={{ minHeight: 44 }}>
            {action.label}
          </Button>
        ))}
      </Stack>
    </Stack>
  );
};
