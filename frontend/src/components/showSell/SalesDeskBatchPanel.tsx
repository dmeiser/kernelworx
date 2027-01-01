/**
 * SalesDeskBatchPanel - the Show & Sell Sales Desk quick-entry panel.
 *
 * Two inline modes for transcribing the paper booth sheet without opening
 * the per-sale dialog (the Correct/Void workflows live on in
 * EventSalesSection next to this panel):
 *
 * - **Record Individual Sales** (default): a row-by-row ledger
 *   transcription (Page 1 Sales Ledger) where each row is one customer
 *   sale. A single-leg row auto-covers its row total; the "Split" action
 *   turns a row into first-class split payments (each leg picks a method
 *   and an amount, and the positive legs must balance the row total
 *   exactly). "+ Add Row" appends rows; "Save Individual Sales" saves one
 *   walk-up sale per non-empty row.
 * - **Record Tallied Totals**: a Products Sold quantity grid plus a
 *   Payments Collected dollar grid (one row per payment option, Other
 *   last) with a live balance bar. "Save Tallied Totals" saves ONE
 *   walk-up sale whose `payments` legs split the sales total across the
 *   methods the desk entered.
 *
 * Both modes pre-validate the whole batch through the pure helpers in
 * `lib/salesDeskMath.ts` before the first mutation goes out, then commit
 * SEQUENTIALLY with a locally advancing `expectedEventVersion` (the
 * backend increments `event.version` by one per sale and checks the
 * expected version). Each committed entry is cleared from its draft
 * immediately, so a mid-batch failure leaves only the unsaved entries in
 * the draft: `onChanged()` fires so the saved sales appear and the fresh
 * `event.version` lands, and clicking Save again re-submits exactly the
 * remaining entries. Every submitted sale carries its `payments` legs -
 * never the top-level `paymentMethodCode` shorthand - so a single-payment
 * sale and a split sale travel through the same first-class field.
 *
 * The panel answers validation on TWO channels so a keystroke never
 * flashes a missing-details complaint: `liveError` (impossible inputs -
 * invalid quantity or dollar text, a duplicate method, oversized Other
 * details, the backend caps, and aggregate allocation overflow) renders
 * while the user types; `submitError` (missing Other details, split
 * balance mismatches, the empty-batch hint) renders ONLY after the user
 * clicks Save and clears automatically on any edit or mode switch. A
 * mutation failure replaces both as a dismissible error alert.
 *
 * Idempotency is per draft entry, keyed by its groupKey (a ledger row id
 * or the tallied draft) - never by payload content, so two identical
 * drafts in one batch (two Cash rows) are two distinct logical writes
 * with distinct keys. Each entry's attempt record also replays the
 * `expectedEventVersion` its previous attempt used, and its fate on
 * failure follows the backend's two-case idempotency contract: the
 * `IDEM#` marker is written atomically inside `TransactWriteItems` and
 * its fingerprint covers the whole input, `expectedEventVersion`
 * included.
 * - A DEFINITIVE backend rejection (a structured GraphQL error whose code
 *   sits on the fail-safe pre-commit allowlist of
 *   `isDefinitivePreCommitRejection`: CONFLICT, RESOURCE_BUSY,
 *   INVALID_INPUT, ...) failed before the transaction committed, so no
 *   marker was stored and the frozen pair could only fail the same OCC
 *   check forever - the attempt record is dropped and the retry mints a
 *   FRESH (key, expectedEventVersion) against the refetched event version.
 * - An AMBIGUOUS failure - anything NOT on that allowlist: `DATABASE_ERROR`
 *   (DynamoDB HTTP 500), `Lambda:Timeout`, `Lambda:Unhandled`,
 *   `InternalServerError`, other 5xx, unknown codes, and transport/timeout
 *   failures with no code - may have committed server-side, so the frozen
 *   (key, version) pair is preserved and the unchanged retry replays
 *   exactly, which the backend's replay cache answers cleanly.
 * An edited payload or a fresh groupKey always mints a fresh key. Attempt
 * records are also deleted when their entry commits, when its row is
 * removed, and on a successful batch's draft reset. `onChanged()` fires once per
 * completed batch and once after a mid-batch failure, never per
 * individual sale; the panel stays busy (gating its own Save button, the
 * mode toggle, and - through `onBusyChange` - the section's Correct and
 * Void buttons) until a possibly-async `onChanged()` refresh settles, so
 * overlapping writes can never race `expectedEventVersion`.
 *
 * The ledger row draft field is named `qtys` (per the Sales Desk UX
 * spec); it is not a dictionary word.
 * cspell:ignore qtys
 */

import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useMutation } from '@apollo/client/react';
import {
  Alert,
  Button,
  Chip,
  IconButton,
  MenuItem,
  Paper,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableFooter,
  TableHead,
  TableRow,
  TextField,
  ToggleButton,
  ToggleButtonGroup,
  Typography,
} from '@mui/material';
import DeleteOutline from '@mui/icons-material/DeleteOutline';

import { CREATE_SHOW_AND_SELL_SALE } from '../../lib/showAndSellGraphql';
import { getErrorMessage, isDefinitivePreCommitRejection } from '../../lib/api-utils';
import { createIdempotencyKey } from '../../lib/idempotency';
import { formatCents } from '../../lib/money';
import {
  buildIndividualSalesPlan,
  buildTalliedTotalsPlan,
  formatCentsForInput,
  orderSalesPaymentOptions,
  parseDeskQuantity,
  parseDollarAmountToCents,
  MAX_DESK_SALE_PAYMENTS,
  OTHER_PAYMENT_CODE,
} from '../../lib/salesDeskMath';
import type {
  DeskIndividualRowDraft,
  DeskPaymentLegDraft,
  DeskPaymentOption,
  DeskSaleEntry,
  DeskSalesPlan,
  DeskTalliedDraft,
  DeskTalliedPlan,
} from '../../lib/salesDeskMath';
import type { GqlCreateShowAndSellSaleMutation, GqlShowAndSellDatasetQuery } from '../../types';

/** One row of the unit admin's dataset for a single Show & Sell event. */
type DatasetRow = GqlShowAndSellDatasetQuery['showAndSellDataset'];
/** The event itself, including its version the batch commits against. */
type EventRow = DatasetRow['event'];
/** One catalog product the event can sell. */
type ProductRow = DatasetRow['catalogProducts'][number];
/** One of the unit's payment methods as the dataset summarizes it. */
type PaymentMethodRow = DatasetRow['unitPaymentMethods'][number];
/** One product's stock allocation reserved for the event. */
type AllocationRow = DatasetRow['allocations'][number];

/** The two quick-entry modes; Record Individual Sales is the default. */
type DeskMode = 'individual' | 'tallied';

/** One draft entry's in-flight attempt record, keyed by the entry's draft groupKey. */
interface EntryAttempt {
  /** The payload fingerprint the key and version were minted for. */
  fingerprint: string;
  /** The idempotency key every attempt of this unchanged payload replays. */
  key: string;
  /** The expectedEventVersion the last attempt used; set on the first attempt. */
  attemptedVersion: number | null;
}

