/**
 * ShowAndSellsSection - the Show & Sell events scheduled on one unit campaign
 * (Show & Sell, slice 3B).
 *
 * Queries UNIT_CAMPAIGN_SHOW_AND_SELLS (network-only) and renders one card per
 * event: the location name, the optional street address, the event window
 * formatted in the unit's timezone, the effective-status chip, the slot count,
 * and a "We Owe Enabled" chip when the event reserves stock for we-owe
 * obligations. Per-event actions:
 *
 * - Open Event -> the event's schedule page under the campaign route
 * - Edit -> UPDATE_SHOW_AND_SELL from the "Edit Show & Sell" dialog (location
 *   name, optional address, split method, we-owe flag; expectedVersion guards
 *   against stale writes). No startAt/endAt inputs: rescheduling is not offered.
 * - Cancel Event -> CANCEL_SHOW_AND_SELL from the "Cancel Show & Sell" dialog,
 *   offered on every event that is not FINALIZED or CANCELLED (SCHEDULED,
 *   ACTIVE, ENDED, REOPENED — the same unlocked set the backend gates on),
 *   with a required reason; the write releases the event's stock allocations,
 *   cancels its signups and commitments, and zeroes its slot counts.
 *
 * The header's "Create Show & Sell" button opens the CREATE_SHOW_AND_SELL
 * dialog: location name, optional address, ONE event date plus start/end
 * time-of-day inputs (the single-day product model — the date is never
 * entered twice), converted to ISO UTC instants in the UNIT's IANA timezone
 * by the shared `zoneTime` helper (validated to open before they close; a
 * wall time that does not exist in the unit's timezone is refused), a
 * split-method select defaulting to the unit's splitDefault, and a we-owe
 * switch.
 *
 * Every mutation carries a fresh createIdempotencyKey() so a retried request
 * replays the original write. Mutation errors surface in a dismissible alert
 * while the dialog stays open; a successful write closes the dialog and
 * refetches the event list.
 */

import React, { useRef, useState } from 'react';
import { useQuery, useMutation } from '@apollo/client/react';
import { useNavigate } from 'react-router-dom';
import {
  Alert,
  Button,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  MenuItem,
  Stack,
  Switch,
  TextField,
  Typography,
} from '@mui/material';

import {
  UNIT_CAMPAIGN_SHOW_AND_SELLS,
  CREATE_SHOW_AND_SELL,
  UPDATE_SHOW_AND_SELL,
  CANCEL_SHOW_AND_SELL,
} from '../../lib/showAndSellGraphql';
import { STATUS_LABELS } from '../../lib/showAndSellStatus';
import { createIdempotencyKey } from '../../lib/idempotency';
import { formatWindowInTimezone, instantFromWallClock } from '../../lib/zoneTime';
import { LoadingState } from '../LoadingState';
import { ErrorAlert } from '../ErrorAlert';
import type {
  GqlUnitCampaignShowAndSellsQuery,
  GqlShowAndSellFieldsFragment,
  GqlShowAndSellStatus,
  GqlSplitMethod,
} from '../../types';

/** One Show & Sell event row, as fetched by UNIT_CAMPAIGN_SHOW_AND_SELLS. */
type EventRow = GqlShowAndSellFieldsFragment;

/** The split methods a create/edit form can select, with their display labels. */
const SPLIT_METHOD_OPTIONS: Array<{ value: GqlSplitMethod; label: string }> = [
  { value: 'EQUAL', label: 'Equal Split' },
  { value: 'TIME_WORKED', label: 'Split by Actual Time Worked' },
];

/** True when an event's effective status still allows edits. */
const isEditable = (status: GqlShowAndSellStatus): boolean =>
  status !== 'FINALIZED' && status !== 'CANCELLED';

/**
 * True when an event's effective status still allows cancellation: every
 * unlocked status (SCHEDULED, ACTIVE, ENDED, REOPENED). FINALIZED events are
 * financially settled and CANCELLED events are terminal — the backend's
 * LOCKED_STATUSES, mirrored here so the button never appears where the write
 * would be refused.
 */
