/**
 * SalesDeskBatchPanel - the Show & Sell Sales Desk quick-entry panel.
 *
 * Two inline modes for transcribing the paper booth sheet without opening
 * the per-sale dialog (the Record/Correct/Void workflows live on in
 * EventSalesSection next to this panel):
 *
 * - **Tallied Totals** (default): a compact Product x Payment Method grid
 *   matching the Page 2 Tally Grid - one column per active payment method
 *   with Other last. "Save Tallied Sales" saves one walk-up
 *   `CREATE_SHOW_AND_SELL_SALE` per payment column that carries units.
 * - **Spreadsheet Entry**: a row-by-row ledger transcription (Page 1 Sales
 *   Ledger) with live per-row totals and per-method total chips. "+ Add
 *   Row" appends rows; "Save Spreadsheet Sales" saves one walk-up sale per
 *   non-empty row.
 *
 * Both modes pre-validate the whole batch through the pure helpers in
 * `lib/salesDeskMath.ts` before the first mutation goes out, then commit
 * SEQUENTIALLY with a locally advancing `expectedEventVersion` (the
 * backend increments `event.version` by one per sale and checks the
 * expected version). Each committed entry is cleared from its draft
 * immediately, so a mid-batch failure leaves only the unsaved entries in
 * the draft: `onChanged()` fires so the saved sales appear and the fresh
 * `event.version` lands, and clicking Save again re-submits exactly the
 * remaining entries.
 *
 * Idempotency is per draft entry, keyed by its groupKey (a tally payment
 * code or a spreadsheet row id) - never by payload content, so two
 * identical drafts in one batch (two Cash rows) are two distinct logical
 * writes with distinct keys. Each entry's attempt record also replays the
 * `expectedEventVersion` its previous attempt used, and its fate on failure
 * follows the backend's two-case idempotency contract: the `IDEM#` marker
 * is written atomically inside `TransactWriteItems` and its fingerprint
 * covers the whole input, `expectedEventVersion` included.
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
 * mode toggle, and - through `onBusyChange` - the section's Record,
 * Correct, and Void buttons) until a possibly-async `onChanged()` refresh
 * settles, so overlapping writes can never race `expectedEventVersion`.
 *
 * The spreadsheet row draft field is named `qtys` (per the Sales Desk UX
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
  buildSpreadsheetSalesPlan,
  buildTalliedSalesPlan,
  EMPTY_DESK_BATCH_MESSAGE,
  orderSalesPaymentOptions,
  parseDeskQuantity,
  OTHER_PAYMENT_CODE,
} from '../../lib/salesDeskMath';
import type {
  DeskPaymentOption,
  DeskQuantityGrid,
  DeskSaleEntry,
  DeskSalesPlan,
  DeskSpreadsheetRowDraft,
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

/** The two quick-entry modes; Tallied Totals is the default. */
type DeskMode = 'tallied' | 'spreadsheet';

/** One Spreadsheet Entry row: the raw draft (its attempt record lives in the panel's ref map). */
type SpreadsheetRow = DeskSpreadsheetRowDraft;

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
  /** True while a sibling write (the record/correct/void dialogs) is in flight. */
  externalBusy?: boolean;
  /** Reports the panel's own busy state so the section can gate sibling writes. */
  onBusyChange?: (busy: boolean) => void;
}

/** Module-level row counter so every spreadsheet row gets a distinct id. */
let rowSequence = 0;

/** A fresh spreadsheet row: blank quantities, Cash. Keys are minted per commit attempt, not per row. */
const blankSpreadsheetRow = (): SpreadsheetRow => {
  rowSequence += 1;
  return {
    rowId: `desk-row-${rowSequence}`,
    paymentCode: 'CASH',
    otherDetails: '',
    qtys: {},
  };
};

/** The three blank rows the Spreadsheet Entry mode starts with. */
const blankSpreadsheetRows = (): SpreadsheetRow[] => [blankSpreadsheetRow(), blankSpreadsheetRow(), blankSpreadsheetRow()];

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