export interface SalesDeskBatchPanelProps {
  event: EventRow;
  catalogProducts: ProductRow[];
  unitPaymentMethods: PaymentMethodRow[];
  allocations: AllocationRow[];
  /**
   * Refreshes the dataset after a completed batch or a mid-batch failure.
   * May be async; the panel stays busy until the returned value settles.
   */
  onChanged: () => void | Promise<unknown>;
  /** True while a sibling write (the correct/void dialogs) is in flight. */
  externalBusy?: boolean;
  /** Reports the panel's own busy state so the section can gate sibling writes. */
  onBusyChange?: (busy: boolean) => void;
}

/** Module-level row counter so every ledger row gets a distinct id. */
let rowSequence = 0;

/** Module-level leg counter so every payment leg gets a distinct id. */
let legSequence = 0;

/** A fresh payment leg: blank amount and details on the given method. */
const blankLeg = (paymentCode: string): DeskPaymentLegDraft => {
  legSequence += 1;
  return { legId: `desk-leg-${legSequence}`, paymentCode, amountRaw: '', otherDetails: '' };
};

/** A fresh ledger row: blank quantities, one Cash leg. Keys are minted per commit attempt, not per row. */
const blankIndividualRow = (): DeskIndividualRowDraft => {
  rowSequence += 1;
  return { rowId: `desk-row-${rowSequence}`, qtys: {}, payments: [blankLeg('CASH')] };
};

/** The three blank rows the Record Individual Sales mode starts with. */
const blankIndividualRows = (): DeskIndividualRowDraft[] => [blankIndividualRow(), blankIndividualRow(), blankIndividualRow()];

/** A fresh Record Tallied Totals draft: every cell blank. */
const blankTalliedDraft = (): DeskTalliedDraft => ({ productQtys: {}, paymentAmounts: {}, otherDetails: '' });

/** Each product's OPEN allocation remainingQty; a product with no OPEN allocation has 0. */
const openRemainingByProduct = (allocations: AllocationRow[], products: ProductRow[]): Record<string, number> => {
  const remaining: Record<string, number> = {};
  for (const product of products) {
    const open = allocations.find(
      (allocation) => allocation.productId === product.productId && allocation.status === 'OPEN',
    );
    remaining[product.productId] = open === undefined ? 0 : open.remainingQty;
  }
  return remaining;
};

/** The units a parsed cell contributes to a live total: 0 for blank, zero, or invalid text. */
const positiveQty = (parsed: number | null): number => (parsed !== null && parsed > 0 ? parsed : 0);

/** The cents a parsed dollar cell contributes: 0 for blank, zero, or invalid text. */
const positiveCents = (parsed: number | null): number => (parsed !== null && parsed > 0 ? parsed : 0);

/** The live dollar total of one ledger row: every parsed qty cell times its product price. */
const individualRowTotalCents = (row: DeskIndividualRowDraft, products: ProductRow[]): number =>
  products.reduce(
    (total, product) => total + positiveQty(parseDeskQuantity(row.qtys[product.productId] ?? '')) * product.priceCents,
    0,
  );

/** The cents sum of a split row's legs, ignoring blank and invalid cells. */
const legAmountCentsSum = (legs: DeskPaymentLegDraft[]): number =>
  legs.reduce((sum, leg) => sum + positiveCents(parseDollarAmountToCents(leg.amountRaw)), 0);

/** The first payment option no leg of the row uses yet, or null when every option is used. */
const nextUnusedOptionCode = (legs: DeskPaymentLegDraft[], options: DeskPaymentOption[]): string | null => {
  const used = new Set(legs.map((leg) => leg.paymentCode));
  const next = options.find((option) => !used.has(option.code));
  return next === undefined ? null : next.code;
};

/** The legs after Split: one more leg on the first unused option, amounts left blank. */
const splitRowLegs = (row: DeskIndividualRowDraft, options: DeskPaymentOption[]): DeskPaymentLegDraft[] => {
  const code = nextUnusedOptionCode(row.payments, options);
  /* v8 ignore start -- Unreachable: Split is only offered on a single-leg row
     (RowPaymentCell dispatches), and the Split button is disabled below 2
     payment options, so one used code can never exhaust the option list. */
  return code === null ? row.payments : [...row.payments, blankLeg(code)];
  /* v8 ignore stop */
};

/** The legs after + Add Payment: the next unused option pre-filled with the remaining cents. */
const addRowLegs = (row: DeskIndividualRowDraft, options: DeskPaymentOption[], products: ProductRow[]): DeskPaymentLegDraft[] => {
  const code = nextUnusedOptionCode(row.payments, options);
  /* v8 ignore start -- Unreachable: + Add Payment is hidden once the row's
     leg count reaches the option count (the canAdd gate), and a row using
     every option always has at least that many legs. */
  if (code === null) {
    return row.payments;
  }
  /* v8 ignore stop */
  const remaining = individualRowTotalCents(row, products) - legAmountCentsSum(row.payments);
  return [...row.payments, { ...blankLeg(code), amountRaw: formatCentsForInput(remaining) }];
};

/** The split row's live balance caption: Balanced, "$X left", or "$Y over"; null before any units. */
const splitBalanceCaption = (rowTotalCents: number, remainingCents: number): string | null => {
  if (remainingCents > 0) {
    return `${formatCents(remainingCents)} left`;
  }
  if (remainingCents < 0) {
    return `${formatCents(-remainingCents)} over`;
  }
  return rowTotalCents > 0 ? 'Balanced' : null;
};

/**
 * The tallied balance bar's status chip label; null while the tally is
 * empty. A live refusal (invalid dollar text, for example) makes the
 * balance meaningless - the refused cell contributes nothing to the
 * totals - so the green "Balanced" chip never renders beside the warning
 * that contradicts it.
 */
const talliedBalanceChipLabel = (plan: DeskTalliedPlan): string | null => {
  if (plan.remainingPaymentCents > 0) {
    return `Remaining: ${formatCents(plan.remainingPaymentCents)}`;
  }
  if (plan.remainingPaymentCents < 0) {
    return `Over by: ${formatCents(-plan.remainingPaymentCents)}`;
  }
  return plan.liveError === null && plan.grandTotalCents > 0 ? 'Balanced' : null;
};

/** The panel's busy gate: its own save or refresh state, or a sibling dialog write. */
const panelBusyFor = (saving: boolean, running: boolean, refreshing: boolean, externalBusy?: boolean): boolean =>
  saving || running || refreshing || externalBusy === true;

/** The live per-method payment total chips under the ledger table, plus the grand total. */
const PaymentTotalChips: React.FC<{ plan: DeskSalesPlan; paymentOptions: DeskPaymentOption[] }> = ({
  plan,
  paymentOptions,
}) => (
  <Stack direction="row" spacing={1} useFlexGap flexWrap="wrap">
    {paymentOptions
      .filter((option) => (plan.totalsByMethod[option.code] ?? 0) > 0)
      .map((option) => (
        <Chip
          key={option.code}
          size="small"
          variant="outlined"
          label={`${option.label}: ${formatCents(plan.totalsByMethod[option.code] ?? 0)}`}
        />
      ))}
    <Chip size="small" color="primary" label={`Grand Total: ${formatCents(plan.grandTotalCents)}`} />
  </Stack>
);