const isCancellable = (status: GqlShowAndSellStatus): boolean =>
  status !== 'FINALIZED' && status !== 'CANCELLED';

/** The slot-count chip label, pluralized. */
const slotCountLabel = (count: number): string => `${count} ${count === 1 ? 'slot' : 'slots'}`;

/** Trims text input; null when empty (the API treats blank as absent). */
const toNullableText = (value: string): string | null => {
  const trimmed = value.trim();
  return trimmed === '' ? null : trimmed;
};

/** The event list from the query result (empty while there is no data). */
const queriedEvents = (data: GqlUnitCampaignShowAndSellsQuery | undefined): EventRow[] =>
  data?.unitCampaignShowAndSells ?? [];

/** The fields a create/edit dialog submits; the parent adds ids, versions, and the key. */
interface CreateSubmission {
  locationName: string;
  address: string | null;
  startAt: string;
  endAt: string;
  splitMethod: GqlSplitMethod;
  weOweEnabled: boolean;
}

interface EditSubmission {
  locationName: string;
  address: string | null;
  splitMethod: GqlSplitMethod;
  weOweEnabled: boolean;
}

/** The validated create submission, or the rejection reason. */
type CreateValidation = { ok: true; submission: CreateSubmission } | { ok: false; error: string };

/**
 * The single-day window: one event date plus a start/end time-of-day pair
 * resolved to ISO UTC instants in the unit's timezone. A DST spring-forward
 * gap (a wall time that never occurs in the zone) resolves to null and is
 * refused with the same "valid time" message; the browser's own timezone
 * never enters the conversion.
 */
const resolveEventWindow = (
  dateRaw: string,
  startRaw: string,
  endRaw: string,
  unitTimezone: string,
): { ok: true; startAt: string; endAt: string } | { ok: false; error: string } => {
  if (dateRaw.trim() === '') {
    return { ok: false, error: 'Enter a valid event date.' };
  }
  const startAt = instantFromWallClock(dateRaw, startRaw, unitTimezone);
  if (startAt === null) {
    return { ok: false, error: 'Enter a valid start time.' };
  }
  const endAt = instantFromWallClock(dateRaw, endRaw, unitTimezone);
  if (endAt === null) {
    return { ok: false, error: 'Enter a valid end time.' };
  }
  if (new Date(startAt).getTime() >= new Date(endAt).getTime()) {
    return { ok: false, error: 'The start time must be before the end time.' };
  }
  return { ok: true, startAt, endAt };
};

/** Validates the create form: location name required, then the single-day window. */
const validateCreateForm = (
  locationName: string,
  address: string,
  dateRaw: string,
  startRaw: string,
  endRaw: string,
  splitMethod: GqlSplitMethod,
  weOweEnabled: boolean,
  unitTimezone: string,
): CreateValidation => {
  const trimmedLocation = locationName.trim();
  if (trimmedLocation === '') {
    return { ok: false, error: 'A location name is required.' };
  }
  const window = resolveEventWindow(dateRaw, startRaw, endRaw, unitTimezone);
  if (!window.ok) {
    return { ok: false, error: window.error };
  }
  return {
    ok: true,
    submission: {
      locationName: trimmedLocation,
      address: toNullableText(address),
      startAt: window.startAt,
      endAt: window.endAt,
      splitMethod,
      weOweEnabled,
    },
  };
};

/** The validated edit submission, or the rejection reason. */
type EditValidation = { ok: true; submission: Omit<EditSubmission, 'splitMethod' | 'weOweEnabled'> } | { ok: false; error: string };

/** Validates the edit form: a location name is required (the window is not editable). */
const validateEditForm = (locationName: string, address: string): EditValidation => {
  const trimmedLocation = locationName.trim();
  if (trimmedLocation === '') {
    return { ok: false, error: 'A location name is required.' };
  }
  return { ok: true, submission: { locationName: trimmedLocation, address: toNullableText(address) } };
};

