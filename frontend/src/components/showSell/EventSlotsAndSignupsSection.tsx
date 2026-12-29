/**
 * EventSlotsAndSignupsSection - the slots and scout signups for one Show &
 * Sell event (Show & Sell, slice 3C).
 *
 * Lists each slot in `event.slots`: its readable identity — the start–end
 * window formatted in the unit's timezone by the shared `zoneTime` helper
 * (a same-day window collapses its date; a legacy multi-day window keeps
 * both endpoints' dates) — a `${activeCount} / ${capacity}` chip, and the
 * slot's ACTIVE signups (`sellerName ?? profileId`, a "Confirmed: N min"
 * chip when `actualMinutes > 0`, and a "Cancel Signup" button while the
 * event is not FINALIZED/CANCELLED, invoking CANCEL_SHOW_AND_SELL_SIGNUP
 * with `expectedVersion: signup.version`).
 *
 * While the event is not FINALIZED/CANCELLED the header offers "Add Slot"
 * and every slot offers "Edit Slot" (both UPSERT_SHOW_AND_SELL_SLOT, the
 * edit carrying `slotId` + `expectedSlotVersion: slot.version`), "Delete
 * Slot" (disabled while `activeCount > 0`; DELETE_SHOW_AND_SELL_SLOT), and
 * "Sign Up Scout" (disabled when the slot is full or the roster is empty;
 * the dialog picks a roster scout and invokes
 * SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT).  Per SHOW_AND_SELL_REBUILD_PLAN
 * §4.3, slots and signups are operational edits locked only on FINALIZED
 * or CANCELLED — an ACTIVE (or ENDED/REOPENED) event keeps the full slot
 * surface. Every mutation carries a fresh createIdempotencyKey() and the
 * event's `expectedVersion` so a retried request replays the original
 * write and stale writers are refused; successful writes call
 * `onChanged()` and validation or mutation errors surface in a dismissible
 * `<Alert severity="error">`.
 *
 * The slot dialogs ask only for start, end, and capacity — there is
 * deliberately no Label field: the single-day product model gives every
 * slot its readable identity from its window, and a stored legacy label
 * (if any) rides through an edit untouched so it is never silently
 * erased. Start/end are time-only inputs on the event's date, converted
 * to ISO UTC instants in the UNIT's timezone by `zoneTime` (never the
 * browser's); a slot whose stored window falls off the event date, or whose
 * stored instant sits on the second occurrence of an ambiguous DST fall-back
 * (which `instantFromWallClock` resolves to the first), keeps full
 * datetime-local inputs and its stored instants so editing it cannot move it
 * onto the event date or an hour.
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
  UPSERT_SHOW_AND_SELL_SLOT,
  DELETE_SHOW_AND_SELL_SLOT,
  SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT,
  CANCEL_SHOW_AND_SELL_SIGNUP,
} from '../../lib/showAndSellGraphql';
import { createIdempotencyKey } from '../../lib/idempotency';
import {
  formatDateInTimezone,
  formatWindowInTimezone,
  instantFromWallClock,
  wallClockInTimezone,
} from '../../lib/zoneTime';
import type {
  GqlShowAndSellFieldsFragment,
  GqlShowAndSellSignupFieldsFragment,
  GqlUpsertShowAndSellSlotInput,
  GqlUpsertShowAndSellSlotMutation,
  GqlDeleteShowAndSellSlotMutation,
  GqlSignupScoutForShowAndSellSlotMutation,
  GqlCancelShowAndSellSignupMutation,
} from '../../types';

type SlotRow = GqlShowAndSellFieldsFragment['slots'][number];
type SignupRow = GqlShowAndSellSignupFieldsFragment;

/** One scout the unit admin may sign up for a slot. */
export interface RosterScout {
  profileId: string;
  campaignId: string;
  sellerName?: string | null;
}

export interface EventSlotsAndSignupsSectionProps {
  event: GqlShowAndSellFieldsFragment;
  unitTimezone: string;
  signups: SignupRow[];
  roster: RosterScout[];
  onChanged: () => void;
}

