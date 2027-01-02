/**
 * CreateShowAndSellDialog - the ONE canonical Create Show & Sell dialog,
 * shared by the unit campaign page (ShowAndSellsSection) and the
 * /show-sells opportunities hub (ScoutOpportunitiesPage), so the
 * validation, DST-aware window resolution, and idempotency-key fingerprinting
 * exist exactly once.
 *
 * The dialog schedules a Show & Sell into one or more unit campaigns:
 * location name, optional address, ONE event date plus start/end time-of-day
 * inputs (the single-day product model — the date is never entered twice),
 * and a split-method select. Every wall time is converted to an ISO UTC
 * instant in the ACTIVE target's IANA timezone by the shared `zoneTime`
 * helper (validated to open before they close; a wall time that does not
 * exist in the zone — a DST spring-forward gap — is refused), and the
 * browser's own timezone never enters the conversion.
 *
 * When the caller offers more than one target campaign, a "Unit Campaign"
 * select appears at the top of the form; switching targets resets the split
 * method to the new target's default (predictable: the select always shows
 * the new unit's preference until the user overrides it) and every wall time
 * re-resolves against the new target's timezone at submit time. A single
 * target renders the identical UI the unit campaign page has always shown.
 *
 * Idempotency: every mutation attempt fingerprints its full submission
 * (unitId, unitCampaignId, locationName, address, startAt, endAt,
 * splitMethod) and keeps one `createIdempotencyKey()` per fingerprint, so a
 * retried request replays the original write while any edit mints a fresh
 * key. `resolveDialogKey` is exported so the Edit/Cancel dialogs in
 * ShowAndSellsSection share the exact same fingerprint helper.
 *
 * While a mutation is in flight the dialog locks its Escape/backdrop close
 * and disables its buttons; validation and mutation errors surface in a
 * dismissible alert while the dialog stays open. Rendering with `open`
 * false — or with no targets — renders nothing, so reopening the dialog
 * always starts from a clean form.
 */

import React, { useEffect, useRef, useState } from 'react';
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

import { createIdempotencyKey } from '../../lib/idempotency';
import { instantFromWallClock } from '../../lib/zoneTime';
import type { GqlSplitMethod } from '../../types';

/** The split methods a create/edit form can select, with their display labels. */
// eslint-disable-next-line react-refresh/only-export-components -- shared with ShowAndSellsSection's edit dialog
export const SPLIT_METHOD_OPTIONS: Array<{ value: GqlSplitMethod; label: string }> = [
  { value: 'EQUAL', label: 'Equal Split' },
  { value: 'TIME_WORKED', label: 'Split by Actual Time Worked' },
];

/** One unit campaign the caller can schedule a Show & Sell into. */
export interface CreateShowAndSellTarget {
  unitId: string;
  unitCampaignId: string;
  /** Display label shown in the Unit Campaign selector when multiple targets exist (e.g. "Pack 1234 · Fall 2026"). */
  label: string;
  unitTimezone: string;
  defaultSplitMethod: GqlSplitMethod;
}

/** The fields a validated create submission carries; the dialog adds the target ids. */
export interface CreateShowAndSellSubmission {
  unitId: string;
  unitCampaignId: string;
  locationName: string;
  address: string | null;
  startAt: string;
  endAt: string;
  splitMethod: GqlSplitMethod;
}

/** Trims text input; null when empty (the API treats blank as absent). */
// eslint-disable-next-line react-refresh/only-export-components -- shared with ShowAndSellsSection's edit dialog
export const toNullableText = (value: string): string | null => {
  const trimmed = value.trim();
  return trimmed === '' ? null : trimmed;
};

/**
 * The single-day window: one event date plus a start/end time-of-day pair
 * resolved to ISO UTC instants in the unit's timezone. A DST spring-forward
 * gap (a wall time that never occurs in the zone) resolves to null and is
 * refused with the same "valid time" message; the browser's own timezone
 * never enters the conversion. Shared by the create form and the edit
 * dialog's changed-window path.
 */