/** One ledger row's payment cell: the single-leg selector + Split, or the split legs + Add Payment. */
interface RowPaymentCellProps {
  rowIndex: number;
  row: DeskIndividualRowDraft;
  products: ProductRow[];
  paymentOptions: DeskPaymentOption[];
  disabled: boolean;
  onLegChange: (rowId: string, legId: string, patch: Partial<DeskPaymentLegDraft>) => void;
  onSplit: (rowId: string) => void;
  onAddLeg: (rowId: string) => void;
  onRemoveLeg: (rowId: string, legId: string) => void;
}

/** The single-leg payment cell: one method selector, Other's details, and the Split action. */
interface SingleLegPaymentCellProps {
  rowIndex: number;
  leg: DeskPaymentLegDraft;
  paymentOptions: DeskPaymentOption[];
  disabled: boolean;
  onLegChange: (patch: Partial<DeskPaymentLegDraft>) => void;
  onSplit: () => void;
}

/** The single-leg cell: the method auto-covers 100% of the row total, so no amount cell. */
const SingleLegPaymentCell: React.FC<SingleLegPaymentCellProps> = ({
  rowIndex,
  leg,
  paymentOptions,
  disabled,
  onLegChange,
  onSplit,
}) => (
  <Stack spacing={0.5}>
    <TextField
      select
      size="small"
      value={leg.paymentCode}
      onChange={(event) => onLegChange({ paymentCode: event.target.value })}
      disabled={disabled}
      slotProps={{ htmlInput: { 'aria-label': `Row ${rowIndex + 1} Payment Method` } }}
    >
      {paymentOptions.map((option) => (
        <MenuItem key={option.code} value={option.code}>
          {option.label}
        </MenuItem>
      ))}
    </TextField>
    {leg.paymentCode === OTHER_PAYMENT_CODE && (
      <TextField
        size="small"
        placeholder="Describe payment"
        value={leg.otherDetails}
        onChange={(event) => onLegChange({ otherDetails: event.target.value })}
        disabled={disabled}
        slotProps={{ htmlInput: { 'aria-label': `Row ${rowIndex + 1} Other Details` } }}
      />
    )}
    <Button
      size="small"
      aria-label={`Split payment for row ${rowIndex + 1}`}
      onClick={onSplit}
      disabled={disabled || paymentOptions.length < 2}
    >
      Split
    </Button>
  </Stack>
);

/** One split leg's controls: method, amount, Other's details, and the remove action. */
interface SplitLegViewProps {
  rowIndex: number;
  leg: DeskPaymentLegDraft;
  legIndex: number;
  paymentOptions: DeskPaymentOption[];
  disabled: boolean;
  removable: boolean;
  onLegChange: (legId: string, patch: Partial<DeskPaymentLegDraft>) => void;
  onRemoveLeg: (legId: string) => void;
}

/** One leg row of a split payment: Method | Amount | (Other details) | remove. */
const SplitLegView: React.FC<SplitLegViewProps> = ({
  rowIndex,
  leg,
  legIndex,
  paymentOptions,
  disabled,
  removable,
  onLegChange,
  onRemoveLeg,
}) => (
  <Stack direction="row" spacing={0.5} alignItems="center" useFlexGap flexWrap="wrap">
    <TextField
      select
      size="small"
      value={leg.paymentCode}
      onChange={(event) => onLegChange(leg.legId, { paymentCode: event.target.value })}
      disabled={disabled}
      slotProps={{ htmlInput: { 'aria-label': `Row ${rowIndex + 1} Payment ${legIndex + 1} Method` } }}
      sx={{ width: 110 }}
    >
      {paymentOptions.map((option) => (
        <MenuItem key={option.code} value={option.code}>
          {option.label}
        </MenuItem>
      ))}
    </TextField>
    <TextField
      size="small"
      value={leg.amountRaw}
      onChange={(event) => onLegChange(leg.legId, { amountRaw: event.target.value })}
      disabled={disabled}
      slotProps={{ htmlInput: { 'aria-label': `Row ${rowIndex + 1} Payment ${legIndex + 1} Amount`, inputMode: 'decimal' } }}
      sx={{ width: 80 }}
    />
    {leg.paymentCode === OTHER_PAYMENT_CODE && (
      <TextField
        size="small"
        placeholder="Describe payment"
        value={leg.otherDetails}
        onChange={(event) => onLegChange(leg.legId, { otherDetails: event.target.value })}
        disabled={disabled}
        slotProps={{ htmlInput: { 'aria-label': `Row ${rowIndex + 1} Payment ${legIndex + 1} Other Details` } }}
      />
    )}
    <IconButton
      size="small"
      aria-label={`Remove payment ${legIndex + 1} for row ${rowIndex + 1}`}
      onClick={() => onRemoveLeg(leg.legId)}
      disabled={disabled || !removable}
    >
      <DeleteOutline />
    </IconButton>
  </Stack>
);

/** The split-mode payment cell: every leg, the + Add Payment action, and the live balance caption. */
interface SplitLegsPaymentCellProps {
  rowIndex: number;
  row: DeskIndividualRowDraft;
  products: ProductRow[];
  paymentOptions: DeskPaymentOption[];
  disabled: boolean;
  onLegChange: (rowId: string, legId: string, patch: Partial<DeskPaymentLegDraft>) => void;
  onAddLeg: (rowId: string) => void;
  onRemoveLeg: (rowId: string, legId: string) => void;
}

/** True when two positive-amount split legs target the same payment method code. */
const hasDuplicateActiveLegCode = (legs: ReadonlyArray<DeskPaymentLegDraft>): boolean => {
  const seen = new Set<string>();
  for (const leg of legs) {
    if (positiveCents(parseDollarAmountToCents(leg.amountRaw)) > 0) {
      if (seen.has(leg.paymentCode)) {
        return true;
      }
      seen.add(leg.paymentCode);
    }
  }
  return false;
};

/** The split legs plus the balance caption; Add Payment stays under the backend's leg cap. */
const SplitLegsPaymentCell: React.FC<SplitLegsPaymentCellProps> = ({
  rowIndex,
  row,
  products,
  paymentOptions,
  disabled,
  onLegChange,
  onAddLeg,
  onRemoveLeg,
}) => {
  const rowTotal = individualRowTotalCents(row, products);
  const remaining = rowTotal - legAmountCentsSum(row.payments);
  // A refused dollar cell contributes nothing to the leg sum, and duplicate
  // active methods are rejected live: the caption must never render "Balanced"
  // beside a live warning that contradicts it.
  const amountsValid = row.payments.every((leg) => parseDollarAmountToCents(leg.amountRaw) !== null);
  const caption =
    amountsValid && !hasDuplicateActiveLegCode(row.payments) ? splitBalanceCaption(rowTotal, remaining) : null;
  const canAdd = row.payments.length < Math.min(paymentOptions.length, MAX_DESK_SALE_PAYMENTS);
  return (
    <Stack spacing={0.5}>
      {row.payments.map((leg, legIndex) => (
        <SplitLegView
          key={leg.legId}
          rowIndex={rowIndex}
          leg={leg}
          legIndex={legIndex}
          paymentOptions={paymentOptions}
          disabled={disabled}
          removable={row.payments.length > 1}
          onLegChange={(legId, patch) => onLegChange(row.rowId, legId, patch)}
          onRemoveLeg={(legId) => onRemoveLeg(row.rowId, legId)}
        />
      ))}
      {canAdd && (
        <Button size="small" aria-label={`Add payment for row ${rowIndex + 1}`} onClick={() => onAddLeg(row.rowId)} disabled={disabled}>
          + Add Payment
        </Button>
      )}
      {caption !== null && (
        <Typography variant="caption" color="text.secondary">
          {caption}
        </Typography>
      )}
    </Stack>
  );
};

