/**
 * EventFinalizationSection - the unit admin's finalization workspace for one
 * Show & Sell event (Show & Sell, slice 5).
 *
 * Renders the finalization summary tiles (whole-event pool, split method,
 * confirmed minutes, calculated expected cash, open we-owe count) and branches
 * on the event's effective status:
 *
 * - SCHEDULED / ACTIVE / CANCELLED: a status info alert explains finalization
 *   is not open yet (or the event was cancelled).
 * - ENDED / REOPENED: the blocking-reasons alert (when the preview refuses
 *   finalization), the return reconciliation table (expected vs. actual per
 *   product with a live variance and a variance-reason input that appears - and
 *   is required - whenever the variance is non-zero), the cash reconciliation
 *   form (a signed manual cash adjustment with a required reason, the counted
 *   cash, and a required discrepancy explanation whenever the cash does not
 *   match), and the Scout split preview with rounding-assignment inputs that
 *   mirror the backend's integer-cent floor split through
 *   computeLocalSplitPreview. "Save Rounding Draft" persists the draft
 *   assignments; "Finalize Show & Sell" is deliberately NOT disabled for
 *   unassigned cents - clicking it validates returns, variance reasons, the
 *   cash adjustment reason, the discrepancy explanation, and rounding
 *   completeness, then submits FINALIZE_SHOW_AND_SELL, stores the settlement
 *   warnings it returns, and calls onChanged().
 * - FINALIZED: the approved ShowAndSellFinalization snapshot (version number,
 *   status chip, approval metadata, pool, cash reconciliation breakdown,
 *   return lines, approved Scout credits, and AUTOMATIC_ALLOCATION_REDUCTION
 *   warnings) plus a "Reopen Show & Sell" button that opens a dialog requiring
 *   a "Reopen Reason" before submitting REOPEN_SHOW_AND_SELL.
 *
 * Whenever the dataset carries finalization history, the Finalization History
 * section renders every version (version number, status chip, approval /
 * suspension metadata, cash summary, return lines, and per-Scout credit rows)
 * so versions can be compared side by side.
 *
 * All money handling stays in integer cents: signed dollar inputs parse through
 * parseSignedDollarsToCents (sign split off, absolute value delegated to the
 * regex-based parseDollarsToCents - never a float), and every mutation carries
 * expectedVersion plus a fresh createIdempotencyKey(). Validation and mutation
 * errors surface in one dismissible error alert.
 */