// eslint-disable-next-line react-refresh/only-export-components -- shared with ShowAndSellsSection's edit dialog
export const resolveEventWindow = (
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

/** The fingerprint/key pair a dialog's idempotency ref carries between submits. */
export interface DialogIdempotencyRef {
  fingerprint: string;
  key: string;
}

/**
 * Returns the same idempotency key while the payload matches, else creates a
 * new one: a retried identical write replays the original key, and any edit
 * to the fingerprinted payload mints a fresh one. Shared by the create
 * dialog here and the Edit/Cancel dialogs in ShowAndSellsSection.
 */
// eslint-disable-next-line react-refresh/only-export-components -- shared idempotency fingerprint helper for the showSell dialogs
export const resolveDialogKey = (
  ref: React.MutableRefObject<DialogIdempotencyRef | null>,
  payload: unknown,
): string => {
  const fingerprint = JSON.stringify(payload);
  if (ref.current?.fingerprint !== fingerprint) {
    ref.current = { fingerprint, key: createIdempotencyKey() };
  }
  return ref.current.key;
};

/** The form fields the create validation resolves, before the target ids are added. */
type CreateFormFields = {
  locationName: string;
  address: string | null;
  startAt: string;
  endAt: string;
  splitMethod: GqlSplitMethod;
};

/** The validated create form, or the rejection reason. */
type CreateValidation = { ok: true; fields: CreateFormFields } | { ok: false; error: string };

/** Validates the create form: location name required, then the single-day window. */
const validateCreateForm = (
  locationName: string,
  address: string,
  dateRaw: string,
  startRaw: string,
  endRaw: string,
  splitMethod: GqlSplitMethod,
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
    fields: {
      locationName: trimmedLocation,
      address: toNullableText(address),
      startAt: window.startAt,
      endAt: window.endAt,
      splitMethod,
    },
  };
};

/** The stable selector key for one target: its unit and campaign ids. */
const targetKey = (target: CreateShowAndSellTarget): string => `${target.unitId}::${target.unitCampaignId}`;

/** The split method the form submits: the user's explicit pick when that pick
 * belongs to the ACTIVE target, else the active target's default. Keying the
 * override by target is what resets the select to a fallback target's default
 * when the caller removes the target the pick was made against, instead of
 * carrying the stale pick over (extracted as a helper to keep the form
 * component's complexity within the ESLint gate). */
const resolveSplitMethod = (
  override: { key: string; method: GqlSplitMethod } | null,
  activeKey: string,
  defaultSplitMethod: GqlSplitMethod,
): GqlSplitMethod => (override?.key === activeKey ? override.method : defaultSplitMethod);

/**
 * Runs ``action`` only while the form's mounted ref is still true. A mutation
 * that resolves after the dialog closed and reopened belongs to the OLD
 * instance: its close/error write must not fire against the new one.
 */
const runIfMounted = (mounted: React.MutableRefObject<boolean>, action: () => void): void => {
  if (mounted.current) {
    action();
  }
};

interface CreateShowAndSellFormProps {
  targets: ReadonlyArray<CreateShowAndSellTarget>;
  isLoading: boolean;
  onClose: () => void;
  onSubmit: (submission: CreateShowAndSellSubmission, idempotencyKey: string) => Promise<void>;
}

/**
 * The dialog form itself, mounted only while the dialog is open so every
 * reopen starts from a clean form. ``selectedKey`` tracks the chosen target;
 * the split method follows the active target's default until the user picks
 * one explicitly (a target switch clears the override, which is what makes
 * the select predictable across targets). The Unit Campaign select binds to
 * the ACTIVE target's key, so a removed selection falls back to the first
 * remaining target instead of an out-of-range blank. A mutation still in
 * flight when the dialog unmounts cannot close or write to a reopened
 * instance: every post-await write checks ``mountedRef``.
 */