/** The live validation refusal to show: every plan refusal except the empty-batch hint. */
const livePlanErrorFor = (plan: DeskSalesPlan): string | null =>
  plan.error !== null && plan.error !== EMPTY_DESK_BATCH_MESSAGE ? plan.error : null;

/** The empty-batch hint to show: only after a Save click on an empty form. */
const emptyBatchErrorFor = (showEmptyError: boolean, plan: DeskSalesPlan): string | null =>
  showEmptyError && plan.error === EMPTY_DESK_BATCH_MESSAGE ? plan.error : null;

/** The panel's busy gate: its own save or refresh state, or a sibling dialog write. */
const panelBusyFor = (saving: boolean, running: boolean, refreshing: boolean, externalBusy?: boolean): boolean =>
  saving || running || refreshing || externalBusy === true;

/** One product's Tallied Totals row: name, price, open allocation left, per-method cells, row sum. */
interface TallyRowProps {
  product: ProductRow;
  /** The open allocation remaining, or null once the event is finalized. */
  remaining: number | null;
  grid: DeskQuantityGrid;
  paymentOptions: DeskPaymentOption[];
  disabled: boolean;
  onCellChange: (paymentCode: string, productId: string, value: string) => void;
}

/** One product row of the tally grid: Product | Price | Left | one cell per payment | Row Qty | Row Total. */
const TallyRow: React.FC<TallyRowProps> = ({ product, remaining, grid, paymentOptions, disabled, onCellChange }) => {
  let rowQty = 0;
  for (const option of paymentOptions) {
    rowQty += positiveQty(parseDeskQuantity(grid[option.code]?.[product.productId] ?? ''));
  }
  return (
    <TableRow>
      <TableCell>{product.productName}</TableCell>
      <TableCell align="right">{formatCents(product.priceCents)}</TableCell>
      <TableCell align="right">{remaining === null ? '—' : remaining}</TableCell>
      {paymentOptions.map((option) => (
        <TableCell key={option.code} align="right">
          <TextField
            size="small"
            value={grid[option.code]?.[product.productId] ?? ''}
            onChange={(event) => onCellChange(option.code, product.productId, event.target.value)}
            disabled={disabled}
            placeholder="0"
            slotProps={{
              htmlInput: {
                'aria-label': `${product.productName} — ${option.label}`,
                inputMode: 'numeric',
                min: 0,
              },
            }}
            sx={{ width: 72 }}
          />
        </TableCell>
      ))}
      <TableCell align="right">{rowQty}</TableCell>
      <TableCell align="right">{formatCents(rowQty * product.priceCents)}</TableCell>
    </TableRow>
  );
};

/** The Tallied Totals grid: the table, the conditional Other-details field, and the save button. */
interface TallyEntryTableProps {
  products: ProductRow[];
  grid: DeskQuantityGrid;
  paymentOptions: DeskPaymentOption[];
  remainingByProduct: Record<string, number>;
  checkAllocations: boolean;
  plan: DeskSalesPlan;
  otherDetails: string;
  saving: boolean;
  onCellChange: (paymentCode: string, productId: string, value: string) => void;
  onOtherDetailsChange: (value: string) => void;
  onSave: () => void;
}

