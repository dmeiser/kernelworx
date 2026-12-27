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
 * - Issue Stock to Scout -> ISSUE_STOCK_TO_SCOUT from a dialog that picks an
 *   ACTIVE roster member (profileId + campaignId), a product, a positive
 *   whole-number quantity, and an optional reason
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
  TextField,
  Typography,
} from '@mui/material';

import { ISSUE_STOCK_TO_SCOUT, RETURN_STOCK_FROM_SCOUT } from '../../lib/inventoryGraphql';
import {
  groupCustodyByScout,
  buildReturnStockItems,
  type ScoutCustodyRow,
  type ScoutCustodyGroup,
  type ReturnStockItem,
} from '../../lib/inventoryMath';
import { createIdempotencyKey } from '../../lib/idempotency';
import type { GqlScoutCustodyBalanceFieldsFragment } from '../../types';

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

/** Parses a strictly positive whole number; null for anything else. */
const parsePositiveWholeNumber = (raw: string): number | null => {
  const trimmed = raw.trim();
  if (!/^\d+$/.test(trimmed)) {
    return null;
  }
  const value = Number(trimmed);
  return value > 0 ? value : null;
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

/** The validated issue payload, or the rejection message. */
type IssueSubmission =
  | { ok: true; profileId: string; campaignId: string; productId: string; quantity: number }
  | { ok: false; error: string };

/** Validates the issue dialog's scout/product selections and quantity in one pass. */
const validateIssueSubmission = (
  selectedMember: RosterMember | undefined,
  selectedProduct: ProductOption | undefined,
  quantityRaw: string,
): IssueSubmission => {
  if (selectedMember === undefined) {
    return { ok: false, error: 'Select a scout to issue stock to.' };
  }
  if (selectedProduct === undefined) {
    return { ok: false, error: 'Select a product to issue.' };
  }
  const quantity = parsePositiveWholeNumber(quantityRaw);
  if (quantity === null) {
    return { ok: false, error: 'Enter a positive whole-number quantity.' };
  }
  return {
    ok: true,
    profileId: selectedMember.profileId,
    campaignId: selectedMember.campaignId,
    productId: selectedProduct.productId,
    quantity,
  };
};

/** The scout select's value: the selection's profileId, or empty when nothing is selected. */
const memberSelectValue = (member: RosterMember | undefined): string => member?.profileId ?? '';

/** The product select's value: the selection's productId, or empty when nothing is selected. */
const productSelectValue = (product: ProductOption | undefined): string => product?.productId ?? '';

interface IssueStockDialogProps {
  roster: RosterMember[];
  products: ProductOption[];
  isLoading: boolean;
  errorMessage: string | null;
  onClearError: () => void;
  onClose: () => void;
  onSubmit: (profileId: string, campaignId: string, productId: string, quantity: number, reason: string) => Promise<void>;
}

/**
 * The issue-stock dialog: pick an ACTIVE roster member, a product, a quantity,
 * and an optional reason. The parent mounts it only while it is open, so every
 * open starts with fresh form state.
 */
const IssueStockDialog: React.FC<IssueStockDialogProps> = ({
  roster,
  products,
  isLoading,
  errorMessage,
  onClearError,
  onClose,
  onSubmit,
}) => {
  const [selectedMember, setSelectedMember] = useState<RosterMember | undefined>(undefined);
  const [selectedProduct, setSelectedProduct] = useState<ProductOption | undefined>(undefined);
  const [quantityRaw, setQuantityRaw] = useState('');
  const [reason, setReason] = useState('');
  const [formError, setFormError] = useState<string | null>(null);

  const alertMessage = formError ?? errorMessage;
  const handleDismissAlert = () => {
    setFormError(null);
    onClearError();
  };

  const handleSubmit = async () => {
    const submission = validateIssueSubmission(selectedMember, selectedProduct, quantityRaw);
    if (!submission.ok) {
      setFormError(submission.error);
      return;
    }
    setFormError(null);
    try {
      await onSubmit(submission.profileId, submission.campaignId, submission.productId, submission.quantity, reason.trim());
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
      <DialogTitle>Issue Stock to Scout</DialogTitle>
      <DialogContent>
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
          <TextField
            select
            label="Product"
            value={productSelectValue(selectedProduct)}
            onChange={(event) => setSelectedProduct(products.find((product) => product.productId === event.target.value))}
            disabled={isLoading}
            required
          >
            {products.map((product) => (
              <MenuItem key={product.productId} value={product.productId}>
                {product.productName}
              </MenuItem>
            ))}
          </TextField>
          <TextField
            label="Quantity"
            value={quantityRaw}
            onChange={(event) => setQuantityRaw(event.target.value)}
            disabled={isLoading}
            required
          />
          <TextField label="Reason" value={reason} onChange={(event) => setReason(event.target.value)} disabled={isLoading} multiline rows={2} />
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
  const [issueError, setIssueError] = useState<string | null>(null);
  const [returnError, setReturnError] = useState<string | null>(null);
  const issueKeySlotRef = useRef<IdempotencyKeySlot | null>(null);
  const returnKeySlotRef = useRef<IdempotencyKeySlot | null>(null);

  const [issueStock, { loading: issuing }] = useMutation(ISSUE_STOCK_TO_SCOUT, {
    onCompleted: () => {
      issueKeySlotRef.current = null;
      setIssueError(null);
      onChanged();
    },
    onError: (error: Error) => {
      setIssueError(error.message);
      onChanged();
    },
  });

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

  const handleIssue = async (
    profileId: string,
    campaignId: string,
    productId: string,
    quantity: number,
    reason: string,
  ) => {
    setIssueError(null);
    const fingerprint = `${profileId}:${campaignId}:${productId}:${quantity}:${reason}`;
    const idempotencyKey = resolveIdempotencyKey(issueKeySlotRef, fingerprint);
    await issueStock({
      variables: {
        input: {
          unitCampaignId,
          profileId,
          campaignId,
          productId,
          quantity,
          reason: reason || undefined,
          idempotencyKey,
        },
      },
    });
  };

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

  const handleOpenIssue = () => {
    issueKeySlotRef.current = null;
    setIssueError(null);
    setIssueOpen(true);
  };

  const handleCloseIssue = () => {
    setIssueError(null);
    setIssueOpen(false);
  };

  return (
    <Stack spacing={2}>
      {returnError !== null && (
        <Alert severity="error" onClose={() => setReturnError(null)}>
          {returnError}
        </Alert>
      )}

      <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
        <Button variant="contained" onClick={handleOpenIssue} disabled={issuing}>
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
          roster={roster}
          products={products}
          isLoading={issuing}
          errorMessage={issueError}
          onClearError={() => setIssueError(null)}
          onClose={handleCloseIssue}
          onSubmit={handleIssue}
        />
      )}
    </Stack>
  );
};
