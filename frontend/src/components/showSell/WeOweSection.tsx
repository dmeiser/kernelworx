/**
 * WeOweSection - the we-owe obligation ledger for one unit campaign
 * (Show & Sell, slice OWE-06 / SS-SM-07 step 14).
 *
 * Queries UNIT_CAMPAIGN_WE_OWE_OBLIGATIONS (network-only) with an
 * All/Open/Closed status filter — the ALL value omits the status variable
 * entirely, the other two pass it. Per obligation (OWE-10: no due date,
 * delivery assignee, or aging columns) the card shows the buyer with their
 * optional phone/email, the location and product snapshot, the original /
 * fulfilled / remaining quantities, the reserved quantity as "Covered" and
 * the uncovered quantity as "Uncovered", the obligation's total value via
 * formatCents, a status chip (Open, or Closed with its close reason when
 * known), and the fulfillment history when the obligation has any.
 *
 * OPEN obligations offer "Reserve Stock" (SET_WE_OWE_RESERVATION: a
 * reserved-quantity input bounded 0..remainingQty, initialized to the
 * obligation's current reservation) and "Fulfill" (FULFILL_WE_OWE: a
 * quantity input bounded 1..remainingQty defaulting to 1, a stock-source
 * select of Reserved Kernel Stock / Council Direct, and an optional note).
 * Both writes carry the obligation's expectedVersion and a fresh
 * createIdempotencyKey(); a successful write closes its dialog, refetches
 * the obligations, and reports the inventory change via onInventoryChanged().
 * Validation and mutation errors render in a dismissible
 * `<Alert severity="error">` that keeps its dialog open.
 */

import React, { useRef, useState } from 'react';
import { useQuery, useMutation } from '@apollo/client/react';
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
  UNIT_CAMPAIGN_WE_OWE_OBLIGATIONS,
  SET_WE_OWE_RESERVATION,
  FULFILL_WE_OWE,
} from '../../lib/showAndSellGraphql';
import { createIdempotencyKey } from '../../lib/idempotency';
import { formatCents } from '../../lib/money';
import { LoadingState } from '../LoadingState';
import { ErrorAlert } from '../ErrorAlert';
import type {
  GqlUnitCampaignWeOweObligationsQuery,
  GqlWeOweObligationFieldsFragment,
  GqlWeOweStatus,
  GqlWeOweCloseReason,
  GqlWeOweFulfillmentSource,
  GqlSetWeOweReservationMutation,
  GqlFulfillWeOweMutation,
} from '../../types';

/** One we-owe obligation row, as fetched by UNIT_CAMPAIGN_WE_OWE_OBLIGATIONS. */
type ObligationRow = GqlWeOweObligationFieldsFragment;
type FulfillmentRow = ObligationRow['fulfillments'][number];

/** The status filter values the section offers; ALL omits the status variable. */
type WeOweStatusFilter = 'ALL' | 'OPEN' | 'CLOSED';

/** The filter options with their display labels. */
const STATUS_FILTER_OPTIONS: Array<{ value: WeOweStatusFilter; label: string }> = [
  { value: 'ALL', label: 'All' },
  { value: 'OPEN', label: 'Open' },
  { value: 'CLOSED', label: 'Closed' },
];

/** The fulfillment stock sources with their display labels. */
const FULFILLMENT_SOURCE_OPTIONS: Array<{ value: GqlWeOweFulfillmentSource; label: string }> = [
  { value: 'RESERVED_KERNEL', label: 'Reserved Kernel Stock' },
  { value: 'COUNCIL_DIRECT', label: 'Council Direct' },
];

/** Friendly labels for an obligation's close reason. */
const CLOSE_REASON_LABELS: Record<GqlWeOweCloseReason, string> = {
  FULFILLED: 'Fulfilled',
  CANCELLED: 'Cancelled',
};

/** Display labels for a fulfillment's stock source. */
const SOURCE_LABELS: Record<GqlWeOweFulfillmentSource, string> = {
  RESERVED_KERNEL: 'Reserved Kernel Stock',
  COUNCIL_DIRECT: 'Council Direct',
};