/** The default mode: the Product x Payment Method tally grid with live Totals footer. */
const TallyEntryTable: React.FC<TallyEntryTableProps> = ({
  products,
  grid,
  paymentOptions,
  remainingByProduct,
  checkAllocations,
  plan,
  otherDetails,
  saving,
  onCellChange,
  onOtherDetailsChange,
  onSave,
}) => {
  const showOtherDetailsField = plan.sales.some((entry) => entry.paymentCode === OTHER_PAYMENT_CODE);
  return (
    <>
      <TableContainer component={Paper} variant="outlined">
        <Table size="small" aria-label="Tallied sales entry">
          <TableHead>
            <TableRow>
              <TableCell>Product</TableCell>
              <TableCell align="right">Price</TableCell>
              <TableCell align="right">Left</TableCell>
              {paymentOptions.map((option) => (
                <TableCell key={option.code} align="right">
                  {option.label}
                </TableCell>
              ))}
              <TableCell align="right">Row Qty</TableCell>
              <TableCell align="right">Row Total</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {products.map((product) => (
              <TallyRow
                key={product.productId}
                product={product}
                remaining={checkAllocations ? remainingByProduct[product.productId] ?? 0 : null}
                grid={grid}
                paymentOptions={paymentOptions}
                disabled={saving}
                onCellChange={onCellChange}
              />
            ))}
          </TableBody>
          <TableFooter>
            <TableRow sx={{ backgroundColor: 'action.hover' }}>
              <TableCell>Totals</TableCell>
              <TableCell />
              <TableCell />
              {paymentOptions.map((option) => (
                <TableCell key={option.code} align="right">
                  {formatCents(plan.totalsByMethod[option.code] ?? 0)}
                </TableCell>
              ))}
              <TableCell align="right">{plan.totalUnits}</TableCell>
              <TableCell align="right">{formatCents(plan.grandTotalCents)}</TableCell>
            </TableRow>
          </TableFooter>
        </Table>
      </TableContainer>
      {showOtherDetailsField && (
        <TextField
          size="small"
          label="Other Payment Details"
          required
          value={otherDetails}
          onChange={(event) => onOtherDetailsChange(event.target.value)}
          disabled={saving}
        />
      )}
      <Stack direction="row" justifyContent="flex-end">
        <Button variant="contained" onClick={onSave} disabled={saving}>
          Save Tallied Sales
        </Button>
      </Stack>
    </>
  );
};

/** One Spreadsheet Entry ledger row: index, per-product cells, payment, row total, remove. */
interface SpreadsheetRowViewProps {
  rowIndex: number;
  row: SpreadsheetRow;
  products: ProductRow[];
  paymentOptions: DeskPaymentOption[];
  disabled: boolean;
  onRowPatch: (rowId: string, patch: Partial<DeskSpreadsheetRowDraft>) => void;
  onRemove: (rowId: string) => void;
}

/** The live dollar total of one spreadsheet row, ignoring cells that do not parse. */
const spreadsheetRowTotalCents = (row: SpreadsheetRow, products: ProductRow[]): number => {
  let total = 0;
  for (const product of products) {
    total += positiveQty(parseDeskQuantity(row.qtys[product.productId] ?? '')) * product.priceCents;
  }
  return total;
};

