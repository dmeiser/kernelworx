/**
 * ScoutCustodySection - stock held in scouts' custody on one unit campaign
 * (Show & Sell, slice 3).
 *
 * Normalizes the snapshot's custody balances (sellerName ?? null,
 * productName ?? productId) and groups them per scout with groupCustodyByScout,
 * then renders one card per scout: display name, total stock in custody, and a
 * per-product quantity breakdown (rows with 0 in custody filtered out). Two
 * writes live here, each reusing one idempotency key per logical submission
 * and surfacing errors via an Alert (issue errors inside the issue dialog):
 *
 * - Issue Stock to Scout -> ISSUE_STOCK_BATCH_TO_SCOUT from a dialog that
 *   picks an ACTIVE roster member (profileId + campaignId), enters one
 *   quantity per product in a compact batch table (blank and zero rows are
 *   skipped; a known availableQty rejects over-issuance client-side), an
 *   optional reason, and a live unit/product summary, validated with
 *   buildIssueBatchItems and sent as one atomic batch
 * - Return to Unit stock -> RETURN_STOCK_FROM_SCOUT from a per-scout inline
 *   form: one numeric field per product the scout holds, an optional reason,
 *   and a single "Return to Unit stock" button that validates the whole batch
 *   with buildReturnStockItems (rejecting invalid / over-custody / empty
 *   batches before submitting) and sends ALL entered products in one call.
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
  MenuItem,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from '@mui/material';

import { ISSUE_STOCK_BATCH_TO_SCOUT, RETURN_STOCK_FROM_SCOUT } from '../../lib/inventoryGraphql';
import {
  groupCustodyByScout,
  buildIssueBatchItems,
  buildReturnStockItems,
  type IssueBatchDraftResult,
  type IssueBatchItem,
  type ScoutCustodyRow,
  type ScoutCustodyGroup,
  type ReturnStockItem,
} from '../../lib/inventoryMath';
import { createIdempotencyKey } from '../../lib/idempotency';
import type {
  GqlIssueStockBatchToScoutMutation,
  GqlIssueStockBatchToScoutMutationVariables,
  GqlScoutCustodyBalanceFieldsFragment,
} from '../../types';

/** A campaign roster member eligible to receive stock (an ACTIVE membership). */
export interface RosterMember {
  profileId: string;
  campaignId: string;
  sellerName?: string | null;
}

/** A product selectable when issuing stock. */
export interface ProductOption {
  productId: string;
  productName: string;
  /** Unassigned kernel stock available to issue; omitted when unknown. */
  availableQty?: number;
}

/** Maps a custody-balance fragment row onto the pure math helper's row shape. */
const toCustodyRow = (row: GqlScoutCustodyBalanceFieldsFragment): ScoutCustodyRow => ({
  profileId: row.profileId,
  sellerName: row.sellerName ?? null,
  campaignId: row.campaignId,
  productId: row.productId,
  productName: row.productName ?? row.productId,
  withScoutQty: row.withScoutQty,
  version: row.version,
});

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

interface ScoutReturnFormProps {
  group: ScoutCustodyGroup;
  isLoading: boolean;
  onReturn: (group: ScoutCustodyGroup, items: ReturnStockItem[], reason: string) => Promise<void>;
}

/** One scout's inline "Return to Unit stock" form: a quantity field per held product. */
const ScoutReturnForm: React.FC<ScoutReturnFormProps> = ({ group, isLoading, onReturn }) => {
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [reason, setReason] = useState('');
  const [formError, setFormError] = useState<string | null>(null);

  const handleChange = (productId: string, value: string) => {
    setDraft((previous) => ({ ...previous, [productId]: value }));
  };

  const handleSubmit = async () => {
    const result = buildReturnStockItems(draft, group.items);
    if (result.error !== null) {
      setFormError(result.error);
      return;
    }
    if (result.items.length === 0) {
      setFormError('Enter at least one quantity to return.');
      return;
    }
    setFormError(null);
    try {
      await onReturn(group, result.items, reason.trim());
      setDraft({});
      setReason('');
    } catch {
      // The parent surfaces mutation errors via its alert; keep the draft for a retry.
    }
  };

  return (
    <Stack spacing={2} sx={{ pt: 1 }}>
      {formError && (
        <Alert severity="error" onClose={() => setFormError(null)}>
          {formError}
        </Alert>
      )}
      <Stack spacing={1}>
        {group.items.map((item) => (
          <TextField
            key={item.productId}
            label={`${item.productName} to return`}
            value={draft[item.productId] ?? ''}
            onChange={(event) => handleChange(item.productId, event.target.value)}
            disabled={isLoading}
          />
        ))}
        <TextField
          label="Reason"
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          disabled={isLoading}
          multiline
          rows={2}
        />
      </Stack>
      <Button onClick={() => { void handleSubmit(); }} variant="outlined" disabled={isLoading}>
        Return to Unit stock
      </Button>
    </Stack>
  );
};

