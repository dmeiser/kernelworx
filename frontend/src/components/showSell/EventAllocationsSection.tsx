/**
 * EventAllocationsSection - the catalog-product inventory allocations for one
 * Show & Sell event (Show & Sell, slice 3C).
 *
 * Renders one table row per inventory position (catalog product): the product
 * name, the sellable Kernel stock (`sellableKernelQty`), the event's current
 * allocation for that product (`remainingQty`, `soldQty`, `status`), and a
 * numeric "Target Quantity for <productName>" input initialized to the open
 * allocation's remaining quantity (or 0). Every input and the "Save Allocations"
 * button are disabled once the event's effective status is FINALIZED or
 * CANCELLED — a locked event never accepts allocation edits.
 *
 * "Save Allocations" validates every specified draft as a non-negative whole
 * number within 0..1,000,000, collects the changed/specified products, and
 * invokes ASSIGN_SHOW_AND_SELL_INVENTORY with
 * `{ showAndSellId, items, expectedVersion: event.version, idempotencyKey }`.
 * The warnings the mutation returns are stored in state and rendered together
 * with warnings derived from the positions (`assignmentOverageQty > 0`) in a
 * dismissible-free `<Alert severity="warning">`. Per SS-SM-05 step 3 the
 * warning is paired with an accessible keyboard-focusable and touch-clickable
 * "Over-assignment help" button (aria-expanded / aria-controls) toggling a
 * `<Collapse>` region explaining sequential non-overlapping events versus
 * concurrent blocks and earlier-event priority reduction — never a hover-only
 * tooltip. Validation and mutation errors surface in a dismissible
 * `<Alert severity="error">`; a successful write calls `onChanged()`.
 */

