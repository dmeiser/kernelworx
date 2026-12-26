/**
 * InventoryPositionsSection - one unit campaign's inventory ledger positions
 * (Show & Sell, slice 3).
 *
 * Renders every §4.1 metric of each product position as a MUI table row —
 * Kernel Physical, Sold in Possession, Sellable, Assigned, Unassigned,
 * Assignment Overage, With Scout, Total Unit-Owned, Council On Order,
 * Unfulfilled Demand, and BOTH council needs (the unit's basis reading is the
 * primary highlight via getCouncilNeedsSummary; the other reading stays
 * visible as the secondary) — and hosts three ledger writes, each opened as a
 * clean dialog that validates cleanly, sends a fresh createIdempotencyKey(),
 * surfaces mutation errors via an Alert, and calls onChanged on success:
 *
 * - Record Receipt -> RECORD_INVENTORY_RECEIPT (positive whole-number
 *   quantity, optional reason)
 * - Adjust Stock -> ADJUST_INVENTORY (non-zero signed integer delta, REQUIRED
 *   reason, expectedVersion: position.version)
 * - Adjust On Order -> ADJUST_COUNCIL_ON_ORDER (non-zero signed integer
 *   delta, optional reason, expectedVersion: position.version)
 */

import React, { useState } from 'react';
import { useMutation } from '@apollo/client/react';
import {
  Alert,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Stack,
  Table,
  TableContainer,
  TableHead,
  TableRow,
  TableCell,
  TableBody,
  TextField,
  Typography,
} from '@mui/material';

