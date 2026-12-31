/**
 * ScoutCustodySection - stock held in scouts' custody on one unit campaign
 * (Show & Sell, slice 3).
 *
 * Normalizes the snapshot's custody balances (sellerName ?? null,
 * productName ?? productId) and groups them per scout with groupCustodyByScout,
 * then renders one compact Stock-tab-style table row per scout (rows with 0 in
 * custody filtered out before grouping): the display name, the bold total held,
 * one outlined chip per held product ("Product: Qty"), and the two row actions
 * as compact icon buttons. Two writes live here, each reusing one idempotency
 * key per logical submission and surfacing errors via an Alert inside its
 * dialog:
 *
 * - Issue Stock to Scout -> ISSUE_STOCK_BATCH_TO_SCOUT from a dialog that
 *   picks an ACTIVE roster member (profileId + campaignId), enters one
 *   quantity per product in a compact batch table (blank and zero rows are
 *   skipped; a known availableQty rejects over-issuance client-side), an
 *   optional reason, and a live unit/product summary, validated with
 *   buildIssueBatchItems and sent as one atomic batch. The header button opens
 *   it unselected; a row's "Issue More" icon opens it with that scout already
 *   picked (only offered while the scout is still on the roster).
 * - Return Stock -> RETURN_STOCK_FROM_SCOUT from the ReturnStockDialog a row's
 *   icon opens: one numeric field per product the scout holds, an optional
 *   reason, and a live unit/product summary. The draft is normalized (trimmed;
 *   explicit zeros blanked so "0" skips a row like the issue and receipt
 *   drafts do) and validated with buildReturnStockItems (rejecting invalid /
 *   over-custody / empty batches and an over-long reason before submitting)
 *   and sends ALL entered products in one call. A failed write keeps the
 *   dialog open with its draft and calls onChanged, and the retry follows a
 *   two-case rule keyed on the user's raw draft: when the draft and reason are
 *   unchanged, the retry replays the exact frozen (idempotency key, attempted
 *   items) pair — bypassing custody re-filtering and re-validation, because
 *   the onChanged refresh may have drained or version-bumped the products the
 *   draft names — so the backend's requestFingerprint matches byte-for-byte.
 *   A definitive pre-commit rejection (a structured GraphQL error code whose
 *   transaction never committed, which never stored an idempotency marker) or
 *   any draft edit clears the slot, so the retry re-validates against the
 *   refreshed custody and mints a fresh key carrying the refreshed
 *   expectedCustodyVersions.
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
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material';
import { AddBox, AssignmentReturn } from '@mui/icons-material';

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
  type ReturnStockDraftResult,
} from '../../lib/inventoryMath';
import { getErrorMessage, isDefinitivePreCommitRejection } from '../../lib/api-utils';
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

interface ReturnAttemptSlot {
  /** Fingerprint of the raw draft + reason that produced this attempt. */
  draftFingerprint: string;
  key: string;
  attemptedItems: ReturnStockItem[];
  attemptedReason: string;
}

/**
 * Fingerprints one return draft from the user's RAW inputs only: the
 * normalized (trimmed, explicit zeros blanked) non-empty entries sorted by
 * productId, plus the trimmed reason and the (profileId, campaignId) pair.
 * It never reads group.items or any expectedCustodyVersion, so a refresh that
 * drains or version-bumps the held products cannot change it — an unchanged
 * draft after an ambiguous failure still fingerprints identically and replays
 * its frozen attempt, while any edit or reason change mints a fresh one.
 */
const buildReturnDraftFingerprint = (
  profileId: string,
  campaignId: string,
  draft: Record<string, string>,
  reason: string,
): string => {
  const normalized = normalizeReturnDraft(draft);
  const entries = Object.entries(normalized)
    .filter(([, value]) => value !== '')
    .sort(([a], [b]) => a.localeCompare(b));
  return JSON.stringify([profileId, campaignId, entries, reason.trim()]);
};