interface ShowAndSellHeaderProps {
  onCreate: () => void;
}

/** The section header with the Create Show & Sell button. */
const ShowAndSellHeader: React.FC<ShowAndSellHeaderProps> = ({ onCreate }) => (
  <Stack direction="row" spacing={1} alignItems="center" justifyContent="space-between">
    <Typography variant="h6">Show & Sells</Typography>
    <Button variant="outlined" onClick={onCreate}>
      Create Show & Sell
    </Button>
  </Stack>
);

interface EventActionsProps {
  event: EventRow;
  onOpen: (event: EventRow) => void;
  onEdit: (event: EventRow) => void;
  onCancel: (event: EventRow) => void;
}

/** The per-event actions, gated by the event's effective status. */
const EventActions: React.FC<EventActionsProps> = ({ event, onOpen, onEdit, onCancel }) => (
  <>
    <Button size="small" onClick={() => onOpen(event)}>
      Open Event
    </Button>
    {isEditable(event.effectiveStatus) && (
      <Button size="small" onClick={() => onEdit(event)}>
        Edit
      </Button>
    )}
    {isCancellable(event.effectiveStatus) && (
      <Button size="small" onClick={() => onCancel(event)}>
        Cancel Event
      </Button>
    )}
  </>
);

interface EventCardProps {
  event: EventRow;
  unitTimezone: string;
  onOpen: (event: EventRow) => void;
  onEdit: (event: EventRow) => void;
  onCancel: (event: EventRow) => void;
}

/** One event card: location, optional address, window, status chips, and actions. */
const ShowAndSellEventCard: React.FC<EventCardProps> = ({ event, unitTimezone, onOpen, onEdit, onCancel }) => (
  <Stack spacing={1} sx={{ py: 1, borderBottom: 1, borderColor: 'divider' }}>
    <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
      {event.locationName}
    </Typography>
    {event.address && (
      <Typography variant="body2" color="text.secondary">
        {event.address}
      </Typography>
    )}
    <Typography variant="body2" color="text.secondary">
      {formatWindowInTimezone(event.startAt, event.endAt, unitTimezone)}
    </Typography>
    <Stack direction="row" spacing={1} sx={{ flexWrap: 'wrap', alignItems: 'center' }}>
      <Chip label={STATUS_LABELS[event.effectiveStatus]} size="small" />
      <Chip label={slotCountLabel(event.slots.length)} size="small" variant="outlined" />
      {event.weOweEnabled && <Chip label="We Owe Enabled" size="small" color="secondary" />}
      <EventActions event={event} onOpen={onOpen} onEdit={onEdit} onCancel={onCancel} />
    </Stack>
  </Stack>
);

interface EventsListProps {
  loading: boolean;
  error?: Error;
  events: EventRow[];
  unitTimezone: string;
  onOpen: (event: EventRow) => void;
  onEdit: (event: EventRow) => void;
  onCancel: (event: EventRow) => void;
}