const CreateShowAndSellForm: React.FC<CreateShowAndSellFormProps> = ({
  targets,
  isLoading,
  onClose,
  onSubmit,
}) => {
  const [selectedKey, setSelectedKey] = useState<string>(targetKey(targets[0]));
  const [locationName, setLocationName] = useState('');
  const [address, setAddress] = useState('');
  const [dateRaw, setDateRaw] = useState('');
  const [startRaw, setStartRaw] = useState('');
  const [endRaw, setEndRaw] = useState('');
  // Keyed by target: null = "follow the active target's default"; a value =
  // the user's explicit pick FOR THAT TARGET's key. When the caller shrinks
  // `targets` and the active target falls back to a different one, the stale
  // key no longer matches, so the select resets to the new target's default
  // instead of carrying the other target's override.
  const [splitMethodOverride, setSplitMethodOverride] = useState<{ key: string; method: GqlSplitMethod } | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const idempotencyRef = useRef<DialogIdempotencyRef | null>(null);
  /** StrictMode-safe mounted guard: the effect body re-arms it after a simulated remount. */
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  // The find fallback keeps a stale selectedKey (a target the caller removed
  // while the dialog was open) from rendering an empty form.
  const activeTarget = targets.find((target) => targetKey(target) === selectedKey) ?? targets[0];
  const activeKey = targetKey(activeTarget);
  const splitMethod = resolveSplitMethod(splitMethodOverride, activeKey, activeTarget.defaultSplitMethod);

  const handleClose = (): void => {
    if (!isLoading) {
      onClose();
    }
  };

  const handleTargetChange = (nextKey: string): void => {
    setSelectedKey(nextKey);
    // A predictable switch: the split method follows the new target's default
    // again, and an error raised against the previous target's timezone no
    // longer applies to this one.
    setSplitMethodOverride(null);
    setFormError(null);
  };

  const handleSubmit = async (): Promise<void> => {
    const validated = validateCreateForm(
      locationName,
      address,
      dateRaw,
      startRaw,
      endRaw,
      splitMethod,
      activeTarget.unitTimezone,
    );
    if (!validated.ok) {
      setFormError(validated.error);
      return;
    }
    setFormError(null);
    // The fingerprint covers every submitted field — including the target ids —
    // so retrying an unchanged submission replays the same idempotency key
    // while any edit (or a target switch) mints a fresh one.
    const submission: CreateShowAndSellSubmission = {
      unitId: activeTarget.unitId,
      unitCampaignId: activeTarget.unitCampaignId,
      ...validated.fields,
    };
    const idempotencyKey = resolveDialogKey(idempotencyRef, submission);
    try {
      await onSubmit(submission, idempotencyKey);
      runIfMounted(mountedRef, onClose);
    } catch (caught) {
      runIfMounted(mountedRef, () => {
        setFormError(caught instanceof Error ? caught.message : 'Failed to create Show & Sell.');
      });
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
          {/* The select binds to the ACTIVE target's key, not the raw
              selectedKey: when the caller removes the selected target while
              2+ targets remain, it shows the fallback target instead of an
              out-of-range blank. */}
          {targets.length > 1 && (
            <TextField
              select
              label="Unit Campaign"
              value={targetKey(activeTarget)}
              onChange={(event) => handleTargetChange(event.target.value)}
              disabled={isLoading}
            >
              {targets.map((target) => (
                <MenuItem key={targetKey(target)} value={targetKey(target)}>
                  {target.label}
                </MenuItem>
              ))}
            </TextField>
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
            {`Show & Sells run on a single day. Times are in the unit's timezone (${activeTarget.unitTimezone}).`}
          </Typography>
          <TextField
            select
            label="Split Method"
            value={splitMethod}
            onChange={(event) => setSplitMethodOverride({ key: activeKey, method: event.target.value as GqlSplitMethod })}
            disabled={isLoading}
          >
            {SPLIT_METHOD_OPTIONS.map((option) => (
              <MenuItem key={option.value} value={option.value}>
                {option.label}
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
          Create Show & Sell
        </Button>
      </DialogActions>
    </Dialog>
  );
};

export interface CreateShowAndSellDialogProps {
  open: boolean;
  /** One or more unit campaigns the caller can schedule into. When >1, shows a "Unit Campaign" select. */
  targets: ReadonlyArray<CreateShowAndSellTarget>;
  isLoading: boolean;
  onClose: () => void;
  onSubmit: (submission: CreateShowAndSellSubmission, idempotencyKey: string) => Promise<void>;
}

/**
 * The shared Create Show & Sell dialog. Renders nothing while closed or with
 * no targets, so callers can mount it unconditionally and a reopen always
 * starts from a clean form.
 */
export const CreateShowAndSellDialog: React.FC<CreateShowAndSellDialogProps> = ({
  open,
  targets,
  isLoading,
  onClose,
  onSubmit,
}) => {
  if (!open || targets.length === 0) {
    return null;
  }
  return (
    <CreateShowAndSellForm
      targets={targets}
      isLoading={isLoading}
      onClose={onClose}
      onSubmit={onSubmit}
    />
  );
};
