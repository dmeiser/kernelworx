/**
 * EventSalesSection - the sales desk for one Show & Sell event (Show &
 * Sell, slice 5).
 *
 * Lists every sale recorded at the event: the buyer (falling back to
 * "Walk-up" for a nameless buyer), a "Rev N" chip once the sale carries
 * more than one revision, a "Voided" chip for VOIDED sales, the sale
 * instant in the unit's timezone, the payment method snapshot, the total
 * in integer cents, and one line per product line. While the event still
 * accepts sale writes (ACTIVE, ENDED, or REOPENED - the statuses the
 * backend's SALE_ALLOWED_STATUSES admits), each ACTIVE sale offers
 * "Correct" and "Void".
 *
 * Status gates: a SCHEDULED event shows an info alert and disables the
 * desk (sales entry opens once the Show & Sell starts); FINALIZED and
 * CANCELLED events show a locked alert and disable it too.
 *
 * While the event accepts sale writes and has catalog products, the header
 * sits above the inline Quick Entry panel (`SalesDeskBatchPanel`): the
 * Tallied Totals / Spreadsheet Entry batch modes that transcribe the paper
 * booth sheet without the dialog. The two share one busy state - the panel
 * reports its batch/refresh busy upward (`onBusyChange`) and receives the
 * dialogs' busy state down (`externalBusy`) - so the header's "Record Sale"
 * and each sale's "Correct"/"Void" stay disabled while any write is in
 * flight, and overlapping writes can never race `expectedEventVersion`.
 * "Record Sale" (outlined, beside "Printable Sheets") still opens the
 * sale-entry dialog: a
 * payment-method selector (the built-in Cash/Check/Other vocabulary plus
 * the unit's active custom methods), the PAY-05 split-payment hint, buyer
 * name/phone/email fields, and one "Immediate Qty for <productName>" /
 * "We Owe Qty for <productName>" pair per catalog product (the We Owe
 * inputs and the product's open-allocation remaining hint ride along; a
 * We-Owe-disabled event shows the disabled notice instead). Saving
 * validates every draft as a whole number within 0..1,000,000, requires a
 * non-empty batch where each submitted line carries at least one unit,
 * requires Buyer Name exactly when a line owes goods, and requires
 * non-blank Other Payment Details for the Other method - then invokes
 * CREATE_SHOW_AND_SELL_SALE with `expectedEventVersion: event.version`
 * and a fresh `createIdempotencyKey()`.
 *
 * "Correct" re-opens the same dialog prefilled from the sale's snapshot
 * (including a snapshot method that is no longer selectable, which the
 * backend keeps referenceable for corrections) plus a required "Correction
 * Reason", and invokes CORRECT_SHOW_AND_SELL_SALE with
 * `expectedSaleVersion: sale.version`. "Void" opens the void dialog with
 * a required "Void Reason" and invokes VOID_SHOW_AND_SELL_SALE. Every
 * dialog surfaces validation and mutation errors in one dismissible
 * `<Alert severity="error">` and stays open; a successful write closes
 * the dialog and calls `onChanged()`. When the caller supplies
 * `onOpenPrintableSheets`, the header offers "Printable Sheets".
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
  MenuItem,
  Stack,
  TextField,
  Typography,
} from '@mui/material';

import {
  CREATE_SHOW_AND_SELL_SALE,
  CORRECT_SHOW_AND_SELL_SALE,
  VOID_SHOW_AND_SELL_SALE,
} from '../../lib/showAndSellGraphql';
import { SalesDeskBatchPanel } from './SalesDeskBatchPanel';
import { createIdempotencyKey } from '../../lib/idempotency';
import { formatCents } from '../../lib/money';
import { STATUS_LABELS } from '../../lib/showAndSellStatus';
import type {
  GqlCreateShowAndSellSaleMutation,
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
/** One payment method the sale form can select. */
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
  { code: 'OTHER', label: 'Other' },
];

/** The unit's active custom payment methods as selectable options. */
const customPaymentOptions = (methods: PaymentMethodRow[]): PaymentOption[] =>
  methods
    .filter((method) => !method.isBuiltIn && method.isActive)
    .map((method) => ({ code: method.paymentMethodId, label: method.displayName }));

