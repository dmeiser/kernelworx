/**
 * EventWorkSection - the unit admin's work confirmation for one Show & Sell
 * event (Show & Sell, slice 3C).
 *
 * Renders one confirmation row per ACTIVE scout signup: the scout's name
 * (falling back to the profile id), the signup's slot (its stored label, else
 * its formatted time window in the unit's timezone — never the raw slot id)
 * and whole-minute duration ("N min max"), the minutes already confirmed for
 * that signup, and an editable minutes input seeded with the current
 * confirmation. Saving validates every draft as a whole number within
 * 0..the slot duration - 0 removes the scout's confirmation, 1..duration
 * confirms it - and submits CONFIRM_SHOW_AND_SELL_WORK with one work entry
 * per active signup, guarded by expectedVersion and a fresh
 * createIdempotencyKey().
 *
 * Status gates: a SCHEDULED event shows an info alert and disables the
 * inputs (work confirmation opens once the Show & Sell starts); FINALIZED
 * and CANCELLED events disable the inputs too. An event with no active
 * signups renders the empty state. Validation and mutation errors surface
 * in one dismissible error alert.
 */

import React, { useState } from 'react';
import { useMutation } from '@apollo/client/react';
import { Alert, Button, Stack, TextField, Typography } from '@mui/material';

import { CONFIRM_SHOW_AND_SELL_WORK } from '../../lib/showAndSellGraphql';
import { createIdempotencyKey } from '../../lib/idempotency';
import { formatWindowInTimezone } from '../../lib/zoneTime';
import type {
  GqlConfirmWorkEntryInput,
  GqlShowAndSellFieldsFragment,
  GqlShowAndSellSignupFieldsFragment,
  GqlShowAndSellStatus,
} from '../../types';

/** One Show & Sell event, as fetched by SHOW_AND_SELL_SCHEDULE. */
type EventRow = GqlShowAndSellFieldsFragment;
/** One time slot within the event. */
type SlotRow = EventRow['slots'][number];
/** One scout signup for the event. */
type SignupRow = GqlShowAndSellSignupFieldsFragment;
/** One scout's work entry submitted with the confirmation. */
type WorkEntry = GqlConfirmWorkEntryInput;

/** True when the event's effective status still allows work confirmation. */
const isConfirmable = (status: GqlShowAndSellStatus): boolean =>
  status === 'ACTIVE' || status === 'ENDED' || status === 'REOPENED';

/** The slot a signup belongs to; undefined when the event no longer carries it. */
const slotForSignup = (signup: SignupRow, slots: SlotRow[]): SlotRow | undefined =>
  slots.find((slot) => slot.slotId === signup.slotId);

/** A slot's duration in whole minutes. */
const slotDurationMinutes = (slot: SlotRow): number =>
  Math.round((Date.parse(slot.endAt) - Date.parse(slot.startAt)) / 60000);

/**
 * The signup's slot display label: a non-blank stored label, else the slot's
 * formatted time window in the unit's timezone, else (only when the event no
 * longer carries the slot at all) the slot id. A null/blank label NEVER falls
 * through to the raw 36-char slotId UUID — the window is the readable identity.
 */
const slotDisplayLabel = (slot: SlotRow | undefined, signup: SignupRow, unitTimezone: string): string => {
  if (slot === undefined) {
    return signup.slotId;
  }
  const label = slot.label?.trim();
  if (label) {
    return label;
  }
  return formatWindowInTimezone(slot.startAt, slot.endAt, unitTimezone);
};

/** The signup's slot max minutes; 0 when the event no longer carries the slot. */
const maxMinutesFor = (slot: SlotRow | undefined): number =>
  slot === undefined ? 0 : slotDurationMinutes(slot);

/** The scout's display name, falling back to the profile id. */
const scoutName = (signup: SignupRow): string => signup.sellerName ?? signup.profileId;

/** The stable per-signup key for draft overrides. */
const workKey = (signup: SignupRow): string => `${signup.slotId}/${signup.profileId}`;