interface ScoutCustodyGroupViewProps {
  group: ScoutCustodyGroup;
  isLoading: boolean;
  onReturn: (group: ScoutCustodyGroup, items: ReturnStockItem[], reason: string) => Promise<void>;
}

/** One scout's custody card: name, total in custody, per-product rows, and the return form. */
const ScoutCustodyGroupView: React.FC<ScoutCustodyGroupViewProps> = ({ group, isLoading, onReturn }) => (
  <Stack spacing={1} sx={{ py: 1, borderBottom: 1, borderColor: 'divider' }}>
    <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
      {group.sellerName ?? `Profile ${group.profileId}`}
      {' · '}
      {group.totalQty} in custody
    </Typography>
    <Stack spacing={0}>
      {group.items.map((item) => (
        <Typography key={item.productId} variant="body2" color="text.secondary">
          {item.productName}: {item.withScoutQty}
        </Typography>
      ))}
    </Stack>
    <ScoutReturnForm group={group} isLoading={isLoading} onReturn={onReturn} />
  </Stack>
);

/** Maximum trimmed reason length accepted by the issue dialog. */
const MAX_ISSUE_REASON_LENGTH = 300;

/** The validated issue payload, or the rejection message. */
type IssueDraftSubmission =
  | { ok: true; profileId: string; campaignId: string; items: IssueBatchItem[]; trimmedReason: string }
  | { ok: false; error: string };

/** Validates the trimmed reason: at most 300 characters. */
const validateIssueReason = (trimmedReason: string): string | null => {
  if (trimmedReason.length > MAX_ISSUE_REASON_LENGTH) {
    return `Reason must be at most ${MAX_ISSUE_REASON_LENGTH} characters.`;
  }
  return null;
};

/**
 * Validates one issue draft in order: the scout, then the batch quantities
 * (via buildIssueBatchItems, which also rejects over-availability against the
 * product's known availableQty), then the reason length.
 */
const validateIssueDraft = (
  selectedMember: RosterMember | undefined,
  draft: Record<string, string>,
  products: ProductOption[],
  reason: string,
): IssueDraftSubmission => {
  if (selectedMember === undefined) {
    return { ok: false, error: 'Select a scout to issue stock to.' };
  }
  const batch = buildIssueBatchItems(draft, products);
  if (batch.error !== null) {
    return { ok: false, error: batch.error };
  }
  if (batch.items.length === 0) {
    return { ok: false, error: 'Enter a quantity for at least one product.' };
  }
  const trimmedReason = reason.trim();
  const reasonError = validateIssueReason(trimmedReason);
  if (reasonError !== null) {
    return { ok: false, error: reasonError };
  }
  return {
    ok: true,
    profileId: selectedMember.profileId,
    campaignId: selectedMember.campaignId,
    items: batch.items,
    trimmedReason,
  };
};

/** The dialog's live summary: unit/product totals for a filled draft, else the empty hint. */
const issueBatchSummary = (preview: IssueBatchDraftResult): string => {
  if (preview.error !== null || preview.items.length === 0) {
    return 'Enter quantities for the products to issue.';
  }
  const unitLabel = `${preview.totalUnits} ${preview.totalUnits === 1 ? 'unit' : 'units'}`;
  const productLabel = `${preview.items.length} ${preview.items.length === 1 ? 'product' : 'products'}`;
  return `${unitLabel} across ${productLabel}`;
};

/** The scout select's value: the selection's profileId, or empty when nothing is selected. */
const memberSelectValue = (member: RosterMember | undefined): string => member?.profileId ?? '';

interface IssueProductRowProps {
  product: ProductOption;
  isLoading: boolean;
  quantity: string;
  onQuantityChange: (productId: string, value: string) => void;
}