/**
 * The payment options for a sale form: the built-ins, the unit's active
 * custom methods, and - when correcting - the sale's own snapshot method
 * when it is no longer selectable, because the backend keeps a sale's
 * method referenceable for corrections even after it was deactivated.
 */
const paymentOptionsFor = (
  methods: PaymentMethodRow[],
  snapshot: SaleRow['paymentMethodSnapshot'] | null,
): PaymentOption[] => {
  const options = [...BUILT_IN_PAYMENT_OPTIONS, ...customPaymentOptions(methods)];
  if (snapshot === null || options.some((option) => option.code === snapshot.methodCode)) {
    return options;
  }
  return [...options, { code: snapshot.methodCode, label: snapshot.displayName }];
};

/** The quantity drafts of one product line: raw text for each input. */
interface LineDraft {
  immediateRaw: string;
  weOweRaw: string;
}

/** The buyer and payment fields of the sale form. */
interface SaleFormValues {
  buyerName: string;
  buyerPhone: string;
  buyerEmail: string;
  paymentMethodCode: string;
  otherDetails: string;
}

/** What a validated sale form submits; the dialogs add ids, versions, and reasons. */
interface SaleSubmission {
  buyerName: string | null;
  buyerPhone: string | null;
  buyerEmail: string | null;
  paymentMethodCode: string;
  otherDetails: string | null;
  lineItems: GqlShowAndSellSaleLineInput[];
  /** The correction reason; empty when the form records a new sale. */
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
    if (parseSaleQuantity(draft.immediateRaw) === null || parseSaleQuantity(draft.weOweRaw) === null) {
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
    const weOwe = parseSaleQuantity(draft.weOweRaw) as number;
    return immediate + weOwe > 0
      ? [{ productId: product.productId, immediateQty: immediate, weOweQty: weOwe }]
      : [];
  });

/** The Other payment details to submit: trimmed text for Other, null everywhere else. */
const resolveOtherDetails = (code: string, raw: string): string | null => {
  if (code !== 'OTHER') {
    return null;
  }
  return trimOrNull(raw);
};

/** The buyer-field rejection: a nameless buyer cannot be owed goods. */
const validateBuyerFields = (form: SaleFormValues, lineItems: GqlShowAndSellSaleLineInput[]): string | null => {
  const carriesWeOwe = lineItems.some((line) => line.weOweQty > 0);
  return carriesWeOwe && form.buyerName.trim() === ''
    ? 'Buyer Name is required when the sale carries We Owe quantity.'
    : null;
};

/** True while a record/correct/void dialog write is in flight. */
const dialogBusyFor = (recording: boolean, correcting: boolean, voiding: boolean): boolean =>
  recording || correcting || voiding;

/** True while any write on the desk is in flight: overlapping writes race `expectedEventVersion`. */
const deskBusyFor = (dialogBusy: boolean, batchBusy: boolean): boolean => dialogBusy || batchBusy;

/** The Other payment details rejection: Other requires non-blank details. */
const validateOtherDetails = (form: SaleFormValues): string | null => {
  if (form.paymentMethodCode !== 'OTHER') {
    return null;
  }
  return resolveOtherDetails(form.paymentMethodCode, form.otherDetails) === null
    ? 'Other Payment Details must be non-blank text.'
    : null;
};

/** The correction-reason rejection: a correction must be explainable. */
const validateCorrectionReason = (reason: string, required: boolean): string | null => {
  if (required && reason.trim() === '') {
    return 'Correction Reason must not be blank.';
  }
  return null;
};

/** The trimmed correction reason to submit; blank text becomes an empty string. */
const resolveReason = (reason: string): string => trimOrNull(reason) ?? '';

/** The validated sale form's submission, or the first rejection reason. */
type SaleValidation = { ok: true; submission: SaleSubmission } | { ok: false; error: string };

/** Validates the sale form: quantities, a non-empty batch, the buyer name, and Other's details. */
const validateSaleForm = (
  products: ProductRow[],
  drafts: Record<string, LineDraft>,
  form: SaleFormValues,
): SaleValidation => {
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
  const buyerError = validateBuyerFields(form, lineItems);
  if (buyerError !== null) {
    return { ok: false, error: buyerError };
  }
  const detailsError = validateOtherDetails(form);
  if (detailsError !== null) {
    return { ok: false, error: detailsError };
  }
  return {
    ok: true,
    submission: {
      buyerName: trimOrNull(form.buyerName),
      buyerPhone: trimOrNull(form.buyerPhone),
      buyerEmail: trimOrNull(form.buyerEmail),
      paymentMethodCode: form.paymentMethodCode,
      otherDetails: resolveOtherDetails(form.paymentMethodCode, form.otherDetails),
      lineItems,
      reason: '',
    },
  };
};

