/**
 * EventSalesSection - the sales desk for one Show & Sell event (Show &
 * Sell, slice 5).
 *
 * Lists every sale recorded at the event: the buyer (falling back to
 * "Walk-up" for a nameless buyer), a "Rev N" chip once the sale carries
 * more than one revision, a "Voided" chip for VOIDED sales, the sale
 * instant in the unit's timezone, the payment summary from the sale's
 * recorded `payments` legs (a single-payment sale shows just its method;
 * a split sale shows `Cash $20.00 + Venmo $25.00`), the total in integer
 * cents, and one line per product line. While the event still accepts
 * sale writes (ACTIVE, ENDED, or REOPENED - the statuses the backend's
 * SALE_ALLOWED_STATUSES admits), each ACTIVE sale offers "Correct" and
 * "Void".
 *
 * Status gates: a SCHEDULED event shows an info alert and disables the
 * desk (sales entry opens once the Show & Sell starts); FINALIZED and
 * CANCELLED events show a locked alert and disable it too.
 *
 * While the event accepts sale writes and has catalog products, the header
 * sits above the inline Quick Entry panel (`SalesDeskBatchPanel`): the
 * Record Individual Sales / Record Tallied Totals batch modes that
 * transcribe the paper booth sheet without a dialog. The two share one
 * busy state - the panel reports its batch/refresh busy upward
 * (`onBusyChange`) and receives the dialogs' busy state down
 * (`externalBusy`) - so each sale's "Correct"/"Void" stays disabled while
 * any write is in flight, and overlapping writes can never race
 * `expectedEventVersion`. There is deliberately no "Record Sale" button
 * or record dialog anymore: new sales are recorded exclusively through
 * the quick-entry panel, whose every save submits first-class `payments`
 * legs.
 *
 * "Correct" opens the correction dialog prefilled from the sale's snapshot
 * (payment legs included - a deactivated custom method stays selectable
 * because the backend keeps a sale's method referenceable for corrections,
 * and buyer fields and the recorded quantities ride along) plus a required
 * "Correction Reason". It validates the leg drafts against the corrected
 * sale total with `validateCorrectionPayments` - a single leg auto-covers
 * the total, split legs must balance it exactly - and invokes
 * CORRECT_SHOW_AND_SELL_SALE with `payments` (never the top-level
 * `paymentMethodCode` shorthand) and `expectedSaleVersion: sale.version`.
 * "Void" opens the void dialog with a required "Void Reason" and invokes
 * VOID_SHOW_AND_SELL_SALE. Every dialog surfaces validation and mutation
 * errors in one dismissible `<Alert severity="error">` and stays open; a
 * successful write closes the dialog and calls `onChanged()`. When the
 * caller supplies `onOpenPrintableSheets`, the header offers "Printable
 * Sheets".
 */