/**
 * True when the event's effective status no longer accepts operational edits.
 *
 * SHOW_AND_SELL_REBUILD_PLAN §4.3 locks slots/signups only on FINALIZED or
 * CANCELLED — SCHEDULED, ACTIVE, ENDED, and REOPENED all stay editable.
 */
const isEventLocked = (event: GqlShowAndSellFieldsFragment): boolean =>
  event.effectiveStatus === 'FINALIZED' || event.effectiveStatus === 'CANCELLED';

/** The name shown for a signup: the seller name when known, else the profile id. */
const signupDisplayName = (signup: SignupRow): string => signup.sellerName ?? signup.profileId;

/** Extracts an error message string from an unknown thrown value. */
const caughtMessage = (caught: unknown, fallback: string): string =>
  caught instanceof Error ? caught.message : fallback;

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

/** The ACTIVE signups held for one slot. */
const activeSignupsFor = (signups: SignupRow[], slotId: string): SignupRow[] =>
  signups.filter((signup) => signup.slotId === slotId && signup.status === 'ACTIVE');

/** Roster scouts not already actively signed up for the given slot. */
const availableRosterFor = (
  roster: RosterScout[],
  signups: SignupRow[],
  slotId: string,
): RosterScout[] => {
  const taken = new Set(activeSignupsFor(signups, slotId).map((signup) => signup.profileId));
  return roster.filter((scout) => !taken.has(scout.profileId));
};

/** Parses the capacity input: a whole number from 1 to 100, else null. */
const parseCapacity = (raw: string): number | null => {
  const trimmed = raw.trim();
  if (!/^\d+$/.test(trimmed)) {
    return null;
  }
  const value = Number(trimmed);
  if (value < 1 || value > 100) {
    return null;
  }
  return value;
};

/**
 * The fields a slot dialog submits; the parent adds ids, versions, and the key.
 *
 * ``label`` is never collected from the UI: the dialog carries a stored
 * label through untouched when editing (the backend overwrites the stored
 * value with whatever the mutation sends), and new slots submit ``null``.
 */
interface SlotSubmission {
  label: string | null;
  startAt: string;
  endAt: string;
  capacity: number;
}

/** The validated slot window + capacity, or the rejection reason. */
type SlotValidation = { ok: true; submission: Omit<SlotSubmission, 'label'> } | { ok: false; error: string };

/** True when the slot window falls outside [eventStartAt, eventEndAt]. */
const isOutsideEventWindow = (
  startAt: string,
  endAt: string,
  eventStartAt: string,
  eventEndAt: string,
): boolean =>
  Date.parse(startAt) < Date.parse(eventStartAt) || Date.parse(endAt) > Date.parse(eventEndAt);

/**
 * The slot dialog's two input modes: ``time-only`` inputs on the event's
 * date (the single-day product model) or full ``datetime-local`` inputs for
 * a legacy slot whose stored window falls off the event's date.
 */
type SlotDialogMode = 'time-only' | 'legacy';

/**
 * True when one stored instant can be re-expressed as a time-only input on
 * the event's date WITHOUT changing: its wall clock falls on ``eventDate``
 * AND re-deriving through ``instantFromWallClock`` yields the identical
 * instant. An ambiguous DST fall-back instant stored on its second
 * (standard-time) occurrence fails this round-trip — the wall time resolves
 * to the first (DST) occurrence — so the dialog must not offer it as a
 * time-only input that would silently move the slot.
 */
const slotInstantRoundTrips = (iso: string, eventDate: string, unitTimezone: string): boolean => {
  const wall = wallClockInTimezone(iso, unitTimezone);
  const resolved = instantFromWallClock(eventDate, wall.time, unitTimezone);
  return wall.date === eventDate && resolved !== null && new Date(resolved).getTime() === new Date(iso).getTime();
};

/** True when the slot's stored window needs full datetime-local inputs. */
const slotNeedsLegacyInputs = (slot: SlotRow, eventDate: string, unitTimezone: string): boolean =>
  !slotInstantRoundTrips(slot.startAt, eventDate, unitTimezone) ||
  !slotInstantRoundTrips(slot.endAt, eventDate, unitTimezone);