/** The payment cell of one ledger row, dispatching between the single-leg and split layouts. */
const RowPaymentCell: React.FC<RowPaymentCellProps> = ({
  rowIndex,
  row,
  products,
  paymentOptions,
  disabled,
  onLegChange,
  onSplit,
  onAddLeg,
  onRemoveLeg,
}) => {
  const [onlyLeg] = row.payments;
  if (row.payments.length === 1 && onlyLeg !== undefined) {
    return (
      <SingleLegPaymentCell
        rowIndex={rowIndex}
        leg={onlyLeg}
        paymentOptions={paymentOptions}
        disabled={disabled}
        onLegChange={(patch) => onLegChange(row.rowId, onlyLeg.legId, patch)}
        onSplit={() => onSplit(row.rowId)}
      />
    );
  }
  return (
    <SplitLegsPaymentCell
      rowIndex={rowIndex}
      row={row}
      products={products}
      paymentOptions={paymentOptions}
      disabled={disabled}
      onLegChange={onLegChange}
      onAddLeg={onAddLeg}
      onRemoveLeg={onRemoveLeg}
    />
  );
};

/** One Record Individual Sales ledger row: index, per-product cells, payment, row total, remove. */
interface IndividualSaleRowViewProps {
  rowIndex: number;
  row: DeskIndividualRowDraft;
  products: ProductRow[];
  paymentOptions: DeskPaymentOption[];
  disabled: boolean;
  onQtyChange: (rowId: string, productId: string, value: string) => void;
  onLegChange: (rowId: string, legId: string, patch: Partial<DeskPaymentLegDraft>) => void;
  onSplit: (rowId: string) => void;
  onAddLeg: (rowId: string) => void;
  onRemoveLeg: (rowId: string, legId: string) => void;
  onRemove: (rowId: string) => void;
}

/** One ledger row of the individual-sales table. */
const IndividualSaleRowView: React.FC<IndividualSaleRowViewProps> = ({
  rowIndex,
  row,
  products,
  paymentOptions,
  disabled,
  onQtyChange,
  onLegChange,
  onSplit,
  onAddLeg,
  onRemoveLeg,
  onRemove,
}) => (
  <TableRow>
    <TableCell>{rowIndex + 1}</TableCell>
    {products.map((product) => (
      <TableCell key={product.productId} align="right">
        <TextField
          size="small"
          value={row.qtys[product.productId] ?? ''}
          onChange={(event) => onQtyChange(row.rowId, product.productId, event.target.value)}
          disabled={disabled}
          slotProps={{
            htmlInput: {
              'aria-label': `Row ${rowIndex + 1} ${product.productName}`,
              inputMode: 'numeric',
              min: 0,
            },
          }}
          sx={{ width: 68 }}
        />
      </TableCell>
    ))}
    <TableCell>
      <RowPaymentCell
        rowIndex={rowIndex}
        row={row}
        products={products}
        paymentOptions={paymentOptions}
        disabled={disabled}
        onLegChange={onLegChange}
        onSplit={onSplit}
        onAddLeg={onAddLeg}
        onRemoveLeg={onRemoveLeg}
      />
    </TableCell>
    <TableCell align="right">{formatCents(individualRowTotalCents(row, products))}</TableCell>
    <TableCell>
      <IconButton
        aria-label={`Remove row ${rowIndex + 1}`}
        size="small"
        onClick={() => onRemove(row.rowId)}
        disabled={disabled}
      >
        <DeleteOutline />
      </IconButton>
    </TableCell>
  </TableRow>
);

/** The Record Individual Sales table: the ledger rows, the Running Totals footer, the chips, and the buttons. */
interface IndividualEntryTableProps {
  rows: DeskIndividualRowDraft[];
  products: ProductRow[];
  paymentOptions: DeskPaymentOption[];
  plan: DeskSalesPlan;
  saving: boolean;
  onQtyChange: (rowId: string, productId: string, value: string) => void;
  onLegChange: (rowId: string, legId: string, patch: Partial<DeskPaymentLegDraft>) => void;
  onSplit: (rowId: string) => void;
  onAddLeg: (rowId: string) => void;
  onRemoveLeg: (rowId: string, legId: string) => void;
  onAddRow: () => void;
  onRemoveRow: (rowId: string) => void;
  onSave: () => void;
}

/** The default mode: zero mental math, one sale per non-empty ledger row, split payments first-class. */
const IndividualEntryTable: React.FC<IndividualEntryTableProps> = ({
  rows,
  products,
  paymentOptions,
  plan,
  saving,
  onQtyChange,
  onLegChange,
  onSplit,
  onAddLeg,
  onRemoveLeg,
  onAddRow,
  onRemoveRow,
  onSave,
}) => (
  <>
    <TableContainer component={Paper} variant="outlined">
      <Table size="small" aria-label="Individual sales entry">
        <TableHead>
          <TableRow>
            <TableCell>#</TableCell>
            {products.map((product) => (
              <TableCell key={product.productId} align="right">
                {`${product.productName} ${formatCents(product.priceCents)}`}
              </TableCell>
            ))}
            <TableCell>Payment</TableCell>
            <TableCell align="right">Total</TableCell>
            <TableCell />
          </TableRow>
        </TableHead>
        <TableBody>
          {rows.map((row, rowIndex) => (
            <IndividualSaleRowView
              key={row.rowId}
              rowIndex={rowIndex}
              row={row}
              products={products}
              paymentOptions={paymentOptions}
              disabled={saving}
              onQtyChange={onQtyChange}
              onLegChange={onLegChange}
              onSplit={onSplit}
              onAddLeg={onAddLeg}
              onRemoveLeg={onRemoveLeg}
              onRemove={onRemoveRow}
            />
          ))}
        </TableBody>
        <TableFooter>
          <TableRow sx={{ backgroundColor: 'action.hover' }}>
            <TableCell>Running Totals</TableCell>
            {products.map((product) => (
              <TableCell key={product.productId} align="right">
                {plan.totalsByProduct[product.productId] ?? 0}
              </TableCell>
            ))}
            <TableCell />
            <TableCell align="right">{formatCents(plan.grandTotalCents)}</TableCell>
            <TableCell />
          </TableRow>
        </TableFooter>
      </Table>
    </TableContainer>
    <PaymentTotalChips plan={plan} paymentOptions={paymentOptions} />
    <Stack direction="row" spacing={1} alignItems="center" justifyContent="space-between">
      <Button variant="outlined" size="small" onClick={onAddRow} disabled={saving}>
        + Add Row
      </Button>
      <Button variant="contained" onClick={onSave} disabled={saving}>
        Save Individual Sales
      </Button>
    </Stack>
  </>
);