/** Maximum trimmed reason length accepted by the custody dialogs. */
const MAX_REASON_LENGTH = 300;

/** Validates the trimmed reason: at most 300 characters. */
const validateReasonLength = (trimmedReason: string): string | null => {
  if (trimmedReason.length > MAX_REASON_LENGTH) {
    return `Reason must be at most ${MAX_REASON_LENGTH} characters.`;
  }
  return null;
};

/** A scout's display name: the seller name when known, else the profile-id fallback. */
const scoutDisplayName = (group: ScoutCustodyGroup): string => group.sellerName ?? `Profile ${group.profileId}`;

/**
 * Normalizes the return draft for buildReturnStockItems: values are trimmed
 * and explicit zeros blanked, so typing "0" skips the row cleanly exactly
 * like the issue and receipt drafts skip a zeroed field.
 */
const normalizeReturnDraft = (draft: Record<string, string>): Record<string, string> => {
  const normalized: Record<string, string> = {};
  for (const [productId, raw] of Object.entries(draft)) {
    const trimmed = raw.trim();
    normalized[productId] = /^0+$/.test(trimmed) ? '' : trimmed;
  }
  return normalized;
};

/**
 * Keeps only the draft entries whose product the scout still holds, so a stale
 * key left by a concurrent refresh (a product that dropped to 0 custody while
 * the dialog was open) cannot trap submission with "No custody balance found
 * for product ...". Both the live preview and the submit validation filter
 * through this, so a vanished product's field simply disappears with its row.
 */
const filterActiveDraft = (draft: Record<string, string>, group: ScoutCustodyGroup): Record<string, string> => {
  const activeIds = new Set(group.items.map((item) => item.productId));
  const activeDraft: Record<string, string> = {};
  for (const [productId, raw] of Object.entries(draft)) {
    if (activeIds.has(productId)) {
      activeDraft[productId] = raw;
    }
  }
  return activeDraft;
};

/** The validated return submission, or the rejection message. */
type ReturnDraftSubmission =
  | { ok: true; items: ReturnStockItem[]; trimmedReason: string }
  | { ok: false; error: string };

/**
 * Validates one return draft in order: the batch quantities (via
 * buildReturnStockItems on the normalized draft, which also rejects
 * over-custody and non-whole-number values), then the reason length.
 */
const validateReturnDraft = (
  draft: Record<string, string>,
  group: ScoutCustodyGroup,
  reason: string,
): ReturnDraftSubmission => {
  const result = buildReturnStockItems(normalizeReturnDraft(filterActiveDraft(draft, group)), group.items);
  if (result.error !== null) {
    return { ok: false, error: result.error };
  }
  if (result.items.length === 0) {
    return { ok: false, error: 'Enter at least one quantity to return.' };
  }
  const trimmedReason = reason.trim();
  const reasonError = validateReasonLength(trimmedReason);
  if (reasonError !== null) {
    return { ok: false, error: reasonError };
  }
  return { ok: true, items: result.items, trimmedReason };
};

/** The return dialog's live summary: unit/product totals for a filled draft, else the entry prompt. */
const returnSummaryText = (preview: ReturnStockDraftResult): string => {
  if (preview.error !== null || preview.items.length === 0) {
    return 'Enter quantities to return.';
  }
  const totalUnits = preview.items.reduce((total, item) => total + item.quantity, 0);
  const unitLabel = `${totalUnits} ${totalUnits === 1 ? 'unit' : 'units'}`;
  const productLabel = `${preview.items.length} ${preview.items.length === 1 ? 'product' : 'products'}`;
  return `${unitLabel} across ${productLabel}`;
};

interface ReturnStockDialogProps {
  group: ScoutCustodyGroup;
  isLoading: boolean;
  returnError: string | null;
  onClearReturnError: () => void;
  onClose: () => void;
  /** Replays the frozen attempt when the live slot matches this draft's fingerprint. */
  onReplayPendingReturn: (group: ScoutCustodyGroup, draftFingerprint: string) => Promise<boolean>;
  onReturn: (
    group: ScoutCustodyGroup,
    items: ReturnStockItem[],
    reason: string,
    draftFingerprint: string,
  ) => Promise<void>;
}