/** One active signup paired with its slot facts and current draft. */
interface WorkRow {
  signup: SignupRow;
  name: string;
  slotLabel: string;
  duration: number;
  draft: string;
}

/** The active signup rows paired with their slots and draft values. */
const buildWorkRows = (
  event: EventRow,
  signups: SignupRow[],
  overrides: Record<string, string>,
  unitTimezone: string,
): WorkRow[] =>
  signups
    .filter((signup) => signup.status === 'ACTIVE')
    .map((signup) => {
      const slot = slotForSignup(signup, event.slots);
      return {
        signup,
        name: scoutName(signup),
        slotLabel: slotDisplayLabel(slot, signup, unitTimezone),
        duration: maxMinutesFor(slot),
        draft: overrides[workKey(signup)] ?? String(signup.actualMinutes),
      };
    });

/** True when the minutes fit the slot: 0 un-confirms, 1..duration confirms. */
const isWithinSlotRange = (minutes: number, duration: number): boolean =>
  minutes >= 0 && minutes <= duration;

/** Parses a draft into whole minutes; null when it is not an integer. */
const parseWholeMinutes = (raw: string): number | null => {
  const trimmed = raw.trim();
  return /^-?\d+$/.test(trimmed) ? Number(trimmed) : null;
};

/** The validated work entries, or the first rejection reason. */
type WorkValidation = { ok: true; work: WorkEntry[] } | { ok: false; error: string };

/** Maximum work confirmation entries submitted in a single mutation. */
const MAX_WORK_BATCH = 98;

/** Selects all entries when within batch limit, otherwise only changed entries. */
const selectWorkBatch = (rows: WorkRow[], work: WorkEntry[]): WorkValidation => {
  if (work.length <= MAX_WORK_BATCH) {
    return { ok: true, work };
  }
  const changed = work.filter((entry, index) => entry.actualMinutes !== rows[index].signup.actualMinutes);
  if (changed.length === 0) {
    return { ok: false, error: 'Change at least one scout confirmation before saving.' };
  }
  if (changed.length > MAX_WORK_BATCH) {
    return { ok: false, error: `Confirm at most ${MAX_WORK_BATCH} scout signups at a time.` };
  }
  return { ok: true, work: changed };
};

/** Validates every draft: whole minutes within 0..the slot's max minutes, capped at MAX_WORK_BATCH. */
const validateWorkRows = (rows: WorkRow[]): WorkValidation => {
  const work: WorkEntry[] = [];
  for (const row of rows) {
    const minutes = parseWholeMinutes(row.draft);
    if (minutes === null) {
      return { ok: false, error: `Minutes for ${row.name} must be a whole number.` };
    }
    if (!isWithinSlotRange(minutes, row.duration)) {
      return { ok: false, error: `Minutes for ${row.name} must be between 0 and ${row.duration}.` };
    }
    work.push({ profileId: row.signup.profileId, slotId: row.signup.slotId, actualMinutes: minutes });
  }
  return selectWorkBatch(rows, work);
};

/** The sum of the current drafts, counting unparseable drafts as zero. */
const totalDraftMinutes = (rows: WorkRow[]): number =>
  rows.reduce((total, row) => total + (parseWholeMinutes(row.draft) ?? 0), 0);

interface StatusNoticeProps {
  status: GqlShowAndSellStatus;
}

/** The scheduled-state info notice; nothing renders for any other status. */
const StatusNotice: React.FC<StatusNoticeProps> = ({ status }) =>
  status === 'SCHEDULED' ? (
    <Alert severity="info">Work confirmation opens once the Show & Sell starts.</Alert>
  ) : null;

interface DismissibleErrorProps {
  message: string | null;
  onDismiss: () => void;
}

/** The dismissible error alert shared by validation and mutation failures. */
const DismissibleError: React.FC<DismissibleErrorProps> = ({ message, onDismiss }) =>
  message === null ? null : (
    <Alert severity="error" onClose={onDismiss}>
      {message}
    </Alert>
  );