/** The query variables for the current filter: only ALL omits the status. */
const weOweQueryVariables = (
  statusFilter: WeOweStatusFilter,
  unitCampaignId: string,
): { unitCampaignId: string; status?: GqlWeOweStatus } =>
  statusFilter === 'ALL' ? { unitCampaignId } : { unitCampaignId, status: statusFilter };

/** The obligation list from the query result (empty while there is no data). */
const queriedObligations = (data: GqlUnitCampaignWeOweObligationsQuery | undefined): ObligationRow[] =>
  data?.unitCampaignWeOweObligations ?? [];

/** Parses a raw input as a non-negative whole number; null when not parseable. */
const parseWholeNumber = (raw: string): number | null => {
  if (!/^\d+$/.test(raw)) {
    return null;
  }
  const value = Number(raw);
  if (!Number.isSafeInteger(value)) {
    return null;
  }
  return value;
};

/** A validated quantity, or the rejection message to show. */
type QuantityValidation = { ok: true; quantity: number } | { ok: false; error: string };

/** Validates a reservation draft: a whole number within 0..remainingQty. */
const validateReservationQuantity = (raw: string, remainingQty: number): QuantityValidation => {
  const parsed = parseWholeNumber(raw);
  if (parsed === null || parsed > remainingQty) {
    return { ok: false, error: `Reserved Quantity must be a whole number from 0 to ${remainingQty}.` };
  }
  return { ok: true, quantity: parsed };
};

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

/** Default fulfillment source: Council Direct when no stock is reserved. */
const defaultFulfillSource = (obligation: ObligationRow): GqlWeOweFulfillmentSource =>
  obligation.reservedQty === 0 ? 'COUNCIL_DIRECT' : 'RESERVED_KERNEL';

/** Validates a Council Direct fulfill quantity against uncoveredQty. */
const validateCouncilDirectQuantity = (raw: string, uncoveredQty: number): QuantityValidation => {
  if (uncoveredQty <= 0) {
    return { ok: false, error: 'No uncovered quantity remains to fulfill from Council Direct.' };
  }
  const parsed = parseWholeNumber(raw);
  if (parsed === null || parsed < 1 || parsed > uncoveredQty) {
    return {
      ok: false,
      error: `Fulfill Quantity from Council Direct must be a whole number from 1 to ${uncoveredQty}.`,
    };
  }
  return { ok: true, quantity: parsed };
};

/** Validates a fulfill draft: 1..remainingQty for reserved stock, 1..uncoveredQty for Council Direct. */
const validateFulfillQuantity = (
  raw: string,
  obligation: ObligationRow,
  source: GqlWeOweFulfillmentSource,
): QuantityValidation => {
  if (source === 'COUNCIL_DIRECT') {
    return validateCouncilDirectQuantity(raw, obligation.uncoveredQty);
  }
  const parsed = parseWholeNumber(raw);
  if (parsed === null || parsed < 1 || parsed > obligation.remainingQty) {
    return { ok: false, error: `Fulfill Quantity must be a whole number from 1 to ${obligation.remainingQty}.` };
  }
  return { ok: true, quantity: parsed };
};

/** The buyer's optional phone/email contact line, or null when neither is present. */
const buyerContactLine = (obligation: ObligationRow): string | null => {
  const contacts = [obligation.buyerPhone, obligation.buyerEmail];
  const present = contacts.filter((contact) => typeof contact === 'string' && contact !== '');
  return present.length === 0 ? null : present.join(' · ');
};

/** The status chip label: Open, or Closed with its close reason when known. */
const statusChipLabel = (obligation: ObligationRow): string => {
  if (obligation.status === 'CLOSED') {
    const reason = obligation.closeReason;
    if (reason === null || reason === undefined) {
      return 'Closed';
    }
    return `Closed · ${CLOSE_REASON_LABELS[reason]}`;
  }
  return 'Open';
};

/** Formats an ISO instant as a UTC calendar date for display. */
const formatDate = (iso: string): string =>
  new Intl.DateTimeFormat('en-US', { timeZone: 'UTC', year: 'numeric', month: 'short', day: 'numeric' }).format(
    new Date(iso),
  );