/** One Products Sold row: name, price, open allocation left, the qty cell, and the line total. */
interface TalliedProductRowProps {
  product: ProductRow;
  /** The open allocation remaining, or null once the event is finalized. */
  remaining: number | null;
  value: string;
  disabled: boolean;
  onQtyChange: (productId: string, value: string) => void;
}

/** One product row of the tally grid: the qty cell carries no numeric placeholder. */
const TalliedProductRow: React.FC<TalliedProductRowProps> = ({ product, remaining, value, disabled, onQtyChange }) => (
  <TableRow>
    <TableCell>{product.productName}</TableCell>
    <TableCell align="right">{formatCents(product.priceCents)}</TableCell>
    <TableCell align="right">{remaining === null ? '—' : remaining}</TableCell>
    <TableCell align="right">
      <TextField
        size="small"
        value={value}
        onChange={(event) => onQtyChange(product.productId, event.target.value)}
        disabled={disabled}
        slotProps={{
          htmlInput: {
            'aria-label': `Qty sold for ${product.productName}`,
            inputMode: 'numeric',
            min: 0,
          },
        }}
        sx={{ width: 72 }}
      />
    </TableCell>
    <TableCell align="right">{formatCents(positiveQty(parseDeskQuantity(value)) * product.priceCents)}</TableCell>
  </TableRow>
);

/** The Products Sold table: the quantity grid with live line totals and the Sales Total footer. */
interface TalliedProductsTableProps {
  products: ProductRow[];
  productQtys: Record<string, string>;
  checkAllocations: boolean;
  remainingByProduct: Record<string, number>;
  plan: DeskTalliedPlan;
  saving: boolean;
  onQtyChange: (productId: string, value: string) => void;
}

/** The tally grid: one qty cell per product, Other-free, with the live Sales Total footer. */
const TalliedProductsTable: React.FC<TalliedProductsTableProps> = ({
  products,
  productQtys,
  checkAllocations,
  remainingByProduct,
  plan,
  saving,
  onQtyChange,
}) => (
  <TableContainer component={Paper} variant="outlined">
    <Table size="small" aria-label="Tallied products sold">
      <TableHead>
        <TableRow>
          <TableCell>Product</TableCell>
          <TableCell align="right">Price</TableCell>
          <TableCell align="right">Left</TableCell>
          <TableCell align="right">Qty Sold</TableCell>
          <TableCell align="right">Line Total</TableCell>
        </TableRow>
      </TableHead>
      <TableBody>
        {products.map((product) => (
          <TalliedProductRow
            key={product.productId}
            product={product}
            remaining={checkAllocations ? remainingByProduct[product.productId] ?? 0 : null}
            value={productQtys[product.productId] ?? ''}
            disabled={saving}
            onQtyChange={onQtyChange}
          />
        ))}
      </TableBody>
      <TableFooter>
        <TableRow sx={{ backgroundColor: 'action.hover' }}>
          <TableCell>Sales Total</TableCell>
          <TableCell />
          <TableCell />
          <TableCell align="right">{plan.totalUnits}</TableCell>
          <TableCell align="right">{formatCents(plan.grandTotalCents)}</TableCell>
        </TableRow>
      </TableFooter>
    </Table>
  </TableContainer>
);

/** One Payments Collected row: the method label, its dollar cell, Other's inline details, and Fill remaining. */
interface TalliedPaymentRowProps {
  option: DeskPaymentOption;
  plan: DeskTalliedPlan;
  value: string;
  otherDetails: string;
  disabled: boolean;
  onAmountChange: (code: string, value: string) => void;
  onOtherDetailsChange: (value: string) => void;
  onFillRemaining: (code: string) => void;
}

/** One method row of the payments grid; the Other row carries its own details field once Other has money. */
const TalliedPaymentRow: React.FC<TalliedPaymentRowProps> = ({
  option,
  plan,
  value,
  otherDetails,
  disabled,
  onAmountChange,
  onOtherDetailsChange,
  onFillRemaining,
}) => {
  const showOtherDetails = option.code === OTHER_PAYMENT_CODE && plan.hasOtherPayment;
  return (
    <TableRow>
      <TableCell>{option.label}</TableCell>
      <TableCell align="right">
        <Stack spacing={0.5} alignItems="flex-end">
          <TextField
            size="small"
            value={value}
            onChange={(event) => onAmountChange(option.code, event.target.value)}
            disabled={disabled}
            slotProps={{ htmlInput: { 'aria-label': `Amount for ${option.label}`, inputMode: 'decimal' } }}
            sx={{ width: 96 }}
          />
          {showOtherDetails && (
            <TextField
              size="small"
              label="Other Payment Details"
              required
              value={otherDetails}
              onChange={(event) => onOtherDetailsChange(event.target.value)}
              disabled={disabled}
              slotProps={{ htmlInput: { 'aria-label': 'Other Payment Details' } }}
            />
          )}
        </Stack>
      </TableCell>
      <TableCell align="right">
        <Button
          size="small"
          aria-label={`Fill remaining for ${option.label}`}
          disabled={disabled || plan.remainingPaymentCents <= 0}
          onClick={() => onFillRemaining(option.code)}
        >
          Fill remaining
        </Button>
      </TableCell>
    </TableRow>
  );
};

/** The Payments Collected table: one dollar row per payment option, Other last. */
interface TalliedPaymentsTableProps {
  paymentOptions: DeskPaymentOption[];
  plan: DeskTalliedPlan;
  paymentAmounts: Record<string, string>;
  otherDetails: string;
  saving: boolean;
  onAmountChange: (code: string, value: string) => void;
  onOtherDetailsChange: (value: string) => void;
  onFillRemaining: (code: string) => void;
}

/** The payments grid the tallied mode collects dollar amounts into. */
const TalliedPaymentsTable: React.FC<TalliedPaymentsTableProps> = ({
  paymentOptions,
  plan,
  paymentAmounts,
  otherDetails,
  saving,
  onAmountChange,
  onOtherDetailsChange,
  onFillRemaining,
}) => (
  <TableContainer component={Paper} variant="outlined">
    <Table size="small" aria-label="Tallied payments collected">
      <TableHead>
        <TableRow>
          <TableCell>Payment Method</TableCell>
          <TableCell align="right">Amount ($)</TableCell>
          <TableCell />
        </TableRow>
      </TableHead>
      <TableBody>
        {paymentOptions.map((option) => (
          <TalliedPaymentRow
            key={option.code}
            option={option}
            plan={plan}
            value={paymentAmounts[option.code] ?? ''}
            otherDetails={otherDetails}
            disabled={saving}
            onAmountChange={onAmountChange}
            onOtherDetailsChange={onOtherDetailsChange}
            onFillRemaining={onFillRemaining}
          />
        ))}
      </TableBody>
    </Table>
  </TableContainer>
);