interface WorkRowCardProps {
  row: WorkRow;
  disabled: boolean;
  onDraftChange: (key: string, value: string) => void;
}

/** One signup's confirmation row: name, slot facts, and its minutes input. */
const WorkRowCard: React.FC<WorkRowCardProps> = ({ row, disabled, onDraftChange }) => (
  <Stack spacing={1} sx={{ py: 1, borderBottom: 1, borderColor: 'divider' }}>
    <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
      {row.name}
    </Typography>
    <Typography variant="body2" color="text.secondary">
      {`${row.slotLabel} · ${row.duration} min max · Confirmed: ${row.signup.actualMinutes} min`}
    </Typography>
    <TextField
      label={`Minutes for ${row.name} (${row.slotLabel})`}
      value={row.draft}
      onChange={(event) => onDraftChange(workKey(row.signup), event.target.value)}
      disabled={disabled}
      inputProps={{ inputMode: 'numeric' }}
    />
  </Stack>
);

interface WorkBodyProps {
  rows: WorkRow[];
  disabled: boolean;
  onDraftChange: (key: string, value: string) => void;
  onSubmit: () => void;
}

/** The empty state or the confirmation rows, the running total, and the save button. */
const WorkBody: React.FC<WorkBodyProps> = ({ rows, disabled, onDraftChange, onSubmit }) => {
  if (rows.length === 0) {
    return (
      <Typography variant="body2" color="text.secondary">
        No active scout signups to confirm.
      </Typography>
    );
  }
  return (
    <Stack spacing={2}>
      {rows.map((row) => (
        <WorkRowCard key={workKey(row.signup)} row={row} disabled={disabled} onDraftChange={onDraftChange} />
      ))}
      <Typography variant="subtitle2">
        {`Total Confirmed Minutes: ${totalDraftMinutes(rows)}`}
      </Typography>
      <Button variant="contained" onClick={onSubmit} disabled={disabled}>
        Save Work Confirmation
      </Button>
    </Stack>
  );
};

export interface EventWorkSectionProps {
  event: EventRow;
  unitTimezone: string;
  signups: SignupRow[];
  onChanged: () => Promise<unknown> | void;
}

/** The work confirmation section for one Show & Sell event. */
export const EventWorkSection: React.FC<EventWorkSectionProps> = ({ event, unitTimezone, signups, onChanged }) => {
  const [draftOverrides, setDraftOverrides] = useState<Record<string, string>>({});
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [confirmWork, { loading }] = useMutation(CONFIRM_SHOW_AND_SELL_WORK, {
    onError: (caught: Error) => {
      setError(caught.message);
    },
  });

  const rows = buildWorkRows(event, signups, draftOverrides, unitTimezone);

  const handleDraftChange = (key: string, value: string) => {
    setDraftOverrides((prev) => ({ ...prev, [key]: value }));
  };

  const handleSubmit = async (): Promise<void> => {
    const validated = validateWorkRows(rows);
    if (!validated.ok) {
      setError(validated.error);
      return;
    }
    setError(null);
    try {
      await confirmWork({
        variables: {
          input: {
            showAndSellId: event.showAndSellId,
            work: validated.work,
            expectedVersion: event.version,
            idempotencyKey: createIdempotencyKey(),
          },
        },
      });
    } catch {
      // onError already surfaced the message; keep the rejection from escaping.
      return;
    }
    setRefreshing(true);
    try {
      await onChanged();
      setDraftOverrides({});
    } catch {
      // Preserve draft overrides if the parent refresh fails.
    } finally {
      setRefreshing(false);
    }
  };

  return (
    <Stack spacing={2}>
      <DismissibleError message={error} onDismiss={() => setError(null)} />
      <StatusNotice status={event.effectiveStatus} />
      <WorkBody
        rows={rows}
        disabled={!isConfirmable(event.effectiveStatus) || loading || refreshing}
        onDraftChange={handleDraftChange}
        onSubmit={() => { void handleSubmit(); }}
      />
    </Stack>
  );
};
