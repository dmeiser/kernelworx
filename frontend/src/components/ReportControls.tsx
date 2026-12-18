/**
 * The shared download / print / calendar controls of every report screen
 * (checklist §7.4.3, BROWSER_REPORTING_ARCHITECTURE §5 and §7).
 *
 * Two rules drive the whole component, and both are about the moment a report is
 * *almost* ready:
 *
 * - **Nothing is offered over an incomplete dataset.** A CSV written from nine of
 *   eleven pages is a wrong number in a file the reader will email onward, so the
 *   controls stay disabled until the loader finished every page and the validator
 *   accepted it — and the reason is stated beside them, not left as a mystery.
 * - **The reader can always get out.** A walk that is still fetching can be
 *   stopped; a file that is still building can be cancelled; a page that failed
 *   says which page failed and offers the same walk again.
 *
 * Progress, errors and the name last written land in one live region, so a screen
 * reader hears the state change instead of hunting for it, and the controls are
 * laid out for a phone held in one hand: one column at phone width, every button a
 * finger-sized target, all of it reachable with the keyboard alone.
 */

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
import type { ReportHeader } from '../lib/reportModel';
import { useReportArtifacts, type ReportArtifactState } from '../hooks/useReportArtifacts';

/** Where the dataset behind the report stands, as the screen's loader reports it. */
export interface ReportLoadState {
  /**
   * `loading` while pages are still arriving, `ready` once every page arrived and
   * the dataset validated and assembled, `failed` when the walk stopped, and
   * `incomplete` when it finished but the validator refused it.
   */
  phase: 'loading' | 'ready' | 'failed' | 'incomplete' | 'cancelled';
  /** How far the walk came, while it is walking. */
  progress?: ReportProgress | null;
  /** What went wrong, in the reader's words. */
  message?: string;
}

const ICONS: Readonly<Record<ReportArtifactKind, typeof DownloadIcon>> = {
  csv: DownloadIcon,
  xlsx: TableChartIcon,
  print: PrintIcon,
  ics: EventIcon,
};

/** What a phase that is not ready says about itself, when the loader said nothing. */
const WAITING_DEFAULTS: Readonly<Record<ReportLoadState['phase'], string>> = {
  loading: 'Loading the report data…',
  failed: 'The report data could not be loaded.',
  incomplete: 'The data did not check out, so there is nothing to download yet.',
  cancelled: 'The report was cancelled.',
  ready: 'Data checked. Choose a format.',
};

/** How far a walk that is still fetching has come. */
function walkMessage(progress: ReportProgress | null | undefined): string {
  if (progress === null || progress === undefined) return WAITING_DEFAULTS.loading;
  return `Reading page ${String(progress.pages)} — ${String(progress.rows)} rows so far.`;
}

/** The sentence beside a dataset that is not ready, which is also the reason. */
function waitingMessage(load: ReportLoadState): string {
  if (load.phase === 'loading') return walkMessage(load.progress);
  return load.message ?? WAITING_DEFAULTS[load.phase];
}

/**
 * What a control is called, in its accessible name and tooltip.
 *
 * The name carries the local file name the click will produce, so the reader knows
 * what they are about to get before asking for it; a control whose name this screen
 * cannot yet speak of is a plain label, and it is disabled rather than inviting the
 * click — a nameless attachment is what nobody opens twice.
 */
function controlName(kind: ReportArtifactKind, header?: ReportHeader, source?: ReportArtifactSource): string {
  const label = artifactLabel(kind);
  const fileName = header !== undefined && source !== undefined ? artifactFileName(kind, header, source) : undefined;
  return fileName === undefined ? `${label} this report` : `Download ${label} as ${fileName}`;
}

/** One format control. */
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

/** How loudly a dataset that is not ready speaks. */
function severityOf(phase: ReportLoadState['phase']): 'info' | 'error' | 'warning' {
  if (phase === 'loading') return 'info';
  return phase === 'cancelled' ? 'warning' : 'error';
}