/** Resolves one dialog start/end input to its ISO UTC instant in the unit's zone. */
const resolveDialogInstant = (
  raw: string,
  mode: SlotDialogMode,
  eventDate: string,
  unitTimezone: string,
): string | null => {
  if (mode === 'legacy') {
    const separator = raw.indexOf('T');
    if (separator < 0) {
      return null;
    }
    return instantFromWallClock(raw.slice(0, separator), raw.slice(separator + 1), unitTimezone);
  }
  return instantFromWallClock(eventDate, raw, unitTimezone);
};

/**
 * The instant a dialog start/end input submits. An existing slot's stored
 * instant is kept VERBATIM while its input is untouched, so a capacity-only
 * edit can never move an ambiguous DST fall-back slot to the other
 * occurrence; a changed (or new) input resolves through the unit's zone.
 */
const resolveSubmissionInstant = (
  preserved: string | null,
  raw: string,
  prefill: string,
  mode: SlotDialogMode,
  eventDate: string,
  unitTimezone: string,
): string | null => {
  if (preserved !== null && raw === prefill) {
    return preserved;
  }
  return resolveDialogInstant(raw, mode, eventDate, unitTimezone);
};

/**
 * The instants an existing slot preserves across an edit: a null (new) slot has
 * none. Split out so the dialog's submit handler stays within the complexity
 * budget — `slot?.startAt ?? null` and its end twin each add a branch the
 * handler does not need to own.
 */
const preservedSlotInstants = (slot: SlotRow | null): { startAt: string | null; endAt: string | null } =>
  slot === null ? { startAt: null, endAt: null } : { startAt: slot.startAt, endAt: slot.endAt };

/** Validates that start and end resolve, start < end, and the window stays inside the event. */
const validateSlotWindow = (
  startAt: string | null,
  endAt: string | null,
  eventStartAt: string,
  eventEndAt: string,
): { ok: true; startAt: string; endAt: string } | { ok: false; error: string } => {
  if (startAt === null) {
    return { ok: false, error: 'Enter a valid start time.' };
  }
  if (endAt === null) {
    return { ok: false, error: 'Enter a valid end time.' };
  }
  if (new Date(startAt).getTime() >= new Date(endAt).getTime()) {
    return { ok: false, error: 'The start time must be before the end time.' };
  }
  if (isOutsideEventWindow(startAt, endAt, eventStartAt, eventEndAt)) {
    return { ok: false, error: 'The slot window must be within the Show & Sell start and end times.' };
  }
  return { ok: true, startAt, endAt };
};

/** Validates the slot form: a valid resolved window inside the event and a capacity from 1 to 100. */
const validateSlotForm = (
  startAt: string | null,
  endAt: string | null,
  capacityRaw: string,
  eventStartAt: string,
  eventEndAt: string,
): SlotValidation => {
  const window = validateSlotWindow(startAt, endAt, eventStartAt, eventEndAt);
  if (!window.ok) {
    return { ok: false, error: window.error };
  }
  const capacity = parseCapacity(capacityRaw);
  if (capacity === null) {
    return { ok: false, error: 'Capacity must be a whole number from 1 to 100.' };
  }
  return { ok: true, submission: { startAt: window.startAt, endAt: window.endAt, capacity } };
};

/** The scout the selection names, or null when no roster entry matches. */
const findRosterScout = (roster: RosterScout[], profileId: string): RosterScout | null =>
  roster.find((scout) => scout.profileId === profileId) ?? null;

/**
 * The slot dialog's prefilled inputs: blanks when creating, the slot's values
 * when editing. Time-only mode prefills ``HH:MM``; the legacy mode keeps full
 * ``YYYY-MM-DDTHH:MM`` datetime-local values so editing an off-event-date
 * slot never silently moves it onto the event date.
 */