/** One product row of the issue batch table: name, available stock, and the quantity field. */
const IssueProductRow: React.FC<IssueProductRowProps> = ({ product, isLoading, quantity, onQuantityChange }) => (
  <TableRow>
    <TableCell>{product.productName}</TableCell>
    <TableCell align="right" sx={{ color: product.availableQty === 0 ? 'text.secondary' : 'text.primary' }}>
      {product.availableQty ?? '—'}
    </TableCell>
    <TableCell align="right">
      <TextField
        size="small"
        value={quantity}
        onChange={(event) => onQuantityChange(product.productId, event.target.value)}
        disabled={isLoading}
        placeholder="0"
        slotProps={{
          htmlInput: {
            'aria-label': `Quantity to issue for ${product.productName}`,
            inputMode: 'numeric',
            min: 0,
          },
        }}
        sx={{ width: 96 }}
      />
    </TableCell>
  </TableRow>
);

interface IssueBatchTableProps {
  products: ProductOption[];
  draft: Record<string, string>;
  isLoading: boolean;
  onQuantityChange: (productId: string, value: string) => void;
}

/** The multi-product issue table: one row per product with its available stock and quantity field. */
const IssueBatchTable: React.FC<IssueBatchTableProps> = ({ products, draft, isLoading, onQuantityChange }) => (
  <Table size="small" aria-label="Issue stock items">
    <TableHead>
      <TableRow>
        <TableCell>Product</TableCell>
        <TableCell align="right">Available</TableCell>
        <TableCell align="right">Qty to Issue</TableCell>
      </TableRow>
    </TableHead>
    <TableBody>
      {products.map((product) => (
        <IssueProductRow
          key={product.productId}
          product={product}
          isLoading={isLoading}
          quantity={draft[product.productId] ?? ''}
          onQuantityChange={onQuantityChange}
        />
      ))}
    </TableBody>
  </Table>
);

interface IssueStockDialogProps {
  unitCampaignId: string;
  roster: RosterMember[];
  products: ProductOption[];
  /** Refreshes the parent's inventory snapshot after a successful write. */
  onChanged: () => void;
  onClose: () => void;
}

/**
 * The issue-stock dialog: pick an ACTIVE roster member, enter a quantity per
 * product in the batch table, and an optional reason. The parent mounts it only
 * while it is open, so every open starts with fresh form state. A mutation
 * error keeps the dialog open with the draft and scout selection intact, so an
 * unchanged retry reuses the same idempotency key.
 */