import {
  RECORD_INVENTORY_RECEIPT,
  ADJUST_INVENTORY,
  ADJUST_COUNCIL_ON_ORDER,
} from '../../lib/inventoryGraphql';
import { getCouncilNeedsSummary, type CouncilNeedBasis } from '../../lib/inventoryMath';
import { createIdempotencyKey } from '../../lib/idempotency';
import type { GqlInventoryPositionFieldsFragment } from '../../types';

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
  onClose,
  onSubmit,
}) => {
  const [quantityRaw, setQuantityRaw] = useState('');
  const [reason, setReason] = useState('');
  const [formError, setFormError] = useState<string | null>(null);

  const handleSubmit = async () => {
    const validated = config.validate(quantityRaw);
    if (!validated.ok) {
      setFormError(validated.error);
      return;
    }
    const trimmedReason = reason.trim();
    if (config.reasonRequired && trimmedReason === '') {
      setFormError('A reason is required for this adjustment.');
      return;
    }
    setFormError(null);
    try {
      await onSubmit(validated.value, trimmedReason);
      onClose();
    } catch {
      // The parent surfaces mutation errors via its alert; keep the dialog open.
    }
  };

  return (
    <Dialog open onClose={onClose} fullWidth>
      <DialogTitle>{config.title}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {formError && (
            <Alert severity="error" onClose={() => setFormError(null)}>
              {formError}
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

/** The §4.1 metric cells one position row carries, council needs included. */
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

interface PositionRowProps {
  position: GqlInventoryPositionFieldsFragment;
  councilNeedBasis: CouncilNeedBasis;
  onAction: (position: GqlInventoryPositionFieldsFragment, action: PositionAction) => void;
}

/** One position row: every metric plus the three action buttons. */
const PositionRow: React.FC<PositionRowProps> = ({ position, councilNeedBasis, onAction }) => {
  const summary = getCouncilNeedsSummary(position, councilNeedBasis);
  return (
    <TableRow key={position.productId}>
      <TableCell>{position.productName}</TableCell>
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
      <TableCell align="right">
        <Stack direction="row" spacing={1} flexWrap="wrap">
          <Button size="small" onClick={() => onAction(position, 'receipt')}>
            Record Receipt
          </Button>
          <Button size="small" onClick={() => onAction(position, 'adjust')}>
            Adjust Stock
          </Button>
          <Button size="small" onClick={() => onAction(position, 'onOrder')}>
            Adjust On Order
          </Button>
        </Stack>
      </TableCell>
    </TableRow>
  );
};

interface PositionsTableProps {
  positions: GqlInventoryPositionFieldsFragment[];
  councilNeedBasis: CouncilNeedBasis;
  onAction: (position: GqlInventoryPositionFieldsFragment, action: PositionAction) => void;
}

/** The product-level metrics table: one row per inventory position. */
const PositionsTable: React.FC<PositionsTableProps> = ({ positions, councilNeedBasis, onAction }) => (
  <TableContainer sx={{ overflowX: 'auto' }}>
    <Table size="small">
      <TableHead>
        <TableRow>
          <TableCell>Product</TableCell>
          {POSITION_METRIC_COLUMNS.map((column) => (
            <TableCell key={column} align="right">
              {column}
            </TableCell>
          ))}
          <TableCell align="right">Actions</TableCell>
        </TableRow>
      </TableHead>
      <TableBody>
        {positions.map((position) => (
          <PositionRow key={position.productId} position={position} councilNeedBasis={councilNeedBasis} onAction={onAction} />
        ))}
      </TableBody>
    </Table>
  </TableContainer>
);

/** True while any of the three ledger writes is in flight. */
const anyWriteBusy = (recording: boolean, adjusting: boolean, adjustingOnOrder: boolean): boolean =>
  recording || adjusting || adjustingOnOrder;

interface PositionsOrEmptyProps {
  positions: GqlInventoryPositionFieldsFragment[];
  councilNeedBasis: CouncilNeedBasis;
  onAction: (position: GqlInventoryPositionFieldsFragment, action: PositionAction) => void;
}

/** The positions table, or the empty-state hint when there are no positions. */
const PositionsOrEmpty: React.FC<PositionsOrEmptyProps> = ({ positions, councilNeedBasis, onAction }) => {
  if (positions.length === 0) {
    return (
      <Typography variant="body2" color="text.secondary">
        No inventory positions yet. Receipts and adjustments create them.
      </Typography>
    );
  }
  return <PositionsTable positions={positions} councilNeedBasis={councilNeedBasis} onAction={onAction} />;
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
  const [mutationError, setMutationError] = useState<string | null>(null);

  const handleError = (error: Error) => {
    setMutationError(error.message);
  };

  const [recordReceipt, { loading: recording }] = useMutation(RECORD_INVENTORY_RECEIPT, {
    onCompleted: () => {
      onChanged();
    },
    onError: handleError,
  });

  const [adjustInventory, { loading: adjusting }] = useMutation(ADJUST_INVENTORY, {
    onCompleted: () => {
      onChanged();
    },
    onError: handleError,
  });

  const [adjustCouncilOnOrder, { loading: adjustingOnOrder }] = useMutation(ADJUST_COUNCIL_ON_ORDER, {
    onCompleted: () => {
      onChanged();
    },
    onError: handleError,
  });

  const busy = anyWriteBusy(recording, adjusting, adjustingOnOrder);

  // One dispatcher per action; each builds its input around the pending position.
  const dispatchers: Record<
    PositionAction,
    (position: GqlInventoryPositionFieldsFragment, value: number, reason: string) => Promise<void>
  > = {
    receipt: async (position, value, reason) => {
      await recordReceipt({
        variables: {
          input: {
            unitCampaignId,
            productId: position.productId,
            quantity: value,
            reason: reason || undefined,
            idempotencyKey: createIdempotencyKey(),
          },
        },
      });
    },
    adjust: async (position, value, reason) => {
      await adjustInventory({
        variables: {
          input: {
            unitCampaignId,
            productId: position.productId,
            quantityDelta: value,
            reason,
            expectedVersion: position.version,
            idempotencyKey: createIdempotencyKey(),
          },
        },
      });
    },
    onOrder: async (position, value, reason) => {
      await adjustCouncilOnOrder({
        variables: {
          input: {
            unitCampaignId,
            productId: position.productId,
            quantityDelta: value,
            reason: reason || undefined,
            expectedVersion: position.version,
            idempotencyKey: createIdempotencyKey(),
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
    await dispatchers[pending.action](pending.position, value, reason);
  };

  return (
    <Stack spacing={2}>
      {mutationError !== null && (
        <Alert severity="error" onClose={() => setMutationError(null)}>
          {mutationError}
        </Alert>
      )}

      <PositionsOrEmpty
        positions={positions}
        councilNeedBasis={councilNeedBasis}
        onAction={(position, action) => setPending({ position, action })}
      />

      {pending !== null && (
        <PositionActionDialog
          config={ACTION_CONFIGS[pending.action]}
          productLabel={pending.position.productName}
          isLoading={busy}
          onClose={() => setPending(null)}
          onSubmit={handleSubmit}
        />
      )}
    </Stack>
  );
};