const slotDialogInitials = (
  slot: SlotRow | null,
  legacyMode: boolean,
  unitTimezone: string,
): { startRaw: string; endRaw: string; capacityRaw: string } => {
  if (slot === null) {
    return { startRaw: '', endRaw: '', capacityRaw: '' };
  }
  const startWall = wallClockInTimezone(slot.startAt, unitTimezone);
  const endWall = wallClockInTimezone(slot.endAt, unitTimezone);
  return {
    startRaw: legacyMode ? `${startWall.date}T${startWall.time}` : startWall.time,
    endRaw: legacyMode ? `${endWall.date}T${endWall.time}` : endWall.time,
    capacityRaw: String(slot.capacity),
  };
};

/** The dialog's resolved mode, event date, and prefilled inputs. */
const slotDialogSetup = (
  slot: SlotRow | null,
  eventStartAt: string,
  unitTimezone: string,
): { mode: SlotDialogMode; eventDate: string; initials: { startRaw: string; endRaw: string; capacityRaw: string } } => {
  const eventDate = wallClockInTimezone(eventStartAt, unitTimezone).date;
  const legacyMode = slot !== null && slotNeedsLegacyInputs(slot, eventDate, unitTimezone);
  return { mode: legacyMode ? 'legacy' : 'time-only', eventDate, initials: slotDialogInitials(slot, legacyMode, unitTimezone) };
};

/** The submission a slot dialog saves: the validated window plus the carried label. */
const slotSubmissionFor = (
  slot: SlotRow | null,
  validated: { startAt: string; endAt: string; capacity: number },
): SlotSubmission => ({ ...validated, label: slot?.label ?? null });

/** The idempotency fingerprint for a slot dialog submission. */
const slotFingerprintFor = (slot: SlotRow | null, submission: SlotSubmission): Record<string, unknown> => ({
  slotId: slot?.slotId ?? null,
  startAt: submission.startAt,
  endAt: submission.endAt,
  capacity: submission.capacity,
});

interface SlotDialogProps {
  title: string;
  slot: SlotRow | null;
  eventStartAt: string;
  eventEndAt: string;
  unitTimezone: string;
  isLoading: boolean;
  onClose: () => void;
  onSubmit: (slot: SlotRow | null, submission: SlotSubmission, idempotencyKey: string) => Promise<void>;
}

/**
 * The slot dialog: start/end inputs, capacity, and the inherited event date.
 *
 * There is deliberately no Label field: the slot's readable identity is its
 * start–end window (the card renders it), so a name would be redundant work.
 * Start/end are time-only inputs on the event's date, converted to ISO UTC
 * instants in the unit's timezone; a slot whose stored window falls off the
 * event date, or whose stored instant sits on the second occurrence of an
 * ambiguous DST fall-back, keeps full datetime-local inputs and its stored
 * instants so editing it cannot silently move it.
 */