const IssueStockDialog: React.FC<IssueStockDialogProps> = ({
  unitCampaignId,
  roster,
  products,
  onChanged,
  onClose,
}) => {
  const [selectedMember, setSelectedMember] = useState<RosterMember | undefined>(undefined);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [reason, setReason] = useState('');
  const [formError, setFormError] = useState<string | null>(null);
  const [mutationError, setMutationError] = useState<string | null>(null);
  const keySlotRef = useRef<IdempotencyKeySlot | null>(null);

  const [issueStockBatch, { loading: isLoading }] = useMutation<
    GqlIssueStockBatchToScoutMutation,
    GqlIssueStockBatchToScoutMutationVariables
  >(ISSUE_STOCK_BATCH_TO_SCOUT, {
    onCompleted: () => {
      keySlotRef.current = null;
      setMutationError(null);
      onChanged();
    },
    onError: (error: Error) => {
      setMutationError(error.message);
      onChanged();
    },
  });

  const preview = buildIssueBatchItems(draft, products);
  const alertMessage = formError ?? mutationError;

  const handleQuantityChange = (productId: string, value: string) => {
    setDraft((previous) => ({ ...previous, [productId]: value }));
  };

  const handleDismissAlert = () => {
    setFormError(null);
    setMutationError(null);
  };

  const handleSubmit = async () => {
    const submission = validateIssueDraft(selectedMember, draft, products, reason);
    if (!submission.ok) {
      setFormError(submission.error);
      return;
    }
    setFormError(null);
    setMutationError(null);
    const fingerprint = JSON.stringify([submission.profileId, submission.campaignId, submission.items, submission.trimmedReason]);
    const idempotencyKey = resolveIdempotencyKey(keySlotRef, fingerprint);
    try {
      await issueStockBatch({
        variables: {
          input: {
            unitCampaignId,
            profileId: submission.profileId,
            campaignId: submission.campaignId,
            items: submission.items,
            reason: submission.trimmedReason || undefined,
            idempotencyKey,
          },
        },
      });
      onClose();
    } catch {
      // The mutation error renders inside this dialog; keep the draft for a retry.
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
      <DialogTitle>Issue Stock to Scout</DialogTitle>
      <DialogContent dividers>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {alertMessage !== null && (
            <Alert severity="error" onClose={handleDismissAlert}>
              {alertMessage}
            </Alert>
          )}
          <TextField
            select
            label="Scout"
            value={memberSelectValue(selectedMember)}
            onChange={(event) => setSelectedMember(roster.find((member) => member.profileId === event.target.value))}
            disabled={isLoading}
            required
          >
            {roster.map((member) => (
              <MenuItem key={member.profileId} value={member.profileId}>
                {member.sellerName ?? `Profile ${member.profileId}`}
              </MenuItem>
            ))}
          </TextField>
          <IssueBatchTable
            products={products}
            draft={draft}
            isLoading={isLoading}
            onQuantityChange={handleQuantityChange}
          />
          <TextField
            label="Reason"
            placeholder="Optional (e.g. Weekend wagon sale)"
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            disabled={isLoading}
            multiline
            rows={2}
          />
          <Typography variant="body2" color="text.secondary">
            {issueBatchSummary(preview)}
          </Typography>
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={isLoading}>
          Cancel
        </Button>
        <Button onClick={() => { void handleSubmit(); }} variant="contained" disabled={isLoading}>
          Issue Stock
        </Button>
      </DialogActions>
    </Dialog>
  );
};

export interface ScoutCustodySectionProps {
  unitCampaignId: string;
  scoutCustody: GqlScoutCustodyBalanceFieldsFragment[];
  products: ProductOption[];
  roster: RosterMember[];
  /** Refreshes the parent's inventory snapshot after a successful write. */
  onChanged: () => void;
}

export const ScoutCustodySection: React.FC<ScoutCustodySectionProps> = ({
  unitCampaignId,
  scoutCustody,
  products,
  roster,
  onChanged,
}) => {
  const [issueOpen, setIssueOpen] = useState(false);
  const [returnError, setReturnError] = useState<string | null>(null);
  const returnKeySlotRef = useRef<IdempotencyKeySlot | null>(null);

  const [returnStock, { loading: returning }] = useMutation(RETURN_STOCK_FROM_SCOUT, {
    onCompleted: () => {
      returnKeySlotRef.current = null;
      setReturnError(null);
      onChanged();
    },
    onError: (error: Error) => {
      setReturnError(error.message);
      onChanged();
    },
  });

  const groups = groupCustodyByScout(
    scoutCustody.filter((row) => row.withScoutQty > 0).map(toCustodyRow),
  );

  const handleReturn = async (group: ScoutCustodyGroup, items: ReturnStockItem[], reason: string) => {
    setReturnError(null);
    const fingerprint = JSON.stringify([group.profileId, group.campaignId, items, reason]);
    const idempotencyKey = resolveIdempotencyKey(returnKeySlotRef, fingerprint);
    await returnStock({
      variables: {
        input: {
          unitCampaignId,
          profileId: group.profileId,
          campaignId: group.campaignId,
          items,
          reason: reason || undefined,
          idempotencyKey,
        },
      },
    });
  };

  return (
    <Stack spacing={2}>
      {returnError !== null && (
        <Alert severity="error" onClose={() => setReturnError(null)}>
          {returnError}
        </Alert>
      )}

      <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
        <Button variant="contained" onClick={() => setIssueOpen(true)}>
          Issue Stock to Scout
        </Button>
      </Stack>

      {groups.length === 0 ? (
        <Typography variant="body2" color="text.secondary">
          No stock is in scouts&apos; custody yet.
        </Typography>
      ) : (
        <Stack spacing={0}>
          {groups.map((group) => (
            <ScoutCustodyGroupView
              key={group.profileId}
              group={group}
              isLoading={returning}
              onReturn={handleReturn}
            />
          ))}
        </Stack>
      )}

      {issueOpen && (
        <IssueStockDialog
          unitCampaignId={unitCampaignId}
          roster={roster}
          products={products}
          onChanged={onChanged}
          onClose={() => setIssueOpen(false)}
        />
      )}
    </Stack>
  );
};
