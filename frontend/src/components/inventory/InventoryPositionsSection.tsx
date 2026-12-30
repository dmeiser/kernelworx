/**
 * InventoryPositionsSection - one unit campaign's inventory ledger positions
 * (Show & Sell, slice 3).
 *
 * Renders each product position as a MUI table row in one of two widths:
 * a compact default (Product, On Hand, Available, Assigned, With Scouts, and
 * the primary council need — the unit's basis reading via
 * getCouncilNeedsSummary) plus the three ledger-write action icon buttons,
 * and — behind a "Show all columns" toggle — every §4.1 metric column of the
 * position (Kernel Physical, Sold in Possession, Sellable, Assigned,
 * Unassigned, Assignment Overage, With Scout, Total Unit-Owned, Council On
 * Order, Unfulfilled Demand, and BOTH council needs: the unit's basis reading
 * is the primary highlight, the other reading stays visible as the secondary).
 * The three ledger writes each open as a clean dialog that validates cleanly,
 * reuses one idempotency key per dialog open/payload, surfaces mutation errors
 * inside the dialog via an Alert, and calls onChanged on success:
 *
 * - Record Receipt -> RECORD_INVENTORY_RECEIPT (positive whole-number
 *   quantity, optional reason)
 * - Adjust Stock -> ADJUST_INVENTORY (non-zero signed integer delta, REQUIRED
 *   reason, expectedVersion: position.version)
 * - Adjust On Order -> ADJUST_COUNCIL_ON_ORDER (non-zero signed integer
 *   delta, optional reason, expectedVersion: position.version)
 *
 * A fourth write — the header's "Receive Inventory" button — opens the batch
 * receipt dialog: one quantity field per position plus one shared optional
 * reason, a live unit/product summary, and one atomic
 * RECORD_INVENTORY_RECEIPTS write. Its idempotency key is fingerprinted over
 * the batch items and reason, so a retry of the same batch reuses the key;
 * a mutation error keeps the dialog open with the entered quantities intact.
 */