const SlotDialog: React.FC<SlotDialogProps> = ({
  title,
  slot,
  eventStartAt,
  eventEndAt,
  unitTimezone,
  isLoading,
  onClose,
  onSubmit,
}) => {
  const { mode, eventDate, initials } = slotDialogSetup(slot, eventStartAt, unitTimezone);
  const [startRaw, setStartRaw] = useState(initials.startRaw);
  const [endRaw, setEndRaw] = useState(initials.endRaw);
  const [capacityRaw, setCapacityRaw] = useState(initials.capacityRaw);
  const [formError, setFormError] = useState<string | null>(null);
  const idempotencyRef = useRef<{ fingerprint: string; key: string } | null>(null);

  const handleClose = (): void => {
    if (!isLoading) {
      onClose();
    }
  };

  const handleSubmit = async (): Promise<void> => {
    // An untouched time input on an existing slot keeps its stored instant
    // verbatim, so a capacity-only edit can never move an ambiguous DST
    // fall-back slot to the other occurrence.
    const preserved = preservedSlotInstants(slot);
    const startAt = resolveSubmissionInstant(preserved.startAt, startRaw, initials.startRaw, mode, eventDate, unitTimezone);
    const endAt = resolveSubmissionInstant(preserved.endAt, endRaw, initials.endRaw, mode, eventDate, unitTimezone);
    const validated = validateSlotForm(startAt, endAt, capacityRaw, eventStartAt, eventEndAt);
    if (!validated.ok) {
      setFormError(validated.error);
      return;
    }
    setFormError(null);
    // The stored label rides through untouched on edit; new slots carry none.
    const submission = slotSubmissionFor(slot, validated.submission);
    const idempotencyKey = resolveDialogKey(idempotencyRef, slotFingerprintFor(slot, submission));
    try {
      await onSubmit(slot, submission, idempotencyKey);
      onClose();
    } catch (caught) {
      setFormError(caughtMessage(caught, 'Failed to save slot.'));
    }
  };

  const inputType = mode === 'legacy' ? 'datetime-local' : 'time';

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
          <TextField
            label="Start"
            type={inputType}
            value={startRaw}
            onChange={(event) => setStartRaw(event.target.value)}
            disabled={isLoading}
            required
            InputLabelProps={{ shrink: true }}
          />
          <TextField
            label="End"
            type={inputType}
            value={endRaw}
            onChange={(event) => setEndRaw(event.target.value)}
            disabled={isLoading}
            required
            InputLabelProps={{ shrink: true }}
          />
          <TextField
            label="Capacity"
            type="number"
            value={capacityRaw}
            onChange={(event) => setCapacityRaw(event.target.value)}
            disabled={isLoading}
            required
          />
          <Typography variant="body2" color="text.secondary">
            {mode === 'legacy'
              ? 'This slot keeps full date-and-time inputs: its stored window does not fall on the event date.'
              : `Slots run on ${formatDateInTimezone(eventStartAt, unitTimezone)} in ${unitTimezone}.`}
          </Typography>
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={handleClose} disabled={isLoading}>
          Cancel
        </Button>
        <Button onClick={() => { void handleSubmit(); }} variant="contained" disabled={isLoading}>
          Save Slot
        </Button>
      </DialogActions>
    </Dialog>
  );
};

interface SignupDialogProps {
  slot: SlotRow;
  roster: RosterScout[];
  isLoading: boolean;
  onClose: () => void;
  onSubmit: (slot: SlotRow, scout: RosterScout, idempotencyKey: string) => Promise<void>;
}

/** The signup dialog: pick one of the unit's available roster scouts for the slot. */
const SignupDialog: React.FC<SignupDialogProps> = ({ slot, roster, isLoading, onClose, onSubmit }) => {
  const [selectedProfileId, setSelectedProfileId] = useState('');
  const [formError, setFormError] = useState<string | null>(null);
  const idempotencyRef = useRef<{ fingerprint: string; key: string } | null>(null);

  const handleClose = (): void => {
    if (!isLoading) {
      onClose();
    }
  };

  const handleSubmit = async (): Promise<void> => {
    const scout = findRosterScout(roster, selectedProfileId);
    if (scout === null) {
      setFormError('Choose a scout to sign up.');
      return;
    }
    setFormError(null);
    const idempotencyKey = resolveDialogKey(idempotencyRef, {
      slotId: slot.slotId,
      profileId: scout.profileId,
      campaignId: scout.campaignId,
    });
    try {
      await onSubmit(slot, scout, idempotencyKey);
      onClose();
    } catch (caught) {
      setFormError(caught instanceof Error ? caught.message : 'Failed to sign up scout.');
    }
  };

  return (
    <Dialog open onClose={handleClose} fullWidth>
      <DialogTitle>Sign Up Scout</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {formError === null ? null : (
            <Alert severity="error" onClose={() => setFormError(null)}>
              {formError}
            </Alert>
          )}
          <TextField
            select
            label="Scout"
            value={selectedProfileId}
            onChange={(event) => setSelectedProfileId(event.target.value)}
            disabled={isLoading}
          >
            {roster.map((scout) => (
              <MenuItem key={scout.profileId} value={scout.profileId}>
                {scout.sellerName ?? scout.profileId}
              </MenuItem>
            ))}
          </TextField>
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={handleClose} disabled={isLoading}>
          Cancel
        </Button>
        <Button onClick={() => { void handleSubmit(); }} variant="contained" disabled={isLoading}>
          Sign Up
        </Button>
      </DialogActions>
    </Dialog>
  );
};

interface SlotActionsProps {
  slot: SlotRow;
  editable: boolean;
  canSignup: boolean;
  onEdit: (slot: SlotRow) => void;
  onDelete: (slot: SlotRow) => void;
  onSignup: (slot: SlotRow) => void;
}