import React, { useState } from 'react';
import { useMutation } from '@apollo/client/react';
import {
  Alert,
  Box,
  Button,
  Collapse,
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

import { ASSIGN_SHOW_AND_SELL_INVENTORY } from '../../lib/showAndSellGraphql';
import { createIdempotencyKey } from '../../lib/idempotency';
import type {
  GqlShowAndSellFieldsFragment,
  GqlEventInventoryAllocationFieldsFragment,
  GqlInventoryPositionFieldsFragment,
  GqlAllocationWarningFieldsFragment,
  GqlAssignShowAndSellInventoryMutation,
  GqlAllocationTargetInput,
} from '../../types';

/** The largest target quantity the assignment input accepts. */
const MAX_TARGET_QTY = 1_000_000;

/** The largest batch size accepted by assignShowAndSellInventory. */
const MAX_ALLOCATION_BATCH = 28;

type PositionRow = GqlInventoryPositionFieldsFragment;
type AllocationRow = GqlEventInventoryAllocationFieldsFragment;

/** An over-allocation warning normalized for display (returned or derived). */
interface WarningRow {
  productId: string;
  productName: string;
  sellableKernelQty: number;
  totalAssignedQty: number;
  overageQty: number;
}

/** A collected save: the items to write, and the first invalid draft's product. */
interface CollectedItems {
  items: GqlAllocationTargetInput[];
  invalidProduct: string | null;
}

/** True when the event's effective status no longer accepts allocation edits. */
const isEventLocked = (event: GqlShowAndSellFieldsFragment): boolean =>
  event.effectiveStatus === 'FINALIZED' || event.effectiveStatus === 'CANCELLED';

/** The event's allocation row for one product, if any. */
const findAllocation = (allocations: AllocationRow[], productId: string): AllocationRow | undefined =>
  allocations.find((allocation) => allocation.productId === productId);

/** The draft a product's input starts with: the open allocation's remaining quantity, or 0. */
const initialDraftFor = (allocation: AllocationRow | undefined): string =>
  allocation !== undefined && allocation.status === 'OPEN' ? String(allocation.remainingQty) : '0';

/** Builds the initial draft text for every catalog product position. */
const buildDrafts = (positions: PositionRow[], allocations: AllocationRow[]): Record<string, string> => {
  const drafts: Record<string, string> = {};
  for (const position of positions) {
    drafts[position.productId] = initialDraftFor(findAllocation(allocations, position.productId));
  }
  return drafts;
};

/** Parses a draft as a non-negative whole number within 0..MAX_TARGET_QTY; null when invalid. */
const parseQuantity = (raw: string): number | null => {
  if (!/^\d+$/.test(raw)) {
    return null;
  }
  const value = Number(raw);
  if (!Number.isSafeInteger(value) || value > MAX_TARGET_QTY) {
    return null;
  }
  return value;
};

/** True when the user typed an override for this product. */
const hasOverride = (overrides: Record<string, string>, productId: string): boolean =>
  Object.prototype.hasOwnProperty.call(overrides, productId);

/** The current draft (user override or initial value) for one product. */
const effectiveDraft = (
  overrides: Record<string, string>,
  initialDrafts: Record<string, string>,
  productId: string,
): string => (hasOverride(overrides, productId) ? overrides[productId] : initialDrafts[productId]);

/** Collects the overridden products as assignment items; the first invalid draft names the product to reject. */
const collectItems = (
  positions: PositionRow[],
  overrides: Record<string, string>,
  initialDrafts: Record<string, string>,
): CollectedItems => {
  const items: GqlAllocationTargetInput[] = [];
  let invalidProduct: string | null = null;
  for (const position of positions) {
    if (!hasOverride(overrides, position.productId)) {
      continue;
    }
    const raw = effectiveDraft(overrides, initialDrafts, position.productId);
    const quantity = parseQuantity(raw);
    if (quantity === null) {
      invalidProduct ??= position.productName;
      continue;
    }
    items.push({ productId: position.productId, quantity });
  }
  return { items, invalidProduct };
};

/** The validation message for a collected save, or null when the save may proceed. */
const validationMessageFor = (collected: CollectedItems): string | null => {
  if (collected.invalidProduct !== null) {
    return `Target Quantity for ${collected.invalidProduct} must be a whole number from 0 to ${MAX_TARGET_QTY.toLocaleString('en-US')}.`;
  }
  if (collected.items.length === 0) {
    return 'Change at least one target quantity before saving allocations.';
  }
  if (collected.items.length > MAX_ALLOCATION_BATCH) {
    return `Save at most ${MAX_ALLOCATION_BATCH} products at a time.`;
  }
  return null;
};

/** The allocation summary shown in the Current Allocation cell. */
const allocationText = (allocation: AllocationRow | undefined): string =>
  allocation === undefined
    ? 'No allocation'
    : `${allocation.remainingQty} remaining, ${allocation.soldQty} sold (${allocation.status})`;

/** The warnings the assignment mutation returned, normalized for display. */
const normalizeAssignmentWarnings = (warnings: GqlAllocationWarningFieldsFragment[]): WarningRow[] =>
  warnings.map((warning) => ({
    productId: warning.productId,
    productName: warning.productName,
    sellableKernelQty: warning.sellableKernelQty,
    totalAssignedQty: warning.totalAssignedQty,
    overageQty: warning.overageQty,
  }));

/** Derives over-allocation warnings from the positions the parent last fetched. */
const deriveWarnings = (positions: PositionRow[]): WarningRow[] =>
  positions
    .filter((position) => position.assignmentOverageQty > 0)
    .map((position) => ({
      productId: position.productId,
      productName: position.productName,
      sellableKernelQty: position.sellableKernelQty,
      totalAssignedQty: position.assignedOpenQty,
      overageQty: position.assignmentOverageQty,
    }));

/** Merges derived warnings with server warnings, one row per product (fresh server warnings win). */
const mergeWarnings = (serverRows: WarningRow[], derivedRows: WarningRow[]): WarningRow[] => {
  const merged = new Map<string, WarningRow>();
  for (const row of derivedRows) {
    merged.set(row.productId, row);
  }
  for (const row of serverRows) {
    merged.set(row.productId, row);
  }
  return [...merged.values()];
};

interface ProductAllocationRowProps {
  position: PositionRow;
  allocation: AllocationRow | undefined;
  value: string;
  onChange: (value: string) => void;
  disabled: boolean;
}

/** One catalog product row: name, sellable stock, current allocation, and the target-quantity input. */
const ProductAllocationRow: React.FC<ProductAllocationRowProps> = ({
  position,
  allocation,
  value,
  onChange,
  disabled,
}) => (
  <TableRow>
    <TableCell>{position.productName}</TableCell>
    <TableCell>{position.sellableKernelQty}</TableCell>
    <TableCell>{allocationText(allocation)}</TableCell>
    <TableCell>
      <TextField
        label={`Target Quantity for ${position.productName}`}
        type="number"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        disabled={disabled}
        size="small"
      />
    </TableCell>
  </TableRow>
);

interface AllocationTableProps {
  positions: PositionRow[];
  allocations: AllocationRow[];
  draftOverrides: Record<string, string>;
  initialDrafts: Record<string, string>;
  onDraftChange: (productId: string, value: string) => void;
  disabled: boolean;
}

/** The catalog products table with one target-quantity input per product. */
const AllocationTable: React.FC<AllocationTableProps> = ({
  positions,
  allocations,
  draftOverrides,
  initialDrafts,
  onDraftChange,
  disabled,
}) => (
  <TableContainer>
    <Table size="small" aria-label="Show & Sell inventory allocations">
      <TableHead>
        <TableRow>
          <TableCell>Product</TableCell>
          <TableCell>Sellable Kernel Stock</TableCell>
          <TableCell>Current Allocation</TableCell>
          <TableCell>Target Quantity</TableCell>
        </TableRow>
      </TableHead>
      <TableBody>
        {positions.map((position) => (
          <ProductAllocationRow
            key={position.productId}
            position={position}
            allocation={findAllocation(allocations, position.productId)}
            value={effectiveDraft(draftOverrides, initialDrafts, position.productId)}
            onChange={(value) => onDraftChange(position.productId, value)}
            disabled={disabled}
          />
        ))}
      </TableBody>
    </Table>
  </TableContainer>
);

interface AllocationWarningsPanelProps {
  warnings: WarningRow[];
  helpOpen: boolean;
  onToggleHelp: () => void;
}

/**
 * The over-assignment warning alert (SS-SM-05 step 3): one line per affected
 * product, plus an accessible keyboard-focusable and touch-clickable toggle
 * for the explanation — never a hover-only tooltip.
 */
const AllocationWarningsPanel: React.FC<AllocationWarningsPanelProps> = ({
  warnings,
  helpOpen,
  onToggleHelp,
}) => {
  if (warnings.length === 0) {
    return null;
  }
  return (
    <Alert severity="warning">
      <Stack spacing={1}>
        <Typography variant="body2" sx={{ fontWeight: 600 }}>
          Over-assignment warnings
        </Typography>
        {warnings.map((warning) => (
          <Typography key={warning.productId} variant="body2">
            {`${warning.productName}: sellable ${warning.sellableKernelQty}, total assigned ${warning.totalAssignedQty}, overage ${warning.overageQty}`}
          </Typography>
        ))}
        <Button aria-expanded={helpOpen} aria-controls="allocation-warning-help" onClick={onToggleHelp}>
          Over-assignment help
        </Button>
        <Collapse in={helpOpen}>
          <Box id="allocation-warning-help" role="region">
            <Typography variant="body2">
              Stock is assigned in sequence. Show &amp; Sells whose windows do not overlap can each reserve the
              same sellable stock in turn. When events overlap, stock is blocked concurrently: every assignment
              reduces the sellable stock left for the others, and assigning to an earlier event first reduces
              what later events can reserve — the earlier event keeps priority.
            </Typography>
          </Box>
        </Collapse>
      </Stack>
    </Alert>
  );
};

export interface EventAllocationsSectionProps {
  event: GqlShowAndSellFieldsFragment;
  allocations: GqlEventInventoryAllocationFieldsFragment[];
  positions: GqlInventoryPositionFieldsFragment[];
  onChanged: () => void;
}

/**
 * The Show & Sell inventory allocation section for one event: the products
 * table with target-quantity inputs, the save action, and the over-assignment
 * warning panel with its accessible help toggle.
 */
export const EventAllocationsSection: React.FC<EventAllocationsSectionProps> = ({
  event,
  allocations,
  positions,
  onChanged,
}) => {
  const locked = isEventLocked(event);
  const initialDrafts = buildDrafts(positions, allocations);
  const [prevEventId, setPrevEventId] = useState(event.showAndSellId);
  const [draftOverrides, setDraftOverrides] = useState<Record<string, string>>({});
  const [serverWarnings, setServerWarnings] = useState<WarningRow[]>([]);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [helpOpen, setHelpOpen] = useState(false);

  if (event.showAndSellId !== prevEventId) {
    setPrevEventId(event.showAndSellId);
    setDraftOverrides({});
    setServerWarnings([]);
    setErrorMessage(null);
  }

  const [assignInventory, { loading: saving }] = useMutation<GqlAssignShowAndSellInventoryMutation>(
    ASSIGN_SHOW_AND_SELL_INVENTORY,
    {
      onError: (caught: Error) => {
        setErrorMessage(caught.message);
        onChanged();
      },
      // The warnings the assignment returned land here; the awaited mutate
      // promise only carries the write's success/failure for the click handler.
      onCompleted: (data) => {
        setServerWarnings(normalizeAssignmentWarnings(data.assignShowAndSellInventory.warnings));
        setDraftOverrides({});
        setErrorMessage(null);
        onChanged();
      },
    },
  );

  const handleDraftChange = (productId: string, value: string): void => {
    setDraftOverrides((previous) => ({ ...previous, [productId]: value }));
  };

  const dismissError = (): void => {
    setErrorMessage(null);
  };

  const toggleHelp = (): void => {
    setHelpOpen((previous) => !previous);
  };

  const handleSave = async (): Promise<void> => {
    const collected = collectItems(positions, draftOverrides, initialDrafts);
    const validationError = validationMessageFor(collected);
    if (validationError !== null) {
      setErrorMessage(validationError);
      return;
    }
    try {
      await assignInventory({
        variables: {
          input: {
            showAndSellId: event.showAndSellId,
            items: collected.items,
            expectedVersion: event.version,
            idempotencyKey: createIdempotencyKey(),
          },
        },
      });
    } catch {
      // onError already surfaced the message; the catch only keeps the
      // rejected mutate promise from escaping the click handler.
    }
  };

  const warnings = mergeWarnings(serverWarnings, deriveWarnings(positions));

  return (
    <Stack spacing={2}>
      <Typography variant="h6">Show &amp; Sell Inventory Allocations</Typography>
      {errorMessage === null ? null : (
        <Alert severity="error" onClose={dismissError}>
          {errorMessage}
        </Alert>
      )}
      <AllocationTable
        positions={positions}
        allocations={allocations}
        draftOverrides={draftOverrides}
        initialDrafts={initialDrafts}
        onDraftChange={handleDraftChange}
        disabled={locked || saving}
      />
      <AllocationWarningsPanel warnings={warnings} helpOpen={helpOpen} onToggleHelp={toggleHelp} />
      <Button variant="contained" onClick={() => { void handleSave(); }} disabled={locked || saving}>
        Save Allocations
      </Button>
    </Stack>
  );
};