/** One fulfillment line: quantity, source, optional note, and date. */
const fulfillmentLine = (fulfillment: FulfillmentRow): string => {
  const note = fulfillment.note;
  const hasNote = typeof note === 'string' && note !== '';
  const noteText = hasNote ? ` (${note})` : '';
  return `${fulfillment.quantity} from ${SOURCE_LABELS[fulfillment.source]}${noteText} on ${formatDate(
    fulfillment.occurredAt,
  )}`;
};

/** Trims the note; null when blank (the API treats blank as absent). */
const toNullableNote = (value: string): string | null => {
  const trimmed = value.trim();
  return trimmed === '' ? null : trimmed;
};

interface BuyerLineProps {
  obligation: ObligationRow;
}

/** The buyer's name with their optional phone/email contact. */
const BuyerLine: React.FC<BuyerLineProps> = ({ obligation }) => {
  const contact = buyerContactLine(obligation);
  return (
    <Stack direction="row" spacing={1} sx={{ flexWrap: 'wrap', alignItems: 'center' }}>
      <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
        {obligation.buyerName}
      </Typography>
      {contact !== null && (
        <Typography variant="body2" color="text.secondary">
          {contact}
        </Typography>
      )}
    </Stack>
  );
};

interface ObligationDetailsProps {
  obligation: ObligationRow;
}

/** The location, product snapshot, quantity chips, and the obligation's total value. */
const ObligationDetails: React.FC<ObligationDetailsProps> = ({ obligation }) => (
  <Stack spacing={0.5}>
    <Typography variant="body2" color="text.secondary">
      {`${obligation.locationName} · ${obligation.productNameSnapshot}`}
    </Typography>
    <Stack direction="row" spacing={1} sx={{ flexWrap: 'wrap' }}>
      <Chip label={`Original: ${obligation.originalQty}`} size="small" variant="outlined" />
      <Chip label={`Fulfilled: ${obligation.fulfilledQty}`} size="small" variant="outlined" />
      <Chip label={`Remaining: ${obligation.remainingQty}`} size="small" variant="outlined" />
      <Chip label={`Covered: ${obligation.reservedQty}`} size="small" variant="outlined" />
      <Chip label={`Uncovered: ${obligation.uncoveredQty}`} size="small" variant="outlined" />
      <Chip label={formatCents(obligation.totalValueCents)} size="small" />
    </Stack>
  </Stack>
);

interface FulfillmentHistoryProps {
  fulfillments: FulfillmentRow[];
}

/** The fulfillment history list, rendered only when the obligation has any. */
const FulfillmentHistory: React.FC<FulfillmentHistoryProps> = ({ fulfillments }) => {
  if (fulfillments.length === 0) {
    return null;
  }
  return (
    <Stack spacing={0.5}>
      <Typography variant="body2" color="text.secondary">
        Fulfillment history
      </Typography>
      {fulfillments.map((fulfillment) => (
        <Typography key={fulfillment.fulfillmentId} variant="body2">
          {fulfillmentLine(fulfillment)}
        </Typography>
      ))}
    </Stack>
  );
};

interface ObligationActionsProps {
  obligation: ObligationRow;
  onReserve: (obligation: ObligationRow) => void;
  onFulfill: (obligation: ObligationRow) => void;
}

/** The Reserve Stock and Fulfill buttons, offered only on OPEN obligations. */
const ObligationActions: React.FC<ObligationActionsProps> = ({ obligation, onReserve, onFulfill }) => {
  if (obligation.status !== 'OPEN') {
    return null;
  }
  return (
    <Stack direction="row" spacing={1}>
      <Button size="small" variant="outlined" onClick={() => onReserve(obligation)}>
        Reserve Stock
      </Button>
      <Button size="small" variant="contained" onClick={() => onFulfill(obligation)}>
        Fulfill
      </Button>
    </Stack>
  );
};

interface ObligationCardProps {
  obligation: ObligationRow;
  onReserve: (obligation: ObligationRow) => void;
  onFulfill: (obligation: ObligationRow) => void;
}