/** The live balance bar: the sales total, the payments total, and the balance status chip. */
const TalliedBalanceBar: React.FC<{ plan: DeskTalliedPlan }> = ({ plan }) => {
  const chipLabel = talliedBalanceChipLabel(plan);
  return (
    <Stack direction="row" spacing={2} alignItems="center" useFlexGap flexWrap="wrap">
      <Typography variant="body2">{`Sales Total: ${formatCents(plan.grandTotalCents)}`}</Typography>
      <Typography variant="body2">{`Payments Total: ${formatCents(plan.paymentsTotalCents)}`}</Typography>
      {chipLabel !== null && (
        <Chip size="small" color={plan.remainingPaymentCents === 0 ? 'success' : 'warning'} label={chipLabel} />
      )}
    </Stack>
  );
};

/**
 * The panel's alerts on the two validation channels plus the mutation
 * failure: a dismissible error (batchError is reserved for it), the live
 * impossible-input refusal (renders and clears itself as the user edits),
 * or - only after a Save click - the submit-time refusal (missing Other
 * details, a split balance mismatch, the empty-batch hint), which clears
 * automatically on any edit or mode switch.
 */
const BatchAlert: React.FC<{
  batchError: string | null;
  livePlanError: string | null;
  submitError: string | null;
  onDismiss: () => void;
}> = ({ batchError, livePlanError, submitError, onDismiss }) => {
  if (batchError !== null) {
    return (
      <Alert severity="error" onClose={onDismiss}>
        {batchError}
      </Alert>
    );
  }
  const validationError = livePlanError ?? submitError;
  if (validationError !== null) {
    return <Alert severity="warning">{validationError}</Alert>;
  }
  return null;
};

/**
 * The batch failure message: what saved and what stays when the batch
 * stopped mid-way, and the plain "could not save" when nothing did. It
 * must never claim "no sales were saved" - a retry of a batch that had
 * already partially saved (e.g. after an ambiguous timeout) would then
 * contradict the sales on the server. `getErrorMessage` reads the message
 * from every shape the mutation can hand back: Apollo's GraphQL-error
 * objects (v4's `CombinedGraphQLErrors` and the plain `{ errors: [...] }`
 * shape), standard Errors, and bare string rejections.
 */
const batchErrorMessage = (caught: unknown, saved: number, total: number): string => {
  const detail = getErrorMessage(caught, 'the write failed');
  if (saved === 0) {
    return `Could not save: ${detail}`;
  }
  return `Saved ${saved} of ${total} sales. The remaining ${total - saved} stay in the form — fix or save again to retry: ${detail}`;
};