import React, { useRef, useState } from 'react';
import { useMutation } from '@apollo/client/react';
import {
  Alert,
  Button,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  IconButton,
  MenuItem,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import DeleteOutline from '@mui/icons-material/DeleteOutline';

import { CORRECT_SHOW_AND_SELL_SALE, VOID_SHOW_AND_SELL_SALE } from '../../lib/showAndSellGraphql';
import { SalesDeskBatchPanel } from './SalesDeskBatchPanel';
import { createIdempotencyKey } from '../../lib/idempotency';
import { formatCents } from '../../lib/money';
import { STATUS_LABELS } from '../../lib/showAndSellStatus';
import {
  collectOtherPaymentDetails,
  formatCentsForInput,
  formatSalePaymentsSummary,
  validateCorrectionPayments,
  MAX_DESK_SALE_PAYMENTS,
  OTHER_PAYMENT_CODE,
} from '../../lib/salesDeskMath';
import type { DeskPaymentLegDraft, DeskSalePaymentInput } from '../../lib/salesDeskMath';
import type {
  GqlCorrectShowAndSellSaleMutation,
  GqlShowAndSellDatasetQuery,
  GqlShowAndSellSaleLineInput,
  GqlShowAndSellStatus,
  GqlVoidShowAndSellSaleMutation,
} from '../../types';

/** One row of the unit admin's dataset for a single Show & Sell event. */
type DatasetRow = GqlShowAndSellDatasetQuery['showAndSellDataset'];
/** The event itself, including its saved rounding draft. */
type EventRow = DatasetRow['event'];
/** One catalog product the event can sell. */
type ProductRow = DatasetRow['catalogProducts'][number];
/** One of the unit's payment methods as the dataset summarizes it. */
type PaymentMethodRow = DatasetRow['unitPaymentMethods'][number];
/** One product's stock allocation reserved for the event. */
type AllocationRow = DatasetRow['allocations'][number];
/** One sale recorded at the event. */
type SaleRow = DatasetRow['sales'][number];
/** One payment method the correction form can select. */
interface PaymentOption {
  code: string;
  label: string;
}

/** The largest quantity a sale line accepts (mirrors the backend MAX_SALE_QTY). */
const MAX_SALE_QTY = 1_000_000;

/** True when the event's effective status still accepts sale writes. */
const isSaleOpen = (status: GqlShowAndSellStatus): boolean =>
  status === 'ACTIVE' || status === 'ENDED' || status === 'REOPENED';

/** True while the event is scheduled but not yet open for sales. */
const isScheduledEvent = (event: EventRow): boolean => event.effectiveStatus === 'SCHEDULED';

/** True when the event's effective status no longer accepts sale writes. */
const isLockedEvent = (event: EventRow): boolean =>
  event.effectiveStatus === 'FINALIZED' || event.effectiveStatus === 'CANCELLED';

/** The built-in payment methods every sale form offers (shared vocabulary codes). */
const BUILT_IN_PAYMENT_OPTIONS: PaymentOption[] = [
  { code: 'CASH', label: 'Cash' },
  { code: 'CHECK', label: 'Check' },
  { code: OTHER_PAYMENT_CODE, label: 'Other' },
];

/** The unit's active custom payment methods as selectable options. */
const customPaymentOptions = (methods: PaymentMethodRow[]): PaymentOption[] =>
  methods
    .filter((method) => !method.isBuiltIn && method.isActive)
    .map((method) => ({ code: method.paymentMethodId, label: method.displayName }));

/**
 * The payment options for the correction form: the built-ins, the unit's
 * active custom methods, and - for every recorded leg - the leg's own
 * snapshot method when it is no longer selectable, because the backend
 * keeps a sale's method referenceable for corrections even after it was
 * deactivated. A split sale's legs each keep their method referenceable.
 */
const paymentOptionsFor = (methods: PaymentMethodRow[], payments: SaleRow['payments']): PaymentOption[] => {
  const options = [...BUILT_IN_PAYMENT_OPTIONS, ...customPaymentOptions(methods)];
  for (const payment of payments) {
    if (!options.some((option) => option.code === payment.methodCode)) {
      options.push({ code: payment.methodCode, label: payment.displayName });
    }
  }
  return options;
};

/** The first payment option no leg uses yet, or null when every option is used. */
const nextUnusedOptionCode = (legs: DeskPaymentLegDraft[], options: PaymentOption[]): string | null => {
  const used = new Set(legs.map((leg) => leg.paymentCode));
  const next = options.find((option) => !used.has(option.code));
  /* v8 ignore start -- Unreachable: the only caller (appendLeg) sits behind
     the + Add Payment button's canAdd gate, which only renders while an
     unused option remains, so this never returns null. */
  return next === undefined ? null : next.code;
  /* v8 ignore stop */
};

/** The quantity drafts of one product line: raw text for each input. */
interface LineDraft {
  immediateRaw: string;
}

/** The buyer fields of the correction form; all optional. */
interface BuyerFormValues {
  buyerName: string;
  buyerPhone: string;
  buyerEmail: string;
}

/** What a validated correction submits; the dialog adds ids, versions, and the reason. */
interface SaleSubmission {
  buyerName: string | null;
  buyerPhone: string | null;
  buyerEmail: string | null;
  payments: DeskSalePaymentInput[];
  lineItems: GqlShowAndSellSaleLineInput[];
  /** The correction reason; a correction is always explainable. */
  reason: string;
}

/** The trimmed text to submit, or null when the field is blank. */
const trimOrNull = (raw: string): string | null => {
  const trimmed = raw.trim();
  return trimmed === '' ? null : trimmed;
};

/** Parses a quantity draft as an integer in 0..MAX_SALE_QTY; null when invalid. */
const parseSaleQuantity = (raw: string): number | null => {
  if (!/^\d+$/.test(raw)) {
    return null;
  }
  const value = Number(raw);
  if (!Number.isSafeInteger(value) || value > MAX_SALE_QTY) {
    return null;
  }
  return value;
};

/** The product whose drafts are not valid quantities, or null when every draft parses. */
const findInvalidQuantityProduct = (products: ProductRow[], drafts: Record<string, LineDraft>): string | null => {
  for (const product of products) {
    const draft = drafts[product.productId];
    if (parseSaleQuantity(draft.immediateRaw) === null) {
      return product.productName;
    }
  }
  return null;
};

/**
 * The sale's line items: only the products carrying at least one unit. The
 * caller runs findInvalidQuantityProduct first, so every draft here parses;
 * the assertion records that contract instead of re-checking.
 */
const buildSaleLineItems = (products: ProductRow[], drafts: Record<string, LineDraft>): GqlShowAndSellSaleLineInput[] =>
  products.flatMap((product) => {
    const draft = drafts[product.productId];
    const immediate = parseSaleQuantity(draft.immediateRaw) as number;
    return immediate > 0 ? [{ productId: product.productId, immediateQty: immediate }] : [];
  });

/**
 * The corrected sale's total in cents: every positive draft times its
 * product's catalog price. The caller runs findInvalidQuantityProduct
 * first, so every draft parses; the assertion records that contract.
 */
const correctedTotalCents = (products: ProductRow[], drafts: Record<string, LineDraft>): number => {
  let total = 0;
  for (const product of products) {
    const immediate = parseSaleQuantity(drafts[product.productId].immediateRaw) as number;
    if (immediate > 0) {
      total += immediate * product.priceCents;
    }
  }
  return total;
};

/** True while a correct/void dialog write is in flight. */
const dialogBusyFor = (correcting: boolean, voiding: boolean): boolean => correcting || voiding;

/** True while any write on the desk is in flight: overlapping writes race `expectedEventVersion`. */
const deskBusyFor = (dialogBusy: boolean, batchBusy: boolean): boolean => dialogBusy || batchBusy;

/** The correction-reason refusal: a correction must be explainable. */
const validateCorrectionReason = (reason: string): string | null =>
  reason.trim() === '' ? 'Correction Reason must not be blank.' : null;

/** The trimmed correction reason to submit; blank text becomes an empty string. */
/* v8 ignore start -- Unreachable: validateCorrectionReason rejects a blank
   reason before resolveReason runs, so trimOrNull always returns text here
   and the ?? '' fallback never fires. */
const resolveReason = (reason: string): string => trimOrNull(reason) ?? '';
/* v8 ignore stop */

/** The corrected sale's lines and payment legs once every gate passes. */
interface CorrectedSaleContent {
  lineItems: GqlShowAndSellSaleLineInput[];
  payments: DeskSalePaymentInput[];
}

/** Validates the correction's quantities, non-empty batch, and payment legs. */
const validateCorrectionContent = (
  products: ProductRow[],
  drafts: Record<string, LineDraft>,
  legs: DeskPaymentLegDraft[],
): { ok: true; content: CorrectedSaleContent } | { ok: false; error: string } => {
  const invalidProduct = findInvalidQuantityProduct(products, drafts);
  if (invalidProduct !== null) {
    return {
      ok: false,
      error: `Quantities for ${invalidProduct} must be whole numbers from 0 to ${MAX_SALE_QTY.toLocaleString('en-US')}.`,
    };
  }
  const lineItems = buildSaleLineItems(products, drafts);
  if (lineItems.length === 0) {
    return { ok: false, error: 'Enter a quantity of at least 1 for at least one product.' };
  }
  const validated = validateCorrectionPayments(legs, correctedTotalCents(products, drafts));
  if (validated.error !== null) {
    return { ok: false, error: validated.error };
  }
  return { ok: true, content: { lineItems, payments: validated.payments } };
};

/** A nullable sale field as editable text: blanks become the empty string. */
const editableText = (value: string | null | undefined): string => value ?? '';

/** The buyer fields a correction starts with, from the sale's snapshot. */
const saleBuyerValues = (sale: SaleRow): BuyerFormValues => ({
  buyerName: editableText(sale.buyerName),
  buyerPhone: editableText(sale.buyerPhone),
  buyerEmail: editableText(sale.buyerEmail),
});

/** One product's drafts inside a sale being corrected. */
const correctionDraftFor = (line: SaleRow['lineItems'][number] | undefined): LineDraft => {
  if (line === undefined) {
    return { immediateRaw: '0' };
  }
  return {
    immediateRaw: String(line.immediateQty),
  };
};

/**
 * The quantity drafts a correction starts with: the sale's recorded
 * quantities, per product.
 */
const saleLineDrafts = (
  products: ProductRow[],
  sale: SaleRow,
): Record<string, LineDraft> => {
  const drafts: Record<string, LineDraft> = {};
  for (const product of products) {
    const line = sale.lineItems.find((item) => item.productId === product.productId);
    drafts[product.productId] = correctionDraftFor(line);
  }
  return drafts;
};

/**
 * The leg drafts a correction starts with: one per recorded payment leg,
 * each carrying its method and its Other details. A split sale's legs are
 * prefilled with their captured amounts; a single-leg sale's amount stays
 * blank (it is hidden - the one leg auto-covers the total - and a Split
 * starts both legs clean).
 */
const correctionLegDrafts = (payments: SaleRow['payments']): DeskPaymentLegDraft[] =>
  payments.map((payment, index) => ({
    legId: `leg-${index + 1}`,
    paymentCode: payment.methodCode,
    amountRaw: payments.length > 1 ? formatCentsForInput(payment.amountCents) : '',
    otherDetails: payment.otherDetails ?? '',
  }));

/** Everything the correction dialog starts with: options, buyer fields, quantity drafts, and leg drafts. */
interface CorrectionInitial {
  paymentOptions: PaymentOption[];
  buyer: BuyerFormValues;
  drafts: Record<string, LineDraft>;
  legs: DeskPaymentLegDraft[];
}

/** The correction dialog's initial state, derived from the sale being corrected. */
const correctionInitial = (
  sale: SaleRow,
  products: ProductRow[],
  methods: PaymentMethodRow[],
): CorrectionInitial => ({
  paymentOptions: paymentOptionsFor(methods, sale.payments),
  buyer: saleBuyerValues(sale),
  drafts: saleLineDrafts(products, sale),
  legs: correctionLegDrafts(sale.payments),
});

/** The event's open stock allocation for one product, if it has one. */
const openAllocationFor = (allocations: AllocationRow[], productId: string): AllocationRow | undefined =>
  allocations.find((allocation) => allocation.productId === productId && allocation.status === 'OPEN');

/** Formats an ISO instant in the unit's timezone for display. */
const formatInTimezone = (iso: string, timeZone: string): string =>
  new Intl.DateTimeFormat('en-US', {
    timeZone,
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  }).format(new Date(iso));

/** One sale line's display: the product and its quantity. */
const saleLineLabel = (line: SaleRow['lineItems'][number]): string =>
  `${line.productNameSnapshot} × ${line.immediateQty}`;

/** Returns the same idempotency key while the payload matches, else creates a new one. */
const resolveDialogKey = (
  ref: React.MutableRefObject<{ fingerprint: string; key: string } | null>,
  payload: unknown,
): string => {
  const fingerprint = JSON.stringify(payload);
  if (ref.current?.fingerprint !== fingerprint) {
    ref.current = { fingerprint, key: createIdempotencyKey() };
  }
  return ref.current.key;
};

/** Sale line items whose productId is missing from the current catalog. */
const findMissingCatalogLines = (sale: SaleRow, products: ProductRow[]): SaleRow['lineItems'] => {
  const productIds = new Set(products.map((product) => product.productId));
  return sale.lineItems.filter((item) => !productIds.has(item.productId));
};

/** Alert for sale corrections that reference missing products. */
const SaleCorrectionAlerts: React.FC<{
  missingProducts: SaleRow['lineItems'];
}> = ({ missingProducts }) => (
  <>
    {missingProducts.length > 0 && (
      <Alert severity="error">
        {`Cannot correct this sale because these products are missing from the catalog: ${missingProducts
          .map((item) => item.productNameSnapshot)
          .join(', ')}.`}
      </Alert>
    )}
  </>
);

interface BuyerFieldsProps {
  form: BuyerFormValues;
  isLoading: boolean;
  onFormChange: (key: keyof BuyerFormValues, value: string) => void;
}

/** The buyer name, phone, and email fields; all optional. */
const BuyerFields: React.FC<BuyerFieldsProps> = ({ form, isLoading, onFormChange }) => (
  <>
    <TextField
      label="Buyer Name"
      value={form.buyerName}
      onChange={(event) => onFormChange('buyerName', event.target.value)}
      disabled={isLoading}
    />
    <TextField
      label="Buyer Phone (optional)"
      value={form.buyerPhone}
      onChange={(event) => onFormChange('buyerPhone', event.target.value)}
      disabled={isLoading}
    />
    <TextField
      label="Buyer Email (optional)"
      value={form.buyerEmail}
      onChange={(event) => onFormChange('buyerEmail', event.target.value)}
      disabled={isLoading}
    />
  </>
);

interface QuantityFieldsProps {
  products: ProductRow[];
  allocations: AllocationRow[];
  drafts: Record<string, LineDraft>;
  isLoading: boolean;
  onDraftChange: (productId: string, field: keyof LineDraft, value: string) => void;
}

/** One immediate quantity input per catalog product, with the open-allocation hint. */
const QuantityFields: React.FC<QuantityFieldsProps> = ({
  products,
  allocations,
  drafts,
  isLoading,
  onDraftChange,
}) => (
  <>
    {products.map((product) => {
      const draft = drafts[product.productId];
      const allocation = openAllocationFor(allocations, product.productId);
      return (
        <Stack key={product.productId} spacing={1}>
          <TextField
            label={`Immediate Qty for ${product.productName}`}
            value={draft.immediateRaw}
            onChange={(event) => onDraftChange(product.productId, 'immediateRaw', event.target.value)}
            disabled={isLoading}
            inputProps={{ inputMode: 'numeric' }}
          />
          {allocation !== undefined && (
            <Typography variant="caption" color="text.secondary">
              {`${allocation.remainingQty} remaining`}
            </Typography>
          )}
        </Stack>
      );
    })}
  </>
);

/** The correction dialog's single-leg payment controls: the method selector and the Split action. */
interface SingleLegPaymentRowProps {
  leg: DeskPaymentLegDraft;
  paymentOptions: PaymentOption[];
  isLoading: boolean;
  onLegChange: (legId: string, patch: Partial<DeskPaymentLegDraft>) => void;
  onAppendLeg: () => void;
}

/** The single-leg cell: the method auto-covers the sale total, so no amount cell. */
const SingleLegPaymentRow: React.FC<SingleLegPaymentRowProps> = ({
  leg,
  paymentOptions,
  isLoading,
  onLegChange,
  onAppendLeg,
}) => (
  <Stack spacing={2}>
    <TextField
      select
      label="Payment Method"
      value={leg.paymentCode}
      onChange={(event) => onLegChange(leg.legId, { paymentCode: event.target.value })}
      disabled={isLoading}
    >
      {paymentOptions.map((option) => (
        <MenuItem key={option.code} value={option.code}>
          {option.label}
        </MenuItem>
      ))}
    </TextField>
    {leg.paymentCode === OTHER_PAYMENT_CODE && (
      <TextField
        label="Other Payment Details"
        value={leg.otherDetails}
        onChange={(event) => onLegChange(leg.legId, { otherDetails: event.target.value })}
        disabled={isLoading}
      />
    )}
    <Button onClick={onAppendLeg} disabled={isLoading || paymentOptions.length < 2}>
      Split
    </Button>
  </Stack>
);

/** One split leg's controls inside the correction dialog: Method | Amount | Other details | remove. */
interface LegRowProps {
  leg: DeskPaymentLegDraft;
  index: number;
  paymentOptions: PaymentOption[];
  isLoading: boolean;
  canRemove: boolean;
  onLegChange: (legId: string, patch: Partial<DeskPaymentLegDraft>) => void;
  onRemoveLeg: (legId: string) => void;
}

/** One leg row of a split correction payment. */
const LegRow: React.FC<LegRowProps> = ({
  leg,
  index,
  paymentOptions,
  isLoading,
  canRemove,
  onLegChange,
  onRemoveLeg,
}) => (
  <Stack direction="row" spacing={1} alignItems="center" useFlexGap flexWrap="wrap">
    <TextField
      select
      size="small"
      value={leg.paymentCode}
      onChange={(event) => onLegChange(leg.legId, { paymentCode: event.target.value })}
      disabled={isLoading}
      slotProps={{ htmlInput: { 'aria-label': `Payment ${index + 1} Method` } }}
      sx={{ width: 130 }}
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
      disabled={isLoading}
      slotProps={{ htmlInput: { 'aria-label': `Payment ${index + 1} Amount`, inputMode: 'decimal' } }}
      sx={{ width: 90 }}
    />
    {leg.paymentCode === OTHER_PAYMENT_CODE && (
      <TextField
        size="small"
        placeholder="Describe payment"
        value={leg.otherDetails}
        onChange={(event) => onLegChange(leg.legId, { otherDetails: event.target.value })}
        disabled={isLoading}
        slotProps={{ htmlInput: { 'aria-label': `Payment ${index + 1} Other Details` } }}
      />
    )}
    <IconButton
      size="small"
      aria-label={`Remove payment ${index + 1}`}
      onClick={() => onRemoveLeg(leg.legId)}
      disabled={isLoading || !canRemove}
    >
      <DeleteOutline />
    </IconButton>
  </Stack>
);

/** The correction dialog's split-leg payment controls: every leg, + Add Payment. */
interface SplitLegRowsProps {
  legs: DeskPaymentLegDraft[];
  paymentOptions: PaymentOption[];
  isLoading: boolean;
  onLegChange: (legId: string, patch: Partial<DeskPaymentLegDraft>) => void;
  onAppendLeg: () => void;
  onRemoveLeg: (legId: string) => void;
}

/** The split legs plus the + Add Payment action, under the backend's leg cap. */
const SplitLegRows: React.FC<SplitLegRowsProps> = ({
  legs,
  paymentOptions,
  isLoading,
  onLegChange,
  onAppendLeg,
  onRemoveLeg,
}) => {
  const canAdd = legs.length < Math.min(paymentOptions.length, MAX_DESK_SALE_PAYMENTS);
  return (
    <Stack spacing={1}>
      {legs.map((leg, index) => (
        <LegRow
          key={leg.legId}
          leg={leg}
          index={index}
          paymentOptions={paymentOptions}
          isLoading={isLoading}
          canRemove={legs.length > 1}
          onLegChange={onLegChange}
          onRemoveLeg={onRemoveLeg}
        />
      ))}
      {canAdd && (
        <Button onClick={onAppendLeg} disabled={isLoading}>
          + Add Payment
        </Button>
      )}
    </Stack>
  );
};

/** The correction dialog's payment section, dispatching between the single-leg and split layouts. */
interface PaymentLegFieldsProps {
  legs: DeskPaymentLegDraft[];
  paymentOptions: PaymentOption[];
  isLoading: boolean;
  onLegChange: (legId: string, patch: Partial<DeskPaymentLegDraft>) => void;
  onAppendLeg: () => void;
  onRemoveLeg: (legId: string) => void;
}

/** The payment section: one method selector + Split, or the leg rows + Add Payment. */
const PaymentLegFields: React.FC<PaymentLegFieldsProps> = ({
  legs,
  paymentOptions,
  isLoading,
  onLegChange,
  onAppendLeg,
  onRemoveLeg,
}) => {
  const [onlyLeg] = legs;
  if (legs.length !== 1 || onlyLeg === undefined) {
    return (
      <SplitLegRows
        legs={legs}
        paymentOptions={paymentOptions}
        isLoading={isLoading}
        onLegChange={onLegChange}
        onAppendLeg={onAppendLeg}
        onRemoveLeg={onRemoveLeg}
      />
    );
  }
  return (
    <SingleLegPaymentRow
      leg={onlyLeg}
      paymentOptions={paymentOptions}
      isLoading={isLoading}
      onLegChange={onLegChange}
      onAppendLeg={onAppendLeg}
    />
  );
};

interface SaleActionsProps {
  sale: SaleRow;
  saleOpen: boolean;
  /** True while any write is in flight; gates Correct/Void against version races. */
  busy: boolean;
  onCorrect: (sale: SaleRow) => void;
  onVoid: (sale: SaleRow) => void;
}

/** The Correct/Void actions, offered only while the event accepts sale writes. */
const SaleActions: React.FC<SaleActionsProps> = ({ sale, saleOpen, busy, onCorrect, onVoid }) =>
  saleOpen && sale.status === 'ACTIVE' ? (
    <>
      <Button size="small" onClick={() => onCorrect(sale)} disabled={busy}>
        Correct
      </Button>
      <Button size="small" onClick={() => onVoid(sale)} disabled={busy}>
        Void
      </Button>
    </>
  ) : null;

/** One recorded sale: buyer, markers, payments, other details, time, total, lines, and actions. */
interface SaleRowCardProps {
  sale: SaleRow;
  unitTimezone: string;
  saleOpen: boolean;
  busy: boolean;
  onCorrect: (sale: SaleRow) => void;
  onVoid: (sale: SaleRow) => void;
}

/** One recorded sale: the payment summary comes from the sale's first-class `payments` legs. */
const SaleRowCard: React.FC<SaleRowCardProps> = ({ sale, unitTimezone, saleOpen, busy, onCorrect, onVoid }) => {
  const otherDetails = collectOtherPaymentDetails(sale.payments);
  return (
    <Stack spacing={1} sx={{ py: 1, borderBottom: 1, borderColor: 'divider' }}>
      <Stack direction="row" spacing={1} alignItems="center">
        <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
          {sale.buyerName ?? 'Walk-up'}
        </Typography>
        {sale.revision > 1 && <Chip label={`Rev ${sale.revision}`} size="small" variant="outlined" />}
        {sale.status === 'VOIDED' && <Chip label="Voided" size="small" color="secondary" />}
      </Stack>
      <Typography variant="body2" color="text.secondary">
        {`${formatInTimezone(sale.saleAt, unitTimezone)} · ${formatSalePaymentsSummary(sale.payments)} · ${formatCents(sale.totalCents)}`}
      </Typography>
      {otherDetails !== null && (
        <Typography variant="body2" color="text.secondary">
          {otherDetails}
        </Typography>
      )}
      {sale.lineItems.map((line) => (
        <Typography key={line.lineItemId} variant="body2">
          {saleLineLabel(line)}
        </Typography>
      ))}
      <Stack direction="row" spacing={1}>
        <SaleActions sale={sale} saleOpen={saleOpen} busy={busy} onCorrect={onCorrect} onVoid={onVoid} />
      </Stack>
    </Stack>
  );
};

interface SalesStatusNoticeProps {
  event: EventRow;
}

/** The scheduled info notice or the locked warning; nothing renders for an open event. */
const SalesStatusNotice: React.FC<SalesStatusNoticeProps> = ({ event }) => {
  if (isScheduledEvent(event)) {
    return <Alert severity="info">Sales entry opens once the Show & Sell starts.</Alert>;
  }
  if (isLockedEvent(event)) {
    return (
      <Alert severity="warning">{`Sales are locked because this Show & Sell is ${STATUS_LABELS[event.effectiveStatus]}.`}</Alert>
    );
  }
  return null;
};

interface CorrectSaleDialogProps {
  sale: SaleRow;
  products: ProductRow[];
  methods: PaymentMethodRow[];
  allocations: AllocationRow[];
  isLoading: boolean;
  onClose: () => void;
  onSubmit: (submission: SaleSubmission, idempotencyKey: string) => Promise<void>;
}

/**
 * The correction dialog: the sale's recorded payment legs (a single leg
 * auto-covers the corrected total; Split turns the sale into first-class
 * split payments), the buyer fields, the quantity drafts, and the required
 * correction reason. It submits `payments` - never the top-level
 * `paymentMethodCode` shorthand.
 */
const CorrectSaleDialog: React.FC<CorrectSaleDialogProps> = ({
  sale,
  products,
  methods,
  allocations,
  isLoading,
  onClose,
  onSubmit,
}) => {
  const initial = correctionInitial(sale, products, methods);
  const [buyer, setBuyer] = useState(initial.buyer);
  const [drafts, setDrafts] = useState(initial.drafts);
  const [legs, setLegs] = useState(initial.legs);
  const [reason, setReason] = useState('');
  const [formError, setFormError] = useState<string | null>(null);
  const idempotencyRef = useRef<{ fingerprint: string; key: string } | null>(null);
  const legSequenceRef = useRef(initial.legs.length);

  const missingProducts = findMissingCatalogLines(sale, products);
  const blocked = missingProducts.length > 0;

  const handleClose = (): void => {
    if (!isLoading) {
      onClose();
    }
  };

  const handleBuyerChange = (key: keyof BuyerFormValues, value: string): void => {
    setBuyer((prev) => ({ ...prev, [key]: value }));
  };

  const handleDraftChange = (productId: string, field: keyof LineDraft, value: string): void => {
    setDrafts((prev) => ({ ...prev, [productId]: { ...prev[productId], [field]: value } }));
  };

  const updateLeg = (legId: string, patch: Partial<DeskPaymentLegDraft>): void => {
    setLegs((prev) => prev.map((leg) => (leg.legId === legId ? { ...leg, ...patch } : leg)));
  };

  /** Appends one leg on the first unused option; a no-op once every option is used. */
  const appendLeg = (): void => {
    const code = nextUnusedOptionCode(legs, initial.paymentOptions);
    /* v8 ignore start -- Unreachable: the + Add Payment button only renders
       while legs.length < the option count (the canAdd gate in SplitLegRows),
       so appendLeg is never invoked once every option is used and code is
       never null here. */
    if (code === null) {
      return;
    }
    /* v8 ignore stop */
    legSequenceRef.current += 1;
    setLegs((prev) => [
      ...prev,
      { legId: `leg-${legSequenceRef.current}`, paymentCode: code, amountRaw: '', otherDetails: '' },
    ]);
  };

  const removeLeg = (legId: string): void => {
    setLegs((prev) => prev.filter((leg) => leg.legId !== legId));
  };

  const handleSubmit = async (): Promise<void> => {
    /* v8 ignore start -- Unreachable: the Save Correction button is disabled
       while blocked (disabled={isLoading || blocked}), so handleSubmit is
       never invoked with blocked true. */
    if (blocked) {
      return;
    }
    /* v8 ignore stop */
    const reasonError = validateCorrectionReason(reason);
    if (reasonError !== null) {
      setFormError(reasonError);
      return;
    }
    const validated = validateCorrectionContent(products, drafts, legs);
    if (!validated.ok) {
      setFormError(validated.error);
      return;
    }
    setFormError(null);
    const submission: SaleSubmission = {
      buyerName: trimOrNull(buyer.buyerName),
      buyerPhone: trimOrNull(buyer.buyerPhone),
      buyerEmail: trimOrNull(buyer.buyerEmail),
      payments: validated.content.payments,
      lineItems: validated.content.lineItems,
      reason: resolveReason(reason),
    };
    const idempotencyKey = resolveDialogKey(idempotencyRef, submission);
    try {
      await onSubmit(submission, idempotencyKey);
      onClose();
    } catch (caught) {
      setFormError((caught as Error).message);
    }
  };

  return (
    <Dialog open onClose={handleClose} fullWidth>
      <DialogTitle>Correct Sale</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {formError === null ? null : (
            <Alert severity="error" onClose={() => setFormError(null)}>
              {formError}
            </Alert>
          )}
          <SaleCorrectionAlerts missingProducts={missingProducts} />
          <PaymentLegFields
            legs={legs}
            paymentOptions={initial.paymentOptions}
            isLoading={isLoading}
            onLegChange={updateLeg}
            onAppendLeg={appendLeg}
            onRemoveLeg={removeLeg}
          />
          <BuyerFields form={buyer} isLoading={isLoading} onFormChange={handleBuyerChange} />
          <QuantityFields
            products={products}
            allocations={allocations}
            drafts={drafts}
            isLoading={isLoading}
            onDraftChange={handleDraftChange}
          />
          <TextField
            label="Correction Reason"
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            disabled={isLoading}
          />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={handleClose} disabled={isLoading}>
          Cancel
        </Button>
        <Button onClick={() => { void handleSubmit(); }} variant="contained" disabled={isLoading || blocked}>
          Save Correction
        </Button>
      </DialogActions>
    </Dialog>
  );
};

interface VoidSaleDialogProps {
  sale: SaleRow;
  isLoading: boolean;
  onClose: () => void;
  onSubmit: (sale: SaleRow, reason: string, idempotencyKey: string) => Promise<void>;
}

/** The void dialog: the required void reason and the void action. */
const VoidSaleDialog: React.FC<VoidSaleDialogProps> = ({ sale, isLoading, onClose, onSubmit }) => {
  const [reason, setReason] = useState('');
  const [formError, setFormError] = useState<string | null>(null);
  const idempotencyRef = useRef<{ fingerprint: string; key: string } | null>(null);

  const handleClose = (): void => {
    if (!isLoading) {
      onClose();
    }
  };

  const handleSubmit = async (): Promise<void> => {
    const trimmed = reason.trim();
    if (trimmed === '') {
      setFormError('Void Reason must not be blank.');
      return;
    }
    setFormError(null);
    const idempotencyKey = resolveDialogKey(idempotencyRef, { saleId: sale.saleId, reason: trimmed });
    try {
      await onSubmit(sale, trimmed, idempotencyKey);
      onClose();
    } catch (caught) {
      setFormError((caught as Error).message);
    }
  };

  return (
    <Dialog open onClose={handleClose} fullWidth>
      <DialogTitle>Void Sale</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {formError === null ? null : (
            <Alert severity="error" onClose={() => setFormError(null)}>
              {formError}
            </Alert>
          )}
          <TextField
            label="Void Reason"
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            disabled={isLoading}
          />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={handleClose} disabled={isLoading}>
          Cancel
        </Button>
        <Button onClick={() => { void handleSubmit(); }} variant="contained" disabled={isLoading}>
          Void Sale
        </Button>
      </DialogActions>
    </Dialog>
  );
};

interface SalesDialogsProps {
  correctSale: SaleRow | null;
  voidSale: SaleRow | null;
  products: ProductRow[];
  methods: PaymentMethodRow[];
  allocations: AllocationRow[];
  correcting: boolean;
  voiding: boolean;
  onCloseCorrect: () => void;
  onCloseVoid: () => void;
  onSubmitCorrect: (sale: SaleRow, submission: SaleSubmission, idempotencyKey: string) => Promise<void>;
  onSubmitVoid: (sale: SaleRow, reason: string, idempotencyKey: string) => Promise<void>;
}

/** The correct and void dialogs, each rendered only while its trigger is active. */
const SalesDialogs: React.FC<SalesDialogsProps> = ({
  correctSale,
  voidSale,
  products,
  methods,
  allocations,
  correcting,
  voiding,
  onCloseCorrect,
  onCloseVoid,
  onSubmitCorrect,
  onSubmitVoid,
}) => (
  <>
    {correctSale !== null && (
      <CorrectSaleDialog
        sale={correctSale}
        products={products}
        methods={methods}
        allocations={allocations}
        isLoading={correcting}
        onClose={onCloseCorrect}
        onSubmit={(submission, idempotencyKey) => onSubmitCorrect(correctSale, submission, idempotencyKey)}
      />
    )}
    {voidSale !== null && (
      <VoidSaleDialog sale={voidSale} isLoading={voiding} onClose={onCloseVoid} onSubmit={onSubmitVoid} />
    )}
  </>
);

interface SalesListProps {
  sales: SaleRow[];
  unitTimezone: string;
  saleOpen: boolean;
  busy: boolean;
  onCorrect: (sale: SaleRow) => void;
  onVoid: (sale: SaleRow) => void;
}

/** The recorded sales, or the empty state. */
const SalesList: React.FC<SalesListProps> = ({ sales, unitTimezone, saleOpen, busy, onCorrect, onVoid }) => {
  if (sales.length === 0) {
    return (
      <Typography variant="body2" color="text.secondary">
        No sales recorded yet.
      </Typography>
    );
  }
  return (
    <Stack spacing={0}>
      {sales.map((sale) => (
        <SaleRowCard
          key={sale.saleId}
          sale={sale}
          unitTimezone={unitTimezone}
          saleOpen={saleOpen}
          busy={busy}
          onCorrect={onCorrect}
          onVoid={onVoid}
        />
      ))}
    </Stack>
  );
};

export interface EventSalesSectionProps {
  event: EventRow;
  unitTimezone: string;
  catalogProducts: ProductRow[];
  unitPaymentMethods: PaymentMethodRow[];
  allocations: AllocationRow[];
  sales: SaleRow[];
  /** Refreshes the dataset after a write; may be async. */
  onChanged: () => void | Promise<unknown>;
  /** Opens the printable Sales Sheet / Payment Help Sheet dialog when supplied. */
  onOpenPrintableSheets?: () => void;
}

/** The Sales Desk header: the heading and the optional Printable Sheets action. */
const SalesDeskHeader: React.FC<{
  onOpenPrintableSheets?: () => void;
}> = ({ onOpenPrintableSheets }) => (
  <Stack direction="row" spacing={1} alignItems="center" justifyContent="space-between">
    <Typography variant="h6">Sales Desk</Typography>
    {onOpenPrintableSheets !== undefined && (
      <Button variant="outlined" onClick={onOpenPrintableSheets}>
        Printable Sheets
      </Button>
    )}
  </Stack>
);

/** The sales desk section for one Show & Sell event. */
export const EventSalesSection: React.FC<EventSalesSectionProps> = ({
  event,
  unitTimezone,
  catalogProducts,
  unitPaymentMethods,
  allocations,
  sales,
  onChanged,
  onOpenPrintableSheets,
}) => {
  const saleOpen = isSaleOpen(event.effectiveStatus);

  const [correctSale, setCorrectSale] = useState<SaleRow | null>(null);
  const [voidSale, setVoidSale] = useState<SaleRow | null>(null);

  const handleMutationError = (): void => {
    void onChanged();
  };

  const [correctSaleWrite, { loading: correcting }] = useMutation<GqlCorrectShowAndSellSaleMutation>(
    CORRECT_SHOW_AND_SELL_SALE,
    { onError: handleMutationError },
  );
  const [voidSaleWrite, { loading: voiding }] = useMutation<GqlVoidShowAndSellSaleMutation>(
    VOID_SHOW_AND_SELL_SALE,
    { onError: handleMutationError },
  );

  /** The quick-entry panel's own busy state, reported up via `onBusyChange`. */
  const [batchBusy, setBatchBusy] = useState(false);
  const dialogBusy = dialogBusyFor(correcting, voiding);
  const anyBusy = deskBusyFor(dialogBusy, batchBusy);

  const handleCorrectSubmit = async (
    sale: SaleRow,
    submission: SaleSubmission,
    idempotencyKey: string,
  ): Promise<void> => {
    await correctSaleWrite({
      variables: {
        input: {
          saleId: sale.saleId,
          showAndSellId: event.showAndSellId,
          payments: submission.payments,
          buyerName: submission.buyerName,
          buyerPhone: submission.buyerPhone,
          buyerEmail: submission.buyerEmail,
          lineItems: submission.lineItems,
          reason: submission.reason,
          expectedEventVersion: event.version,
          expectedSaleVersion: sale.version,
          idempotencyKey,
        },
      },
    });
    void onChanged();
  };

  const handleVoidSubmit = async (sale: SaleRow, reason: string, idempotencyKey: string): Promise<void> => {
    await voidSaleWrite({
      variables: {
        input: {
          saleId: sale.saleId,
          showAndSellId: event.showAndSellId,
          reason,
          expectedEventVersion: event.version,
          expectedSaleVersion: sale.version,
          idempotencyKey,
        },
      },
    });
    void onChanged();
  };

  return (
    <Stack spacing={2}>
      <SalesDeskHeader onOpenPrintableSheets={onOpenPrintableSheets} />
      <SalesStatusNotice event={event} />
      {saleOpen && catalogProducts.length > 0 && (
        // Keyed by the event id: the pathless layout route can swap
        // :showAndSellId under a mounted section, and the key forces the
        // panel (its drafts and attempt records) to remount cleanly per
        // event instead of re-pointing one event's desk at another's data.
        <SalesDeskBatchPanel
          key={event.showAndSellId}
          event={event}
          catalogProducts={catalogProducts}
          unitPaymentMethods={unitPaymentMethods}
          allocations={allocations}
          onChanged={onChanged}
          externalBusy={dialogBusy}
          onBusyChange={setBatchBusy}
        />
      )}
      <SalesList
        sales={sales}
        unitTimezone={unitTimezone}
        saleOpen={saleOpen}
        busy={anyBusy}
        onCorrect={setCorrectSale}
        onVoid={setVoidSale}
      />
      <SalesDialogs
        correctSale={correctSale}
        voidSale={voidSale}
        products={catalogProducts}
        methods={unitPaymentMethods}
        allocations={allocations}
        correcting={correcting}
        voiding={voiding}
        onCloseCorrect={() => setCorrectSale(null)}
        onCloseVoid={() => setVoidSale(null)}
        onSubmitCorrect={handleCorrectSubmit}
        onSubmitVoid={handleVoidSubmit}
      />
    </Stack>
  );
};