/** One obligation card: buyer, details, status chip, history, and actions. */
const ObligationCard: React.FC<ObligationCardProps> = ({ obligation, onReserve, onFulfill }) => (
  <Stack spacing={1} sx={{ py: 1, borderBottom: 1, borderColor: 'divider' }}>
    <BuyerLine obligation={obligation} />
    <ObligationDetails obligation={obligation} />
    <Chip
      label={statusChipLabel(obligation)}
      size="small"
      color={obligation.status === 'CLOSED' ? 'default' : 'primary'}
    />
    <FulfillmentHistory fulfillments={obligation.fulfillments} />
    <ObligationActions obligation={obligation} onReserve={onReserve} onFulfill={onFulfill} />
  </Stack>
);

interface ObligationsContentProps {
  loading: boolean;
  error?: Error;
  obligations: ObligationRow[];
  onReserve: (obligation: ObligationRow) => void;
  onFulfill: (obligation: ObligationRow) => void;
}

/** Loading / error / empty / obligation cards for the list. */
const ObligationsContent: React.FC<ObligationsContentProps> = ({
  loading,
  error,
  obligations,
  onReserve,
  onFulfill,
}) => {
  if (loading) {
    return <LoadingState minHeight="200px" />;
  }
  if (error !== undefined) {
    return <ErrorAlert message={`Failed to load We Owe obligations: ${error.message}`} />;
  }
  if (obligations.length === 0) {
    return (
      <Typography variant="body2" color="text.secondary">
        No we-owe obligations yet.
      </Typography>
    );
  }
  return (
    <Stack spacing={0}>
      {obligations.map((obligation) => (
        <ObligationCard
          key={obligation.weOweId}
          obligation={obligation}
          onReserve={onReserve}
          onFulfill={onFulfill}
        />
      ))}
    </Stack>
  );
};

interface WeOweHeaderProps {
  statusFilter: WeOweStatusFilter;
  onFilterChange: (filter: WeOweStatusFilter) => void;
}

/** The section header with the All/Open/Closed status filter select. */
const WeOweHeader: React.FC<WeOweHeaderProps> = ({ statusFilter, onFilterChange }) => (
  <Stack direction="row" spacing={1} alignItems="center" justifyContent="space-between">
    <Typography variant="h6">We Owe Obligations</Typography>
    <TextField
      select
      label="Obligation Status"
      size="small"
      value={statusFilter}
      onChange={(event) => onFilterChange(event.target.value as WeOweStatusFilter)}
    >
      {STATUS_FILTER_OPTIONS.map((option) => (
        <MenuItem key={option.value} value={option.value}>
          {option.label}
        </MenuItem>
      ))}
    </TextField>
  </Stack>
);

interface ReserveStockDialogProps {
  obligation: ObligationRow;
  isLoading: boolean;
  error: string | null;
  onClose: () => void;
  onError: (message: string) => void;
  onDismissError: () => void;
  onSubmit: (obligation: ObligationRow, reservedQty: number, idempotencyKey: string) => Promise<void>;
}

/**
 * The reserve dialog: a reserved-quantity input bounded 0..remainingQty and
 * initialized to the obligation's current reservation. Validation errors and
 * mutation errors share the dismissible alert; the dialog stays open on both.
 */
const ReserveStockDialog: React.FC<ReserveStockDialogProps> = ({
  obligation,
  isLoading,
  error,
  onClose,
  onError,
  onDismissError,
  onSubmit,
}) => {
  const [rawQuantity, setRawQuantity] = useState(String(obligation.reservedQty));
  const idempotencyRef = useRef<{ fingerprint: string; key: string } | null>(null);

  const handleClose = (): void => {
    if (!isLoading) {
      onClose();
    }
  };

  const handleSubmit = async () => {
    const validated = validateReservationQuantity(rawQuantity, obligation.remainingQty);
    if (!validated.ok) {
      onError(validated.error);
      return;
    }
    const idempotencyKey = resolveDialogKey(idempotencyRef, {
      weOweId: obligation.weOweId,
      reservedQty: validated.quantity,
    });
    try {
      await onSubmit(obligation, validated.quantity, idempotencyKey);
      onClose();
    } catch {
      // The parent surfaces mutation errors via the alert; keep the dialog open.
    }
  };

  return (
    <Dialog open onClose={handleClose} fullWidth>
      <DialogTitle>Reserve Stock</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {error !== null && (
            <Alert severity="error" onClose={onDismissError}>
              {error}
            </Alert>
          )}
          <TextField
            label="Reserved Quantity"
            type="number"
            value={rawQuantity}
            onChange={(event) => setRawQuantity(event.target.value)}
            disabled={isLoading}
            inputProps={{ min: 0, max: obligation.remainingQty }}
          />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={handleClose} disabled={isLoading}>
          Cancel
        </Button>
        <Button onClick={() => { void handleSubmit(); }} variant="contained" disabled={isLoading}>
          Save Reservation
        </Button>
      </DialogActions>
    </Dialog>
  );
};