import React, { useRef, useState } from 'react';
import { useMutation } from '@apollo/client/react';
import {
  Alert,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  IconButton,
  Stack,
  Switch,
  Table,
  TableContainer,
  TableHead,
  TableRow,
  TableCell,
  TableBody,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material';
import { AddBox, LocalShipping, Tune } from '@mui/icons-material';

import {
  RECORD_INVENTORY_RECEIPT,
  RECORD_INVENTORY_RECEIPTS,
  ADJUST_INVENTORY,
  ADJUST_COUNCIL_ON_ORDER,
} from '../../lib/inventoryGraphql';
import {
  buildReceiptBatchItems,
  getCouncilNeedsSummary,
  type CouncilNeedBasis,
  type ReceiptBatchDraftResult,
  type ReceiptBatchItem,
} from '../../lib/inventoryMath';
import { createIdempotencyKey } from '../../lib/idempotency';
import { brand } from '../../lib/theme';
import type {
  GqlInventoryPositionFieldsFragment,
  GqlRecordInventoryReceiptsMutation,
  GqlRecordInventoryReceiptsMutationVariables,
} from '../../types';

/** The three ledger writes one position row offers. */
type PositionAction = 'receipt' | 'adjust' | 'onOrder';

/** The action a position row opened in the shared dialog. */
interface PendingAction {
  position: GqlInventoryPositionFieldsFragment;
  action: PositionAction;
}

/** The parsed dialog quantity: a validated value or the rejection reason. */
type ValidatedNumber = { ok: true; value: number } | { ok: false; error: string };

/** Parses a strictly positive whole number; null for anything else. */
const parsePositiveWholeNumber = (raw: string): number | null => {
  const trimmed = raw.trim();
  if (!/^\d+$/.test(trimmed)) {
    return null;
  }
  const value = Number(trimmed);
  return value > 0 ? value : null;
};

/** Parses a non-zero signed whole number; null for zero or malformed input. */
const parseSignedDelta = (raw: string): number | null => {
  const trimmed = raw.trim();
  if (!/^[+-]?\d+$/.test(trimmed)) {
    return null;
  }
  const value = Number(trimmed);
  return value !== 0 ? value : null;
};

/** Validates the receipt quantity: a positive whole number. */
const validateReceiptQuantity = (raw: string): ValidatedNumber => {
  const value = parsePositiveWholeNumber(raw);
  return value === null ? { ok: false, error: 'Enter a positive whole-number quantity.' } : { ok: true, value };
};

/** Validates a stock/on-order delta: a non-zero signed whole number. */
const validateSignedDelta = (raw: string): ValidatedNumber => {
  const value = parseSignedDelta(raw);
  return value === null
    ? { ok: false, error: 'Enter a non-zero whole-number delta; use + or - to sign it.' }
    : { ok: true, value };
};

/** Maximum trimmed reason length accepted by the ledger domain. */
const MAX_REASON_LENGTH = 300;

/** Validates the trimmed reason: required when flagged and at most 300 chars. */
const validateReason = (reason: string, required: boolean): string | null => {
  if (required && reason === '') {
    return 'A reason is required for this adjustment.';
  }
  if (reason.length > MAX_REASON_LENGTH) {
    return `Reason must be at most ${MAX_REASON_LENGTH} characters.`;
  }
  return null;
};

interface IdempotencyKeySlot {
  fingerprint: string;
  key: string;
}

/** Returns the slot's key for an unchanged payload, minting a fresh one otherwise. */
const resolveIdempotencyKey = (slot: { current: IdempotencyKeySlot | null }, fingerprint: string): string => {
  const existing = slot.current;
  if (existing !== null && existing.fingerprint === fingerprint) {
    return existing.key;
  }
  const key = createIdempotencyKey();
  slot.current = { fingerprint, key };
  return key;
};

/** Reads the position's latest snapshot from the positions prop (fresh OCC version). */
const freshPositionFor = (
  positions: GqlInventoryPositionFieldsFragment[],
  fallback: GqlInventoryPositionFieldsFragment,
): GqlInventoryPositionFieldsFragment =>
  positions.find((position) => position.productId === fallback.productId) ?? fallback;

/** The dialog copy and validation for one position action. */
interface ActionConfig {
  title: string;
  fieldLabel: string;
  reasonRequired: boolean;
  validate: (raw: string) => ValidatedNumber;
}

/** Action -> dialog configuration; adjust stock is the only reason-required write. */
const ACTION_CONFIGS: Record<PositionAction, ActionConfig> = {
  receipt: { title: 'Record Receipt', fieldLabel: 'Quantity', reasonRequired: false, validate: validateReceiptQuantity },
  adjust: { title: 'Adjust Stock', fieldLabel: 'Delta', reasonRequired: true, validate: validateSignedDelta },
  onOrder: { title: 'Adjust On Order', fieldLabel: 'Delta', reasonRequired: false, validate: validateSignedDelta },
};

interface PositionActionDialogProps {
  config: ActionConfig;
  productLabel: string;
  isLoading: boolean;
  mutationError: string | null;
  onClearMutationError: () => void;
  onClose: () => void;
  onSubmit: (value: number, reason: string) => Promise<void>;
}

/**
 * The shared position-action dialog: one signed/positive quantity field plus an
 * optional or required reason. The parent mounts it only while an action is
 * pending, so every open starts with fresh form state.
 */
const PositionActionDialog: React.FC<PositionActionDialogProps> = ({
  config,
  productLabel,
  isLoading,
  mutationError,
  onClearMutationError,
  onClose,
  onSubmit,
}) => {
  const [quantityRaw, setQuantityRaw] = useState('');
  const [reason, setReason] = useState('');
  const [formError, setFormError] = useState<string | null>(null);

  const alertMessage = formError ?? mutationError;
  const handleDismissAlert = () => {
    setFormError(null);
    onClearMutationError();
  };

  const handleSubmit = async () => {
    const validated = config.validate(quantityRaw);
    if (!validated.ok) {
      setFormError(validated.error);
      return;
    }
    const trimmedReason = reason.trim();
    const reasonError = validateReason(trimmedReason, config.reasonRequired);
    if (reasonError !== null) {
      setFormError(reasonError);
      return;
    }
    setFormError(null);
    try {
      await onSubmit(validated.value, trimmedReason);
      onClose();
    } catch {
      // The parent surfaces the mutation error inside this dialog; keep it open.
    }
  };

  return (
    <Dialog
      open
      onClose={() => {
        if (!isLoading) {
          onClose();
        }
      }}
      fullWidth
    >
      <DialogTitle>{config.title}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {alertMessage !== null && (
            <Alert severity="error" onClose={handleDismissAlert}>
              {alertMessage}
            </Alert>
          )}
          <TextField
            label={config.fieldLabel}
            value={quantityRaw}
            onChange={(event) => setQuantityRaw(event.target.value)}
            disabled={isLoading}
            required
            helperText={`Product: ${productLabel}`}
          />
          <TextField
            label="Reason"
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            disabled={isLoading}
            required={config.reasonRequired}
            multiline
            rows={2}
          />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={isLoading}>
          Cancel
        </Button>
        <Button onClick={() => { void handleSubmit(); }} variant="contained" disabled={isLoading}>
          {config.title}
        </Button>
      </DialogActions>
    </Dialog>
  );
};

/** The batch draft's own validation error, or null when its items are submittable. */
const batchValidationError = (result: ReceiptBatchDraftResult): string | null => {
  if (result.error !== null) {
    return result.error;
  }
  if (result.items.length === 0) {
    return 'Enter a quantity for at least one product.';
  }
  return null;
};

/** "1 unit" / "3 units" — the count and its noun together. */
const countLabel = (count: number, noun: string): string =>
  `${count} ${count === 1 ? noun : `${noun}s`}`;

/** The live summary line: the draft's unit/product totals, or the entry prompt. */
const batchSummaryText = (preview: ReceiptBatchDraftResult): string => {
  if (preview.error !== null || preview.items.length === 0) {
    return 'Enter quantities for the products received.';
  }
  return `${countLabel(preview.totalUnits, 'unit')} across ${countLabel(preview.items.length, 'product')}`;
};

interface BatchReceiptDialogProps {
  positions: GqlInventoryPositionFieldsFragment[];
  isLoading: boolean;
  mutationError: string | null;
  onClearMutationError: () => void;
  onClose: () => void;
  onSubmit: (items: ReceiptBatchItem[], reason: string) => Promise<void>;
}

/**
 * The batch receipt dialog: one quantity field per position, one shared
 * optional reason, and a live unit/product summary of the entered rows. The
 * parent mounts it only while it is open, so every open starts with a fresh
 * draft; a mutation error keeps it open (quantities preserved) so the user can
 * fix and retry the same batch — the parent's idempotency key follows the
 * fingerprint, not the attempt count.
 */
const BatchReceiptDialog: React.FC<BatchReceiptDialogProps> = ({
  positions,
  isLoading,
  mutationError,
  onClearMutationError,
  onClose,
  onSubmit,
}) => {
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [reason, setReason] = useState('');
  const [formError, setFormError] = useState<string | null>(null);

  const preview = buildReceiptBatchItems(draft, positions);
  const alertMessage = formError ?? mutationError;

  const handleQuantityChange = (productId: string) => (event: React.ChangeEvent<HTMLInputElement>) => {
    setDraft((current) => ({ ...current, [productId]: event.target.value }));
  };

  const handleDismissAlert = () => {
    setFormError(null);
    onClearMutationError();
  };

  const handleSubmit = async () => {
    const result = buildReceiptBatchItems(draft, positions);
    const validationError = batchValidationError(result) ?? validateReason(reason.trim(), false);
    if (validationError !== null) {
      setFormError(validationError);
      return;
    }
    setFormError(null);
    try {
      await onSubmit(result.items, reason.trim());
      onClose();
    } catch {
      // The parent surfaces the mutation error inside this dialog; keep it open
      // so the entered quantities survive the retry.
    }
  };

  return (
    <Dialog
      open
      onClose={() => {
        if (!isLoading) {
          onClose();
        }
      }}
      maxWidth="sm"
      fullWidth
    >
      <DialogTitle>Receive Inventory</DialogTitle>
      <DialogContent dividers>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {alertMessage !== null && (
            <Alert severity="error" onClose={handleDismissAlert}>
              {alertMessage}
            </Alert>
          )}
          <Table size="small" aria-label="Receive inventory items">
            <TableHead>
              <TableRow>
                <TableCell>Product</TableCell>
                <TableCell align="right">On Hand</TableCell>
                <TableCell align="right">Qty to Add</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {positions.map((position) => (
                <TableRow key={position.productId}>
                  <TableCell>{position.productName}</TableCell>
                  <TableCell align="right">{position.kernelPhysicalQty}</TableCell>
                  <TableCell align="right">
                    <TextField
                      size="small"
                      value={draft[position.productId] ?? ''}
                      onChange={handleQuantityChange(position.productId)}
                      disabled={isLoading}
                      placeholder="0"
                      slotProps={{
                        htmlInput: {
                          'aria-label': `Quantity to receive for ${position.productName}`,
                          inputMode: 'numeric',
                          min: 0,
                        },
                      }}
                      sx={{ width: 96 }}
                    />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <TextField
            label="Reason"
            placeholder="Optional (e.g. Council delivery)"
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            disabled={isLoading}
            multiline
            rows={2}
          />
          <Typography variant="body2" color="text.secondary">
            {batchSummaryText(preview)}
          </Typography>
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={isLoading}>
          Cancel
        </Button>
        <Button onClick={() => { void handleSubmit(); }} variant="contained" disabled={isLoading}>
          Receive Inventory
        </Button>
      </DialogActions>
    </Dialog>
  );
};

/** The §4.1 metric cells one detailed position row carries, council needs included. */
const POSITION_METRIC_COLUMNS = [
  'Kernel Physical',
  'Sold in Possession',
  'Sellable',
  'Assigned',
  'Unassigned',
  'Assignment Overage',
  'With Scout',
  'Total Unit-Owned',
  'Council On Order',
  'Unfulfilled Demand',
  'Council Need (primary)',
  'Council Need (secondary)',
] as const;

/**
 * The compact ledger's focused metric columns: the on-hand reading, the
 * unassigned/assigned split, what scouts carry, and the primary council need.
 * The full §4.1 column set stays one toggle away.
 */
const COMPACT_METRIC_COLUMNS = ['On Hand', 'Available', 'Assigned', 'With Scouts', 'Council Need'] as const;

// The Product column is each row's identity. With 13 metric columns the table is
// far wider than the viewport and scrolls horizontally, so Product is pinned to
// the left edge (position: sticky, left: 0) with an opaque paper background and a
// z-index that keeps the scrolling metric cells from showing through or sliding
// over it. Inline styles (rather than `sx`) keep the sticky positioning and
// z-index assertable in jsdom; the header sits one layer above the body cells.
const STICKY_PRODUCT_BASE: React.CSSProperties = {
  position: 'sticky',
  left: 0,
  backgroundColor: brand.background.container,
};
const STICKY_PRODUCT_HEADER_STYLE: React.CSSProperties = { ...STICKY_PRODUCT_BASE, zIndex: 3 };
const STICKY_PRODUCT_BODY_STYLE: React.CSSProperties = { ...STICKY_PRODUCT_BASE, zIndex: 2 };

interface PositionRowProps {
  position: GqlInventoryPositionFieldsFragment;
  councilNeedBasis: CouncilNeedBasis;
  onAction: (position: GqlInventoryPositionFieldsFragment, action: PositionAction) => void;
}

interface PositionActionButtonsProps {
  position: GqlInventoryPositionFieldsFragment;
  onAction: (position: GqlInventoryPositionFieldsFragment, action: PositionAction) => void;
}

/**
 * The three ledger writes as compact icon buttons. The aria-labels keep the
 * exact action names ("Record Receipt", "Adjust Stock", "Adjust On Order") as
 * the accessible names, and the nowrap Stack keeps the trio on one line at
 * every viewport width — the table scrolls instead of overlapping them.
 */
const PositionActionButtons: React.FC<PositionActionButtonsProps> = ({ position, onAction }) => (
  <Stack direction="row" spacing={0.5} sx={{ flexWrap: 'nowrap', justifyContent: 'flex-end' }}>
    <Tooltip title="Record Receipt">
      <IconButton size="small" color="primary" aria-label="Record Receipt" onClick={() => onAction(position, 'receipt')}>
        <AddBox />
      </IconButton>
    </Tooltip>
    <Tooltip title="Adjust Stock">
      <IconButton size="small" aria-label="Adjust Stock" onClick={() => onAction(position, 'adjust')}>
        <Tune />
      </IconButton>
    </Tooltip>
    <Tooltip title="Adjust On Order">
      <IconButton size="small" aria-label="Adjust On Order" onClick={() => onAction(position, 'onOrder')}>
        <LocalShipping />
      </IconButton>
    </Tooltip>
  </Stack>
);

/** One compact row: the focused columns plus the primary council need. */
const CompactPositionRow: React.FC<PositionRowProps> = ({ position, councilNeedBasis, onAction }) => {
  const summary = getCouncilNeedsSummary(position, councilNeedBasis);
  return (
    <TableRow key={position.productId}>
      <TableCell style={STICKY_PRODUCT_BODY_STYLE}>{position.productName}</TableCell>
      <TableCell align="right">{position.kernelPhysicalQty}</TableCell>
      <TableCell align="right">{position.unassignedKernelQty}</TableCell>
      <TableCell align="right">{position.assignedOpenQty}</TableCell>
      <TableCell align="right">{position.withScoutQty}</TableCell>
      <TableCell align="right" sx={{ fontWeight: 600, color: 'primary.main' }}>
        {`${summary.primaryLabel}: ${summary.primaryQty}`}
      </TableCell>
      <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
        <PositionActionButtons position={position} onAction={onAction} />
      </TableCell>
    </TableRow>
  );
};

/** One detailed row: every §4.1 metric column plus the three action buttons. */
const DetailedPositionRow: React.FC<PositionRowProps> = ({ position, councilNeedBasis, onAction }) => {
  const summary = getCouncilNeedsSummary(position, councilNeedBasis);
  return (
    <TableRow key={position.productId}>
      <TableCell style={STICKY_PRODUCT_BODY_STYLE}>{position.productName}</TableCell>
      <TableCell align="right">{position.kernelPhysicalQty}</TableCell>
      <TableCell align="right">{position.soldInPossessionQty}</TableCell>
      <TableCell align="right">{position.sellableKernelQty}</TableCell>
      <TableCell align="right">{position.assignedOpenQty}</TableCell>
      <TableCell align="right">{position.unassignedKernelQty}</TableCell>
      <TableCell align="right">{position.assignmentOverageQty}</TableCell>
      <TableCell align="right">{position.withScoutQty}</TableCell>
      <TableCell align="right">{position.totalUnitOwnedUndeliveredQty}</TableCell>
      <TableCell align="right">{position.councilOnOrderQty}</TableCell>
      <TableCell align="right">{position.unfulfilledIndividualQty}</TableCell>
      <TableCell align="right" sx={{ fontWeight: 600, color: 'primary.main' }}>
        {`${summary.primaryLabel}: ${summary.primaryQty}`}
      </TableCell>
      <TableCell align="right" sx={{ color: 'text.secondary' }}>
        {`${summary.secondaryLabel}: ${summary.secondaryQty}`}
      </TableCell>
      <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
        <PositionActionButtons position={position} onAction={onAction} />
      </TableCell>
    </TableRow>
  );
};

interface PositionsTableProps {
  positions: GqlInventoryPositionFieldsFragment[];
  councilNeedBasis: CouncilNeedBasis;
  onAction: (position: GqlInventoryPositionFieldsFragment, action: PositionAction) => void;
  showAllColumns: boolean;
}

/** The product-level metrics table: compact by default, every §4.1 column on toggle. */
const PositionsTable: React.FC<PositionsTableProps> = ({
  positions,
  councilNeedBasis,
  onAction,
  showAllColumns,
}) => {
  const PositionRowComponent = showAllColumns ? DetailedPositionRow : CompactPositionRow;
  const metricColumns = showAllColumns ? POSITION_METRIC_COLUMNS : COMPACT_METRIC_COLUMNS;
  return (
    <TableContainer sx={{ overflowX: 'auto' }}>
      {/* border-collapse: separate (spacing 0) is what makes position: sticky work
          reliably on table cells; the table has no cell borders, so the rendering
          is otherwise unchanged. */}
      <Table size="small" sx={{ borderCollapse: 'separate', borderSpacing: 0 }}>
        <TableHead>
          <TableRow>
            <TableCell style={STICKY_PRODUCT_HEADER_STYLE}>Product</TableCell>
            {metricColumns.map((column) => (
              <TableCell key={column} align="right">
                {column}
              </TableCell>
            ))}
            <TableCell align="right">Actions</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {positions.map((position) => (
            <PositionRowComponent
              key={position.productId}
              position={position}
              councilNeedBasis={councilNeedBasis}
              onAction={onAction}
            />
          ))}
        </TableBody>
      </Table>
    </TableContainer>
  );
};

interface PositionsHeaderProps {
  busy: boolean;
  showAllColumns: boolean;
  onToggleShowAllColumns: (showAll: boolean) => void;
  onOpenBatchReceipt: () => void;
}

/**
 * The section header: the batch "Receive Inventory" entry on the left and the
 * compact/detailed column toggle on the right. The parent renders it only when
 * the table has positions — neither control floats above the empty state.
 */
const PositionsHeader: React.FC<PositionsHeaderProps> = ({
  busy,
  showAllColumns,
  onToggleShowAllColumns,
  onOpenBatchReceipt,
}) => (
  <Stack direction="row" justifyContent="space-between" alignItems="center" flexWrap="wrap" spacing={1}>
    <Button variant="contained" size="small" startIcon={<AddBox />} onClick={onOpenBatchReceipt} disabled={busy}>
      Receive Inventory
    </Button>
    <FormControlLabel
      control={
        <Switch
          size="small"
          checked={showAllColumns}
          onChange={(event) => onToggleShowAllColumns(event.target.checked)}
        />
      }
      label="Show all columns"
    />
  </Stack>
);

/** True while any ledger write — single-product or batch — is in flight. */
const anyWriteBusy = (
  recording: boolean,
  adjusting: boolean,
  adjustingOnOrder: boolean,
  recordingBatch: boolean,
): boolean => recording || adjusting || adjustingOnOrder || recordingBatch;

interface PositionsOrEmptyProps {
  positions: GqlInventoryPositionFieldsFragment[];
  councilNeedBasis: CouncilNeedBasis;
  onAction: (position: GqlInventoryPositionFieldsFragment, action: PositionAction) => void;
  showAllColumns: boolean;
}

/** The positions table, or the empty-state hint when there are no positions. */
const PositionsOrEmpty: React.FC<PositionsOrEmptyProps> = ({
  positions,
  councilNeedBasis,
  onAction,
  showAllColumns,
}) => {
  if (positions.length === 0) {
    return (
      <Typography variant="body2" color="text.secondary">
        No inventory positions yet. Receipts and adjustments create them.
      </Typography>
    );
  }
  return (
    <PositionsTable
      positions={positions}
      councilNeedBasis={councilNeedBasis}
      onAction={onAction}
      showAllColumns={showAllColumns}
    />
  );
};

export interface InventoryPositionsSectionProps {
  unitCampaignId: string;
  positions: GqlInventoryPositionFieldsFragment[];
  councilNeedBasis: CouncilNeedBasis;
  /** Refreshes the parent's inventory snapshot after a successful write. */
  onChanged: () => void;
}

export const InventoryPositionsSection: React.FC<InventoryPositionsSectionProps> = ({
  unitCampaignId,
  positions,
  councilNeedBasis,
  onChanged,
}) => {
  const [pending, setPending] = useState<PendingAction | null>(null);
  const [batchReceiptOpen, setBatchReceiptOpen] = useState(false);
  const [mutationError, setMutationError] = useState<string | null>(null);
  const [showAllColumns, setShowAllColumns] = useState(false);
  const keySlotRef = useRef<IdempotencyKeySlot | null>(null);
  const batchKeySlotRef = useRef<IdempotencyKeySlot | null>(null);

  const handleCompleted = () => {
    setMutationError(null);
    onChanged();
  };
  const handleError = (error: Error) => {
    setMutationError(error.message);
  };

  const [recordReceipt, { loading: recording }] = useMutation(RECORD_INVENTORY_RECEIPT, {
    onCompleted: handleCompleted,
    onError: handleError,
  });

  const [adjustInventory, { loading: adjusting }] = useMutation(ADJUST_INVENTORY, {
    onCompleted: handleCompleted,
    onError: handleError,
  });

  const [adjustCouncilOnOrder, { loading: adjustingOnOrder }] = useMutation(ADJUST_COUNCIL_ON_ORDER, {
    onCompleted: handleCompleted,
    onError: handleError,
  });

  const [recordReceipts, { loading: recordingBatch }] = useMutation<
    GqlRecordInventoryReceiptsMutation,
    GqlRecordInventoryReceiptsMutationVariables
  >(RECORD_INVENTORY_RECEIPTS, {
    onCompleted: handleCompleted,
    onError: handleError,
  });

  const busy = anyWriteBusy(recording, adjusting, adjustingOnOrder, recordingBatch);

  // One dispatcher per action; each builds its input around the fresh position.
  const dispatchers: Record<
    PositionAction,
    (position: GqlInventoryPositionFieldsFragment, value: number, reason: string, idempotencyKey: string) => Promise<void>
  > = {
    receipt: async (position, value, reason, idempotencyKey) => {
      await recordReceipt({
        variables: {
          input: {
            unitCampaignId,
            productId: position.productId,
            quantity: value,
            reason: reason || undefined,
            idempotencyKey,
          },
        },
      });
    },
    adjust: async (position, value, reason, idempotencyKey) => {
      await adjustInventory({
        variables: {
          input: {
            unitCampaignId,
            productId: position.productId,
            quantityDelta: value,
            reason,
            expectedVersion: position.version,
            idempotencyKey,
          },
        },
      });
    },
    onOrder: async (position, value, reason, idempotencyKey) => {
      await adjustCouncilOnOrder({
        variables: {
          input: {
            unitCampaignId,
            productId: position.productId,
            quantityDelta: value,
            reason: reason || undefined,
            expectedVersion: position.version,
            idempotencyKey,
          },
        },
      });
    },
  };

  const handleSubmit = async (value: number, reason: string) => {
    /* v8 ignore start -- The dialog only mounts while pending is set, so this guard is unreachable in the UI */
    if (!pending) {
      return;
    }
    /* v8 ignore stop */
    setMutationError(null);
    const position = freshPositionFor(positions, pending.position);
    const fingerprint = `${pending.action}:${position.productId}:${value}:${reason}`;
    const idempotencyKey = resolveIdempotencyKey(keySlotRef, fingerprint);
    await dispatchers[pending.action](position, value, reason, idempotencyKey);
  };

  const handleOpenAction = (position: GqlInventoryPositionFieldsFragment, action: PositionAction) => {
    keySlotRef.current = null;
    setMutationError(null);
    setPending({ position, action });
  };

  const handleCloseDialog = () => {
    setMutationError(null);
    setPending(null);
  };

  const handleOpenBatchReceipt = () => {
    batchKeySlotRef.current = null;
    setMutationError(null);
    setBatchReceiptOpen(true);
  };

  const handleCloseBatchReceipt = () => {
    setMutationError(null);
    setBatchReceiptOpen(false);
  };

  // The batch key follows the fingerprint, not the attempt: an unchanged retry
  // replays the same key, an edited batch mints a fresh one.
  const handleBatchSubmit = async (items: ReceiptBatchItem[], reason: string) => {
    setMutationError(null);
    const fingerprint = `batchReceipt:${JSON.stringify(items)}:${reason}`;
    const idempotencyKey = resolveIdempotencyKey(batchKeySlotRef, fingerprint);
    await recordReceipts({
      variables: {
        input: {
          unitCampaignId,
          items,
          reason: reason || undefined,
          idempotencyKey,
        },
      },
    });
  };

  return (
    <Stack spacing={2}>
      {positions.length > 0 && (
        <PositionsHeader
          busy={busy}
          showAllColumns={showAllColumns}
          onToggleShowAllColumns={setShowAllColumns}
          onOpenBatchReceipt={handleOpenBatchReceipt}
        />
      )}
      <PositionsOrEmpty
        positions={positions}
        councilNeedBasis={councilNeedBasis}
        onAction={handleOpenAction}
        showAllColumns={showAllColumns}
      />

      {pending !== null && (
        <PositionActionDialog
          config={ACTION_CONFIGS[pending.action]}
          productLabel={pending.position.productName}
          isLoading={busy}
          mutationError={mutationError}
          onClearMutationError={() => setMutationError(null)}
          onClose={handleCloseDialog}
          onSubmit={handleSubmit}
        />
      )}

      {batchReceiptOpen && (
        <BatchReceiptDialog
          positions={positions}
          isLoading={busy}
          mutationError={mutationError}
          onClearMutationError={() => setMutationError(null)}
          onClose={handleCloseBatchReceipt}
          onSubmit={handleBatchSubmit}
        />
      )}
    </Stack>
  );
};