import React, { useState } from 'react';
import { useMutation } from '@apollo/client/react';
import {
  Alert,
  Button,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from '@mui/material';

import {
  FINALIZE_SHOW_AND_SELL,
  REOPEN_SHOW_AND_SELL,
  UPDATE_SHOW_AND_SELL_ROUNDING_DRAFT,
} from '../../lib/showAndSellGraphql';
import { createIdempotencyKey } from '../../lib/idempotency';
import { computeLocalSplitPreview } from '../../lib/printSheets';
import type { LocalSplitPreview } from '../../lib/printSheets';
import { centsToDollarInput, formatCents, parseDollarsToCents } from '../../lib/money';
import type {
  GqlFinalizeShowAndSellInput,
  GqlFinalizeShowAndSellMutation,
  GqlFinalizationStatus,
  GqlReopenShowAndSellMutation,
  GqlShowAndSellDatasetQuery,
  GqlShowAndSellStatus,
  GqlSplitMethod,
  GqlUpdateShowAndSellRoundingDraftMutation,
} from '../../types';

/** One row of the unit admin's dataset for a single Show & Sell event. */
type DatasetRow = GqlShowAndSellDatasetQuery['showAndSellDataset'];
/** The event itself, including its saved rounding draft. */
type EventRow = DatasetRow['event'];
/** The dry-run finalization preview. */
type PreviewRow = DatasetRow['finalizationPreview'];
/** One scout credit line (preview or finalization - the same shape). */
type CreditRow = PreviewRow['scoutPreviews'][number];
/** One expected return line from the preview. */
type ExpectedReturnRow = PreviewRow['expectedReturns'][number];
/** One finalization record (snapshot or history entry). */
type FinalizationRow = DatasetRow['finalizations'][number];
/** One return line recorded on a finalization. */
type RecordedReturnLine = FinalizationRow['returnLines'][number];
/** One cash summary recorded on a finalization. */
type CashSummaryRow = FinalizationRow['cash'];
/** One allocation warning raised while settling. */
type WarningRow = FinalizationRow['warnings'][number];
/** One resolved row of the local split preview. */
type PreviewSplitRow = LocalSplitPreview['rows'][number];

/** The split methods' display labels, mirroring the schedule UI. */
const SPLIT_METHOD_LABELS: Record<GqlSplitMethod, string> = {
  EQUAL: 'Equal Split',
  TIME_WORKED: 'Split by Actual Time Worked',
};

/** The cash form's rejection messages (named so validation and tests share them). */
const ADJUSTMENT_AMOUNT_MESSAGE = 'Manual Cash Adjustment ($) must be a valid dollar amount.';
const ADJUSTMENT_REASON_MESSAGE = 'Adjustment Reason is required when the cash adjustment is not zero.';
const CASH_AMOUNT_MESSAGE = 'Actual Cash Counted ($) must be a valid dollar amount.';
const DISCREPANCY_EXPLANATION_MESSAGE =
  'Discrepancy Explanation is required when the cash discrepancy is not zero.';

/**
 * Parse a dollar string with an optional leading sign into integer cents.
 *
 * `+10`, `10.00`, `-5.25`, and `$-1.50`-style inputs parse cleanly with zero
 * floats: the sign is split off with a regex, the absolute value is delegated
 * to parseDollarsToCents, and the sign is re-applied to the integer result.
 *
 * @param raw - Dollar amount as typed (sign optional, currency symbol allowed)
 * @returns Integer cents, or null when the input is not a valid amount
 */
function parseSignedDollarsToCents(raw: string): number | null {
  const trimmed = raw.trim();
  const signed = /^([+-])(.*)$/.exec(trimmed);
  if (signed === null) {
    return parseDollarsToCents(trimmed);
  }
  const absolute = parseDollarsToCents(signed[2]);
  if (absolute === null) {
    return null;
  }
  return signed[1] === '-' ? -absolute : absolute;
}

/** Parses a draft as a non-negative whole number; null when it is not one. */
const parseWholeNumber = (raw: string): number | null => {
  const trimmed = raw.trim();
  return /^\d+$/.test(trimmed) ? Number(trimmed) : null;
};

/** True when the trimmed text is empty. */
const isBlank = (text: string): boolean => text.trim() === '';

/** Trims text; null when empty (the API treats blank as absent). */
const toNullableText = (value: string): string | null => {
  const trimmed = value.trim();
  return trimmed === '' ? null : trimmed;
};

/** A scout's display name, falling back to the profile id. */
const scoutLabel = (scout: { sellerName?: string | null; profileId: string }): string =>
  scout.sellerName ?? scout.profileId;

/** A split method's display label. */
const splitMethodLabel = (method: GqlSplitMethod): string => SPLIT_METHOD_LABELS[method];

/** The status notice message for an event that cannot be finalized yet. */
const statusNoticeMessage = (status: GqlShowAndSellStatus): string | null => {
  if (status === 'SCHEDULED' || status === 'ACTIVE') {
    return 'Finalization opens once the Show & Sell ends.';
  }
  if (status === 'CANCELLED') {
    return 'This Show & Sell was cancelled and cannot be finalized.';
  }
  return null;
};

/** The rounding-assignment status line, or null when no rounding is needed. */
const roundingStatusMessage = (unassignedCents: number, remainingCents: number): string | null => {
  if (remainingCents > 0) {
    return `${remainingCents} unassigned cent(s) remaining`;
  }
  if (remainingCents < 0) {
    return 'Rounding assignments exceed unassigned cents';
  }
  if (unassignedCents > 0) {
    return 'All rounding cents assigned';
  }
  return null;
};

/** The finalize-blocking message for incomplete rounding; null when complete. */
const roundingBlockMessage = (remainingCents: number): string | null => {
  if (remainingCents === 0) {
    return null;
  }
  if (remainingCents > 0) {
    return `${remainingCents} unassigned cent(s) remain; assign all rounding cents before finalizing`;
  }
  return `Rounding assignments exceed unassigned cents by ${-remainingCents} cent(s).`;
};

/** The rejection message when a non-zero value lacks its required reason. */
const requireReasonMessage = (value: number, reason: string, message: string): string | null => {
  if (value !== 0 && isBlank(reason)) {
    return message;
  }
  return null;
};

/** One product's return reconciliation row: the drafts plus the preview's expectation. */
interface ReturnRow {
  productId: string;
  productName: string;
  expectedQty: number;
  actualDraft: string;
  reasonDraft: string;
}

/** Builds the return rows from the preview's expected returns and the drafts. */
const buildReturnRows = (
  expected: ExpectedReturnRow[],
  actualDrafts: Record<string, string>,
  reasonDrafts: Record<string, string>,
): ReturnRow[] =>
  expected.map((row) => ({
    productId: row.productId,
    productName: row.productName,
    expectedQty: row.expectedReturnQty,
    actualDraft: actualDrafts[row.productId] ?? String(row.expectedReturnQty),
    reasonDraft: reasonDrafts[row.productId] ?? '',
  }));

/** The actual return quantity from a row's draft; invalid drafts count as 0. */
const returnActualQty = (row: ReturnRow): number => parseWholeNumber(row.actualDraft) ?? 0;

/** A row's variance: the actual quantity minus the expected. */
const returnVariance = (row: ReturnRow): number => returnActualQty(row) - row.expectedQty;

/** One return row's rejection message, or null when the row validates. */
const validateReturnRow = (row: ReturnRow): string | null => {
  if (parseWholeNumber(row.actualDraft) === null) {
    return `Actual Return for ${row.productName} must be a whole number.`;
  }
  return requireReasonMessage(
    returnVariance(row),
    row.reasonDraft,
    `Variance Reason for ${row.productName} is required when the actual quantity differs from expected.`,
  );
};

/** The first return row's rejection message, or null when every row validates. */
const validateReturnRows = (rows: ReturnRow[]): string | null => {
  for (const row of rows) {
    const message = validateReturnRow(row);
    if (message !== null) {
      return message;
    }
  }
  return null;
};

/** The cash reconciliation form's draft values. */
interface CashForm {
  adjustment: string;
  adjustmentReason: string;
  actualCash: string;
  explanation: string;
}

/** The cash form's initial drafts, seeded from the preview's calculated cash. */
const initialCashForm = (calculatedCents: number): CashForm => ({
  adjustment: '0.00',
  adjustmentReason: '',
  actualCash: centsToDollarInput(calculatedCents),
  explanation: '',
});

/** The cash form's parsed drafts for display and submission (invalid drafts count as 0). */
const cashDrafts = (cash: CashForm): { adjustmentCents: number; countedCashCents: number } => ({
  adjustmentCents: parseSignedDollarsToCents(cash.adjustment) ?? 0,
  countedCashCents: parseDollarsToCents(cash.actualCash) ?? 0,
});

/** The cash form's rejection message, or null when the form validates. */
const validateCashForm = (cash: CashForm, calculatedCents: number): string | null => {
  const adjustmentCents = parseSignedDollarsToCents(cash.adjustment);
  if (adjustmentCents === null) {
    return ADJUSTMENT_AMOUNT_MESSAGE;
  }
  const actualCashCents = parseDollarsToCents(cash.actualCash);
  if (actualCashCents === null) {
    return CASH_AMOUNT_MESSAGE;
  }
  const discrepancy = actualCashCents - (calculatedCents + adjustmentCents);
  return (
    requireReasonMessage(adjustmentCents, cash.adjustmentReason, ADJUSTMENT_REASON_MESSAGE) ??
    requireReasonMessage(discrepancy, cash.explanation, DISCREPANCY_EXPLANATION_MESSAGE)
  );
};

/** Builds the per-profile rounding-cents map from the draft inputs. */
const buildRoundingMap = (scouts: CreditRow[], drafts: Record<string, string>): Record<string, number> => {
  const map: Record<string, number> = {};
  for (const scout of scouts) {
    const parsed = parseWholeNumber(drafts[scout.profileId] ?? '');
    if (parsed !== null) {
      map[scout.profileId] = parsed;
    }
  }
  return map;
};

/** Hydrates the rounding draft inputs from the event's saved rounding draft. */
const buildRoundingDrafts = (draft: EventRow['roundingDraft']): Record<string, string> => {
  const drafts: Record<string, string> = {};
  for (const assignment of draft) {
    drafts[assignment.profileId] = String(assignment.cents);
  }
  return drafts;
};

/** Resolves the approved finalization snapshot using dataset fallback order. */
const resolveApprovedFinalization = (
  dataset: DatasetRow,
  event: EventRow,
): FinalizationRow | null =>
  dataset.selectedFinalization ??
  dataset.finalizations.find((f) => f.finalizationId === event.approvedFinalizationId) ??
  dataset.finalizations.find((f) => f.status === 'APPROVED') ??
  null;

/** Rejects non-empty rounding inputs that are not non-negative whole numbers. */
const validateRoundingDrafts = (
  scouts: CreditRow[],
  roundingDrafts: Record<string, string>,
): string | null => {
  for (const scout of scouts) {
    const raw = (roundingDrafts[scout.profileId] ?? '').trim();
    if (raw !== '' && parseWholeNumber(raw) === null) {
      return `Rounding Cents for ${scoutLabel(scout)} must be a non-negative whole number.`;
    }
  }
  return null;
};

/** Builds rounding assignments, returning [] when no cents need rounding. */
const buildRoundingAssignments = (
  scouts: CreditRow[],
  roundingDrafts: Record<string, string>,
  unassignedCents: number,
): Array<{ profileId: string; cents: number }> => {
  if (unassignedCents === 0) {
    return [];
  }
  return scouts.map((scout) => ({
    profileId: scout.profileId,
    cents: parseWholeNumber(roundingDrafts[scout.profileId] ?? '') ?? 0,
  }));
};

/** Everything the finalize click validates and submits. */
interface FinalizeContext {
  rows: ReturnRow[];
  cash: CashForm;
  calculatedCents: number;
  adjustmentCents: number;
  countedCashCents: number;
  scouts: CreditRow[];
  roundingDrafts: Record<string, string>;
  unassignedCents: number;
  remainingCents: number;
}

/** The finalize draft's first rejection message, or null when the draft is complete. */
const validateFinalizeDraft = (context: FinalizeContext): string | null =>
  validateReturnRows(context.rows) ??
  validateCashForm(context.cash, context.calculatedCents) ??
  validateRoundingDrafts(context.scouts, context.roundingDrafts) ??
  roundingBlockMessage(context.remainingCents);

/** The finalize mutation input built from the validated draft. */
const buildFinalizeInput = (context: FinalizeContext, event: EventRow): GqlFinalizeShowAndSellInput => ({
  showAndSellId: event.showAndSellId,
  expectedVersion: event.version,
  idempotencyKey: createIdempotencyKey(),
  returns: context.rows.map((row) => ({
    productId: row.productId,
    actualReturnQty: returnActualQty(row),
    reason: toNullableText(row.reasonDraft),
  })),
  actualCashCents: context.countedCashCents,
  manualCashAdjustmentCents: context.adjustmentCents,
  manualCashAdjustmentReason: toNullableText(context.cash.adjustmentReason),
  cashDiscrepancyExplanation: toNullableText(context.cash.explanation),
  roundingAssignments: buildRoundingAssignments(context.scouts, context.roundingDrafts, context.unassignedCents),
});

/** The parenthetical annotation for optional reason text; empty when absent. */
const reasonNote = (reason: string | null | undefined): string => {
  const trimmed = (reason ?? '').trim();
  return trimmed === '' ? '' : ` (${trimmed})`;
};

/** The chip color for a finalization status. */
const statusChipColor = (status: GqlFinalizationStatus): 'success' | 'warning' | 'default' => {
  if (status === 'APPROVED') {
    return 'success';
  }
  if (status === 'SUSPENDED') {
    return 'warning';
  }
  return 'default';
};

interface DismissibleErrorProps {
  message: string | null;
  onDismiss: () => void;
}

/** The dismissible error alert shared by validation and mutation failures. */
const DismissibleError: React.FC<DismissibleErrorProps> = ({ message, onDismiss }) =>
  message === null ? null : (
    <Alert severity="error" onClose={onDismiss}>
      {message}
    </Alert>
  );

interface StatusNoticeProps {
  status: GqlShowAndSellStatus;
}

/** The info alert for an event that cannot be finalized yet; nothing otherwise. */
const StatusNotice: React.FC<StatusNoticeProps> = ({ status }) => {
  const message = statusNoticeMessage(status);
  return message === null ? null : <Alert severity="info">{message}</Alert>;
};

interface SummaryTileProps {
  label: string;
  value: string;
}

/** One summary tile: a caption label above its value. */
const SummaryTile: React.FC<SummaryTileProps> = ({ label, value }) => (
  <Stack spacing={0} sx={{ px: 1, py: 0.5, borderRight: 1, borderColor: 'divider' }}>
    <Typography variant="caption" color="text.secondary">
      {label}
    </Typography>
    <Typography variant="subtitle2" sx={{ fontWeight: 600 }}>
      {value}
    </Typography>
  </Stack>
);

interface SummaryTilesProps {
  preview: PreviewRow;
}

/** The finalization summary tiles: pool, split method, minutes, cash, and we-owe. */
const SummaryTiles: React.FC<SummaryTilesProps> = ({ preview }) => (
  <Stack direction="row" spacing={1} sx={{ flexWrap: 'wrap', border: 1, borderColor: 'divider' }}>
    <SummaryTile label="Whole-Event Pool" value={formatCents(preview.wholePoolCents)} />
    <SummaryTile label="Split Method" value={splitMethodLabel(preview.splitMethod)} />
    <SummaryTile label="Confirmed Minutes" value={String(preview.totalConfirmedMinutes)} />
    <SummaryTile label="Calculated Expected Cash" value={formatCents(preview.calculatedExpectedCashCents)} />
    <SummaryTile label="Open We Owe" value={String(preview.openWeOweCount)} />
  </Stack>
);

interface BlockingReasonsAlertProps {
  reasons: string[];
}

/** The blocking-reasons alert shown while the preview refuses finalization. */
const BlockingReasonsAlert: React.FC<BlockingReasonsAlertProps> = ({ reasons }) => {
  if (reasons.length === 0) {
    return null;
  }
  return (
    <Alert severity="info">
      <Stack spacing={1}>
        <Typography variant="body2" sx={{ fontWeight: 600 }}>
          Blocking reasons
        </Typography>
        {reasons.map((reason, index) => (
          <Typography key={index} variant="body2">
            {reason}
          </Typography>
        ))}
      </Stack>
    </Alert>
  );
};

interface ReturnReconciliationRowProps {
  row: ReturnRow;
  onActualChange: (productId: string, value: string) => void;
  onReasonChange: (productId: string, value: string) => void;
}

/** One product's return row: expectation, actual input, live variance, and reason input. */
const ReturnReconciliationRow: React.FC<ReturnReconciliationRowProps> = ({
  row,
  onActualChange,
  onReasonChange,
}) => {
  const variance = returnVariance(row);
  return (
    <TableRow>
      <TableCell>{row.productName}</TableCell>
      <TableCell>{row.expectedQty}</TableCell>
      <TableCell>
        <TextField
          label={`Actual Return for ${row.productName}`}
          type="number"
          value={row.actualDraft}
          onChange={(event) => onActualChange(row.productId, event.target.value)}
          size="small"
        />
      </TableCell>
      <TableCell>{variance}</TableCell>
      <TableCell>
        {variance !== 0 ? (
          <TextField
            label={`Variance Reason for ${row.productName}`}
            value={row.reasonDraft}
            onChange={(event) => onReasonChange(row.productId, event.target.value)}
            size="small"
          />
        ) : null}
      </TableCell>
    </TableRow>
  );
};

interface ReturnReconciliationTableProps {
  rows: ReturnRow[];
  onActualChange: (productId: string, value: string) => void;
  onReasonChange: (productId: string, value: string) => void;
}

/** The return reconciliation table: one row per expected return. */
const ReturnReconciliationTable: React.FC<ReturnReconciliationTableProps> = ({
  rows,
  onActualChange,
  onReasonChange,
}) => (
  <TableContainer>
    <Table size="small" aria-label="Return reconciliation">
      <TableHead>
        <TableRow>
          <TableCell>Product</TableCell>
          <TableCell>Expected Return</TableCell>
          <TableCell>Actual Return</TableCell>
          <TableCell>Variance</TableCell>
          <TableCell>Variance Reason</TableCell>
        </TableRow>
      </TableHead>
      <TableBody>
        {rows.map((row) => (
          <ReturnReconciliationRow
            key={row.productId}
            row={row}
            onActualChange={onActualChange}
            onReasonChange={onReasonChange}
          />
        ))}
      </TableBody>
    </Table>
  </TableContainer>
);

interface CashReconciliationFormProps {
  cash: CashForm;
  calculatedCents: number;
  adjustmentCents: number;
  countedCashCents: number;
  onFieldChange: (field: keyof CashForm, value: string) => void;
}

/** The cash reconciliation form: signed adjustment, counted cash, and their reasons. */
const CashReconciliationForm: React.FC<CashReconciliationFormProps> = ({
  cash,
  calculatedCents,
  adjustmentCents,
  countedCashCents,
  onFieldChange,
}) => {
  const adjustedExpectedCents = calculatedCents + adjustmentCents;
  const discrepancyCents = countedCashCents - adjustedExpectedCents;
  return (
    <Stack spacing={2}>
      <Typography variant="subtitle2">Cash Reconciliation</Typography>
      <Typography variant="body2">{`Calculated Expected Cash: ${formatCents(calculatedCents)}`}</Typography>
      <TextField
        label="Manual Cash Adjustment ($)"
        value={cash.adjustment}
        onChange={(event) => onFieldChange('adjustment', event.target.value)}
        size="small"
        inputProps={{ inputMode: 'decimal' }}
      />
      <TextField
        label="Adjustment Reason"
        value={cash.adjustmentReason}
        onChange={(event) => onFieldChange('adjustmentReason', event.target.value)}
        size="small"
      />
      <Typography variant="body2">{`Adjusted Expected Cash: ${formatCents(adjustedExpectedCents)}`}</Typography>
      <TextField
        label="Actual Cash Counted ($)"
        value={cash.actualCash}
        onChange={(event) => onFieldChange('actualCash', event.target.value)}
        size="small"
        inputProps={{ inputMode: 'decimal' }}
      />
      <Typography variant="body2">{`Cash Discrepancy: ${formatCents(discrepancyCents)}`}</Typography>
      <TextField
        label="Discrepancy Explanation"
        value={cash.explanation}
        onChange={(event) => onFieldChange('explanation', event.target.value)}
        size="small"
      />
    </Stack>
  );
};

interface ScoutSplitRowProps {
  row: PreviewSplitRow;
  draft: string;
  showInput: boolean;
  onRoundingChange: (profileId: string, value: string) => void;
}

/** One scout's split row: name, minutes, base share, rounding input, and total credit. */
const ScoutSplitRow: React.FC<ScoutSplitRowProps> = ({ row, draft, showInput, onRoundingChange }) => (
  <TableRow>
    <TableCell>{scoutLabel(row)}</TableCell>
    <TableCell>{row.actualMinutes}</TableCell>
    <TableCell>{formatCents(row.baseShareCents)}</TableCell>
    <TableCell>
      {showInput ? (
        <TextField
          label={`Rounding Cents for ${scoutLabel(row)}`}
          type="number"
          value={draft}
          onChange={(event) => onRoundingChange(row.profileId, event.target.value)}
          size="small"
        />
      ) : null}
    </TableCell>
    <TableCell>{formatCents(row.totalCreditCents)}</TableCell>
  </TableRow>
);

interface SplitPreviewTableProps {
  rows: PreviewSplitRow[];
  roundingDrafts: Record<string, string>;
  showInputs: boolean;
  statusMessage: string | null;
  onRoundingChange: (profileId: string, value: string) => void;
}

/** The Scout split preview table with rounding inputs and the assignment status line. */
const SplitPreviewTable: React.FC<SplitPreviewTableProps> = ({
  rows,
  roundingDrafts,
  showInputs,
  statusMessage,
  onRoundingChange,
}) => (
  <Stack spacing={1}>
    <TableContainer>
      <Table size="small" aria-label="Scout split preview and rounding assignment">
        <TableHead>
          <TableRow>
            <TableCell>Scout</TableCell>
            <TableCell>Actual Minutes</TableCell>
            <TableCell>Base Share</TableCell>
            <TableCell>Rounding Cents</TableCell>
            <TableCell>Total Credit</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {rows.map((row) => (
            <ScoutSplitRow
              key={row.profileId}
              row={row}
              draft={roundingDrafts[row.profileId] ?? ''}
              showInput={showInputs}
              onRoundingChange={onRoundingChange}
            />
          ))}
        </TableBody>
      </Table>
    </TableContainer>
    {statusMessage === null ? null : <Typography variant="body2">{statusMessage}</Typography>}
  </Stack>
);

interface FinalizationWarningsAlertProps {
  warnings: WarningRow[];
}

/** The settlement warnings alert (e.g. AUTOMATIC_ALLOCATION_REDUCTION); nothing when empty. */
const FinalizationWarningsAlert: React.FC<FinalizationWarningsAlertProps> = ({ warnings }) => {
  if (warnings.length === 0) {
    return null;
  }
  return (
    <Alert severity="warning">
      <Stack spacing={1}>
        <Typography variant="body2" sx={{ fontWeight: 600 }}>
          Finalization warnings
        </Typography>
        {warnings.map((warning, index) => (
          <Typography key={index} variant="body2">
            {`${warning.code}: ${warning.message}`}
          </Typography>
        ))}
      </Stack>
    </Alert>
  );
};

interface CashSummaryProps {
  cash: CashSummaryRow;
}

/** The recorded cash breakdown: calculated, adjustment, adjusted, counted, and discrepancy. */
const CashSummary: React.FC<CashSummaryProps> = ({ cash }) => (
  <Stack spacing={1}>
    <Typography variant="body2">{`Calculated Expected Cash: ${formatCents(cash.calculatedExpectedCashCents)}`}</Typography>
    <Typography variant="body2">{`Manual Adjustment: ${formatCents(cash.manualAdjustmentCents)}${reasonNote(cash.manualAdjustmentReason)}`}</Typography>
    <Typography variant="body2">{`Adjusted Expected Cash: ${formatCents(cash.adjustedExpectedCashCents)}`}</Typography>
    <Typography variant="body2">{`Actual Cash Counted: ${formatCents(cash.actualCashCents)}`}</Typography>
    <Typography variant="body2">{`Cash Discrepancy: ${formatCents(cash.discrepancyCents)}${reasonNote(cash.discrepancyExplanation)}`}</Typography>
  </Stack>
);

interface FinalizationReturnsTableProps {
  lines: RecordedReturnLine[];
}

/** The recorded return lines: product, expected, actual, variance, and reason. */
const FinalizationReturnsTable: React.FC<FinalizationReturnsTableProps> = ({ lines }) => (
  <TableContainer>
    <Table size="small" aria-label="Finalization return lines">
      <TableHead>
        <TableRow>
          <TableCell>Product</TableCell>
          <TableCell>Expected Return</TableCell>
          <TableCell>Actual Return</TableCell>
          <TableCell>Variance</TableCell>
          <TableCell>Reason</TableCell>
        </TableRow>
      </TableHead>
      <TableBody>
        {lines.map((line) => (
          <TableRow key={line.productId}>
            <TableCell>{line.productName}</TableCell>
            <TableCell>{line.expectedReturnQty}</TableCell>
            <TableCell>{line.actualReturnQty}</TableCell>
            <TableCell>{line.varianceQty}</TableCell>
            <TableCell>{line.reason ?? '—'}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  </TableContainer>
);

interface FinalizationCreditsTableProps {
  credits: CreditRow[];
}

/** The scout credit rows: name, minutes, base share, rounding, and total credit. */
const FinalizationCreditsTable: React.FC<FinalizationCreditsTableProps> = ({ credits }) => (
  <TableContainer>
    <Table size="small" aria-label="Scout credits">
      <TableHead>
        <TableRow>
          <TableCell>Scout</TableCell>
          <TableCell>Actual Minutes</TableCell>
          <TableCell>Base Share</TableCell>
          <TableCell>Rounding</TableCell>
          <TableCell>Total Credit</TableCell>
        </TableRow>
      </TableHead>
      <TableBody>
        {credits.map((credit) => (
          <TableRow key={credit.profileId}>
            <TableCell>{scoutLabel(credit)}</TableCell>
            <TableCell>{credit.actualMinutes}</TableCell>
            <TableCell>{formatCents(credit.baseShareCents)}</TableCell>
            <TableCell>{formatCents(credit.roundingCents)}</TableCell>
            <TableCell>{formatCents(credit.totalCreditCents)}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  </TableContainer>
);

interface FinalizationSnapshotProps {
  finalization: FinalizationRow;
}

/** The approved snapshot: version, chip, approval, pool, cash, returns, credits, and warnings. */
const FinalizationSnapshot: React.FC<FinalizationSnapshotProps> = ({ finalization }) => (
  <Stack spacing={2}>
    <Stack direction="row" spacing={1} alignItems="center">
      <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
        {`Version ${finalization.versionNumber}`}
      </Typography>
      <Chip label={finalization.status} size="small" color={statusChipColor(finalization.status)} />
    </Stack>
    <Typography variant="body2" color="text.secondary">
      {`Approved at ${finalization.approvedAt} by ${finalization.approvedByAccountId}`}
    </Typography>
    <Typography variant="body2">
      {`Whole-Event Pool: ${formatCents(finalization.wholePoolCents)}`}
    </Typography>
    <CashSummary cash={finalization.cash} />
    <FinalizationReturnsTable lines={finalization.returnLines} />
    <FinalizationCreditsTable credits={finalization.credits} />
    <FinalizationWarningsAlert warnings={finalization.warnings} />
  </Stack>
);

interface SuspensionNoticeProps {
  finalization: FinalizationRow;
}

/** The suspension metadata line; nothing when the finalization was never suspended. */
const SuspensionNotice: React.FC<SuspensionNoticeProps> = ({ finalization }) => {
  const suspendedAt = finalization.suspendedAt ?? null;
  if (suspendedAt === null) {
    return null;
  }
  return (
    <Typography variant="body2" color="text.secondary">
      {`Suspended at ${suspendedAt} by ${finalization.suspendedByAccountId ?? 'unknown'}${reasonNote(finalization.suspensionReason)}`}
    </Typography>
  );
};

interface FinalizationHistoryEntryProps {
  finalization: FinalizationRow;
}

/** One history version: header, approval, suspension, cash, returns, and credits. */
const FinalizationHistoryEntry: React.FC<FinalizationHistoryEntryProps> = ({ finalization }) => (
  <Stack spacing={1} sx={{ py: 1, borderTop: 1, borderColor: 'divider' }}>
    <Stack direction="row" spacing={1} alignItems="center">
      <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
        {`Version ${finalization.versionNumber}`}
      </Typography>
      <Chip label={finalization.status} size="small" color={statusChipColor(finalization.status)} />
    </Stack>
    <Typography variant="body2" color="text.secondary">
      {`Approved at ${finalization.approvedAt} by ${finalization.approvedByAccountId}`}
    </Typography>
    <SuspensionNotice finalization={finalization} />
    <CashSummary cash={finalization.cash} />
    <FinalizationReturnsTable lines={finalization.returnLines} />
    <FinalizationCreditsTable credits={finalization.credits} />
  </Stack>
);

interface FinalizationHistoryPanelProps {
  finalizations: FinalizationRow[];
}

/** The finalization history section; nothing when the dataset carries no versions. */
const FinalizationHistoryPanel: React.FC<FinalizationHistoryPanelProps> = ({ finalizations }) => {
  if (finalizations.length === 0) {
    return null;
  }
  return (
    <Stack spacing={2}>
      <Typography variant="h6">Finalization History</Typography>
      {finalizations.map((finalization) => (
        <FinalizationHistoryEntry key={finalization.finalizationId} finalization={finalization} />
      ))}
    </Stack>
  );
};

interface ReopenDialogProps {
  isLoading: boolean;
  onClose: () => void;
  onSubmit: (reason: string) => Promise<void>;
}

/** The reopen dialog: a required Reopen Reason, then REOPEN_SHOW_AND_SELL. */
const ReopenDialog: React.FC<ReopenDialogProps> = ({ isLoading, onClose, onSubmit }) => {
  const [reason, setReason] = useState('');
  const [formError, setFormError] = useState<string | null>(null);

  const handleSubmit = async (): Promise<void> => {
    const trimmed = reason.trim();
    if (trimmed === '') {
      setFormError('A reason is required to reopen a Show & Sell.');
      return;
    }
    setFormError(null);
    try {
      await onSubmit(trimmed);
      onClose();
    } catch (caught) {
      setFormError(caught instanceof Error ? caught.message : 'Failed to reopen Show & Sell.');
    }
  };

  return (
    <Dialog open onClose={() => { if (!isLoading) onClose(); }} fullWidth>
      <DialogTitle>Reopen Show &amp; Sell</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {formError === null ? null : (
            <Alert severity="error" onClose={() => setFormError(null)}>
              {formError}
            </Alert>
          )}
          <TextField
            label="Reopen Reason"
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            disabled={isLoading}
            required
          />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={isLoading}>
          Cancel
        </Button>
        <Button onClick={() => { void handleSubmit(); }} variant="contained" disabled={isLoading}>
          Reopen Event
        </Button>
      </DialogActions>
    </Dialog>
  );
};

interface ReopenDialogPanelProps {
  open: boolean;
  isLoading: boolean;
  onClose: () => void;
  onSubmit: (reason: string) => Promise<void>;
}

/** The reopen dialog, rendered only while its trigger is open. */
const ReopenDialogPanel: React.FC<ReopenDialogPanelProps> = ({ open, isLoading, onClose, onSubmit }) => {
  if (!open) {
    return null;
  }
  return <ReopenDialog isLoading={isLoading} onClose={onClose} onSubmit={onSubmit} />;
};

interface FinalizedViewProps {
  status: GqlShowAndSellStatus;
  finalization: FinalizationRow | null | undefined;
  onReopen: () => void;
}

/** The finalized view: the approved snapshot (or its absence) plus the reopen action; nothing for other statuses. */
const FinalizedView: React.FC<FinalizedViewProps> = ({ status, finalization, onReopen }) => {
  if (status !== 'FINALIZED') {
    return null;
  }
  return (
    <Stack spacing={2}>
      {finalization === null || finalization === undefined ? (
        <Typography variant="body2" color="text.secondary">
          No approved finalization snapshot is available.
        </Typography>
      ) : (
        <FinalizationSnapshot finalization={finalization} />
      )}
      <Button variant="outlined" onClick={onReopen}>
        Reopen Show &amp; Sell
      </Button>
    </Stack>
  );
};

interface ReconciliationViewProps {
  status: GqlShowAndSellStatus;
  preview: PreviewRow;
  returnRows: ReturnRow[];
  cashForm: CashForm;
  calculatedCents: number;
  adjustmentCents: number;
  countedCashCents: number;
  splitPreview: LocalSplitPreview;
  roundingDrafts: Record<string, string>;
  onReturnActualChange: (productId: string, value: string) => void;
  onVarianceReasonChange: (productId: string, value: string) => void;
  onCashFieldChange: (field: keyof CashForm, value: string) => void;
  onRoundingChange: (profileId: string, value: string) => void;
  onRoundingSave: () => void;
  onFinalize: () => void;
  savingDraft: boolean;
  finalizing: boolean;
}

/** The ENDED/REOPENED reconciliation workspace: returns, cash, split, and actions; nothing for other statuses. */
const ReconciliationView: React.FC<ReconciliationViewProps> = ({
  status,
  preview,
  returnRows,
  cashForm,
  calculatedCents,
  adjustmentCents,
  countedCashCents,
  splitPreview,
  roundingDrafts,
  onReturnActualChange,
  onVarianceReasonChange,
  onCashFieldChange,
  onRoundingChange,
  onRoundingSave,
  onFinalize,
  savingDraft,
  finalizing,
}) => {
  if (status !== 'ENDED' && status !== 'REOPENED') {
    return null;
  }
  const roundingStatus = roundingStatusMessage(splitPreview.unassignedCents, splitPreview.remainingUnassignedCents);
  return (
    <Stack spacing={2}>
      <BlockingReasonsAlert reasons={preview.blockingReasons} />
      <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
        Return Reconciliation
      </Typography>
      <ReturnReconciliationTable rows={returnRows} onActualChange={onReturnActualChange} onReasonChange={onVarianceReasonChange} />
      <CashReconciliationForm
        cash={cashForm}
        calculatedCents={calculatedCents}
        adjustmentCents={adjustmentCents}
        countedCashCents={countedCashCents}
        onFieldChange={onCashFieldChange}
      />
      <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
        Scout Split Preview &amp; Rounding Assignment
      </Typography>
      <SplitPreviewTable
        rows={splitPreview.rows}
        roundingDrafts={roundingDrafts}
        showInputs={splitPreview.unassignedCents > 0}
        statusMessage={roundingStatus}
        onRoundingChange={onRoundingChange}
      />
      <Stack direction="row" spacing={2}>
        <Button variant="outlined" onClick={onRoundingSave} disabled={savingDraft || finalizing}>
          Save Rounding Draft
        </Button>
        <Button variant="contained" onClick={onFinalize} disabled={savingDraft || finalizing}>
          Finalize Show &amp; Sell
        </Button>
      </Stack>
    </Stack>
  );
};

export interface EventFinalizationSectionProps {
  dataset: GqlShowAndSellDatasetQuery['showAndSellDataset'];
  onChanged: () => void;
}

/** The finalization section for one Show & Sell event. */
export const EventFinalizationSection: React.FC<EventFinalizationSectionProps> = ({ dataset, onChanged }) => {
  const event = dataset.event;
  const preview = dataset.finalizationPreview;

  const [returnActualDrafts, setReturnActualDrafts] = useState<Record<string, string>>({});
  const [varianceReasons, setVarianceReasons] = useState<Record<string, string>>({});
  const [cashForm, setCashForm] = useState<CashForm>(initialCashForm(preview.calculatedExpectedCashCents));
  const [roundingDrafts, setRoundingDrafts] = useState<Record<string, string>>(buildRoundingDrafts(event.roundingDraft));
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [settlementWarnings, setSettlementWarnings] = useState<WarningRow[]>([]);
  const [reopenOpen, setReopenOpen] = useState(false);

  const [updateRoundingDraft, { loading: savingDraft }] = useMutation<
    GqlUpdateShowAndSellRoundingDraftMutation
  >(UPDATE_SHOW_AND_SELL_ROUNDING_DRAFT, {
    onError: (caught: Error) => setErrorMessage(caught.message),
    onCompleted: () => {
      setErrorMessage(null);
      onChanged();
    },
  });

  const [finalizeEvent, { loading: finalizing }] = useMutation<GqlFinalizeShowAndSellMutation>(
    FINALIZE_SHOW_AND_SELL,
    {
      onError: (caught: Error) => setErrorMessage(caught.message),
      onCompleted: (data) => {
        setSettlementWarnings(data.finalizeShowAndSell.warnings);
        setErrorMessage(null);
        onChanged();
      },
    },
  );

  const [reopenEvent, { loading: reopening }] = useMutation<GqlReopenShowAndSellMutation>(
    REOPEN_SHOW_AND_SELL,
    {
      onCompleted: () => {
        setErrorMessage(null);
        onChanged();
      },
    },
  );

  const returnRows = buildReturnRows(preview.expectedReturns, returnActualDrafts, varianceReasons);
  const roundingMap = buildRoundingMap(preview.scoutPreviews, roundingDrafts);
  const splitPreview = computeLocalSplitPreview(preview.wholePoolCents, preview.splitMethod, preview.scoutPreviews, roundingMap);
  const { adjustmentCents, countedCashCents } = cashDrafts(cashForm);
  const approvedFinalization = resolveApprovedFinalization(dataset, event);

  const finalizeContext: FinalizeContext = {
    rows: returnRows,
    cash: cashForm,
    calculatedCents: preview.calculatedExpectedCashCents,
    adjustmentCents,
    countedCashCents,
    scouts: preview.scoutPreviews,
    roundingDrafts,
    unassignedCents: splitPreview.unassignedCents,
    remainingCents: splitPreview.remainingUnassignedCents,
  };

  const handleReturnActualChange = (productId: string, value: string): void => {
    setReturnActualDrafts((previous) => ({ ...previous, [productId]: value }));
  };

  const handleVarianceReasonChange = (productId: string, value: string): void => {
    setVarianceReasons((previous) => ({ ...previous, [productId]: value }));
  };

  const handleCashFieldChange = (field: keyof CashForm, value: string): void => {
    setCashForm((previous) => ({ ...previous, [field]: value }));
  };

  const handleRoundingChange = (profileId: string, value: string): void => {
    setRoundingDrafts((previous) => ({ ...previous, [profileId]: value }));
  };

  const dismissError = (): void => {
    setErrorMessage(null);
  };

  const handleSubmitFinalize = async (): Promise<void> => {
    const error = validateFinalizeDraft(finalizeContext);
    if (error !== null) {
      setErrorMessage(error);
      return;
    }
    try {
      await finalizeEvent({ variables: { input: buildFinalizeInput(finalizeContext, event) } });
    } catch {
      // onError already surfaced the message; the catch only keeps the
      // rejected mutate promise from escaping the click handler.
    }
  };

  const handleSubmitRoundingSave = async (): Promise<void> => {
    const validationError = validateRoundingDrafts(preview.scoutPreviews, roundingDrafts);
    if (validationError !== null) {
      setErrorMessage(validationError);
      return;
    }
    try {
      await updateRoundingDraft({
        variables: {
          input: {
            showAndSellId: event.showAndSellId,
            expectedVersion: event.version,
            idempotencyKey: createIdempotencyKey(),
            roundingAssignments: buildRoundingAssignments(
              preview.scoutPreviews,
              roundingDrafts,
              splitPreview.unassignedCents,
            ),
          },
        },
      });
    } catch {
      // onError already surfaced the message; the catch only keeps the
      // rejected mutate promise from escaping the click handler.
    }
  };

  const handleSubmitReopen = async (reason: string): Promise<void> => {
    // Deliberately NOT catching: the dialog renders the error and stays open.
    await reopenEvent({
      variables: {
        input: {
          showAndSellId: event.showAndSellId,
          reason,
          expectedVersion: event.version,
          idempotencyKey: createIdempotencyKey(),
        },
      },
    });
  };

  return (
    <Stack spacing={2}>
      <Typography variant="h6">Show &amp; Sell Finalization</Typography>
      <DismissibleError message={errorMessage} onDismiss={dismissError} />
      <FinalizationWarningsAlert warnings={settlementWarnings} />
      <SummaryTiles preview={preview} />
      <StatusNotice status={event.effectiveStatus} />
      <FinalizedView
        status={event.effectiveStatus}
        finalization={approvedFinalization}
        onReopen={() => setReopenOpen(true)}
      />
      <ReconciliationView
        status={event.effectiveStatus}
        preview={preview}
        returnRows={returnRows}
        cashForm={cashForm}
        calculatedCents={preview.calculatedExpectedCashCents}
        adjustmentCents={adjustmentCents}
        countedCashCents={countedCashCents}
        splitPreview={splitPreview}
        roundingDrafts={roundingDrafts}
        onReturnActualChange={handleReturnActualChange}
        onVarianceReasonChange={handleVarianceReasonChange}
        onCashFieldChange={handleCashFieldChange}
        onRoundingChange={handleRoundingChange}
        onRoundingSave={() => { void handleSubmitRoundingSave(); }}
        onFinalize={() => { void handleSubmitFinalize(); }}
        savingDraft={savingDraft}
        finalizing={finalizing}
      />
      <FinalizationHistoryPanel finalizations={dataset.finalizations} />
      <ReopenDialogPanel
        open={reopenOpen}
        isLoading={reopening}
        onClose={() => setReopenOpen(false)}
        onSubmit={handleSubmitReopen}
      />
    </Stack>
  );
};