interface FulfillWeOweDialogProps {
  obligation: ObligationRow;
  isLoading: boolean;
  error: string | null;
  onClose: () => void;
  onError: (message: string) => void;
  onDismissError: () => void;
  onSubmit: (
    obligation: ObligationRow,
    quantity: number,
    source: GqlWeOweFulfillmentSource,
    note: string | null,
    idempotencyKey: string,
  ) => Promise<void>;
}

/**
 * The fulfill dialog: a quantity input bounded 1..remainingQty (or
 * 1..uncoveredQty for Council Direct), the stock-source select, and an
 * optional note. Validation errors and mutation errors share the dismissible
 * alert; the dialog stays open on both.
 */
const FulfillWeOweDialog: React.FC<FulfillWeOweDialogProps> = ({
  obligation,
  isLoading,
  error,
  onClose,
  onError,
  onDismissError,
  onSubmit,
}) => {
  const [rawQuantity, setRawQuantity] = useState('1');
  const [source, setSource] = useState<GqlWeOweFulfillmentSource>(() => defaultFulfillSource(obligation));
  const [note, setNote] = useState('');
  const idempotencyRef = useRef<{ fingerprint: string; key: string } | null>(null);

  const handleClose = (): void => {
    if (!isLoading) {
      onClose();
    }
  };

  const handleSubmit = async () => {
    const validated = validateFulfillQuantity(rawQuantity, obligation, source);
    if (!validated.ok) {
      onError(validated.error);
      return;
    }
    const nullableNote = toNullableNote(note);
    const idempotencyKey = resolveDialogKey(idempotencyRef, {
      weOweId: obligation.weOweId,
      quantity: validated.quantity,
      source,
      note: nullableNote,
    });
    try {
      await onSubmit(obligation, validated.quantity, source, nullableNote, idempotencyKey);
      onClose();
    } catch {
      // The parent surfaces mutation errors via the alert; keep the dialog open.
    }
  };

  return (
    <Dialog open onClose={handleClose} fullWidth>
      <DialogTitle>Fulfill We Owe</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {error !== null && (
            <Alert severity="error" onClose={onDismissError}>
              {error}
            </Alert>
          )}
          <TextField
            label="Fulfill Quantity"
            type="number"
            value={rawQuantity}
            onChange={(event) => setRawQuantity(event.target.value)}
            disabled={isLoading}
            inputProps={{
              min: 1,
              max: source === 'COUNCIL_DIRECT' ? obligation.uncoveredQty : obligation.remainingQty,
            }}
          />
          <TextField
            select
            label="Stock Source"
            value={source}
            onChange={(event) => setSource(event.target.value as GqlWeOweFulfillmentSource)}
            disabled={isLoading}
          >
            {FULFILLMENT_SOURCE_OPTIONS.map((option) => (
              <MenuItem key={option.value} value={option.value}>
                {option.label}
              </MenuItem>
            ))}
          </TextField>
          <TextField
            label="Note"
            value={note}
            onChange={(event) => setNote(event.target.value)}
            disabled={isLoading}
          />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={handleClose} disabled={isLoading}>
          Cancel
        </Button>
        <Button onClick={() => { void handleSubmit(); }} variant="contained" disabled={isLoading}>
          Deliver Stock
        </Button>
      </DialogActions>
    </Dialog>
  );
};

