/**
 * SalesDeskBatchPanel - the Show & Sell Sales Desk quick-entry panel
 * (Option C: unified vertical product table, explicit mode choice, built
 * for 24-product booth sheets).
 *
 * Two entry modes feed one planned sale, and NEITHER is pre-selected: the
 * panel opens on a plain-English instruction plus two explicit mode cards
 * (Record Tallied Totals / Record Individual Sales) and a dashed prompt,
 * and no entry form, product table, or Save button exists until a mode is
 * picked. The mode cards report their state with `aria-pressed` and a
 * small Selected/Select chip; picking a mode opens the shared two-column
 * layout (product table left, payment card right).
 *
 * - **Record Individual Sales**: one customer sale at a time. The unified
 *   vertical product table (Product | Left | Qty | Total - no unit-price
 *   column) collects per-product quantities; the right card lists the
 *   selected items, collects payment (one method button per option, or
 *   Split Payment's first-class legs that must balance the sale total
 *   exactly), and saves with ONE `CREATE_SHOW_AND_SELL_SALE` carrying
 *   `payments` - never the top-level `paymentMethodCode` shorthand.
 * - **Record Tallied Totals**: the same product table (Qty Sold column)
 *   plus a Payments Collected grid (one dollar row per payment option,
 *   Other last, each with a Fill button and inline Other details while
 *   Other carries money). Saves as ONE walk-up sale whose `payments` legs
 *   split the sales total across the entered methods.
 *
 * Both the search filter and the At Booth / All allocation filter (shown
 * only while the event is pre-finalized and its open allocation is
 * partial) narrow the visible rows through `filterDeskProducts`; the
 * drafts keep every product's quantity, so filtering never loses an
 * entry. An empty filter result renders one centered refusal row.
 *
 * The panel pre-validates the whole sale through the pure helpers in
 * `lib/salesDeskMath.ts` before the mutation goes out, then commits ONE
 * sale per Save at the event's current `expectedEventVersion`. Both
 * validation channels are preserved: `liveError` (impossible inputs -
 * invalid quantity or dollar text, a duplicate method, oversized Other
 * details, the backend caps, aggregate allocation overflow) renders while
 * the user types; `submitError` (missing Other details, split balance
 * mismatches, the empty-batch hint) renders ONLY after a Save click and
 * clears automatically on any edit or mode switch. A mutation failure
 * replaces both as a dismissible error alert.
 *
 * Idempotency is mode-scoped: the attempt map is keyed by the planned
 * sale's groupKey (`'individual'` or `'tallied'`), never by payload
 * content. An unchanged payload replays its frozen (key,
 * expectedEventVersion) pair - the exact-replay contract for AMBIGUOUS
 * failures (anything outside `isDefinitivePreCommitRejection`'s
 * fail-safe allowlist, commit outcome unknown), which the backend's
 * replay cache answers cleanly. A DEFINITIVE backend rejection (no
 * `IDEM#` marker was stored) drops ONLY that mode's attempt record so
 * the retry mints a FRESH pair against the refetched event version; an
 * edited payload or the other mode's records always survive. Clearing the
 * Individual draft abandons its preserved record for the same reason: a
 * new customer's identical purchase must never replay a stale pair. A
 * preserved exact replay also bypasses the allocation overflow gate - a
 * timed-out sale may have committed server-side, and the refresh can
 * legitimately report fewer remaining units - while any edit re-engages
 * the gate immediately. A clean
 * commit resets ONLY the submitted mode's draft and deletes ONLY that
 * mode's attempt record, so a half-entered draft in the other mode (and
 * its preserved ambiguous-timeout record) rides through untouched.
 * `onChanged()` fires once per completed save; the panel stays busy
 * (gating its own Save, the mode cards, and - through `onBusyChange` -
 * the section's Correct and Void buttons) until a possibly-async
 * `onChanged()` refresh settles, so overlapping writes can never race
 * `expectedEventVersion`.
 *
 * The individual draft's quantity field is named `qtys` (per the Sales
 * Desk UX spec); it is not a dictionary word.
 * cspell:ignore qtys
 */