/**
 * The return-stock dialog: one quantity field per product the scout holds,
 * one shared optional reason, and a live unit/product summary of the entered
 * rows. The parent mounts it only while a scout group is selected, so every
 * open starts with a fresh draft; a mutation error keeps it open (quantities
 * preserved) and the parent's onChanged refresh hands the retry fresh custody
 * versions. An unchanged retry replays the frozen attempt behind the original
 * key WITHOUT re-filtering or re-validating against the refreshed custody (a
 * drained or version-bumped product must not block or mutate the replay),
 * while a definitive pre-commit rejection or any draft edit re-validates and
 * sends under a fresh key.
 */
const ReturnStockDialog: React.FC<ReturnStockDialogProps> = ({
  group,
  isLoading,
  returnError,
  onClearReturnError,
  onClose,
  onReplayPendingReturn,
  onReturn,
}) => {
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [reason, setReason] = useState('');
  const [formError, setFormError] = useState<string | null>(null);

  const hasCustody = group.items.length > 0;
  const preview = buildReturnStockItems(normalizeReturnDraft(filterActiveDraft(draft, group)), group.items);
  const alertMessage = formError ?? returnError;

  const handleQuantityChange = (productId: string) => (event: React.ChangeEvent<HTMLInputElement>) => {
    setDraft((previous) => ({ ...previous, [productId]: event.target.value }));
  };

  const handleDismissAlert = () => {
    setFormError(null);
    onClearReturnError();
  };

  const handleSubmit = async () => {
    setFormError(null);
    onClearReturnError();
    const draftFingerprint = buildReturnDraftFingerprint(group.profileId, group.campaignId, draft, reason);
    try {
      // An unchanged draft replays the parent's frozen attempt (same key, same
      // items, same versions) and skips custody re-filtering and validation:
      // the onChanged refresh may have drained or version-bumped the products
      // the draft names, which must not block or mutate the replay.
      if (await onReplayPendingReturn(group, draftFingerprint)) {
        onClose();
        return;
      }
      const submission = validateReturnDraft(draft, group, reason);
      if (!submission.ok) {
        setFormError(submission.error);
        return;
      }
      await onReturn(group, submission.items, submission.trimmedReason, draftFingerprint);
      onClose();
    } catch {
      // The parent surfaces the mutation error inside this dialog; keep the draft for a retry.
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
      <DialogTitle>Return Stock</DialogTitle>
      <DialogContent dividers>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <Typography variant="body2" color="text.secondary">
            {`Returning stock from ${scoutDisplayName(group)} (${group.totalQty} held)`}
          </Typography>
          {alertMessage !== null && (
            <Alert severity="error" onClose={handleDismissAlert}>
              {alertMessage}
            </Alert>
          )}
          {hasCustody ? (
            <>
              <Table size="small" aria-label="Return stock items">
                <TableHead>
                  <TableRow>
                    <TableCell>Product</TableCell>
                    <TableCell align="right">In Custody</TableCell>
                    <TableCell align="right">Qty to Return</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {group.items.map((item) => (
                    <TableRow key={item.productId}>
                      <TableCell>{item.productName}</TableCell>
                      <TableCell align="right">{item.withScoutQty}</TableCell>
                      <TableCell align="right">
                        <TextField
                          size="small"
                          value={draft[item.productId] ?? ''}
                          onChange={handleQuantityChange(item.productId)}
                          disabled={isLoading}
                          placeholder="0"
                          slotProps={{
                            htmlInput: {
                              'aria-label': `${item.productName} to return`,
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
                placeholder="Optional (e.g. Unsold weekend stock)"
                value={reason}
                onChange={(event) => setReason(event.target.value)}
                disabled={isLoading}
                multiline
                rows={2}
              />
              <Typography variant="body2" color="text.secondary">
                {returnSummaryText(preview)}
              </Typography>
            </>
          ) : (
            <Typography variant="body2" color="text.secondary">
              This scout no longer has any stock in custody.
            </Typography>
          )}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={isLoading}>
          Cancel
        </Button>
        <Button onClick={() => { void handleSubmit(); }} variant="contained" disabled={isLoading || !hasCustody}>
          Return to Unit stock
        </Button>
      </DialogActions>
    </Dialog>
  );
};

interface CustodyItemChipsProps {
  group: ScoutCustodyGroup;
}

/** One scout row's held products as compact horizontal-wrapping chips. */
const CustodyItemChips: React.FC<CustodyItemChipsProps> = ({ group }) => (
  <Stack direction="row" spacing={0.75} useFlexGap flexWrap="wrap">
    {group.items.map((item) => (
      <Chip key={item.productId} size="small" variant="outlined" label={`${item.productName}: ${item.withScoutQty}`} />
    ))}
  </Stack>
);

interface CustodyRowActionsProps {
  group: ScoutCustodyGroup;
  canIssueMore: boolean;
  onIssueMore: (group: ScoutCustodyGroup) => void;
  onReturn: (group: ScoutCustodyGroup) => void;
}

/**
 * The row's two writes as compact icon buttons, keeping the exact action
 * names ("Issue More", "Return Stock") as the accessible names. Issue More
 * only renders for scouts still on the ACTIVE roster, so a removed scout
 * holding leftover stock sees a clean Return Stock action with no broken
 * pre-select.
 */
const CustodyRowActions: React.FC<CustodyRowActionsProps> = ({ group, canIssueMore, onIssueMore, onReturn }) => (
  <Stack direction="row" spacing={0.5} sx={{ flexWrap: 'nowrap', justifyContent: 'flex-end' }}>
    {canIssueMore && (
      <Tooltip title="Issue More">
        <IconButton size="small" color="primary" aria-label="Issue More" onClick={() => onIssueMore(group)}>
          <AddBox />
        </IconButton>
      </Tooltip>
    )}
    <Tooltip title="Return Stock">
      <IconButton size="small" aria-label="Return Stock" onClick={() => onReturn(group)}>
        <AssignmentReturn />
      </IconButton>
    </Tooltip>
  </Stack>
);

interface CustodyGroupRowProps {
  group: ScoutCustodyGroup;
  canIssueMore: boolean;
  onIssueMore: (group: ScoutCustodyGroup) => void;
  onReturn: (group: ScoutCustodyGroup) => void;
}

/** One scout's custody row: name, bold total held, the held-product chips, and the actions. */
const CustodyGroupRow: React.FC<CustodyGroupRowProps> = ({ group, canIssueMore, onIssueMore, onReturn }) => (
  <TableRow>
    <TableCell>{scoutDisplayName(group)}</TableCell>
    <TableCell align="right" sx={{ fontWeight: 600 }}>
      {group.totalQty}
    </TableCell>
    <TableCell>
      <CustodyItemChips group={group} />
    </TableCell>
    <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
      <CustodyRowActions group={group} canIssueMore={canIssueMore} onIssueMore={onIssueMore} onReturn={onReturn} />
    </TableCell>
  </TableRow>
);

interface CustodyTableProps {
  groups: ScoutCustodyGroup[];
  roster: RosterMember[];
  onIssueMore: (group: ScoutCustodyGroup) => void;
  onReturn: (group: ScoutCustodyGroup) => void;
}

/** The compact custody table: one row per scout group, Stock-tab style. */
const CustodyTable: React.FC<CustodyTableProps> = ({ groups, roster, onIssueMore, onReturn }) => (
  <TableContainer sx={{ overflowX: 'auto' }}>
    <Table size="small" aria-label="Scout custody balances">
      <TableHead>
        <TableRow>
          <TableCell>Scout</TableCell>
          <TableCell align="right">Total Held</TableCell>
          <TableCell>Items in Custody</TableCell>
          <TableCell align="right">Actions</TableCell>
        </TableRow>
      </TableHead>
      <TableBody>
        {groups.map((group) => (
          <CustodyGroupRow
            key={group.profileId}
            group={group}
            canIssueMore={roster.some((member) => member.profileId === group.profileId)}
            onIssueMore={onIssueMore}
            onReturn={onReturn}
          />
        ))}
      </TableBody>
    </Table>
  </TableContainer>
);


/** The validated issue payload, or the rejection message. */
type IssueDraftSubmission =
  | { ok: true; profileId: string; campaignId: string; items: IssueBatchItem[]; trimmedReason: string }
  | { ok: false; error: string };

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
  const reasonError = validateReasonLength(trimmedReason);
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
  /** Pre-selects this roster member when the dialog opens (the row's "Issue More" action). */
  initialProfileId?: string;
  /** Refreshes the parent's inventory snapshot after a write (may be async). */
  onChanged: () => void | Promise<unknown>;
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
  initialProfileId,
  onChanged,
  onClose,
}) => {
  // The parent mounts the dialog only while it is open, so this initializer
  // runs once per open: a row's "Issue More" pre-selects that scout, while
  // the header button passes no initialProfileId and starts unselected.
  const [selectedMember, setSelectedMember] = useState<RosterMember | undefined>(() =>
    roster.find((member) => member.profileId === initialProfileId),
  );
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
      void onChanged();
    },
    onError: (error: Error) => {
      setMutationError(error.message);
      void onChanged();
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

/**
 * The group a row's Return Stock action opened, looked up fresh from the
 * current groups on every render, so the onChanged refresh a failed write
 * triggers hands the dialog's retry fresh custody versions.
 */
const findReturningGroup = (
  groups: ScoutCustodyGroup[],
  returningProfileId: string | null,
): ScoutCustodyGroup | null => {
  if (returningProfileId === null) {
    return null;
  }
  return groups.find((group) => group.profileId === returningProfileId) ?? null;
};

/**
 * Keeps a scout's identity (name, profile, campaign) but zeroes the items and
 * total, so the return dialog stays mounted with a clean "no stock" state when
 * a concurrent refresh drains the scout's custody to 0 instead of unmounting
 * and silently dropping the draft and error.
 */
const emptyCustodyGroup = (group: ScoutCustodyGroup): ScoutCustodyGroup => ({
  ...group,
  items: [],
  totalQty: 0,
});

/**
 * Resolves the group the return dialog drafts against: the live group while the
 * scout still holds stock, else an emptied copy of the group captured at open
 * time, else null when no return was opened.
 */
const resolveReturnDialogGroup = (
  liveGroup: ScoutCustodyGroup | null,
  opened: ScoutCustodyGroup | null,
): ScoutCustodyGroup | null => {
  if (opened === null) {
    return null;
  }
  return liveGroup ?? emptyCustodyGroup(opened);
};

interface SectionReturnErrorAlertProps {
  error: string | null;
  dialogOpen: boolean;
  onDismiss: () => void;
}

/**
 * The section-level fallback for a return error whose dialog has already closed:
 * renders the error as an Alert only while no return dialog is open, so the
 * message is never silently dropped.
 */
const SectionReturnErrorAlert: React.FC<SectionReturnErrorAlertProps> = ({ error, dialogOpen, onDismiss }) => {
  if (error === null || dialogOpen) {
    return null;
  }
  return (
    <Alert severity="error" onClose={onDismiss}>
      {error}
    </Alert>
  );
};

interface ReturnStockFlowProps {
  returnError: string | null;
  onClearReturnError: () => void;
  openedReturnGroup: ScoutCustodyGroup | null;
  returningGroup: ScoutCustodyGroup | null;
  returning: boolean;
  returnRefreshing: boolean;
  onClose: () => void;
  onReplayPendingReturn: (group: ScoutCustodyGroup, draftFingerprint: string) => Promise<boolean>;
  onReturn: (
    group: ScoutCustodyGroup,
    items: ReturnStockItem[],
    reason: string,
    draftFingerprint: string,
  ) => Promise<void>;
}

/**
 * The section's return-stock flow: the fallback error Alert (when no dialog is
 * open) plus the ReturnStockDialog, gated on an opened group so a concurrent
 * refresh that drains custody to 0 keeps the dialog mounted (with a clean "no
 * stock" state and any error) instead of unmounting it. isLoading also covers
 * the onChanged refresh a failed write triggers, so a retry cannot submit a
 * stale expectedCustodyVersion while fresh versions are still loading.
 */
const ReturnStockFlow: React.FC<ReturnStockFlowProps> = ({
  returnError,
  onClearReturnError,
  openedReturnGroup,
  returningGroup,
  returning,
  returnRefreshing,
  onClose,
  onReplayPendingReturn,
  onReturn,
}) => {
  const dialogGroup = resolveReturnDialogGroup(returningGroup, openedReturnGroup);
  return (
    <>
      <SectionReturnErrorAlert
        error={returnError}
        dialogOpen={openedReturnGroup !== null}
        onDismiss={onClearReturnError}
      />
      {dialogGroup !== null && (
        <ReturnStockDialog
          group={dialogGroup}
          isLoading={returning || returnRefreshing}
          returnError={returnError}
          onClearReturnError={onClearReturnError}
          onClose={onClose}
          onReplayPendingReturn={onReplayPendingReturn}
          onReturn={onReturn}
        />
      )}
    </>
  );
};

export interface ScoutCustodySectionProps {
  unitCampaignId: string;
  scoutCustody: GqlScoutCustodyBalanceFieldsFragment[];
  products: ProductOption[];
  roster: RosterMember[];
  /** Refreshes the parent's inventory snapshot after a write (may be async). */
  onChanged: () => void | Promise<unknown>;
}

export const ScoutCustodySection: React.FC<ScoutCustodySectionProps> = ({
  unitCampaignId,
  scoutCustody,
  products,
  roster,
  onChanged,
}) => {
  const [issueOpen, setIssueOpen] = useState(false);
  const [issueProfileId, setIssueProfileId] = useState<string | undefined>(undefined);
  const [returningProfileId, setReturningProfileId] = useState<string | null>(null);
  const [openedReturnGroup, setOpenedReturnGroup] = useState<ScoutCustodyGroup | null>(null);
  const [returnError, setReturnError] = useState<string | null>(null);
  const [returnRefreshing, setReturnRefreshing] = useState(false);
  const returnKeySlotRef = useRef<ReturnAttemptSlot | null>(null);

  const [returnStock, { loading: returning }] = useMutation(RETURN_STOCK_FROM_SCOUT, {
    onCompleted: () => {
      returnKeySlotRef.current = null;
      setReturnError(null);
      void onChanged();
    },
    onError: (error: Error) => {
      if (isDefinitivePreCommitRejection(error)) {
        // The rejection failed before the transaction committed, so no
        // idempotency marker exists: clear the slot so the retry re-validates
        // against the refreshed custody and mints a fresh key carrying the
        // refreshed expectedCustodyVersions.
        returnKeySlotRef.current = null;
      }
      setReturnError(getErrorMessage(error));
      // Track the onChanged refresh so a retry cannot submit a stale
      // expectedCustodyVersion while fresh custody versions are still loading.
      setReturnRefreshing(true);
      void Promise.resolve(onChanged()).finally(() => setReturnRefreshing(false));
    },
  });

  const groups = groupCustodyByScout(
    scoutCustody.filter((row) => row.withScoutQty > 0).map(toCustodyRow),
  );

  // The dialog drafts against the CURRENT group lookup, so the onChanged
  // refresh a failed write triggers hands the retry fresh custody versions.
  const returningGroup = findReturningGroup(groups, returningProfileId);

  /**
   * Replays the live attempt's exact frozen (key, items, reason) pair when the
   * dialog's current raw draft still fingerprints identically, so the backend's
   * requestFingerprint matches byte-for-byte even though the onChanged refresh
   * moved custody. Returns false when no slot is live or the draft/reason
   * changed, leaving the caller to validate and submit fresh.
   */
  const handleReplayPendingReturn = async (
    group: ScoutCustodyGroup,
    draftFingerprint: string,
  ): Promise<boolean> => {
    const slot = returnKeySlotRef.current;
    if (slot === null || slot.draftFingerprint !== draftFingerprint) {
      return false;
    }
    setReturnError(null);
    await returnStock({
      variables: {
        input: {
          unitCampaignId,
          profileId: group.profileId,
          campaignId: group.campaignId,
          items: slot.attemptedItems,
          reason: slot.attemptedReason || undefined,
          idempotencyKey: slot.key,
        },
      },
    });
    return true;
  };

  /**
   * Submits a fresh attempt under a fresh key, freezing the (fingerprint,
   * key, items, reason) tuple in the slot for an unchanged-draft replay. Only
   * reached when no matching live slot exists (a definitive pre-commit
   * rejection cleared it, or the dialog was reopened) or the user edited the
   * draft/reason, so minting here is always exact.
   */
  const handleReturn = async (
    group: ScoutCustodyGroup,
    items: ReturnStockItem[],
    reason: string,
    draftFingerprint: string,
  ): Promise<void> => {
    setReturnError(null);
    const key = createIdempotencyKey();
    returnKeySlotRef.current = { draftFingerprint, key, attemptedItems: items, attemptedReason: reason };
    await returnStock({
      variables: {
        input: {
          unitCampaignId,
          profileId: group.profileId,
          campaignId: group.campaignId,
          items,
          reason: reason || undefined,
          idempotencyKey: key,
        },
      },
    });
  };

  const handleOpenIssue = () => {
    setIssueProfileId(undefined);
    setIssueOpen(true);
  };

  const handleOpenIssueFor = (group: ScoutCustodyGroup) => {
    setIssueProfileId(group.profileId);
    setIssueOpen(true);
  };

  const handleOpenReturn = (group: ScoutCustodyGroup) => {
    returnKeySlotRef.current = null;
    setReturnError(null);
    setReturningProfileId(group.profileId);
    setOpenedReturnGroup(group);
  };

  const handleCloseReturn = () => {
    setReturnError(null);
    setReturningProfileId(null);
    setOpenedReturnGroup(null);
  };

  return (
    <Stack spacing={2}>
      <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
        <Button variant="contained" size="small" startIcon={<AddBox />} onClick={handleOpenIssue} disabled={returning}>
          Issue Stock to Scout
        </Button>
      </Stack>

      {groups.length === 0 ? (
        <Typography variant="body2" color="text.secondary">
          No stock is in scouts&apos; custody yet.
        </Typography>
      ) : (
        <CustodyTable groups={groups} roster={roster} onIssueMore={handleOpenIssueFor} onReturn={handleOpenReturn} />
      )}

      {issueOpen && (
        <IssueStockDialog
          unitCampaignId={unitCampaignId}
          roster={roster}
          products={products}
          initialProfileId={issueProfileId}
          onChanged={onChanged}
          onClose={() => setIssueOpen(false)}
        />
      )}

      <ReturnStockFlow
        returnError={returnError}
        onClearReturnError={() => setReturnError(null)}
        openedReturnGroup={openedReturnGroup}
        returningGroup={returningGroup}
        returning={returning}
        returnRefreshing={returnRefreshing}
        onClose={handleCloseReturn}
        onReplayPendingReturn={handleReplayPendingReturn}
        onReturn={handleReturn}
      />
    </Stack>
  );
};