/**
 * The role the waiting sentence carries.
 *
 * The box around every one of these sentences is already the screen's live region, so a
 * progress line that also announces itself as an `alert` interrupts the reader twice and
 * at the loudest setting — on every page that arrived. Only a report that is not coming is
 * worth an assertive announcement: a read that failed, and a walk that finished only for the
 * validator to refuse it, both leave nothing to download and need the reader to do something.
 * Loading and the reader's own Stop stay decoration inside the polite region.
 */
function waitingRole(phase: ReportLoadState['phase']): 'alert' | 'none' {
  return phase === 'failed' || phase === 'incomplete' ? 'alert' : 'none';
}

/** The sentence beside a dataset that is not ready. */
const WaitingStatus: React.FC<{ load: ReportLoadState }> = ({ load }) => (
  <Alert severity={severityOf(load.phase)} role={waitingRole(load.phase)} data-testid="report-waiting">
    <Typography variant="body2">{waitingMessage(load)}</Typography>
  </Alert>
);

/** One renderer per generation phase, so the live region cannot miss one of them. */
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
  // `role="none"`: this sentence is inside the screen's live region, which already
  // announces the change — an Alert announcing itself as well is the nested-live-region
  // double announcement this component exists to avoid. A failed write keeps the dataset
  // ready and the same control enabled, so one polite announcement carries it.
  failed: (state) => (
    <Alert severity="error" role="none" data-testid="report-error">
      <Typography variant="body2">{state.message}</Typography>
      <Typography variant="body2">
        {state.retryable ? 'Try the same control again.' : 'Narrow the selection, then try again.'}
      </Typography>
    </Alert>
  ),
};

/** The one live sentence: where the walk is, what it produced, or what failed. */
const ReportStatusLine: React.FC<{ load: ReportLoadState; state: ReportArtifactState }> = ({ load, state }) =>
  load.phase === 'ready' ? <>{GENERATION_STATUS[state.phase](state)}</> : <WaitingStatus load={load} />;

/** A secondary action beside the format controls. */
interface ControlAction {
  testId: string;
  label: string;
  onClick: () => void;
}

/** Whether a report exists to write a file from at all. */
function reportAssembled(load: ReportLoadState, header?: ReportHeader, source?: ReportArtifactSource): boolean {
  return load.phase === 'ready' && header !== undefined && source !== undefined;
}

/** Stop a walk that is still fetching, when the screen can stop one. */
function walkStopAction(load: ReportLoadState, onCancel?: () => void): ControlAction[] {
  if (load.phase !== 'loading' || onCancel === undefined) return [];
  return [{ testId: 'report-cancel-load', label: 'Stop loading', onClick: onCancel }];
}

/** Offer the same walk again after a page failed or the validator refused it. */
function walkRetryAction(load: ReportLoadState, onRetry?: () => void): ControlAction[] {
  const refused = load.phase !== 'loading' && load.phase !== 'ready';
  if (!refused || onRetry === undefined) return [];
  return [{ testId: 'report-retry', label: 'Load the report again', onClick: onRetry }];
}

export interface ReportControlsProps {
  /** What the dataset behind the report can support right now. */
  load: ReportLoadState;
  /** The assembled report's own header; absent until one exists. */
  header?: ReportHeader;
  /** What this screen can build for each control. */
  source?: ReportArtifactSource;
  /** Which controls this screen offers, in display order. */
  offered?: readonly ReportArtifactKind[];
  /** Ask the loader to walk the same scope again. */
  onRetry?: () => void;
  /** Stop a walk that is still fetching. */
  onCancel?: () => void;
}

/**
 * The controls themselves.
 *
 * `onRetry` and `onCancel` belong to the screen's loader — this component reports
 * progress and asks, it does not own the walk. A generation the reader started here
 * is stopped by the Cancel that appears while a file is being written.
 */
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