/** One ledger row of the spreadsheet table. */
const SpreadsheetRowView: React.FC<SpreadsheetRowViewProps> = ({
  rowIndex,
  row,
  products,
  paymentOptions,
  disabled,
  onRowPatch,
  onRemove,
}) => (
  <TableRow>
    <TableCell>{rowIndex + 1}</TableCell>
    {products.map((product) => (
      <TableCell key={product.productId} align="right">
        <TextField
          size="small"
          value={row.qtys[product.productId] ?? ''}
          onChange={(event) => onRowPatch(row.rowId, { qtys: { ...row.qtys, [product.productId]: event.target.value } })}
          disabled={disabled}
          placeholder="0"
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
      <Stack spacing={0.5}>
        <TextField
          select
          size="small"
          value={row.paymentCode}
          onChange={(event) => onRowPatch(row.rowId, { paymentCode: event.target.value })}
          disabled={disabled}
          slotProps={{ htmlInput: { 'aria-label': `Row ${rowIndex + 1} Payment Method` } }}
        >
          {paymentOptions.map((option) => (
            <MenuItem key={option.code} value={option.code}>
              {option.label}
            </MenuItem>
          ))}
        </TextField>
        {row.paymentCode === OTHER_PAYMENT_CODE && (
          <TextField
            size="small"
            placeholder="Other details"
            value={row.otherDetails}
            onChange={(event) => onRowPatch(row.rowId, { otherDetails: event.target.value })}
            disabled={disabled}
            slotProps={{ htmlInput: { 'aria-label': `Row ${rowIndex + 1} Other Details` } }}
          />
        )}
      </Stack>
    </TableCell>
    <TableCell align="right">{formatCents(spreadsheetRowTotalCents(row, products))}</TableCell>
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

/** The live per-method payment total chips under the spreadsheet table, plus the grand total. */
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

/** The Spreadsheet Entry table: the ledger rows, the Running Totals footer, the chips, and the buttons. */
interface SpreadsheetEntryTableProps {
  rows: SpreadsheetRow[];
  products: ProductRow[];
  paymentOptions: DeskPaymentOption[];
  plan: DeskSalesPlan;
  saving: boolean;
  onRowPatch: (rowId: string, patch: Partial<DeskSpreadsheetRowDraft>) => void;
  onRemove: (rowId: string) => void;
  onAddRow: () => void;
  onSave: () => void;
}

/** The row-by-row mode: zero mental math, one sale per non-empty ledger row. */
const SpreadsheetEntryTable: React.FC<SpreadsheetEntryTableProps> = ({
  rows,
  products,
  paymentOptions,
  plan,
  saving,
  onRowPatch,
  onRemove,
  onAddRow,
  onSave,
}) => (
  <>
    <TableContainer component={Paper} variant="outlined">
      <Table size="small" aria-label="Spreadsheet sales entry">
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
            <SpreadsheetRowView
              key={row.rowId}
              rowIndex={rowIndex}
              row={row}
              products={products}
              paymentOptions={paymentOptions}
              disabled={saving}
              onRowPatch={onRowPatch}
              onRemove={onRemove}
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
        Save Spreadsheet Sales
      </Button>
    </Stack>
  </>
);

/**
 * The panel's alerts: a mutation failure (dismissible; batchError is
 * reserved for it), the live validation refusal (renders and clears itself
 * as the user edits), or the empty-batch hint (only after a Save click on
 * an empty form).
 */
const BatchAlert: React.FC<{
  batchError: string | null;
  livePlanError: string | null;
  emptyBatchError: string | null;
  onDismiss: () => void;
}> = ({ batchError, livePlanError, emptyBatchError, onDismiss }) => {
  if (batchError !== null) {
    return (
      <Alert severity="error" onClose={onDismiss}>
        {batchError}
      </Alert>
    );
  }
  const validationError = livePlanError ?? emptyBatchError;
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

/** The Sales Desk quick-entry panel: Tallied Totals and Spreadsheet Entry modes over one batch commit loop. */
export const SalesDeskBatchPanel: React.FC<SalesDeskBatchPanelProps> = ({
  event,
  catalogProducts,
  unitPaymentMethods,
  allocations,
  onChanged,
  externalBusy,
  onBusyChange,
}) => {
  const [mode, setMode] = useState<DeskMode>('tallied');
  const [tallyGrid, setTallyGrid] = useState<DeskQuantityGrid>({});
  const [otherDetails, setOtherDetails] = useState('');
  const [rows, setRows] = useState<SpreadsheetRow[]>(blankSpreadsheetRows);
  const [batchError, setBatchError] = useState<string | null>(null);
  const [showEmptyError, setShowEmptyError] = useState(false);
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

  /** One attempt record per draft entry (tally payment code or spreadsheet row id). */
  const entryAttemptRef = useRef<Map<string, EntryAttempt>>(new Map());

  const paymentOptions = useMemo(() => orderSalesPaymentOptions(unitPaymentMethods), [unitPaymentMethods]);
  const remainingByProduct = useMemo(
    () => openRemainingByProduct(allocations, catalogProducts),
    [allocations, catalogProducts],
  );
  const checkAllocations = !event.latestFinalizationId;

  const tallyPlan = useMemo(
    () =>
      buildTalliedSalesPlan(
        tallyGrid,
        catalogProducts,
        paymentOptions,
        otherDetails,
        remainingByProduct,
        checkAllocations,
      ),
    [tallyGrid, catalogProducts, paymentOptions, otherDetails, remainingByProduct, checkAllocations],
  );
  const spreadsheetPlan = useMemo(
    () => buildSpreadsheetSalesPlan(rows, catalogProducts, remainingByProduct, checkAllocations),
    [rows, catalogProducts, remainingByProduct, checkAllocations],
  );
  const activePlan = mode === 'tallied' ? tallyPlan : spreadsheetPlan;
  const livePlanError = livePlanErrorFor(activePlan);
  const emptyBatchError = emptyBatchErrorFor(showEmptyError, activePlan);

  // `running` holds the gate across the whole batch (including the gaps
  // between sequential mutations, where `saving` flickers false); a pending
  // `onChanged()` refresh or a sibling dialog write keeps it shut too.
  const panelBusy = panelBusyFor(saving, running, refreshing, externalBusy);

  // Gate the section's Record/Correct/Void buttons while the panel is busy,
  // and clear the flag if the panel unmounts while busy.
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
   * Any draft edit or mode switch clears the stale batch error and the
   * empty-batch hint: batchError is reserved for mutation failures, and a
   * client-side refusal lives (and dies) as live validation.
   */
  const clearDraftErrors = (): void => {
    setBatchError(null);
    setShowEmptyError(false);
  };

  const updateTallyCell = (paymentCode: string, productId: string, value: string): void => {
    clearDraftErrors();
    setTallyGrid((previous) => ({ ...previous, [paymentCode]: { ...previous[paymentCode], [productId]: value } }));
  };

  const updateOtherDetails = (value: string): void => {
    clearDraftErrors();
    setOtherDetails(value);
  };

  const clearTallyColumn = (paymentCode: string): void => {
    setTallyGrid((previous) => {
      const next = { ...previous };
      delete next[paymentCode];
      return next;
    });
  };

  const updateSpreadsheetRow = (rowId: string, patch: Partial<DeskSpreadsheetRowDraft>): void => {
    clearDraftErrors();
    setRows((previous) => previous.map((row) => (row.rowId === rowId ? { ...row, ...patch } : row)));
  };

  const removeSpreadsheetRow = (rowId: string): void => {
    clearDraftErrors();
    // The deleted row's attempt record must not survive: replaying its key
    // against a payload the user abandoned would resurrect a stale write.
    entryAttemptRef.current.delete(rowId);
    setRows((previous) => previous.filter((row) => row.rowId !== rowId));
  };

  const addSpreadsheetRow = (): void => {
    clearDraftErrors();
    setRows((previous) => [...previous, blankSpreadsheetRow()]);
  };

  const resetDrafts = (): void => {
    entryAttemptRef.current.clear();
    setTallyGrid({});
    setOtherDetails('');
    setRows(blankSpreadsheetRows());
  };

  /**
   * Resolves one entry's attempt record, keyed by its draft groupKey (a
   * tally payment code or a spreadsheet row id) - never by payload content:
   * two identical drafts in one batch (two Cash rows) are two distinct
   * logical writes and must get distinct keys. An unchanged payload replays
   * its key AND the expectedEventVersion its previous attempt used - the
   * exact-replay contract for AMBIGUOUS failures (anything outside
   * `isDefinitivePreCommitRejection`'s allowlist, commit outcome unknown),
   * which the backend's replay cache answers
   * cleanly. A fresh groupKey, an edited payload, or a record dropped after
   * a DEFINITIVE backend rejection (no `IDEM#` marker was stored) mints a
   * fresh key against the current `event.version`.
   */
  const resolveAttempt = (
    entry: DeskSaleEntry,
    fallbackVersion: number,
  ): { key: string; expectedEventVersion: number } => {
    const fingerprint = JSON.stringify([entry.paymentCode, entry.otherDetails, entry.lineItems]);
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
          paymentMethodCode: entry.paymentCode,
          otherDetails: entry.otherDetails,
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

  /**
   * Refreshes the parent dataset with the panel in its refreshing state (so
   * every busy gate stays shut until the fresh data lands). An unmounted
   * panel leaves no state behind, but committed sales still fire the refresh
   * so the parent never keeps working from a stale dataset.
   */
  const refreshAfterBatch = async (savedCount: number): Promise<void> => {
    if (!mountedRef.current) {
      if (savedCount > 0) {
        void onChanged();
      }
      return;
    }
    setRefreshing(true);
    try {
      await Promise.resolve(onChanged());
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
   * resets both drafts and calls `onChanged()` once. Every post-await state
   * write is guarded by the mounted ref.
   */
  const commitBatch = async (plan: DeskSalesPlan, clearEntry: (groupKey: string) => void): Promise<void> => {
    let nextVersion = event.version;
    let saved = 0;
    for (const entry of plan.sales) {
      if (!mountedRef.current) {
        if (saved > 0) {
          void onChanged();
        }
        return;
      }
      const attempt = resolveAttempt(entry, nextVersion);
      const failure = await commitEntrySafely(entry, attempt);
      if (failure !== null) {
        clearAttemptIfDefinitive(entry.groupKey, failure);
        updateIfMounted(() => setBatchError(batchErrorMessage(failure, saved, plan.sales.length)));
        await refreshAfterBatch(saved);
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
      setShowEmptyError(false);
      resetDrafts();
    });
    await refreshAfterBatch(saved);
  };

  /**
   * Runs one batch under the `running` gate: the gate holds across the whole
   * batch and is released even when the panel unmounted mid-batch (the
   * release itself is mounted-guarded, so no state write escapes).
   */
  const runBatch = async (plan: DeskSalesPlan, clearEntry: (groupKey: string) => void): Promise<void> => {
    setRunning(true);
    try {
      await commitBatch(plan, clearEntry);
    } finally {
      updateIfMounted(() => setRunning(false));
    }
  };

  const handleSubmit = (): void => {
    const plan = activePlan;
    if (panelBusy) {
      return;
    }
    if (plan.error !== null) {
      // A non-empty refusal already renders as live validation and clears
      // itself on the next edit; only the empty-batch hint waits for Save.
      if (plan.error === EMPTY_DESK_BATCH_MESSAGE) {
        setShowEmptyError(true);
      }
      return;
    }
    clearDraftErrors();
    void runBatch(plan, mode === 'tallied' ? clearTallyColumn : removeSpreadsheetRow);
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
            <ToggleButton value="tallied">Tallied Totals</ToggleButton>
            <ToggleButton value="spreadsheet">Spreadsheet Entry</ToggleButton>
          </ToggleButtonGroup>
        </Stack>

        <BatchAlert
          batchError={batchError}
          livePlanError={livePlanError}
          emptyBatchError={emptyBatchError}
          onDismiss={() => setBatchError(null)}
        />

        {mode === 'tallied' ? (
          <TallyEntryTable
            products={catalogProducts}
            grid={tallyGrid}
            paymentOptions={paymentOptions}
            remainingByProduct={remainingByProduct}
            checkAllocations={checkAllocations}
            plan={tallyPlan}
            otherDetails={otherDetails}
            saving={panelBusy}
            onCellChange={updateTallyCell}
            onOtherDetailsChange={updateOtherDetails}
            onSave={handleSubmit}
          />
        ) : (
          <SpreadsheetEntryTable
            rows={rows}
            products={catalogProducts}
            paymentOptions={paymentOptions}
            plan={spreadsheetPlan}
            saving={panelBusy}
            onRowPatch={updateSpreadsheetRow}
            onRemove={removeSpreadsheetRow}
            onAddRow={addSpreadsheetRow}
            onSave={handleSubmit}
          />
        )}
      </Stack>
    </Paper>
  );
};