/** Loading / error / empty / event cards for the Show & Sells list. */
const ShowAndSellEventsList: React.FC<EventsListProps> = ({ loading, error, events, unitTimezone, onOpen, onEdit, onCancel }) => {
  if (loading) {
    return <LoadingState minHeight="200px" />;
  }
  if (error !== undefined) {
    return <ErrorAlert message={`Failed to load Show & Sells: ${error.message}`} />;
  }
  if (events.length === 0) {
    return (
      <Typography variant="body2" color="text.secondary">
        No Show & Sells scheduled yet.
      </Typography>
    );
  }
  return (
    <Stack spacing={0}>
      {events.map((event) => (
        <ShowAndSellEventCard
          key={event.showAndSellId}
          event={event}
          unitTimezone={unitTimezone}
          onOpen={onOpen}
          onEdit={onEdit}
          onCancel={onCancel}
        />
      ))}
    </Stack>
  );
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

interface CreateShowAndSellDialogProps {
  defaultSplitMethod: GqlSplitMethod;
  unitTimezone: string;
  isLoading: boolean;
  onClose: () => void;
  onSubmit: (submission: CreateSubmission, idempotencyKey: string) => Promise<void>;
}

/**
 * The create dialog: location, address, ONE event date plus start/end
 * times, split method, and we-owe flag. The date is entered once and every
 * time resolves against it in the unit's timezone — the single-day product
 * model — so the dialog never asks for a second date.
 */
const CreateShowAndSellDialog: React.FC<CreateShowAndSellDialogProps> = ({
  defaultSplitMethod,
  unitTimezone,
  isLoading,
  onClose,
  onSubmit,
}) => {
  const [locationName, setLocationName] = useState('');
  const [address, setAddress] = useState('');
  const [dateRaw, setDateRaw] = useState('');
  const [startRaw, setStartRaw] = useState('');
  const [endRaw, setEndRaw] = useState('');
  const [splitMethod, setSplitMethod] = useState<GqlSplitMethod>(defaultSplitMethod);
  const [weOweEnabled, setWeOweEnabled] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const idempotencyRef = useRef<{ fingerprint: string; key: string } | null>(null);

  const handleClose = (): void => {
    if (!isLoading) {
      onClose();
    }
  };

  const handleSubmit = async () => {
    const validated = validateCreateForm(
      locationName,
      address,
      dateRaw,
      startRaw,
      endRaw,
      splitMethod,
      weOweEnabled,
      unitTimezone,
    );
    if (!validated.ok) {
      setFormError(validated.error);
      return;
    }
    setFormError(null);
    const idempotencyKey = resolveDialogKey(idempotencyRef, validated.submission);
    try {
      await onSubmit(validated.submission, idempotencyKey);
      onClose();
    } catch (caught) {
      setFormError(caught instanceof Error ? caught.message : 'Failed to create Show & Sell.');
    }
  };

  return (
    <Dialog open onClose={handleClose} fullWidth>
      <DialogTitle>Create Show & Sell</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {formError && (
            <Alert severity="error" onClose={() => setFormError(null)}>
              {formError}
            </Alert>
          )}
          <TextField
            label="Location Name"
            value={locationName}
            onChange={(event) => setLocationName(event.target.value)}
            disabled={isLoading}
            required
          />
          <TextField
            label="Address"
            value={address}
            onChange={(event) => setAddress(event.target.value)}
            disabled={isLoading}
          />
          <TextField
            label="Date"
            type="date"
            value={dateRaw}
            onChange={(event) => setDateRaw(event.target.value)}
            disabled={isLoading}
            required
            InputLabelProps={{ shrink: true }}
          />
          <TextField
            label="Start"
            type="time"
            value={startRaw}
            onChange={(event) => setStartRaw(event.target.value)}
            disabled={isLoading}
            required
            InputLabelProps={{ shrink: true }}
          />
          <TextField
            label="End"
            type="time"
            value={endRaw}
            onChange={(event) => setEndRaw(event.target.value)}
            disabled={isLoading}
            required
            InputLabelProps={{ shrink: true }}
          />
          <Typography variant="body2" color="text.secondary">
            {`Show & Sells run on a single day. Times are in the unit's timezone (${unitTimezone}).`}
          </Typography>
          <TextField
            select
            label="Split Method"
            value={splitMethod}
            onChange={(event) => setSplitMethod(event.target.value as GqlSplitMethod)}
            disabled={isLoading}
          >
            {SPLIT_METHOD_OPTIONS.map((option) => (
              <MenuItem key={option.value} value={option.value}>
                {option.label}
              </MenuItem>
            ))}
          </TextField>
          <FormControlLabel
            control={
              <Switch
                checked={weOweEnabled}
                onChange={(event) => setWeOweEnabled(event.target.checked)}
                disabled={isLoading}
              />
            }
            label="We Owe Enabled"
          />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={handleClose} disabled={isLoading}>
          Cancel
        </Button>
        <Button onClick={() => { void handleSubmit(); }} variant="contained" disabled={isLoading}>
          Create Show & Sell
        </Button>
      </DialogActions>
    </Dialog>
  );
};

interface EditShowAndSellDialogProps {
  event: EventRow;
  isLoading: boolean;
  onClose: () => void;
  onSubmit: (event: EventRow, submission: EditSubmission, idempotencyKey: string) => Promise<void>;
}

/**
 * The edit dialog: location, address, split method, and we-owe flag. There are
 * deliberately no startAt/endAt inputs and no reschedule option — the event
 * window is fixed once scheduled.
 */
const EditShowAndSellDialog: React.FC<EditShowAndSellDialogProps> = ({ event, isLoading, onClose, onSubmit }) => {
  const [locationName, setLocationName] = useState(event.locationName);
  const [address, setAddress] = useState(event.address ?? '');
  const [splitMethod, setSplitMethod] = useState<GqlSplitMethod>(event.splitMethod);
  const [weOweEnabled, setWeOweEnabled] = useState(event.weOweEnabled);
  const [formError, setFormError] = useState<string | null>(null);
  const idempotencyRef = useRef<{ fingerprint: string; key: string } | null>(null);

  const handleClose = (): void => {
    if (!isLoading) {
      onClose();
    }
  };

  const handleSubmit = async () => {
    const validated = validateEditForm(locationName, address);
    if (!validated.ok) {
      setFormError(validated.error);
      return;
    }
    setFormError(null);
    const submission: EditSubmission = { ...validated.submission, splitMethod, weOweEnabled };
    const idempotencyKey = resolveDialogKey(idempotencyRef, {
      showAndSellId: event.showAndSellId,
      ...submission,
    });
    try {
      await onSubmit(event, submission, idempotencyKey);
      onClose();
    } catch (caught) {
      setFormError(caught instanceof Error ? caught.message : 'Failed to update Show & Sell.');
    }
  };

  return (
    <Dialog open onClose={handleClose} fullWidth>
      <DialogTitle>Edit Show & Sell</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {formError && (
            <Alert severity="error" onClose={() => setFormError(null)}>
              {formError}
            </Alert>
          )}
          <TextField
            label="Location Name"
            value={locationName}
            onChange={(event) => setLocationName(event.target.value)}
            disabled={isLoading}
            required
          />
          <TextField
            label="Address"
            value={address}
            onChange={(event) => setAddress(event.target.value)}
            disabled={isLoading}
          />
          <TextField
            select
            label="Split Method"
            value={splitMethod}
            onChange={(event) => setSplitMethod(event.target.value as GqlSplitMethod)}
            disabled={isLoading}
          >
            {SPLIT_METHOD_OPTIONS.map((option) => (
              <MenuItem key={option.value} value={option.value}>
                {option.label}
              </MenuItem>
            ))}
          </TextField>
          <FormControlLabel
            control={
              <Switch
                checked={weOweEnabled}
                onChange={(event) => setWeOweEnabled(event.target.checked)}
                disabled={isLoading}
              />
            }
            label="We Owe Enabled"
          />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={handleClose} disabled={isLoading}>
          Cancel
        </Button>
        <Button onClick={() => { void handleSubmit(); }} variant="contained" disabled={isLoading}>
          Save Changes
        </Button>
      </DialogActions>
    </Dialog>
  );
};

interface CancelShowAndSellDialogProps {
  event: EventRow;
  isLoading: boolean;
  onClose: () => void;
  onSubmit: (event: EventRow, reason: string, idempotencyKey: string) => Promise<void>;
}

/** The cancel dialog: a reason is required because a cancellation must be explainable. */
const CancelShowAndSellDialog: React.FC<CancelShowAndSellDialogProps> = ({ event, isLoading, onClose, onSubmit }) => {
  const [reason, setReason] = useState('');
  const [formError, setFormError] = useState<string | null>(null);
  const idempotencyRef = useRef<{ fingerprint: string; key: string } | null>(null);

  /**
   * What cancelling does AND what blocks it — stated in the dialog because the
   * action is offered on events that already ran (ACTIVE/ENDED/REOPENED), and
   * the backend refuses a cancel while the event still carries live sales,
   * open We Owe obligations, or stranded finalization variance.
   */
  const impactNote =
    'Cancelling releases the event’s open stock allocations, cancels its active scout signups and commitments, and zeroes its slot counts. This cannot be undone. An event cannot be cancelled while it still has active (non-voided) sales, open We Owe obligations, or stock variance from a prior finalization — void any mistaken sales, or finalize the event to settle its real sales, first.';

  const handleClose = (): void => {
    if (!isLoading) {
      onClose();
    }
  };

  const handleSubmit = async () => {
    const trimmed = reason.trim();
    if (trimmed === '') {
      setFormError('A reason is required to cancel a Show & Sell.');
      return;
    }
    setFormError(null);
    const idempotencyKey = resolveDialogKey(idempotencyRef, {
      showAndSellId: event.showAndSellId,
      reason: trimmed,
    });
    try {
      await onSubmit(event, trimmed, idempotencyKey);
      onClose();
    } catch (caught) {
      setFormError(caught instanceof Error ? caught.message : 'Failed to cancel Show & Sell.');
    }
  };

  return (
    <Dialog open onClose={handleClose} fullWidth>
      <DialogTitle>Cancel Show & Sell</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {formError && (
            <Alert severity="error" onClose={() => setFormError(null)}>
              {formError}
            </Alert>
          )}
          <Typography variant="body2" color="text.secondary">
            {impactNote}
          </Typography>
          <TextField
            label="Reason"
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            disabled={isLoading}
            required
            multiline
            rows={2}
          />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={handleClose} disabled={isLoading}>
          Cancel
        </Button>
        <Button onClick={() => { void handleSubmit(); }} variant="contained" disabled={isLoading}>
          Cancel Event
        </Button>
      </DialogActions>
    </Dialog>
  );
};

interface ShowAndSellDialogsProps {
  createOpen: boolean;
  editTarget: EventRow | null;
  cancelTarget: EventRow | null;
  creating: boolean;
  updating: boolean;
  cancelling: boolean;
  defaultSplitMethod: GqlSplitMethod;
  unitTimezone: string;
  onCloseCreate: () => void;
  onCloseEdit: () => void;
  onCloseCancel: () => void;
  onSubmitCreate: (submission: CreateSubmission, idempotencyKey: string) => Promise<void>;
  onSubmitEdit: (event: EventRow, submission: EditSubmission, idempotencyKey: string) => Promise<void>;
  onSubmitCancel: (event: EventRow, reason: string, idempotencyKey: string) => Promise<void>;
}

/** The three dialogs, each rendered only while its trigger is active. */
const ShowAndSellDialogs: React.FC<ShowAndSellDialogsProps> = ({
  createOpen,
  editTarget,
  cancelTarget,
  creating,
  updating,
  cancelling,
  defaultSplitMethod,
  unitTimezone,
  onCloseCreate,
  onCloseEdit,
  onCloseCancel,
  onSubmitCreate,
  onSubmitEdit,
  onSubmitCancel,
}) => (
  <>
    {createOpen && (
      <CreateShowAndSellDialog
        defaultSplitMethod={defaultSplitMethod}
        unitTimezone={unitTimezone}
        isLoading={creating}
        onClose={onCloseCreate}
        onSubmit={onSubmitCreate}
      />
    )}
    {editTarget !== null && (
      <EditShowAndSellDialog
        event={editTarget}
        isLoading={updating}
        onClose={onCloseEdit}
        onSubmit={onSubmitEdit}
      />
    )}
    {cancelTarget !== null && (
      <CancelShowAndSellDialog
        event={cancelTarget}
        isLoading={cancelling}
        onClose={onCloseCancel}
        onSubmit={onSubmitCancel}
      />
    )}
  </>
);

export interface ShowAndSellsSectionProps {
  unitId: string;
  unitCampaignId: string;
  unitTimezone: string;
  defaultSplitMethod: GqlSplitMethod;
}

export const ShowAndSellsSection: React.FC<ShowAndSellsSectionProps> = ({
  unitId,
  unitCampaignId,
  unitTimezone,
  defaultSplitMethod,
}) => {
  const navigate = useNavigate();
  const [createOpen, setCreateOpen] = useState(false);
  const [editTarget, setEditTarget] = useState<EventRow | null>(null);
  const [cancelTarget, setCancelTarget] = useState<EventRow | null>(null);
  const [mutationError, setMutationError] = useState<string | null>(null);

  const { data, loading, error, refetch } = useQuery<GqlUnitCampaignShowAndSellsQuery>(
    UNIT_CAMPAIGN_SHOW_AND_SELLS,
    {
      variables: { unitCampaignId },
      fetchPolicy: 'network-only',
    },
  );

  const handleError = () => {
    // Dialogs surface mutation errors directly; refetch so event versions stay fresh.
    void refetch();
  };

  // A create/edit/cancel rewrites the event list, so refresh it once the write lands.
  const refreshEvents = () => {
    setMutationError(null);
    void refetch();
  };

  const [createEvent, { loading: creating }] = useMutation(CREATE_SHOW_AND_SELL, {
    onCompleted: refreshEvents,
    onError: handleError,
  });
  const [updateEvent, { loading: updating }] = useMutation(UPDATE_SHOW_AND_SELL, {
    onCompleted: refreshEvents,
    onError: handleError,
  });
  const [cancelEvent, { loading: cancelling }] = useMutation(CANCEL_SHOW_AND_SELL, {
    onCompleted: refreshEvents,
    onError: handleError,
  });

  const handleOpen = (event: EventRow) => {
    void navigate(
      `/units/${unitId}/campaigns/${encodeURIComponent(unitCampaignId)}/show-sells/${encodeURIComponent(event.showAndSellId)}`,
    );
  };

  const handleCreateSubmit = async (submission: CreateSubmission, idempotencyKey: string) => {
    setMutationError(null);
    await createEvent({
      variables: {
        input: {
          ...submission,
          unitCampaignId,
          idempotencyKey,
        },
      },
    });
  };

  const handleEditSubmit = async (event: EventRow, submission: EditSubmission, idempotencyKey: string) => {
    setMutationError(null);
    await updateEvent({
      variables: {
        input: {
          ...submission,
          showAndSellId: event.showAndSellId,
          expectedVersion: event.version,
          idempotencyKey,
        },
      },
    });
  };

  const handleCancelSubmit = async (event: EventRow, reason: string, idempotencyKey: string) => {
    setMutationError(null);
    await cancelEvent({
      variables: {
        input: {
          showAndSellId: event.showAndSellId,
          reason,
          expectedVersion: event.version,
          idempotencyKey,
        },
      },
    });
  };

  return (
    <Stack spacing={2}>
      {mutationError !== null && (
        <Alert severity="error" onClose={() => setMutationError(null)}>
          {mutationError}
        </Alert>
      )}
      <ShowAndSellHeader onCreate={() => setCreateOpen(true)} />
      <ShowAndSellEventsList
        loading={loading}
        error={error}
        events={queriedEvents(data)}
        unitTimezone={unitTimezone}
        onOpen={handleOpen}
        onEdit={(event) => setEditTarget(event)}
        onCancel={(event) => setCancelTarget(event)}
      />
      <ShowAndSellDialogs
        createOpen={createOpen}
        editTarget={editTarget}
        cancelTarget={cancelTarget}
        creating={creating}
        updating={updating}
        cancelling={cancelling}
        defaultSplitMethod={defaultSplitMethod}
        unitTimezone={unitTimezone}
        onCloseCreate={() => setCreateOpen(false)}
        onCloseEdit={() => setEditTarget(null)}
        onCloseCancel={() => setCancelTarget(null)}
        onSubmitCreate={handleCreateSubmit}
        onSubmitEdit={handleEditSubmit}
        onSubmitCancel={handleCancelSubmit}
      />
    </Stack>
  );
};