export interface WeOweSectionProps {
  unitCampaignId: string;
  onInventoryChanged: () => void;
}

/**
 * The we-owe obligations ledger for one unit campaign: the filterable
 * obligation list plus the reserve-stock and fulfill dialogs. A successful
 * write refetches the obligations and reports the inventory change.
 */
export const WeOweSection: React.FC<WeOweSectionProps> = ({ unitCampaignId, onInventoryChanged }) => {
  const [statusFilter, setStatusFilter] = useState<WeOweStatusFilter>('ALL');
  const [reserveTarget, setReserveTarget] = useState<ObligationRow | null>(null);
  const [fulfillTarget, setFulfillTarget] = useState<ObligationRow | null>(null);
  const [dialogError, setDialogError] = useState<string | null>(null);

  const { data, loading, error, refetch } = useQuery<GqlUnitCampaignWeOweObligationsQuery>(
    UNIT_CAMPAIGN_WE_OWE_OBLIGATIONS,
    {
      variables: weOweQueryVariables(statusFilter, unitCampaignId),
      fetchPolicy: 'network-only',
    },
  );

  const handleWriteError = (caught: Error) => {
    setDialogError(caught.message);
    void refetch();
  };

  // A reservation or fulfillment rewrites the obligation list, so refresh it
  // and report the inventory change once the write lands.
  const refreshAfterWrite = () => {
    void refetch();
    onInventoryChanged();
  };

  const [setReservation, { loading: reserving }] = useMutation<GqlSetWeOweReservationMutation>(
    SET_WE_OWE_RESERVATION,
    { onCompleted: refreshAfterWrite, onError: handleWriteError },
  );
  const [fulfillObligation, { loading: fulfilling }] = useMutation<GqlFulfillWeOweMutation>(
    FULFILL_WE_OWE,
    { onCompleted: refreshAfterWrite, onError: handleWriteError },
  );

  const openReserveDialog = (obligation: ObligationRow) => {
    setDialogError(null);
    setReserveTarget(obligation);
  };

  const openFulfillDialog = (obligation: ObligationRow) => {
    setDialogError(null);
    setFulfillTarget(obligation);
  };

  const closeDialogs = () => {
    setReserveTarget(null);
    setFulfillTarget(null);
  };

  const dismissDialogError = () => {
    setDialogError(null);
  };

  const submitReservation = async (
    obligation: ObligationRow,
    reservedQty: number,
    idempotencyKey: string,
  ) => {
    await setReservation({
      variables: {
        input: {
          weOweId: obligation.weOweId,
          reservedQty,
          expectedVersion: obligation.version,
          idempotencyKey,
        },
      },
    });
  };

  const submitFulfillment = async (
    obligation: ObligationRow,
    quantity: number,
    source: GqlWeOweFulfillmentSource,
    note: string | null,
    idempotencyKey: string,
  ) => {
    await fulfillObligation({
      variables: {
        input: {
          weOweId: obligation.weOweId,
          quantity,
          source,
          note,
          expectedVersion: obligation.version,
          idempotencyKey,
        },
      },
    });
  };

  return (
    <Stack spacing={2}>
      <WeOweHeader statusFilter={statusFilter} onFilterChange={setStatusFilter} />
      <ObligationsContent
        loading={loading}
        error={error}
        obligations={queriedObligations(data)}
        onReserve={openReserveDialog}
        onFulfill={openFulfillDialog}
      />
      {reserveTarget !== null && (
        <ReserveStockDialog
          obligation={reserveTarget}
          isLoading={reserving}
          error={dialogError}
          onClose={closeDialogs}
          onError={setDialogError}
          onDismissError={dismissDialogError}
          onSubmit={submitReservation}
        />
      )}
      {fulfillTarget !== null && (
        <FulfillWeOweDialog
          obligation={fulfillTarget}
          isLoading={fulfilling}
          error={dialogError}
          onClose={closeDialogs}
          onError={setDialogError}
          onDismissError={dismissDialogError}
          onSubmit={submitFulfillment}
        />
      )}
    </Stack>
  );
};