/** The Sales Desk quick-entry panel: Record Individual Sales and Record Tallied Totals modes over one batch commit loop. */
export const SalesDeskBatchPanel: React.FC<SalesDeskBatchPanelProps> = ({
  event,
  catalogProducts,
  unitPaymentMethods,
  allocations,
  onChanged,
  externalBusy,
  onBusyChange,
}) => {
  const [mode, setMode] = useState<DeskMode>('individual');
  const [rows, setRows] = useState<DeskIndividualRowDraft[]>(blankIndividualRows);
  const [talliedDraft, setTalliedDraft] = useState<DeskTalliedDraft>(blankTalliedDraft);
  const [batchError, setBatchError] = useState<string | null>(null);
  const [showSubmitError, setShowSubmitError] = useState(false);
  const [running, setRunning] = useState(false);
  const [refreshing, setRefreshing] = useState(false);

  const [createSale, { loading: saving }] = useMutation<GqlCreateShowAndSellSaleMutation>(CREATE_SHOW_AND_SELL_SALE);

  /** StrictMode-safe mounted guard: the effect body re-arms it after a simulated remount. */
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  /** One attempt record per draft entry (a ledger row id or the tallied draft). */
  const entryAttemptRef = useRef<Map<string, EntryAttempt>>(new Map());

  const paymentOptions = useMemo(() => orderSalesPaymentOptions(unitPaymentMethods), [unitPaymentMethods]);
  const remainingByProduct = useMemo(
    () => openRemainingByProduct(allocations, catalogProducts),
    [allocations, catalogProducts],
  );
  const checkAllocations = !event.latestFinalizationId;

  const individualPlan = useMemo(
    () => buildIndividualSalesPlan(rows, catalogProducts, remainingByProduct, checkAllocations),
    [rows, catalogProducts, remainingByProduct, checkAllocations],
  );
  const talliedPlan = useMemo(
    () => buildTalliedTotalsPlan(talliedDraft, catalogProducts, paymentOptions, remainingByProduct, checkAllocations),
    [talliedDraft, catalogProducts, paymentOptions, remainingByProduct, checkAllocations],
  );
  const activePlan = mode === 'individual' ? individualPlan : talliedPlan;

  // `running` holds the gate across the whole batch (including the gaps
  // between sequential mutations, where `saving` flickers false); a pending
  // `onChanged()` refresh or a sibling dialog write keeps it shut too.
  const panelBusy = panelBusyFor(saving, running, refreshing, externalBusy);

  // Gate the section's Correct/Void buttons while the panel is busy, and
  // clear the flag if the panel unmounts while busy.
  useEffect(() => {
    onBusyChange?.(panelBusy);
    return () => {
      onBusyChange?.(false);
    };
  }, [panelBusy, onBusyChange]);

  /** Runs a state update only while the panel is still mounted. */
  const updateIfMounted = (update: () => void): void => {
    if (mountedRef.current) {
      update();
    }
  };

  /**
   * Fire-and-forget the parent refresh from an UNMOUNTED panel: the
   * committed sales still notify the parent so it never keeps working from
   * a stale dataset, but no panel state follows - and a rejecting
   * `onChanged()` must be swallowed here instead of escaping as an
   * unhandled promise rejection.
   */
  const notifyChangedSafely = (): void => {
    void Promise.resolve()
      .then(() => onChanged())
      .catch(() => undefined);
  };

  /**
   * Any draft edit or mode switch clears the stale batch error and the
   * submit-time refusal: batchError is reserved for mutation failures, a
   * live refusal lives (and dies) as live validation, and a submit-time
   * refusal only re-renders after the next Save click.
   */
  const clearDraftErrors = (): void => {
    setBatchError(null);
    setShowSubmitError(false);
  };

  const updateRowQty = (rowId: string, productId: string, value: string): void => {
    clearDraftErrors();
    setRows((previous) =>
      previous.map((row) => (row.rowId === rowId ? { ...row, qtys: { ...row.qtys, [productId]: value } } : row)),
    );
  };

  const updateLeg = (rowId: string, legId: string, patch: Partial<DeskPaymentLegDraft>): void => {
    clearDraftErrors();
    setRows((previous) =>
      previous.map((row) =>
        row.rowId === rowId
          ? { ...row, payments: row.payments.map((leg) => (leg.legId === legId ? { ...leg, ...patch } : leg)) }
          : row,
      ),
    );
  };

  const handleSplitLeg = (rowId: string): void => {
    clearDraftErrors();
    setRows((previous) =>
      previous.map((row) => (row.rowId === rowId ? { ...row, payments: splitRowLegs(row, paymentOptions) } : row)),
    );
  };

  const handleAddLeg = (rowId: string): void => {
    clearDraftErrors();
    setRows((previous) =>
      previous.map((row) =>
        row.rowId === rowId ? { ...row, payments: addRowLegs(row, paymentOptions, catalogProducts) } : row,
      ),
    );
  };

  const handleRemoveLeg = (rowId: string, legId: string): void => {
    clearDraftErrors();
    setRows((previous) =>
      previous.map((row) =>
        row.rowId === rowId ? { ...row, payments: row.payments.filter((leg) => leg.legId !== legId) } : row,
      ),
    );
  };

  const handleRemoveRow = (rowId: string): void => {
    clearDraftErrors();
    // The deleted row's attempt record must not survive: replaying its key
    // against a payload the user abandoned would resurrect a stale write.
    entryAttemptRef.current.delete(rowId);
    setRows((previous) => previous.filter((row) => row.rowId !== rowId));
  };

  const handleAddRow = (): void => {
    clearDraftErrors();
    setRows((previous) => [...previous, blankIndividualRow()]);
  };

  const updateProductQty = (productId: string, value: string): void => {
    clearDraftErrors();
    setTalliedDraft((previous) => ({ ...previous, productQtys: { ...previous.productQtys, [productId]: value } }));
  };

  const updatePaymentAmount = (code: string, value: string): void => {
    clearDraftErrors();
    setTalliedDraft((previous) => ({ ...previous, paymentAmounts: { ...previous.paymentAmounts, [code]: value } }));
  };

  const updateOtherDetails = (value: string): void => {
    clearDraftErrors();
    setTalliedDraft((previous) => ({ ...previous, otherDetails: value }));
  };

  /** Fill remaining: the option's current cents plus what the tally still owes. */
  const fillRemainingAmount = (code: string): void => {
    clearDraftErrors();
    const current = positiveCents(parseDollarAmountToCents(talliedDraft.paymentAmounts[code] ?? ''));
    const target = formatCentsForInput(current + talliedPlan.remainingPaymentCents);
    setTalliedDraft((previous) => ({ ...previous, paymentAmounts: { ...previous.paymentAmounts, [code]: target } }));
  };

  /**
   * Clears the SUBMITTED mode's draft when a batch finishes cleanly and
   * leaves the other mode's in-progress draft alone: committing Individual
   * Sales must not wipe a half-entered Tallied tally, and committing
   * Tallied Totals must not wipe in-progress ledger rows. The attempt map
   * gets the same mode-scoped treatment: the commit loop already deletes
   * each committed entry's record as its sale lands, so what a clean finish
   * leaves behind is only the OTHER mode's preserved ambiguous-timeout
   * records - wiping them would force a fresh (key, version) on an entry
   * whose commit outcome is still unknown. This mode's records are the
   * stale leftovers (entries committed, or rows emptied after an ambiguous
   * failure) and are pruned here.
   */
  const resetModeDraft = (submittedMode: DeskMode): void => {
    if (submittedMode === 'tallied') {
      entryAttemptRef.current.delete('tallied');
    } else {
      for (const key of entryAttemptRef.current.keys()) {
        if (key !== 'tallied') {
          entryAttemptRef.current.delete(key);
        }
      }
    }
    if (submittedMode === 'individual') {
      setRows(blankIndividualRows());
    } else {
      setTalliedDraft(blankTalliedDraft());
    }
  };

  /**
   * Resolves one entry's attempt record, keyed by its draft groupKey (a
   * ledger row id or the tallied draft) - never by payload content: two
   * identical drafts in one batch (two Cash rows) are two distinct logical
   * writes and must get distinct keys. An unchanged payload replays its key
   * AND the expectedEventVersion its previous attempt used - the exact-replay
   * contract for AMBIGUOUS failures (anything outside
   * `isDefinitivePreCommitRejection`'s allowlist, commit outcome unknown),
   * which the backend's replay cache answers cleanly. A fresh groupKey, an
   * edited payload, or a record dropped after a DEFINITIVE backend rejection
   * (no `IDEM#` marker was stored) mints a fresh key against the current
   * `event.version`.
   */
  const resolveAttempt = (
    entry: DeskSaleEntry,
    fallbackVersion: number,
  ): { key: string; expectedEventVersion: number } => {
    const fingerprint = JSON.stringify([entry.payments, entry.lineItems]);
    const existing = entryAttemptRef.current.get(entry.groupKey);
    if (existing !== undefined && existing.fingerprint === fingerprint) {
      const expectedEventVersion = existing.attemptedVersion ?? fallbackVersion;
      existing.attemptedVersion = expectedEventVersion;
      return { key: existing.key, expectedEventVersion };
    }
    const key = createIdempotencyKey();
    entryAttemptRef.current.set(entry.groupKey, { fingerprint, key, attemptedVersion: fallbackVersion });
    return { key, expectedEventVersion: fallbackVersion };
  };

  /**
   * Drops the failed entry's attempt record when the backend rejected it
   * DEFINITIVELY (`isDefinitivePreCommitRejection`'s fail-safe allowlist:
   * CONFLICT, RESOURCE_BUSY, INVALID_INPUT, ...): the transaction never
   * committed, so no idempotency marker was stored, and replaying the frozen
   * (key, expectedEventVersion) against the refetched event version could
   * only fail the same OCC check again - wedging the entry. Everything else
   * - `DATABASE_ERROR`, `Lambda:Timeout`, `Lambda:Unhandled`, 5xx, unknown
   * codes, and transport errors - defaults to ambiguous and keeps its record
   * for an exact replay.
   */
  const clearAttemptIfDefinitive = (groupKey: string, failure: unknown): void => {
    if (isDefinitivePreCommitRejection(failure)) {
      entryAttemptRef.current.delete(groupKey);
    }
  };

  const commitEntry = async (
    entry: DeskSaleEntry,
    expectedEventVersion: number,
    idempotencyKey: string,
  ): Promise<void> => {
    const result = await createSale({
      variables: {
        input: {
          showAndSellId: event.showAndSellId,
          payments: entry.payments,
          lineItems: entry.lineItems,
          expectedEventVersion,
          idempotencyKey,
        },
      },
    });
    if (result.error !== undefined) {
      // Throw the structured error itself (Apollo's GraphQL-error object),
      // never a re-wrapped bare Error: `commitBatch` classifies it through
      // `isDefinitivePreCommitRejection` to tell a definitive backend
      // rejection (no `IDEM#` marker stored) from an ambiguous failure.
      throw result.error;
    }
  };

  /**
   * Commits one entry, returning the caught failure (null on success) so the
   * batch loop stays free of try/catch branches. The failure carries
   * Apollo's structured GraphQL metadata intact, so `commitBatch` can
   * classify it: a definitive backend rejection drops the entry's attempt
   * record for a fresh (key, version) retry, while an ambiguous failure
   * keeps the frozen pair, so the retry replays the exact same key and
   * version even if `event.version` moved on in the meantime.
   */
  const commitEntrySafely = async (
    entry: DeskSaleEntry,
    attempt: { key: string; expectedEventVersion: number },
  ): Promise<unknown> => {
    try {
      await commitEntry(entry, attempt.expectedEventVersion, attempt.key);
      return null;
    } catch (caught) {
      return caught;
    }
  };

  /** Reports a post-batch refresh failure without overwriting an earlier write failure. */
  const reportRefreshFailure = (caught: unknown, hadWriteFailure: boolean): void => {
    if (!hadWriteFailure) {
      updateIfMounted(() =>
        setBatchError(
          `Saved, but refreshing the event failed. Refresh before retrying: ${getErrorMessage(caught, 'the refresh failed')}`,
        ),
      );
    }
  };

  /**
   * Refreshes the parent dataset with the panel in its refreshing state (so
   * every busy gate stays shut until the fresh data lands). An unmounted
   * panel leaves no state behind, but committed sales still fire the refresh
   * so the parent never keeps working from a stale dataset.
   */
  const refreshAfterBatch = async (savedCount: number, hadWriteFailure: boolean): Promise<void> => {
    if (!mountedRef.current) {
      if (savedCount > 0) {
        notifyChangedSafely();
      }
      return;
    }
    setRefreshing(true);
    try {
      await Promise.resolve(onChanged());
    } catch (caught) {
      reportRefreshFailure(caught, hadWriteFailure);
    } finally {
      if (mountedRef.current) {
        setRefreshing(false);
      }
    }
  };

  /**
   * Commits the planned sales sequentially, each at the locally advancing
   * `expectedEventVersion`, clearing every committed entry (and its attempt
   * record) from the draft as it lands. A mid-batch failure keeps the unsaved
   * entries in the draft, refreshes via `onChanged()`, and explains the saved
   * count without ever claiming nothing saved; it also drops the failed
   * entry's attempt record when the rejection was definitive, so the retry
   * mints a fresh (key, version) against the refetched event. A clean finish
   * resets the submitted mode's draft - the other mode's in-progress draft
   * survives - and calls `onChanged()` once. Every post-await state
   * write is guarded by the mounted ref.
   */
  const commitBatch = async (
    plan: DeskSalesPlan,
    submittedMode: DeskMode,
    clearEntry: (groupKey: string) => void,
  ): Promise<void> => {
    let nextVersion = event.version;
    let saved = 0;
    for (const entry of plan.sales) {
      if (!mountedRef.current) {
        if (saved > 0) {
          notifyChangedSafely();
        }
        return;
      }
      const attempt = resolveAttempt(entry, nextVersion);
      const failure = await commitEntrySafely(entry, attempt);
      if (failure !== null) {
        clearAttemptIfDefinitive(entry.groupKey, failure);
        updateIfMounted(() => setBatchError(batchErrorMessage(failure, saved, plan.sales.length)));
        await refreshAfterBatch(saved, true);
        return;
      }
      // An ambiguous replay can commit at a version BELOW the refetched
      // `event.version`; the local cursor must never move backwards, or the
      // next entry would send a stale expectedEventVersion.
      nextVersion = Math.max(nextVersion, attempt.expectedEventVersion + 1);
      saved += 1;
      entryAttemptRef.current.delete(entry.groupKey);
      updateIfMounted(() => clearEntry(entry.groupKey));
    }
    updateIfMounted(() => {
      setBatchError(null);
      setShowSubmitError(false);
      resetModeDraft(submittedMode);
    });
    await refreshAfterBatch(saved, false);
  };

  /**
   * Runs one batch under the `running` gate: the gate holds across the whole
   * batch and is released even when the panel unmounted mid-batch (the
   * release itself is mounted-guarded, so no state write escapes).
   */
  const runBatch = async (
    plan: DeskSalesPlan,
    submittedMode: DeskMode,
    clearEntry: (groupKey: string) => void,
  ): Promise<void> => {
    setRunning(true);
    try {
      await commitBatch(plan, submittedMode, clearEntry);
    } finally {
      updateIfMounted(() => setRunning(false));
    }
  };

  /** Clears one committed ledger row from the draft as its sale lands. */
  const clearIndividualRow = (rowId: string): void => {
    setRows((previous) => previous.filter((row) => row.rowId !== rowId));
  };

  /** Clears the tallied draft as its single sale lands. */
  const clearTalliedDraft = (): void => {
    setTalliedDraft(blankTalliedDraft());
  };

  const handleSubmit = (): void => {
    const plan = activePlan;
    /* v8 ignore start -- Defense-in-depth busy gate: the disabled attribute
       already blocks the DOM from delivering a click while busy, so this
       early return is unreachable in jsdom - it guards states the DOM cannot
       express (a stale-closure dispatch racing a just-latched busy flag). */
    if (panelBusy) {
      return;
    }
    /* v8 ignore stop */
    if (plan.error !== null) {
      // The submit-time refusal (missing Other details, a split balance
      // mismatch, the empty-batch hint) renders only now and clears on the
      // next edit; live refusals already render on their own channel.
      setShowSubmitError(true);
      return;
    }
    clearDraftErrors();
    void runBatch(plan, mode, mode === 'individual' ? clearIndividualRow : clearTalliedDraft);
  };

  const handleModeChange = (_event: React.MouseEvent<HTMLElement>, next: DeskMode | null): void => {
    if (next !== null) {
      clearDraftErrors();
      setMode(next);
    }
  };

  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Stack spacing={2}>
        <Stack
          direction="row"
          spacing={1}
          alignItems="center"
          justifyContent="space-between"
          flexWrap="wrap"
          useFlexGap
        >
          <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
            Quick Entry
          </Typography>
          <ToggleButtonGroup size="small" exclusive value={mode} onChange={handleModeChange} disabled={panelBusy}>
            <ToggleButton value="individual">Record Individual Sales</ToggleButton>
            <ToggleButton value="tallied">Record Tallied Totals</ToggleButton>
          </ToggleButtonGroup>
        </Stack>

        <BatchAlert
          batchError={batchError}
          livePlanError={activePlan.liveError}
          submitError={showSubmitError ? activePlan.submitError : null}
          onDismiss={() => setBatchError(null)}
        />

        {mode === 'individual' ? (
          <IndividualEntryTable
            rows={rows}
            products={catalogProducts}
            paymentOptions={paymentOptions}
            plan={individualPlan}
            saving={panelBusy}
            onQtyChange={updateRowQty}
            onLegChange={updateLeg}
            onSplit={handleSplitLeg}
            onAddLeg={handleAddLeg}
            onRemoveLeg={handleRemoveLeg}
            onAddRow={handleAddRow}
            onRemoveRow={handleRemoveRow}
            onSave={handleSubmit}
          />
        ) : (
          <>
            <TalliedProductsTable
              products={catalogProducts}
              productQtys={talliedDraft.productQtys}
              checkAllocations={checkAllocations}
              remainingByProduct={remainingByProduct}
              plan={talliedPlan}
              saving={panelBusy}
              onQtyChange={updateProductQty}
            />
            <TalliedPaymentsTable
              paymentOptions={paymentOptions}
              plan={talliedPlan}
              paymentAmounts={talliedDraft.paymentAmounts}
              otherDetails={talliedDraft.otherDetails}
              saving={panelBusy}
              onAmountChange={updatePaymentAmount}
              onOtherDetailsChange={updateOtherDetails}
              onFillRemaining={fillRemainingAmount}
            />
            <TalliedBalanceBar plan={talliedPlan} />
            <Stack direction="row" justifyContent="flex-end">
              <Button variant="contained" onClick={handleSubmit} disabled={panelBusy}>
                Save Tallied Totals
              </Button>
            </Stack>
          </>
        )}
      </Stack>
    </Paper>
  );
};