/** The per-slot actions, offered unless the event is FINALIZED/CANCELLED (§4.3). */
const SlotActions: React.FC<SlotActionsProps> = ({ slot, editable, canSignup, onEdit, onDelete, onSignup }) => (
  <>
    {editable && (
      <Button size="small" onClick={() => onEdit(slot)}>
        Edit Slot
      </Button>
    )}
    {editable && (
      <Button size="small" onClick={() => onDelete(slot)} disabled={slot.activeCount > 0}>
        Delete Slot
      </Button>
    )}
    {editable && (
      <Button size="small" onClick={() => onSignup(slot)} disabled={!canSignup}>
        Sign Up Scout
      </Button>
    )}
  </>
);

interface SlotSignupsProps {
  signups: SignupRow[];
  canCancel: boolean;
  onCancelSignup: (signup: SignupRow) => void;
}

/** The ACTIVE signups for one slot, with a cancel action while the event is editable. */
const SlotSignups: React.FC<SlotSignupsProps> = ({ signups, canCancel, onCancelSignup }) => (
  <Stack spacing={0.5}>
    {signups.length === 0 && (
      <Typography variant="body2" color="text.secondary">
        No signups yet.
      </Typography>
    )}
    {signups.map((signup) => (
      <Stack key={signup.profileId} direction="row" spacing={1} alignItems="center">
        <Typography variant="body2">{signupDisplayName(signup)}</Typography>
        {signup.actualMinutes > 0 && (
          <Chip label={`Confirmed: ${signup.actualMinutes} min`} size="small" variant="outlined" />
        )}
        {canCancel && (
          <Button size="small" onClick={() => onCancelSignup(signup)}>
            Cancel Signup
          </Button>
        )}
      </Stack>
    ))}
  </Stack>
);

interface SlotCardProps {
  slot: SlotRow;
  slotSignups: SignupRow[];
  unitTimezone: string;
  canCancel: boolean;
  editable: boolean;
  canSignup: boolean;
  onCancelSignup: (signup: SignupRow) => void;
  onEdit: (slot: SlotRow) => void;
  onDelete: (slot: SlotRow) => void;
  onSignup: (slot: SlotRow) => void;
}

/** One slot card: the time-derived window identity, capacity chip, its ACTIVE signups, and the actions. */
const SlotCard: React.FC<SlotCardProps> = ({
  slot,
  slotSignups,
  unitTimezone,
  canCancel,
  editable,
  canSignup,
  onCancelSignup,
  onEdit,
  onDelete,
  onSignup,
}) => (
  <Stack spacing={1} sx={{ py: 1, borderBottom: 1, borderColor: 'divider' }}>
    <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
      <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
        {formatWindowInTimezone(slot.startAt, slot.endAt, unitTimezone)}
      </Typography>
      <Chip label={`${slot.activeCount} / ${slot.capacity}`} size="small" variant="outlined" />
    </Stack>
    <SlotSignups signups={slotSignups} canCancel={canCancel} onCancelSignup={onCancelSignup} />
    <Stack direction="row" spacing={1} sx={{ flexWrap: 'wrap', alignItems: 'center' }}>
      <SlotActions slot={slot} editable={editable} canSignup={canSignup} onEdit={onEdit} onDelete={onDelete} onSignup={onSignup} />
    </Stack>
  </Stack>
);

interface SlotListProps {
  slots: SlotRow[];
  signups: SignupRow[];
  roster: RosterScout[];
  unitTimezone: string;
  canCancel: boolean;
  editable: boolean;
  onCancelSignup: (signup: SignupRow) => void;
  onEdit: (slot: SlotRow) => void;
  onDelete: (slot: SlotRow) => void;
  onSignup: (slot: SlotRow) => void;
}