import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useMutation } from '@apollo/client/react';
import type { SxProps, Theme } from '@mui/material/styles';
import {
  Alert,
  Box,
  Button,
  ButtonBase,
  Chip,
  IconButton,
  MenuItem,
  Paper,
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
import CallSplitIcon from '@mui/icons-material/CallSplit';
import DeleteOutline from '@mui/icons-material/DeleteOutline';

import { CREATE_SHOW_AND_SELL_SALE } from '../../lib/showAndSellGraphql';
import { getErrorMessage, isDefinitivePreCommitRejection } from '../../lib/api-utils';
import { createIdempotencyKey } from '../../lib/idempotency';
import { formatCents } from '../../lib/money';
import {
  buildIndividualSalePlan,
  buildTalliedTotalsPlan,
  countAllocatedProducts,
  filterDeskProducts,
  formatCentsForInput,
  hasPartialBoothAllocation,
  orderSalesPaymentOptions,
  parseDeskQuantity,
  parseDollarAmountToCents,
  MAX_DESK_SALE_PAYMENTS,
  OTHER_PAYMENT_CODE,
} from '../../lib/salesDeskMath';
import type {
  DeskIndividualSaleDraft,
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

/** The two quick-entry modes; neither is selected until the user picks one. */
type DeskMode = 'individual' | 'tallied';

/** One mode's in-flight attempt record, keyed by the planned sale's groupKey. */
interface EntryAttempt {
  /** The payload fingerprint the key and version were minted for. */
  fingerprint: string;
  /** The idempotency key every attempt of this unchanged payload replays. */
  key: string;
  /** The expectedEventVersion the last attempt used; set on the first attempt. */
  attemptedVersion: number | null;
}

/** The payload fingerprint an attempt record keys on: its payments and line items, in order. */
const entryFingerprint = (entry: DeskSaleEntry): string => JSON.stringify([entry.payments, entry.lineItems]);

/**
 * True when the candidate plan is the exact single sale a preserved
 * ambiguous-attempt fingerprinted: the retry contract's "unchanged
 * payload" test, read from render-safe state so the plan builders can
 * bypass the allocation overflow gate for it (a timed-out sale may have
 * committed server-side, and the refresh can legitimately report fewer
 * remaining units).
 */
const isExactReplayFor = (candidatePlan: DeskSalesPlan, savedFingerprint: string | null): boolean =>
  savedFingerprint !== null &&
  candidatePlan.sales.length === 1 &&
  entryFingerprint(candidatePlan.sales[0]) === savedFingerprint;

/** One live balance status chip: label plus its semantic color and variant. */
interface BalanceChip {
  label: string;
  color: 'success' | 'warning';
  variant: 'filled' | 'outlined';
}

/** One selected product line of the individual sale's summary list. */
interface SelectedItem {
  product: ProductRow;
  qty: number;
}

export interface SalesDeskBatchPanelProps {
  event: EventRow;
  catalogProducts: ProductRow[];
  unitPaymentMethods: PaymentMethodRow[];
  allocations: AllocationRow[];
  /**
   * Refreshes the dataset after a completed save or a failed one.
   * May be async; the panel stays busy until the returned value settles.
   */
  onChanged: () => void | Promise<unknown>;
  /** True while a sibling write (the correct/void dialogs) is in flight. */
  externalBusy?: boolean;
  /** Reports the panel's own busy state so the section can gate sibling writes. */
  onBusyChange?: (busy: boolean) => void;
}

/** Module-level leg counter so every payment leg gets a distinct id. */
let legSequence = 0;

/** A fresh payment leg: blank amount and details on the given method. */
const blankLeg = (paymentCode: string): DeskPaymentLegDraft => {
  legSequence += 1;
  return { legId: `desk-leg-${legSequence}`, paymentCode, amountRaw: '', otherDetails: '' };
};

/** A fresh Record Individual Sales draft: blank quantities, one Cash leg. */
const blankIndividualDraft = (): DeskIndividualSaleDraft => ({ qtys: {}, payments: [blankLeg('CASH')] });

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

/** The cents sum of a split sale's legs, ignoring blank and invalid cells. */
const legAmountCentsSum = (legs: DeskPaymentLegDraft[]): number =>
  legs.reduce((sum, leg) => sum + positiveCents(parseDollarAmountToCents(leg.amountRaw)), 0);

/** The first payment option no leg of the sale uses yet, or null when every option is used. */
const nextUnusedOptionCode = (legs: DeskPaymentLegDraft[], options: DeskPaymentOption[]): string | null => {
  const used = new Set(legs.map((leg) => leg.paymentCode));
  const next = options.find((option) => !used.has(option.code));
  return next === undefined ? null : next.code;
};

/** True when two positive-amount split legs target the same payment method code. */
const hasDuplicateActiveLegCode = (legs: ReadonlyArray<DeskPaymentLegDraft>): boolean => {
  const seen = new Set<string>();
  for (const leg of legs) {
    if (positiveCents(parseDollarAmountToCents(leg.amountRaw)) > 0) {
      /* v8 ignore start -- Unreachable: the lib's legLiveError already refuses
         duplicate active codes (a non-null liveError) before
         legsValidForBalance consults this defense-in-depth check, so the
         duplicate return never fires on a plan with a null liveError. */
      if (seen.has(leg.paymentCode)) {
        return true;
      }
      /* v8 ignore stop */
      seen.add(leg.paymentCode);
    }
  }
  return false;
};

/** The catalog products with a positive entered qty, in catalog order. */
const selectedItemsFor = (qtys: Record<string, string>, products: ProductRow[]): SelectedItem[] =>
  products.flatMap((product) => {
    const qty = positiveQty(parseDeskQuantity(qtys[product.productId] ?? ''));
    return qty > 0 ? [{ product, qty }] : [];
  });

/** The product table's accessible name per mode. */
const productTableLabel = (mode: DeskMode): string =>
  mode === 'individual' ? 'Individual sale items' : 'Tallied products sold';

/** The quantity column's header per mode: Qty for the sale entry, Sold for the tally. */
const qtyColumnHeader = (mode: DeskMode): string => (mode === 'individual' ? 'Qty' : 'Sold');

/** The qty cell's accessible label per mode, naming the product. */
const qtyCellLabel = (mode: DeskMode, productName: string): string =>
  mode === 'individual' ? `Qty for ${productName}` : `Qty sold for ${productName}`;

/** The quantity map the product table reads, per mode. */
const qtysFor = (
  mode: DeskMode,
  individualDraft: DeskIndividualSaleDraft,
  talliedDraft: DeskTalliedDraft,
): Record<string, string> => (mode === 'individual' ? individualDraft.qtys : talliedDraft.productQtys);

/** The left card's step title per mode. */
const entryTitle = (mode: DeskMode): string =>
  mode === 'individual' ? '1. Items in This Sale' : '1. Total Products Sold';

/** The unit noun of the left card's summary: items for the sale, units for the tally. */
const unitWordFor = (mode: DeskMode, totalUnits: number): string => {
  if (mode === 'individual') {
    return totalUnits === 1 ? 'item' : 'items';
  }
  return totalUnits === 1 ? 'unit' : 'units';
};

/** The left card's muted summary: the entered units and the sale total. */
const entrySummary = (mode: DeskMode, plan: DeskSalesPlan | null): string => {
  const totalUnits = plan?.totalUnits ?? 0;
  const totalCents = plan?.grandTotalCents ?? 0;
  return `${totalUnits} ${unitWordFor(mode, totalUnits)} · ${formatCents(totalCents)}`;
};

/** The active plan the panel renders and submits, or null while no mode is picked. */
const activePlanFor = (
  mode: DeskMode | null,
  individualPlan: DeskSalesPlan,
  talliedPlan: DeskTalliedPlan,
): DeskSalesPlan | null => {
  if (mode === 'individual') {
    return individualPlan;
  }
  return mode === 'tallied' ? talliedPlan : null;
};

/** The panel's busy gate: its own save or refresh state, or a sibling dialog write. */
const panelBusyFor = (saving: boolean, running: boolean, refreshing: boolean, externalBusy?: boolean): boolean =>
  saving || running || refreshing || externalBusy === true;

/** The row highlight for a product whose parsed qty is positive. */
const rowHighlight = (parsed: number | null): SxProps<Theme> | undefined =>
  parsed !== null && parsed > 0 ? { bgcolor: 'action.hover' } : undefined;

/** The muted input color while a quantity or dollar cell parses to zero. */
const zeroMutedColor = (isZero: boolean): string => (isZero ? 'text.secondary' : 'text.primary');

/** The balance chip for a remaining cents figure: Balanced, left, or over. */
const balanceChipFor = (remaining: number): BalanceChip => {
  if (remaining === 0) {
    return { label: 'Balanced', color: 'success', variant: 'filled' };
  }
  if (remaining > 0) {
    return { label: `${formatCents(remaining)} left`, color: 'warning', variant: 'outlined' };
  }
  return { label: `Over by ${formatCents(-remaining)}`, color: 'warning', variant: 'outlined' };
};

/** True when a split sale's legs are valid enough for its balance chip to mean anything. */
const legsValidForBalance = (plan: DeskSalesPlan, legs: DeskPaymentLegDraft[]): boolean =>
  plan.liveError === null &&
  plan.grandTotalCents > 0 &&
  !hasDuplicateActiveLegCode(legs) &&
  legs.every((leg) => parseDollarAmountToCents(leg.amountRaw) !== null);

/**
 * The split sale's live balance chip; null while any live refusal stands,
 * any leg's dollar text is invalid, two active legs reuse one method, or
 * the sale total is still zero - a green "Balanced" beside a live warning
 * that contradicts it never renders.
 */
const splitBalanceChip = (plan: DeskSalesPlan, legs: DeskPaymentLegDraft[]): BalanceChip | null => {
  if (!legsValidForBalance(plan, legs)) {
    return null;
  }
  return balanceChipFor(plan.grandTotalCents - legAmountCentsSum(legs));
};

/**
 * The tallied balance chip; null while the tally is empty. A live refusal
 * (invalid dollar text, for example) makes the balance meaningless - the
 * refused cell contributes nothing to the totals - so the green "Balanced"
 * chip never renders beside the warning that contradicts it; the warning
 * chips still track the shortfall.
 */
const talliedBalanceChip = (plan: DeskTalliedPlan): BalanceChip | null => {
  if (plan.grandTotalCents === 0) {
    return null;
  }
  if (plan.remainingPaymentCents === 0 && plan.liveError !== null) {
    return null;
  }
  return balanceChipFor(plan.remainingPaymentCents);
};

/** True when the Other payment row should show its inline details field (positive Other money). */
const showOtherDetailsFor = (option: DeskPaymentOption, raw: string): boolean => {
  if (option.code !== OTHER_PAYMENT_CODE) {
    return false;
  }
  const parsed = parseDollarAmountToCents(raw);
  return parsed !== null && parsed > 0;
};
/** The plain-English instruction line above the mode cards. */
const DeskInstructions: React.FC = () => (
  <Typography variant="body2" color="text.secondary">
    {`Enter what was sold at this booth so inventory and cash can be reconciled on Finalization. `}
    <Box component="strong">Pick one method below</Box>
    {` — you do not need to fill out both.`}
  </Typography>
);

interface ModeCardProps {
  label: string;
  subtitle: string;
  selected: boolean;
  disabled: boolean;
  onSelect: () => void;
}

/** The Selected/Select status chip's presentation for a mode card. */
const modeChipFor = (selected: boolean): { label: string; color: 'primary' | 'default'; variant: 'filled' | 'outlined' } =>
  selected
    ? { label: 'Selected', color: 'primary', variant: 'filled' }
    : { label: 'Select', color: 'default', variant: 'outlined' };

/** One explicit mode-choice card: title + Selected/Select chip + plain-English subtitle. */
const ModeCard: React.FC<ModeCardProps> = ({ label, subtitle, selected, disabled, onSelect }) => (
  <ButtonBase
    component="button"
    type="button"
    aria-label={label}
    aria-pressed={selected}
    disabled={disabled}
    onClick={onSelect}
    sx={{
      display: 'flex',
      flexDirection: 'column',
      alignItems: 'flex-start',
      gap: 0.75,
      textAlign: 'left',
      p: 2,
      border: 1,
      borderColor: selected ? 'primary.main' : 'divider',
      borderRadius: 1,
      bgcolor: selected ? 'action.selected' : 'background.paper',
    }}
  >
    <Stack direction="row" spacing={1} alignItems="center">
      <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
        {label}
      </Typography>
      <Chip size="small" {...modeChipFor(selected)} />
    </Stack>
    <Typography variant="body2" color="text.secondary">
      {subtitle}
    </Typography>
  </ButtonBase>
);

/** The dashed prompt shown while no entry mode is selected. */
const ModePrompt: React.FC = () => (
  <Box sx={{ border: '1px dashed', borderColor: 'divider', borderRadius: 1, p: 3, textAlign: 'center' }}>
    <Typography color="text.secondary">
      Pick Record Tallied Totals or Record Individual Sales above to open the entry form.
    </Typography>
  </Box>
);

interface FilterBarProps {
  searchQuery: string;
  onSearchChange: (value: string) => void;
  showAllocationFilter: boolean;
  allocatedCount: number;
  totalCount: number;
  onlyAllocated: boolean;
  onOnlyAllocatedChange: (only: boolean) => void;
}

/** The search field plus the At Booth / All allocation filter buttons. */
const FilterBar: React.FC<FilterBarProps> = ({
  searchQuery,
  onSearchChange,
  showAllocationFilter,
  allocatedCount,
  totalCount,
  onlyAllocated,
  onOnlyAllocatedChange,
}) => (
  <Stack direction="row" spacing={1} alignItems="center" useFlexGap flexWrap="wrap">
    <TextField
      size="small"
      placeholder="Filter products..."
      value={searchQuery}
      onChange={(event) => onSearchChange(event.target.value)}
      slotProps={{ htmlInput: { 'aria-label': 'Filter products' } }}
      sx={{ flex: '1 1 180px' }}
    />
    {showAllocationFilter && (
      <>
        <Button
          size="small"
          variant={onlyAllocated ? 'contained' : 'outlined'}
          aria-pressed={onlyAllocated}
          onClick={() => onOnlyAllocatedChange(true)}
        >
          {`At Booth (${allocatedCount})`}
        </Button>
        <Button
          size="small"
          variant={!onlyAllocated ? 'contained' : 'outlined'}
          aria-pressed={!onlyAllocated}
          onClick={() => onOnlyAllocatedChange(false)}
        >
          {`All (${totalCount})`}
        </Button>
      </>
    )}
  </Stack>
);

interface ProductQtyCellProps {
  product: ProductRow;
  mode: DeskMode;
  raw: string;
  disabled: boolean;
  onQtyChange: (productId: string, value: string) => void;
}

/**
 * The quantity input cell: a focus-aware '0' placeholder - the focused cell
 * shows its raw text (empty while being cleared, so Backspace never snaps
 * the placeholder back in front of the cursor), the unfocused empty cell
 * shows a muted '0', and select-on-focus lets the first keystroke replace
 * whatever is there. Muted while the cell parses to zero.
 */
const ProductQtyCell: React.FC<ProductQtyCellProps> = ({ product, mode, raw, disabled, onQtyChange }) => {
  const parsed = parseDeskQuantity(raw);
  const [focused, setFocused] = useState(false);
  const displayValue = !focused && raw === '' ? '0' : raw;
  return (
    <TextField
      size="small"
      value={displayValue}
      onFocus={(event) => {
        setFocused(true);
        event.currentTarget.select();
      }}
      onBlur={() => {
        setFocused(false);
      }}
      onChange={(event) => onQtyChange(product.productId, event.target.value)}
      disabled={disabled}
      slotProps={{
        htmlInput: {
          'aria-label': qtyCellLabel(mode, product.productName),
          inputMode: 'numeric',
        },
      }}
      sx={{
        width: 76,
        '& input': { textAlign: 'right', color: zeroMutedColor(parsed === 0) },
      }}
    />
  );
};

interface ProductRowViewProps {
  product: ProductRow;
  mode: DeskMode;
  raw: string;
  remaining: number | string;
  disabled: boolean;
  onQtyChange: (productId: string, value: string) => void;
}

/** One product row of the unified vertical table: name, left, the qty cell, and the line total. */
const ProductRowView: React.FC<ProductRowViewProps> = ({
  product,
  mode,
  raw,
  remaining,
  disabled,
  onQtyChange,
}) => (
  <TableRow sx={rowHighlight(parseDeskQuantity(raw))}>
    <TableCell>{product.productName}</TableCell>
    <TableCell align="right">{remaining}</TableCell>
    <TableCell align="right">
      <ProductQtyCell product={product} mode={mode} raw={raw} disabled={disabled} onQtyChange={onQtyChange} />
    </TableCell>
    <TableCell align="right">{formatCents(positiveQty(parseDeskQuantity(raw)) * product.priceCents)}</TableCell>
  </TableRow>
);

interface ProductTableProps {
  mode: DeskMode;
  products: ProductRow[];
  qtys: Record<string, string>;
  checkAllocations: boolean;
  remainingByProduct: Record<string, number>;
  disabled: boolean;
  onQtyChange: (productId: string, value: string) => void;
}

/** One product's Left cell content: the open allocation remaining, or an em dash post-finalization. */
const leftCellContent = (
  checkAllocations: boolean,
  remainingByProduct: Record<string, number>,
  productId: string,
): number | string => (checkAllocations ? remainingByProduct[productId] ?? 0 : '—');

/**
 * The unified vertical product table: Product | Left | Qty/Sold | Total,
 * scrollable with a sticky header, and no unit-price column - the line
 * total is the only money a row shows.
 */
const ProductTable: React.FC<ProductTableProps> = ({
  mode,
  products,
  qtys,
  checkAllocations,
  remainingByProduct,
  disabled,
  onQtyChange,
}) => (
  <TableContainer sx={{ maxHeight: 440, border: 1, borderColor: 'divider', borderRadius: 1 }}>
    <Table size="small" stickyHeader aria-label={productTableLabel(mode)}>
      <TableHead>
        <TableRow>
          <TableCell>Product</TableCell>
          <TableCell align="right">Left</TableCell>
          <TableCell align="right">{qtyColumnHeader(mode)}</TableCell>
          <TableCell align="right">Total</TableCell>
        </TableRow>
      </TableHead>
      <TableBody>
        {products.length === 0 ? (
          <TableRow>
            <TableCell colSpan={4} align="center">
              No products match your filter.
            </TableCell>
          </TableRow>
        ) : (
          products.map((product) => (
            <ProductRowView
              key={product.productId}
              product={product}
              mode={mode}
              raw={qtys[product.productId] ?? ''}
              remaining={leftCellContent(checkAllocations, remainingByProduct, product.productId)}
              disabled={disabled}
              onQtyChange={onQtyChange}
            />
          ))
        )}
      </TableBody>
    </Table>
  </TableContainer>
);

/** The selected-items summary list: one compact row per product with positive qty. */
const SelectedItemsSummary: React.FC<{ items: SelectedItem[] }> = ({ items }) => (
  <Stack spacing={0.5}>
    {items.map((item) => (
      <Stack key={item.product.productId} direction="row" justifyContent="space-between" spacing={1}>
        <Typography variant="body2">{`${item.product.productName} × ${item.qty}`}</Typography>
        <Typography variant="body2" color="text.secondary">
          {formatCents(item.qty * item.product.priceCents)}
        </Typography>
      </Stack>
    ))}
  </Stack>
);

/** The 'Payment' header row: the Split Payment action (single leg) or Single Payment (split). */
const PaymentToggleRow: React.FC<{
  legCount: number;
  optionCount: number;
  disabled: boolean;
  onSplit: () => void;
  onSingle: () => void;
}> = ({ legCount, optionCount, disabled, onSplit, onSingle }) => (
  <Stack direction="row" spacing={1} alignItems="center" justifyContent="space-between" useFlexGap flexWrap="wrap">
    <Typography variant="subtitle2">Payment</Typography>
    {legCount === 1 ? (
      <Button
        size="small"
        variant="outlined"
        startIcon={<CallSplitIcon />}
        aria-label="Split payment"
        onClick={onSplit}
        disabled={disabled || optionCount < 2}
      >
        Split Payment
      </Button>
    ) : (
      <Button size="small" variant="outlined" aria-label="Single payment" onClick={onSingle} disabled={disabled}>
        Single Payment
      </Button>
    )}
  </Stack>
);

/** The single-leg payment controls: one button per method, Other's inline details. */
const SingleLegMethods: React.FC<{
  leg: DeskPaymentLegDraft;
  paymentOptions: DeskPaymentOption[];
  disabled: boolean;
  onLegChange: (patch: Partial<DeskPaymentLegDraft>) => void;
}> = ({ leg, paymentOptions, disabled, onLegChange }) => (
  <Stack spacing={1}>
    <Stack direction="row" spacing={0.75} useFlexGap flexWrap="wrap">
      {paymentOptions.map((option) => (
        <Button
          key={option.code}
          size="small"
          variant={leg.paymentCode === option.code ? 'contained' : 'outlined'}
          aria-pressed={leg.paymentCode === option.code}
          onClick={() => onLegChange({ paymentCode: option.code })}
          disabled={disabled}
        >
          {option.label}
        </Button>
      ))}
    </Stack>
    {leg.paymentCode === OTHER_PAYMENT_CODE && (
      <TextField
        size="small"
        fullWidth
        label="Other Payment Details"
        value={leg.otherDetails}
        onChange={(event) => onLegChange({ otherDetails: event.target.value })}
        disabled={disabled}
        slotProps={{ htmlInput: { 'aria-label': 'Other Payment Details' } }}
      />
    )}
  </Stack>
);

/** One split leg's controls: method, amount, Other's details, and the remove action. */
const SplitLegRow: React.FC<{
  leg: DeskPaymentLegDraft;
  legNumber: number;
  paymentOptions: DeskPaymentOption[];
  disabled: boolean;
  onLegChange: (legId: string, patch: Partial<DeskPaymentLegDraft>) => void;
  onRemoveLeg: (legId: string) => void;
}> = ({ leg, legNumber, paymentOptions, disabled, onLegChange, onRemoveLeg }) => {
  const parsedAmount = parseDollarAmountToCents(leg.amountRaw);
  const [amountFocused, setAmountFocused] = useState(false);
  // Focus-aware display: the focused cell shows its raw text (empty while
  // being cleared, so Backspace never snaps the 0.00 placeholder back), the
  // unfocused empty cell shows a muted 0.00.
  const displayAmount = !amountFocused && leg.amountRaw === '' ? '0.00' : leg.amountRaw;
  return (
    <Stack spacing={0.5}>
      <Stack direction="row" spacing={0.75} alignItems="center" useFlexGap flexWrap="wrap">
        <TextField
          select
          size="small"
          value={leg.paymentCode}
          onChange={(event) => onLegChange(leg.legId, { paymentCode: event.target.value })}
          disabled={disabled}
          slotProps={{ htmlInput: { 'aria-label': `Payment ${legNumber} Method` } }}
          sx={{ minWidth: 130 }}
        >
          {paymentOptions.map((option) => (
            <MenuItem key={option.code} value={option.code}>
              {option.label}
            </MenuItem>
          ))}
        </TextField>
        <TextField
          size="small"
          value={displayAmount}
          onFocus={(event) => {
            setAmountFocused(true);
            event.currentTarget.select();
          }}
          onBlur={() => {
            setAmountFocused(false);
          }}
          onChange={(event) => onLegChange(leg.legId, { amountRaw: event.target.value })}
          disabled={disabled}
          slotProps={{
            htmlInput: {
              'aria-label': `Payment ${legNumber} Amount`,
              inputMode: 'decimal',
            },
          }}
          sx={{ width: 90, '& input': { textAlign: 'right', color: zeroMutedColor(parsedAmount === 0) } }}
        />
        <IconButton size="small" aria-label={`Remove payment ${legNumber}`} onClick={() => onRemoveLeg(leg.legId)} disabled={disabled}>
          <DeleteOutline fontSize="small" />
        </IconButton>
      </Stack>
      {leg.paymentCode === OTHER_PAYMENT_CODE && (
        <TextField
          size="small"
          fullWidth
          placeholder="Describe payment"
          value={leg.otherDetails}
          onChange={(event) => onLegChange(leg.legId, { otherDetails: event.target.value })}
          disabled={disabled}
          slotProps={{ htmlInput: { 'aria-label': `Payment ${legNumber} Other Details` } }}
        />
      )}
    </Stack>
  );
};

/** The split-leg editor: every leg, + Add Payment under the cap, and the live balance chip. */
const SplitLegsEditor: React.FC<{
  legs: DeskPaymentLegDraft[];
  plan: DeskSalesPlan;
  paymentOptions: DeskPaymentOption[];
  disabled: boolean;
  onLegChange: (legId: string, patch: Partial<DeskPaymentLegDraft>) => void;
  onAddLeg: () => void;
  onRemoveLeg: (legId: string) => void;
}> = ({ legs, plan, paymentOptions, disabled, onLegChange, onAddLeg, onRemoveLeg }) => {
  // The backend's payment cap AND the option pool: a duplicate method on one
  // leg never hides + Add Payment while an unused option remains.
  const canAdd = legs.length < MAX_DESK_SALE_PAYMENTS && nextUnusedOptionCode(legs, paymentOptions) !== null;
  const chip = splitBalanceChip(plan, legs);
  return (
    <Stack spacing={1}>
      {legs.map((leg, index) => (
        <SplitLegRow
          key={leg.legId}
          leg={leg}
          legNumber={index + 1}
          paymentOptions={paymentOptions}
          disabled={disabled}
          onLegChange={onLegChange}
          onRemoveLeg={onRemoveLeg}
        />
      ))}
      <Stack direction="row" spacing={1} alignItems="center" useFlexGap flexWrap="wrap">
        {canAdd && (
          <Button size="small" variant="outlined" aria-label="Add payment" onClick={onAddLeg} disabled={disabled}>
            + Add Payment
          </Button>
        )}
        {chip !== null && <Chip size="small" color={chip.color} variant={chip.variant} label={chip.label} />}
      </Stack>
    </Stack>
  );
};

/** The payment-leg editor: the single-leg method buttons, or the split legs with their balance. */
const PaymentLegsEditor: React.FC<{
  legs: DeskPaymentLegDraft[];
  plan: DeskSalesPlan;
  paymentOptions: DeskPaymentOption[];
  disabled: boolean;
  onLegChange: (legId: string, patch: Partial<DeskPaymentLegDraft>) => void;
  onAddLeg: () => void;
  onRemoveLeg: (legId: string) => void;
}> = ({ legs, plan, paymentOptions, disabled, onLegChange, onAddLeg, onRemoveLeg }) => {
  const [onlyLeg] = legs;
  if (legs.length === 1 && onlyLeg !== undefined) {
    return (
      <SingleLegMethods
        leg={onlyLeg}
        paymentOptions={paymentOptions}
        disabled={disabled}
        onLegChange={(patch) => onLegChange(onlyLeg.legId, patch)}
      />
    );
  }
  return (
    <SplitLegsEditor
      legs={legs}
      plan={plan}
      paymentOptions={paymentOptions}
      disabled={disabled}
      onLegChange={onLegChange}
      onAddLeg={onAddLeg}
      onRemoveLeg={onRemoveLeg}
    />
  );
};

interface IndividualPaymentCardProps {
  plan: DeskSalesPlan;
  draft: DeskIndividualSaleDraft;
  products: ProductRow[];
  paymentOptions: DeskPaymentOption[];
  disabled: boolean;
  onLegChange: (legId: string, patch: Partial<DeskPaymentLegDraft>) => void;
  onSplit: () => void;
  onSingle: () => void;
  onAddLeg: () => void;
  onRemoveLeg: (legId: string) => void;
  onClear: () => void;
  onSubmit: () => void;
}

/** The Record Individual Sales right card: selected items, payment, sale total, and Save Sale. */
const IndividualPaymentCard: React.FC<IndividualPaymentCardProps> = ({
  plan,
  draft,
  products,
  paymentOptions,
  disabled,
  onLegChange,
  onSplit,
  onSingle,
  onAddLeg,
  onRemoveLeg,
  onClear,
  onSubmit,
}) => {
  const items = selectedItemsFor(draft.qtys, products);
  return (
    <Stack spacing={1.5}>
      <Stack direction="row" spacing={1} alignItems="center" justifyContent="space-between">
        <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
          2. Payment & Save
        </Typography>
        {plan.totalUnits > 0 && (
          <Button size="small" variant="outlined" onClick={onClear} disabled={disabled}>
            Clear
          </Button>
        )}
      </Stack>
      {plan.totalUnits === 0 ? (
        <Typography variant="body2" color="text.secondary">
          Enter quantities on the left for one customer sale.
        </Typography>
      ) : (
        <SelectedItemsSummary items={items} />
      )}
      <PaymentToggleRow
        legCount={draft.payments.length}
        optionCount={paymentOptions.length}
        disabled={disabled}
        onSplit={onSplit}
        onSingle={onSingle}
      />
      <PaymentLegsEditor
        legs={draft.payments}
        plan={plan}
        paymentOptions={paymentOptions}
        disabled={disabled}
        onLegChange={onLegChange}
        onAddLeg={onAddLeg}
        onRemoveLeg={onRemoveLeg}
      />
      <Stack direction="row" justifyContent="space-between">
        <Typography variant="body2">Sale Total</Typography>
        <Typography variant="body2" sx={{ fontWeight: 600 }}>
          {formatCents(plan.grandTotalCents)}
        </Typography>
      </Stack>
      <Button fullWidth variant="contained" onClick={onSubmit} disabled={disabled}>
        Save Sale
      </Button>
    </Stack>
  );
};

/** One Payments Collected row: the method label, its dollar cell, and Fill. */
const TalliedPaymentRow: React.FC<{
  option: DeskPaymentOption;
  raw: string;
  disabled: boolean;
  /** True while the tally still owes money: Fill only fills a positive remainder. */
  canFill: boolean;
  onAmountChange: (code: string, value: string) => void;
  onFillRemaining: (code: string) => void;
}> = ({ option, raw, disabled, canFill, onAmountChange, onFillRemaining }) => {
  const parsed = parseDollarAmountToCents(raw);
  const [focused, setFocused] = useState(false);
  // Focus-aware display: the focused cell shows its raw text (empty while
  // being cleared, so Backspace never snaps the 0.00 placeholder back), the
  // unfocused empty cell shows a muted 0.00.
  const displayAmount = !focused && raw === '' ? '0.00' : raw;
  return (
    <TableRow>
      <TableCell>{option.label}</TableCell>
      <TableCell align="right">
        <TextField
          size="small"
          value={displayAmount}
          onFocus={(event) => {
            setFocused(true);
            event.currentTarget.select();
          }}
          onBlur={() => {
            setFocused(false);
          }}
          onChange={(event) => onAmountChange(option.code, event.target.value)}
          disabled={disabled}
          slotProps={{
            htmlInput: {
              'aria-label': `Amount for ${option.label}`,
              inputMode: 'decimal',
            },
          }}
          sx={{
            width: 96,
            '& input': { textAlign: 'right', color: zeroMutedColor(parsed === 0) },
          }}
        />
      </TableCell>
      <TableCell align="right">
        <Button
          size="small"
          variant="outlined"
          aria-label={`Fill remaining for ${option.label}`}
          onClick={() => onFillRemaining(option.code)}
          disabled={disabled || !canFill}
        >
          Fill
        </Button>
      </TableCell>
    </TableRow>
  );
};

/** The Other row's inline details field, shown only while Other carries money. */
const TalliedOtherDetailsRow: React.FC<{
  otherDetails: string;
  disabled: boolean;
  onOtherDetailsChange: (value: string) => void;
}> = ({ otherDetails, disabled, onOtherDetailsChange }) => (
  <TableRow>
    <TableCell colSpan={3}>
      <TextField
        size="small"
        fullWidth
        label="Other Payment Details"
        value={otherDetails}
        onChange={(event) => onOtherDetailsChange(event.target.value)}
        disabled={disabled}
        slotProps={{ htmlInput: { 'aria-label': 'Other Payment Details' } }}
      />
    </TableCell>
  </TableRow>
);

/** The Payments Collected table: one dollar row per payment option, Other last. */
const TalliedPaymentsTable: React.FC<{
  paymentOptions: DeskPaymentOption[];
  paymentAmounts: Record<string, string>;
  otherDetails: string;
  disabled: boolean;
  canFill: boolean;
  onAmountChange: (code: string, value: string) => void;
  onOtherDetailsChange: (value: string) => void;
  onFillRemaining: (code: string) => void;
}> = ({ paymentOptions, paymentAmounts, otherDetails, disabled, canFill, onAmountChange, onOtherDetailsChange, onFillRemaining }) => (
  <TableContainer>
    <Table size="small" aria-label="Tallied payments collected">
      <TableBody>
        {paymentOptions.map((option) => {
          const raw = paymentAmounts[option.code] ?? '';
          return (
            <React.Fragment key={option.code}>
              <TalliedPaymentRow
                option={option}
                raw={raw}
                disabled={disabled}
                canFill={canFill}
                onAmountChange={onAmountChange}
                onFillRemaining={onFillRemaining}
              />
              {showOtherDetailsFor(option, raw) && (
                <TalliedOtherDetailsRow otherDetails={otherDetails} disabled={disabled} onOtherDetailsChange={onOtherDetailsChange} />
              )}
            </React.Fragment>
          );
        })}
      </TableBody>
    </Table>
  </TableContainer>
);

interface TalliedPaymentCardProps {
  plan: DeskTalliedPlan;
  paymentAmounts: Record<string, string>;
  otherDetails: string;
  paymentOptions: DeskPaymentOption[];
  disabled: boolean;
  onAmountChange: (code: string, value: string) => void;
  onOtherDetailsChange: (value: string) => void;
  onFillRemaining: (code: string) => void;
  onSubmit: () => void;
}

/** The Record Tallied Totals right card: Payments Collected, the summaries, and Save Tallied Totals. */
const TalliedPaymentCard: React.FC<TalliedPaymentCardProps> = ({
  plan,
  paymentAmounts,
  otherDetails,
  paymentOptions,
  disabled,
  onAmountChange,
  onOtherDetailsChange,
  onFillRemaining,
  onSubmit,
}) => {
  const chip = talliedBalanceChip(plan);
  // Fill only fills a positive remainder: a balanced ($0 left) or
  // over-allocated tally keeps every entered amount untouched.
  const canFill = plan.remainingPaymentCents > 0;
  return (
    <Stack spacing={1.5}>
      <Stack direction="row" spacing={1} alignItems="center" justifyContent="space-between" useFlexGap flexWrap="wrap">
        <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
          2. Payments Collected
        </Typography>
        {chip !== null && <Chip size="small" color={chip.color} variant={chip.variant} label={chip.label} />}
      </Stack>
      <TalliedPaymentsTable
        paymentOptions={paymentOptions}
        paymentAmounts={paymentAmounts}
        otherDetails={otherDetails}
        disabled={disabled}
        canFill={canFill}
        onAmountChange={onAmountChange}
        onOtherDetailsChange={onOtherDetailsChange}
        onFillRemaining={onFillRemaining}
      />
      <Stack direction="row" justifyContent="space-between">
        <Typography variant="body2">Products Total</Typography>
        <Typography variant="body2" sx={{ fontWeight: 600 }}>
          {formatCents(plan.grandTotalCents)}
        </Typography>
      </Stack>
      <Stack direction="row" justifyContent="space-between">
        <Typography variant="body2">Payments Entered</Typography>
        <Typography variant="body2" sx={{ fontWeight: 600 }}>
          {formatCents(plan.paymentsTotalCents)}
        </Typography>
      </Stack>
      <Button fullWidth variant="contained" onClick={onSubmit} disabled={disabled}>
        Save Tallied Totals
      </Button>
    </Stack>
  );
};

/** The validation refusal the panel renders beside the batch error, or null. */
const validationErrorFor = (plan: DeskSalesPlan | null, showSubmitError: boolean): string | null => {
  if (plan === null) {
    return null;
  }
  return plan.liveError ?? (showSubmitError ? plan.submitError : null);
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
  plan: DeskSalesPlan | null;
  showSubmitError: boolean;
  onDismiss: () => void;
}> = ({ batchError, plan, showSubmitError, onDismiss }) => {
  if (batchError !== null) {
    return (
      <Alert severity="error" onClose={onDismiss}>
        {batchError}
      </Alert>
    );
  }
  const validationError = validationErrorFor(plan, showSubmitError);
  return validationError === null ? null : <Alert severity="warning">{validationError}</Alert>;
};

/** The mode card subtitles, in plain English. */
const TALLIED_SUBTITLE =
  'Already counted your sheet or leftover boxes? Enter total units sold and total money collected once.';
const INDIVIDUAL_SUBTITLE =
  'Enter each customer sale separately (live at the booth or line-by-line from your sheet) so the totals add up for you.';

/**
 * The Sales Desk quick-entry panel: an explicit two-card mode choice over
 * one unified vertical product table, saving ONE walk-up sale per mode
 * through the batch/attempt loop below.
 */
export const SalesDeskBatchPanel: React.FC<SalesDeskBatchPanelProps> = ({
  event,
  catalogProducts,
  unitPaymentMethods,
  allocations,
  onChanged,
  externalBusy,
  onBusyChange,
}) => {
  const [mode, setMode] = useState<DeskMode | null>(null);
  const [individualDraft, setIndividualDraft] = useState<DeskIndividualSaleDraft>(blankIndividualDraft);
  const [talliedDraft, setTalliedDraft] = useState<DeskTalliedDraft>(blankTalliedDraft);
  const [searchQuery, setSearchQuery] = useState('');
  const [onlyAllocated, setOnlyAllocated] = useState(false);
  const [batchError, setBatchError] = useState<string | null>(null);
  const [showSubmitError, setShowSubmitError] = useState(false);
  const [running, setRunning] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  /**
   * Render-safe mirror of the preserved ambiguous-attempt fingerprints: the
   * plan builders consult these to bypass the allocation overflow gate for
   * an exact replay (a timed-out sale may have committed server-side, and
   * the refresh can legitimately report fewer remaining units). The attempt
   * ref itself is never read during render.
   */
  const [replayFingerprints, setReplayFingerprints] = useState<{ individual: string | null; tallied: string | null }>({
    individual: null,
    tallied: null,
  });

  const [createSale, { loading: saving }] = useMutation<GqlCreateShowAndSellSaleMutation>(CREATE_SHOW_AND_SELL_SALE);

  /** StrictMode-safe mounted guard: the effect body re-arms it after a simulated remount. */
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  /** One attempt record per mode ('individual' or 'tallied'), keyed by the planned sale's groupKey. */
  const entryAttemptRef = useRef<Map<string, EntryAttempt>>(new Map());

  const paymentOptions = useMemo(() => orderSalesPaymentOptions(unitPaymentMethods), [unitPaymentMethods]);
  const remainingByProduct = useMemo(
    () => openRemainingByProduct(allocations, catalogProducts),
    [allocations, catalogProducts],
  );
  const checkAllocations = !event.latestFinalizationId;
  const allocatedCount = countAllocatedProducts(catalogProducts, remainingByProduct);
  const showAllocationFilter = checkAllocations && hasPartialBoothAllocation(catalogProducts, remainingByProduct);
  // A hidden filter must never strand products: once the chips disappear (the
  // event finalized, or the booth's allocation became complete), the stale
  // onlyAllocated flag falls back to showing every product.
  const effectiveOnlyAllocated = showAllocationFilter && onlyAllocated;
  const visibleProducts = useMemo(
    () => filterDeskProducts(catalogProducts, remainingByProduct, searchQuery, effectiveOnlyAllocated),
    [catalogProducts, remainingByProduct, searchQuery, effectiveOnlyAllocated],
  );

  /**
   * Each mode's plan: built WITHOUT the allocation gate first, and the
   * allocation-checked plan only when the gate is live AND the draft is not
   * an exact replay of a preserved ambiguous attempt (see
   * `isExactReplayFor`). After a timeout that actually committed server-side,
   * `onChanged()`'s refresh can legitimately drop `remainingQty` to zero;
   * the overflow refusal must never block the frozen (key,
   * expectedEventVersion) replay the backend's idempotency cache answers
   * cleanly. Any edit - or Clear - changes the fingerprint and re-engages
   * the gate immediately.
   */
  const individualPlan = useMemo(() => {
    const unchecked = buildIndividualSalePlan(individualDraft, catalogProducts, remainingByProduct, false);
    if (!checkAllocations || isExactReplayFor(unchecked, replayFingerprints.individual)) {
      return unchecked;
    }
    return buildIndividualSalePlan(individualDraft, catalogProducts, remainingByProduct, true);
  }, [individualDraft, catalogProducts, remainingByProduct, checkAllocations, replayFingerprints.individual]);
  const talliedPlan = useMemo(() => {
    const unchecked = buildTalliedTotalsPlan(talliedDraft, catalogProducts, paymentOptions, remainingByProduct, false);
    if (!checkAllocations || isExactReplayFor(unchecked, replayFingerprints.tallied)) {
      return unchecked;
    }
    return buildTalliedTotalsPlan(talliedDraft, catalogProducts, paymentOptions, remainingByProduct, true);
  }, [talliedDraft, catalogProducts, paymentOptions, remainingByProduct, checkAllocations, replayFingerprints.tallied]);
  const activePlan = activePlanFor(mode, individualPlan, talliedPlan);

  // `running` holds the gate across the whole save (including the gap while
  // `saving` flickers false between the mutation and the refresh); a pending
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
   * committed sale still notifies the parent so it never keeps working from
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

  /** Mirrors one attempt record's fate into the render-safe fingerprint state. */
  const syncReplayFingerprint = (groupKey: DeskMode, fingerprint: string | null): void => {
    setReplayFingerprints((previous) => {
      if (previous[groupKey] === fingerprint) {
        return previous;
      }
      return groupKey === 'individual' ? { ...previous, individual: fingerprint } : { ...previous, tallied: fingerprint };
    });
  };

  const handleModeSelect = (next: DeskMode): void => {
    clearDraftErrors();
    setMode(next);
  };

  const updateIndividualQty = (productId: string, value: string): void => {
    clearDraftErrors();
    setIndividualDraft((previous) => ({ ...previous, qtys: { ...previous.qtys, [productId]: value } }));
  };

  const updateTalliedQty = (productId: string, value: string): void => {
    clearDraftErrors();
    setTalliedDraft((previous) => ({ ...previous, productQtys: { ...previous.productQtys, [productId]: value } }));
  };

  /** The product table's qty writer, dispatching on the selected mode. */
  const handleQtyChange = (productId: string, value: string): void => {
    if (mode === 'individual') {
      updateIndividualQty(productId, value);
      return;
    }
    updateTalliedQty(productId, value);
  };

  const updateIndividualLeg = (legId: string, patch: Partial<DeskPaymentLegDraft>): void => {
    clearDraftErrors();
    setIndividualDraft((previous) => ({
      ...previous,
      payments: previous.payments.map((leg) => (leg.legId === legId ? { ...leg, ...patch } : leg)),
    }));
  };

  const handleSplitIndividual = (): void => {
    clearDraftErrors();
    const code = nextUnusedOptionCode(individualDraft.payments, paymentOptions);
    /* v8 ignore start -- Unreachable: Split Payment is only offered on a
       single-leg draft, and its button is disabled below 2 payment options,
       so one used code can never exhaust the option list. */
    if (code === null) {
      return;
    }
    /* v8 ignore stop */
    setIndividualDraft({ ...individualDraft, payments: [...individualDraft.payments, blankLeg(code)] });
  };

  const handleSingleIndividual = (): void => {
    clearDraftErrors();
    setIndividualDraft((previous) => ({ ...previous, payments: previous.payments.slice(0, 1) }));
  };

  const handleAddIndividualLeg = (): void => {
    clearDraftErrors();
    const code = nextUnusedOptionCode(individualDraft.payments, paymentOptions);
    /* v8 ignore start -- Unreachable: + Add Payment only renders while an
       unused option remains, and the canAdd gate IS nextUnusedOptionCode's
       null check, so a null code cannot reach here. */
    if (code === null) {
      return;
    }
    /* v8 ignore stop */
    const remaining = individualPlan.grandTotalCents - legAmountCentsSum(individualDraft.payments);
    const amountRaw = remaining > 0 ? formatCentsForInput(remaining) : '';
    setIndividualDraft({
      ...individualDraft,
      payments: [...individualDraft.payments, { ...blankLeg(code), amountRaw }],
    });
  };

  const handleRemoveIndividualLeg = (legId: string): void => {
    clearDraftErrors();
    setIndividualDraft((previous) => ({
      ...previous,
      payments: previous.payments.filter((leg) => leg.legId !== legId),
    }));
  };

  const handleClearIndividual = (): void => {
    clearDraftErrors();
    // Abandoning a draft must never replay its preserved ambiguous attempt:
    // a timed-out sale's stale (key, expectedEventVersion) could answer a
    // NEW customer's identical purchase from the backend's replay cache.
    entryAttemptRef.current.delete('individual');
    syncReplayFingerprint('individual', null);
    setIndividualDraft(blankIndividualDraft());
  };

  const updatePaymentAmount = (code: string, value: string): void => {
    clearDraftErrors();
    setTalliedDraft((previous) => ({ ...previous, paymentAmounts: { ...previous.paymentAmounts, [code]: value } }));
  };

  const updateOtherDetails = (value: string): void => {
    clearDraftErrors();
    setTalliedDraft((previous) => ({ ...previous, otherDetails: value }));
  };

  /** Fill: the option's current cents plus what the tally still owes. */
  const fillRemainingAmount = (code: string): void => {
    /* v8 ignore start -- Defense-in-depth: the Fill button disables itself
       on the same condition (canFill = remainingPaymentCents > 0), so a
       click can never reach this guard - it keeps a stray programmatic
       invoke from overwriting entered amounts on a balanced or
       over-allocated tally. */
    if (talliedPlan.remainingPaymentCents <= 0) {
      return;
    }
    /* v8 ignore stop */
    clearDraftErrors();
    const current = positiveCents(parseDollarAmountToCents(talliedDraft.paymentAmounts[code] ?? ''));
    const target = formatCentsForInput(current + talliedPlan.remainingPaymentCents);
    setTalliedDraft((previous) => ({ ...previous, paymentAmounts: { ...previous.paymentAmounts, [code]: target } }));
  };

  /**
   * Resets the SUBMITTED mode's draft and deletes ONLY that mode's attempt
   * record (and its mirrored fingerprint) when a save finishes cleanly:
   * committing Individual Sales must not wipe a half-entered Tallied tally
   * (or its preserved ambiguous-timeout record), and vice versa.
   */
  const resetModeDraft = (submittedMode: DeskMode): void => {
    entryAttemptRef.current.delete(submittedMode);
    syncReplayFingerprint(submittedMode, null);
    if (submittedMode === 'individual') {
      setIndividualDraft(blankIndividualDraft());
    } else {
      setTalliedDraft(blankTalliedDraft());
    }
  };

  /**
   * Resolves one mode's attempt record, keyed by the planned sale's groupKey
   * ('individual' or 'tallied') - never by payload content. An unchanged
   * payload replays its key AND the expectedEventVersion its previous attempt
   * used - the exact-replay contract for AMBIGUOUS failures (anything outside
   * `isDefinitivePreCommitRejection`'s allowlist, commit outcome unknown),
   * which the backend's replay cache answers cleanly. An edited payload mints
   * a fresh key against the current `event.version`.
   */
  const resolveAttempt = (
    entry: DeskSaleEntry,
    fallbackVersion: number,
  ): { key: string; expectedEventVersion: number; fingerprint: string } => {
    const fingerprint = entryFingerprint(entry);
    const existing = entryAttemptRef.current.get(entry.groupKey);
    if (existing !== undefined && existing.fingerprint === fingerprint) {
      const expectedEventVersion = existing.attemptedVersion ?? fallbackVersion;
      existing.attemptedVersion = expectedEventVersion;
      return { key: existing.key, expectedEventVersion, fingerprint };
    }
    const key = createIdempotencyKey();
    entryAttemptRef.current.set(entry.groupKey, { fingerprint, key, attemptedVersion: fallbackVersion });
    return { key, expectedEventVersion: fallbackVersion, fingerprint };
  };

  /**
   * Settles a failed commit's attempt record, keyed by the planned sale's
   * groupKey ('individual' or 'tallied') - never by payload content. A
   * DEFINITIVE backend rejection (`isDefinitivePreCommitRejection`'s
   * fail-safe allowlist: CONFLICT, RESOURCE_BUSY, INVALID_INPUT, ...) drops
   * the record AND its mirrored fingerprint: the transaction never
   * committed, so no idempotency marker was stored, and replaying the
   * frozen (key, expectedEventVersion) against the refetched event version
   * could only fail the same OCC check again - wedging the mode. Everything
   * else - `DATABASE_ERROR`, `Lambda:Timeout`, `Lambda:Unhandled`, 5xx,
   * unknown codes, and transport errors - defaults to ambiguous: the record
   * survives for an exact replay, and its fingerprint is mirrored into
   * `replayFingerprints` so the plan builders bypass the allocation overflow
   * gate for that unchanged draft (the timed-out request may have committed
   * server-side, and the refresh can legitimately show fewer remaining
   * units). The OTHER mode's records are never touched.
   */
  const settleFailedAttempt = (groupKey: DeskMode, failure: unknown, preservedFingerprint: string): void => {
    if (isDefinitivePreCommitRejection(failure)) {
      entryAttemptRef.current.delete(groupKey);
      syncReplayFingerprint(groupKey, null);
      return;
    }
    syncReplayFingerprint(groupKey, preservedFingerprint);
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
   * Commits the planned sale, returning the caught failure (null on success)
   * so the commit path stays free of try/catch branches. The failure carries
   * Apollo's structured GraphQL metadata intact, so `commitBatch` can
   * classify it: a definitive backend rejection drops the mode's attempt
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

  /** Reports a post-save refresh failure without overwriting an earlier write failure. */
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
   * Commits the plan's single sale at the event's current
   * `expectedEventVersion`. A failure keeps the draft for a retry and
   * explains it without ever claiming nothing saved; it also drops the
   * mode's attempt record when the rejection was definitive, so the retry
   * mints a fresh (key, version) against the refetched event. A clean
   * commit resets ONLY the submitted mode's draft - the other mode's
   * in-progress draft and preserved records survive - and calls
   * `onChanged()` once. Every post-await state write is guarded by the
   * mounted ref.
   */
  const commitBatch = async (plan: DeskSalesPlan, submittedMode: DeskMode): Promise<void> => {
    const [entry] = plan.sales;
    /* v8 ignore start -- Unreachable: handleSubmit only runs a batch whose
       plan carries no refusal, and a ready plan always carries exactly one
       sale entry (both builders emit 0 or 1). */
    if (entry === undefined) {
      return;
    }
    /* v8 ignore stop */
    const attempt = resolveAttempt(entry, event.version);
    const failure = await commitEntrySafely(entry, attempt);
    if (failure !== null) {
      settleFailedAttempt(submittedMode, failure, attempt.fingerprint);
      updateIfMounted(() => setBatchError(`Could not save: ${getErrorMessage(failure, 'the write failed')}`));
      await refreshAfterBatch(0, true);
      return;
    }
    entryAttemptRef.current.delete(entry.groupKey);
    updateIfMounted(() => {
      setBatchError(null);
      setShowSubmitError(false);
      resetModeDraft(submittedMode);
    });
    await refreshAfterBatch(1, false);
  };

  /**
   * Runs one save under the `running` gate: the gate holds across the whole
   * save and is released even when the panel unmounted mid-save (the
   * release itself is mounted-guarded, so no state write escapes).
   */
  const runBatch = async (plan: DeskSalesPlan, submittedMode: DeskMode): Promise<void> => {
    setRunning(true);
    try {
      await commitBatch(plan, submittedMode);
    } finally {
      updateIfMounted(() => setRunning(false));
    }
  };

  const handleSubmit = (): void => {
    /* v8 ignore start -- Defense-in-depth busy gate: the Save button only
       renders inside a selected mode, and its disabled attribute already
       blocks the DOM from delivering a click while busy, so this early
       return is unreachable in jsdom - it guards states the DOM cannot
       express (a stale-closure dispatch racing a just-latched busy flag). */
    if (mode === null || panelBusy) {
      return;
    }
    /* v8 ignore stop */
    const plan = mode === 'individual' ? individualPlan : talliedPlan;
    if (plan.error !== null) {
      // The submit-time refusal (missing Other details, a split balance
      // mismatch, the empty-batch hint) renders only now and clears on the
      // next edit; live refusals already render on their own channel.
      setShowSubmitError(true);
      return;
    }
    clearDraftErrors();
    void runBatch(plan, mode);
  };

  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Stack spacing={2}>
        <DeskInstructions />

        <Box display="grid" gridTemplateColumns={{ xs: '1fr', sm: '1fr 1fr' }} gap={1.5}>
          <ModeCard
            label="Record Tallied Totals"
            subtitle={TALLIED_SUBTITLE}
            selected={mode === 'tallied'}
            disabled={panelBusy}
            onSelect={() => handleModeSelect('tallied')}
          />
          <ModeCard
            label="Record Individual Sales"
            subtitle={INDIVIDUAL_SUBTITLE}
            selected={mode === 'individual'}
            disabled={panelBusy}
            onSelect={() => handleModeSelect('individual')}
          />
        </Box>

        <BatchAlert
          batchError={batchError}
          plan={activePlan}
          showSubmitError={showSubmitError}
          onDismiss={() => setBatchError(null)}
        />

        {mode === null ? (
          <ModePrompt />
        ) : (
          <Box
            display="grid"
            gridTemplateColumns={{ xs: '1fr', md: 'minmax(0, 1.35fr) minmax(280px, 1fr)' }}
            gap={2}
            alignItems="start"
          >
            <Paper variant="outlined" sx={{ p: 2 }}>
              <Stack spacing={1.5}>
                <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
                  {entryTitle(mode)}
                </Typography>
                <Typography variant="body2" color="text.secondary">
                  {entrySummary(mode, activePlan)}
                </Typography>
                <Typography variant="caption" color="text.secondary">
                  Click any 0 and type — it replaces 0 automatically.
                </Typography>
                <FilterBar
                  searchQuery={searchQuery}
                  onSearchChange={setSearchQuery}
                  showAllocationFilter={showAllocationFilter}
                  allocatedCount={allocatedCount}
                  totalCount={catalogProducts.length}
                  onlyAllocated={onlyAllocated}
                  onOnlyAllocatedChange={setOnlyAllocated}
                />
                <ProductTable
                  mode={mode}
                  products={visibleProducts}
                  qtys={qtysFor(mode, individualDraft, talliedDraft)}
                  checkAllocations={checkAllocations}
                  remainingByProduct={remainingByProduct}
                  disabled={panelBusy}
                  onQtyChange={handleQtyChange}
                />
              </Stack>
            </Paper>
            <Paper variant="outlined" sx={{ p: 2, position: { md: 'sticky' }, top: { md: 16 } }}>
              {mode === 'individual' ? (
                <IndividualPaymentCard
                  plan={individualPlan}
                  draft={individualDraft}
                  products={catalogProducts}
                  paymentOptions={paymentOptions}
                  disabled={panelBusy}
                  onLegChange={updateIndividualLeg}
                  onSplit={handleSplitIndividual}
                  onSingle={handleSingleIndividual}
                  onAddLeg={handleAddIndividualLeg}
                  onRemoveLeg={handleRemoveIndividualLeg}
                  onClear={handleClearIndividual}
                  onSubmit={handleSubmit}
                />
              ) : (
                <TalliedPaymentCard
                  plan={talliedPlan}
                  paymentAmounts={talliedDraft.paymentAmounts}
                  otherDetails={talliedDraft.otherDetails}
                  paymentOptions={paymentOptions}
                  disabled={panelBusy}
                  onAmountChange={updatePaymentAmount}
                  onOtherDetailsChange={updateOtherDetails}
                  onFillRemaining={fillRemainingAmount}
                  onSubmit={handleSubmit}
                />
              )}
            </Paper>
          </Box>
        )}
      </Stack>
    </Paper>
  );
};