/** A nullable sale field as editable text: blanks become the empty string. */
const editableText = (value: string | null | undefined): string => value ?? '';

/** The buyer and payment fields a new sale form starts with. */
const blankSaleForm = (): SaleFormValues => ({
  buyerName: '',
  buyerPhone: '',
  buyerEmail: '',
  paymentMethodCode: 'CASH',
  otherDetails: '',
});

/** The buyer and payment fields a correction starts with, from the sale's snapshot. */
const saleFormValues = (sale: SaleRow): SaleFormValues => ({
  buyerName: editableText(sale.buyerName),
  buyerPhone: editableText(sale.buyerPhone),
  buyerEmail: editableText(sale.buyerEmail),
  paymentMethodCode: sale.paymentMethodSnapshot.methodCode,
  otherDetails: editableText(sale.paymentMethodSnapshot.otherDetails),
});

/** The blank quantity drafts every sale form starts with. */
const blankLineDrafts = (products: ProductRow[]): Record<string, LineDraft> => {
  const drafts: Record<string, LineDraft> = {};
  for (const product of products) {
    drafts[product.productId] = { immediateRaw: '0', weOweRaw: '0' };
  }
  return drafts;
};

/** One product's drafts inside a sale being corrected. */
const correctionDraftFor = (line: SaleRow['lineItems'][number] | undefined, weOweEnabled: boolean): LineDraft => {
  if (line === undefined) {
    return { immediateRaw: '0', weOweRaw: '0' };
  }
  return {
    immediateRaw: String(line.immediateQty),
    weOweRaw: weOweEnabled ? String(line.weOweQty) : '0',
  };
};

/**
 * The quantity drafts a correction starts with: the sale's recorded
 * quantities, with We Owe zeroed when the event no longer has We Owe
 * enabled - a disabled event refuses We Owe quantity, so a correction
 * cannot carry it.
 */
const saleLineDrafts = (
  products: ProductRow[],
  sale: SaleRow,
  weOweEnabled: boolean,
): Record<string, LineDraft> => {
  const drafts: Record<string, LineDraft> = {};
  for (const product of products) {
    const line = sale.lineItems.find((item) => item.productId === product.productId);
    drafts[product.productId] = correctionDraftFor(line, weOweEnabled);
  }
  return drafts;
};

/** Everything the sale form starts with: payment options, buyer fields, and quantity drafts. */
interface SaleFormInitial {
  paymentOptions: PaymentOption[];
  form: SaleFormValues;
  drafts: Record<string, LineDraft>;
}