/** The slot cards, or the empty state when the event has no slots yet. */
const SlotList: React.FC<SlotListProps> = ({
  slots,
  signups,
  roster,
  unitTimezone,
  canCancel,
  editable,
  onCancelSignup,
  onEdit,
  onDelete,
  onSignup,
}) => {
  if (slots.length === 0) {
    return (
      <Typography variant="body2" color="text.secondary">
        No slots configured yet.
      </Typography>
    );
  }
  return (
    <Stack spacing={0}>
      {slots.map((slot) => (
        <SlotCard
          key={slot.slotId}
          slot={slot}
          slotSignups={activeSignupsFor(signups, slot.slotId)}
          unitTimezone={unitTimezone}
          canCancel={canCancel}
          editable={editable}
          canSignup={
            availableRosterFor(roster, signups, slot.slotId).length > 0 &&
            slot.activeCount < slot.capacity
          }
          onCancelSignup={onCancelSignup}
          onEdit={onEdit}
          onDelete={onDelete}
          onSignup={onSignup}
        />
      ))}
    </Stack>
  );
};

interface SlotDialogsProps {
  addOpen: boolean;
  editSlot: SlotRow | null;
  signupSlot: SlotRow | null;
  eventStartAt: string;
  eventEndAt: string;
  unitTimezone: string;
  signups: SignupRow[];
  roster: RosterScout[];
  savingSlot: boolean;
  signingUp: boolean;
  onCloseAdd: () => void;
  onCloseEdit: () => void;
  onCloseSignup: () => void;
  onSubmitSlot: (slot: SlotRow | null, submission: SlotSubmission, idempotencyKey: string) => Promise<void>;
  onSubmitSignup: (slot: SlotRow, scout: RosterScout, idempotencyKey: string) => Promise<void>;
}

/** The three dialogs, each rendered only while its trigger is active. */
const SlotDialogs: React.FC<SlotDialogsProps> = ({
  addOpen,
  editSlot,
  signupSlot,
  eventStartAt,
  eventEndAt,
  unitTimezone,
  signups,
  roster,
  savingSlot,
  signingUp,
  onCloseAdd,
  onCloseEdit,
  onCloseSignup,
  onSubmitSlot,
  onSubmitSignup,
}) => (
  <>
    {addOpen && (
      <SlotDialog
        title="Add Slot"
        slot={null}
        eventStartAt={eventStartAt}
        eventEndAt={eventEndAt}
        unitTimezone={unitTimezone}
        isLoading={savingSlot}
        onClose={onCloseAdd}
        onSubmit={onSubmitSlot}
      />
    )}
    {editSlot !== null && (
      <SlotDialog
        title="Edit Slot"
        slot={editSlot}
        eventStartAt={eventStartAt}
        eventEndAt={eventEndAt}
        unitTimezone={unitTimezone}
        isLoading={savingSlot}
        onClose={onCloseEdit}
        onSubmit={onSubmitSlot}
      />
    )}
    {signupSlot !== null && (
      <SignupDialog
        slot={signupSlot}
        roster={availableRosterFor(roster, signups, signupSlot.slotId)}
        isLoading={signingUp}
        onClose={onCloseSignup}
        onSubmit={onSubmitSignup}
      />
    )}
  </>
);