/** The sale form's initial state: blanks when recording, the sale's snapshot when correcting. */
const saleFormInitial = (
  sale: SaleRow | null,
  products: ProductRow[],
  methods: PaymentMethodRow[],
  weOweEnabled: boolean,
): SaleFormInitial => ({
  paymentOptions: paymentOptionsFor(methods, sale === null ? null : sale.paymentMethodSnapshot),
  form: sale === null ? blankSaleForm() : saleFormValues(sale),
  drafts: sale === null ? blankLineDrafts(products) : saleLineDrafts(products, sale, weOweEnabled),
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

/** One sale line's display: the product, its total quantity, and its owed share. */
const saleLineLabel = (line: SaleRow['lineItems'][number]): string => {
  const quantity = line.immediateQty + line.weOweQty;
  const owed = line.weOweQty > 0 ? ` · ${line.weOweQty} owed` : '';
  return `${line.productNameSnapshot} × ${quantity}${owed}`;
};

interface PaymentFieldsProps {
  options: PaymentOption[];
  form: SaleFormValues;
  isLoading: boolean;
  onFormChange: (key: keyof SaleFormValues, value: string) => void;
}

/** The payment method selector, the PAY-05 split-payment hint, and Other's details field. */
const PaymentFields: React.FC<PaymentFieldsProps> = ({ options, form, isLoading, onFormChange }) => (
  <>
    <TextField
      select
      label="Payment Method"
      value={form.paymentMethodCode}
      onChange={(event) => onFormChange('paymentMethodCode', event.target.value)}
      disabled={isLoading}
      helperText="For split payments, select Other and enter each payment method and amount."
    >
      {options.map((option) => (
        <MenuItem key={option.code} value={option.code}>
          {option.label}
        </MenuItem>
      ))}
    </TextField>
    {form.paymentMethodCode === 'OTHER' && (
      <TextField
        label="Other Payment Details"
        value={form.otherDetails}
        onChange={(event) => onFormChange('otherDetails', event.target.value)}
        disabled={isLoading}
      />
    )}
  </>
);

interface BuyerFieldsProps {
  form: SaleFormValues;
  isLoading: boolean;
  onFormChange: (key: keyof SaleFormValues, value: string) => void;
}

/** The buyer name, phone, and email fields; the name is required only for We Owe sales. */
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
  weOweEnabled: boolean;
  isLoading: boolean;
  onDraftChange: (productId: string, field: keyof LineDraft, value: string) => void;
}

/** One immediate/we-owe quantity pair per catalog product, with the open-allocation hint. */
const QuantityFields: React.FC<QuantityFieldsProps> = ({
  products,
  allocations,
  drafts,
  weOweEnabled,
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
          {weOweEnabled && (
            <TextField
              label={`We Owe Qty for ${product.productName}`}
              value={draft.weOweRaw}
              onChange={(event) => onDraftChange(product.productId, 'weOweRaw', event.target.value)}
              disabled={isLoading}
              inputProps={{ inputMode: 'numeric' }}
            />
          )}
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
const findMissingCatalogLines = (
  sale: SaleRow | null,
  products: ProductRow[],
): SaleRow['lineItems'] => {
  if (sale === null) {
    return [];
  }
  const productIds = new Set(products.map((product) => product.productId));
  return sale.lineItems.filter((item) => !productIds.has(item.productId));
};

/** True when correcting a sale on a we-owe-disabled event that carries stored we-owe qty. */
const hasDroppedStoredWeOwe = (sale: SaleRow | null, weOweEnabled: boolean): boolean =>
  sale !== null && !weOweEnabled && sale.lineItems.some((item) => item.weOweQty > 0);

/** Trimmed Other payment details from a sale snapshot, or null when blank. */
const saleOtherDetails = (sale: SaleRow): string | null =>
  trimOrNull(editableText(sale.paymentMethodSnapshot.otherDetails));

/** Alerts for sale corrections that drop stored we-owe or reference missing products. */
const SaleCorrectionAlerts: React.FC<{
  dropsWeOwe: boolean;
  missingProducts: SaleRow['lineItems'];
}> = ({ dropsWeOwe, missingProducts }) => (
  <>
    {dropsWeOwe && (
      <Alert severity="warning">
        We Owe is disabled for this Show &amp; Sell. Saving this correction will set stored We Owe quantities to 0.
      </Alert>
    )}
    {missingProducts.length > 0 && (
      <Alert severity="error">
        {`Cannot correct this sale because these products are missing from the catalog: ${missingProducts
          .map((item) => item.productNameSnapshot)
          .join(', ')}.`}
      </Alert>
    )}
  </>
);

interface SaleFormDialogProps {
  /** The sale being corrected; null records a new sale. */
  sale: SaleRow | null;
  title: string;
  submitLabel: string;
  products: ProductRow[];
  methods: PaymentMethodRow[];
  allocations: AllocationRow[];
  weOweEnabled: boolean;
  isLoading: boolean;
  onClose: () => void;
  onSubmit: (submission: SaleSubmission, idempotencyKey: string) => Promise<void>;
}

/** The sale entry dialog: payment method, buyer fields, quantity drafts, and the correction reason. */
const SaleFormDialog: React.FC<SaleFormDialogProps> = ({
  sale,
  title,
  submitLabel,
  products,
  methods,
  allocations,
  weOweEnabled,
  isLoading,
  onClose,
  onSubmit,
}) => {
  const initial = saleFormInitial(sale, products, methods, weOweEnabled);
  const [form, setForm] = useState(initial.form);
  const [drafts, setDrafts] = useState(initial.drafts);
  const [reason, setReason] = useState('');
  const [formError, setFormError] = useState<string | null>(null);
  const idempotencyRef = useRef<{ fingerprint: string; key: string } | null>(null);

  const missingProducts = findMissingCatalogLines(sale, products);
  const dropsWeOwe = hasDroppedStoredWeOwe(sale, weOweEnabled);
  const blocked = missingProducts.length > 0;

  const handleClose = (): void => {
    if (!isLoading) {
      onClose();
    }
  };

  const handleFormChange = (key: keyof SaleFormValues, value: string): void => {
    setForm((prev) => ({ ...prev, [key]: value }));
  };

  const handleDraftChange = (productId: string, field: keyof LineDraft, value: string): void => {
    setDrafts((prev) => ({ ...prev, [productId]: { ...prev[productId], [field]: value } }));
  };

  const handleSubmit = async (): Promise<void> => {
    if (blocked) {
      return;
    }
    const reasonError = validateCorrectionReason(reason, sale !== null);
    if (reasonError !== null) {
      setFormError(reasonError);
      return;
    }
    const validated = validateSaleForm(products, drafts, form);
    if (!validated.ok) {
      setFormError(validated.error);
      return;
    }
    setFormError(null);
    const submission: SaleSubmission = { ...validated.submission, reason: resolveReason(reason) };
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
      <DialogTitle>{title}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {formError === null ? null : (
            <Alert severity="error" onClose={() => setFormError(null)}>
              {formError}
            </Alert>
          )}
          <SaleCorrectionAlerts dropsWeOwe={dropsWeOwe} missingProducts={missingProducts} />
          <PaymentFields
            options={initial.paymentOptions}
            form={form}
            isLoading={isLoading}
            onFormChange={handleFormChange}
          />
          <BuyerFields form={form} isLoading={isLoading} onFormChange={handleFormChange} />
          {!weOweEnabled && <Alert severity="info">We Owe is disabled for this Show & Sell</Alert>}
          <QuantityFields
            products={products}
            allocations={allocations}
            drafts={drafts}
            weOweEnabled={weOweEnabled}
            isLoading={isLoading}
            onDraftChange={handleDraftChange}
          />
          {sale !== null && (
            <TextField
              label="Correction Reason"
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              disabled={isLoading}
            />
          )}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={handleClose} disabled={isLoading}>
          Cancel
        </Button>
        <Button onClick={() => { void handleSubmit(); }} variant="contained" disabled={isLoading || blocked}>
          {submitLabel}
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

interface SaleRowCardProps {
  sale: SaleRow;
  unitTimezone: string;
  saleOpen: boolean;
  busy: boolean;
  onCorrect: (sale: SaleRow) => void;
  onVoid: (sale: SaleRow) => void;
}

/** One recorded sale: buyer, markers, payment, other details, time, total, lines, and actions. */
const SaleRowCard: React.FC<SaleRowCardProps> = ({ sale, unitTimezone, saleOpen, busy, onCorrect, onVoid }) => {
  const otherDetails = saleOtherDetails(sale);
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
        {`${formatInTimezone(sale.saleAt, unitTimezone)} · ${sale.paymentMethodSnapshot.displayName} · ${formatCents(sale.totalCents)}`}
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

interface SalesDialogsProps {
  recordOpen: boolean;
  correctSale: SaleRow | null;
  voidSale: SaleRow | null;
  products: ProductRow[];
  methods: PaymentMethodRow[];
  allocations: AllocationRow[];
  weOweEnabled: boolean;
  recording: boolean;
  correcting: boolean;
  voiding: boolean;
  onCloseRecord: () => void;
  onCloseCorrect: () => void;
  onCloseVoid: () => void;
  onSubmitRecord: (submission: SaleSubmission, idempotencyKey: string) => Promise<void>;
  onSubmitCorrect: (sale: SaleRow, submission: SaleSubmission, idempotencyKey: string) => Promise<void>;
  onSubmitVoid: (sale: SaleRow, reason: string, idempotencyKey: string) => Promise<void>;
}

/** The record, correct, and void dialogs, each rendered only while its trigger is active. */
const SalesDialogs: React.FC<SalesDialogsProps> = ({
  recordOpen,
  correctSale,
  voidSale,
  products,
  methods,
  allocations,
  weOweEnabled,
  recording,
  correcting,
  voiding,
  onCloseRecord,
  onCloseCorrect,
  onCloseVoid,
  onSubmitRecord,
  onSubmitCorrect,
  onSubmitVoid,
}) => (
  <>
    {recordOpen && (
      <SaleFormDialog
        sale={null}
        title="Record Sale"
        submitLabel="Save Sale"
        products={products}
        methods={methods}
        allocations={allocations}
        weOweEnabled={weOweEnabled}
        isLoading={recording}
        onClose={onCloseRecord}
        onSubmit={onSubmitRecord}
      />
    )}
    {correctSale !== null && (
      <SaleFormDialog
        sale={correctSale}
        title="Correct Sale"
        submitLabel="Save Correction"
        products={products}
        methods={methods}
        allocations={allocations}
        weOweEnabled={weOweEnabled}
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

/** The Sales Desk header: the heading, the We Owe chip, Printable Sheets, and the outlined Record Sale trigger. */
const SalesDeskHeader: React.FC<{
  weOweEnabled: boolean;
  saleOpen: boolean;
  /** True while any write (dialog or quick-entry batch) is in flight. */
  busy: boolean;
  onOpenPrintableSheets?: () => void;
  onRecord: () => void;
}> = ({ weOweEnabled, saleOpen, busy, onOpenPrintableSheets, onRecord }) => (
  <Stack direction="row" spacing={1} alignItems="center" justifyContent="space-between">
    <Typography variant="h6">Sales Desk</Typography>
    <Stack direction="row" spacing={1} alignItems="center">
      {weOweEnabled && <Chip label="We Owe Enabled" size="small" color="secondary" />}
      {onOpenPrintableSheets !== undefined && (
        <Button variant="outlined" onClick={onOpenPrintableSheets}>
          Printable Sheets
        </Button>
      )}
      <Button variant="outlined" onClick={onRecord} disabled={!saleOpen || busy}>
        Record Sale
      </Button>
    </Stack>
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

  const [recordOpen, setRecordOpen] = useState(false);
  const [correctSale, setCorrectSale] = useState<SaleRow | null>(null);
  const [voidSale, setVoidSale] = useState<SaleRow | null>(null);

  const handleMutationError = (): void => {
    void onChanged();
  };

  const [createSale, { loading: recording }] = useMutation<GqlCreateShowAndSellSaleMutation>(
    CREATE_SHOW_AND_SELL_SALE,
    { onError: handleMutationError },
  );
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
  const dialogBusy = dialogBusyFor(recording, correcting, voiding);
  const anyBusy = deskBusyFor(dialogBusy, batchBusy);

  const handleRecordSubmit = async (submission: SaleSubmission, idempotencyKey: string): Promise<void> => {
    await createSale({
      variables: {
        input: {
          showAndSellId: event.showAndSellId,
          paymentMethodCode: submission.paymentMethodCode,
          otherDetails: submission.otherDetails,
          buyerName: submission.buyerName,
          buyerPhone: submission.buyerPhone,
          buyerEmail: submission.buyerEmail,
          lineItems: submission.lineItems,
          expectedEventVersion: event.version,
          idempotencyKey,
        },
      },
    });
    void onChanged();
  };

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
          paymentMethodCode: submission.paymentMethodCode,
          otherDetails: submission.otherDetails,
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
      <SalesDeskHeader
        weOweEnabled={event.weOweEnabled}
        saleOpen={saleOpen}
        busy={anyBusy}
        onOpenPrintableSheets={onOpenPrintableSheets}
        onRecord={() => setRecordOpen(true)}
      />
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
        recordOpen={recordOpen}
        correctSale={correctSale}
        voidSale={voidSale}
        products={catalogProducts}
        methods={unitPaymentMethods}
        allocations={allocations}
        weOweEnabled={event.weOweEnabled}
        recording={recording}
        correcting={correcting}
        voiding={voiding}
        onCloseRecord={() => setRecordOpen(false)}
        onCloseCorrect={() => setCorrectSale(null)}
        onCloseVoid={() => setVoidSale(null)}
        onSubmitRecord={handleRecordSubmit}
        onSubmitCorrect={handleCorrectSubmit}
        onSubmitVoid={handleVoidSubmit}
      />
    </Stack>
  );
};