export const EventSlotsAndSignupsSection: React.FC<EventSlotsAndSignupsSectionProps> = ({
  event,
  unitTimezone,
  signups,
  roster,
  onChanged,
}) => {
  const locked = isEventLocked(event);
  const editable = !locked;

  const [addOpen, setAddOpen] = useState(false);
  const [editSlot, setEditSlot] = useState<SlotRow | null>(null);
  const [signupSlot, setSignupSlot] = useState<SlotRow | null>(null);
  const [mutationError, setMutationError] = useState<string | null>(null);

  const handleSectionError = (caught: Error): void => {
    setMutationError(caught.message);
    onChanged();
  };

  const handleDialogError = (): void => {
    onChanged();
  };

  const [upsertSlot, { loading: savingSlot }] = useMutation<GqlUpsertShowAndSellSlotMutation>(
    UPSERT_SHOW_AND_SELL_SLOT,
    { onError: handleDialogError },
  );
  const [deleteSlot] = useMutation<GqlDeleteShowAndSellSlotMutation>(DELETE_SHOW_AND_SELL_SLOT, {
    onError: handleSectionError,
  });
  const [signupScout, { loading: signingUp }] = useMutation<GqlSignupScoutForShowAndSellSlotMutation>(
    SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT,
    { onError: handleDialogError },
  );
  const [cancelSignup] = useMutation<GqlCancelShowAndSellSignupMutation>(CANCEL_SHOW_AND_SELL_SIGNUP, {
    onError: handleSectionError,
  });

  const handleSlotSubmit = async (
    slot: SlotRow | null,
    submission: SlotSubmission,
    idempotencyKey: string,
  ): Promise<void> => {
    const input: GqlUpsertShowAndSellSlotInput =
      slot === null
        ? {
            ...submission,
            showAndSellId: event.showAndSellId,
            expectedEventVersion: event.version,
            idempotencyKey,
          }
        : {
            ...submission,
            showAndSellId: event.showAndSellId,
            slotId: slot.slotId,
            expectedEventVersion: event.version,
            expectedSlotVersion: slot.version,
            idempotencyKey,
          };
    await upsertSlot({ variables: { input } });
    onChanged();
  };

  const handleDeleteSlot = async (slot: SlotRow): Promise<void> => {
    try {
      await deleteSlot({
        variables: {
          input: {
            showAndSellId: event.showAndSellId,
            slotId: slot.slotId,
            expectedVersion: event.version,
            idempotencyKey: createIdempotencyKey(),
          },
        },
      });
      onChanged();
    } catch {
      // onError already surfaced the message; the catch only keeps the
      // rejected mutate promise from escaping the void call site.
    }
  };

  const handleSignupSubmit = async (
    slot: SlotRow,
    scout: RosterScout,
    idempotencyKey: string,
  ): Promise<void> => {
    await signupScout({
      variables: {
        input: {
          showAndSellId: event.showAndSellId,
          slotId: slot.slotId,
          campaignId: scout.campaignId,
          profileId: scout.profileId,
          idempotencyKey,
        },
      },
    });
    onChanged();
  };

  const handleCancelSignup = async (signup: SignupRow): Promise<void> => {
    try {
      await cancelSignup({
        variables: {
          input: {
            showAndSellId: event.showAndSellId,
            slotId: signup.slotId,
            profileId: signup.profileId,
            expectedVersion: signup.version,
            idempotencyKey: createIdempotencyKey(),
          },
        },
      });
      onChanged();
    } catch {
      // onError already surfaced the message; the catch only keeps the
      // rejected mutate promise from escaping the void call site.
    }
  };

  return (
    <Stack spacing={2}>
      {mutationError === null ? null : (
        <Alert severity="error" onClose={() => setMutationError(null)}>
          {mutationError}
        </Alert>
      )}
      <Stack direction="row" spacing={1} alignItems="center" justifyContent="space-between">
        <Typography variant="h6">Show &amp; Sell Slots &amp; Signups</Typography>
        {editable && (
          <Button variant="outlined" onClick={() => setAddOpen(true)}>
            Add Slot
          </Button>
        )}
      </Stack>
      <SlotList
        slots={event.slots}
        signups={signups}
        roster={roster}
        unitTimezone={unitTimezone}
        canCancel={!locked}
        editable={editable}
        onCancelSignup={(signup) => { void handleCancelSignup(signup); }}
        onEdit={(slot) => setEditSlot(slot)}
        onDelete={(slot) => { void handleDeleteSlot(slot); }}
        onSignup={(slot) => setSignupSlot(slot)}
      />
      <SlotDialogs
        addOpen={addOpen}
        editSlot={editSlot}
        signupSlot={signupSlot}
        eventStartAt={event.startAt}
        eventEndAt={event.endAt}
        unitTimezone={unitTimezone}
        signups={signups}
        roster={roster}
        savingSlot={savingSlot}
        signingUp={signingUp}
        onCloseAdd={() => setAddOpen(false)}
        onCloseEdit={() => setEditSlot(null)}
        onCloseSignup={() => setSignupSlot(null)}
        onSubmitSlot={handleSlotSubmit}
        onSubmitSignup={handleSignupSubmit}
      />
    </Stack>
  );
};
