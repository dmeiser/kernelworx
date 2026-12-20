import React, { useEffect, useState } from 'react';
import { useMutation } from '@apollo/client/react';
import {
  Alert,
  Box,
  Button,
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
import { CANCEL_SHOW_AND_SELL, CREATE_SHOW_AND_SELL, UPDATE_SHOW_AND_SELL } from '../../lib/graphql';
import {
  MAX_CANCELLATION_REASON_LENGTH,
  acceptsEventEdits,
  describeShowAndSellFailure,
  intervalLabel,
  parseAddress,
  parseCancellationReason,
  parseInterval,
  parseLocationName,
  reportWriteFailure,
  splitMethodLabel,
  trimmedOrNull,
  utcToZonedWallClock,
  withIdempotency,
  type IntervalParse,
} from '../../lib/showSell';
import { createWriteIntent, refreshQuery } from '../../lib/units';
import { ErrorNote } from '../ErrorAlert';
import type {
  GqlCreateShowAndSellMutation,
  GqlShowAndSellAdminFieldsFragment,
  GqlSplitMethod,
} from '../../types/graphql-generated';

export type PendingEventAction =
  | { kind: 'create' }
  | { kind: 'recreate'; from: GqlShowAndSellAdminFieldsFragment }
  | { kind: 'edit'; event: GqlShowAndSellAdminFieldsFragment }
  | { kind: 'cancel'; event: GqlShowAndSellAdminFieldsFragment }
  | null;

export interface EventUnitContext {
  unitCampaignId: string;
  timezone: string;
  splitDefault: GqlSplitMethod;
  campaignName: string;
}

export interface CancelSummary {
  locationName: string;
  released: number;
  signups: number;
}

interface FormValues {
  locationName: string;
  address: string;
  startAt: string;
  endAt: string;
  splitMethod: GqlSplitMethod | '';
  weOweEnabled: boolean;
}

export const EventActionDialogs: React.FC<{
  pending: PendingEventAction;
  context: EventUnitContext;
  onClose: () => void;
  onRefresh: () => Promise<unknown> | void;
  onCancelled: (summary: CancelSummary) => void;
  liveEvent?: (showAndSellId: string) => GqlShowAndSellAdminFieldsFragment | null;
}> = ({ pending, context, onClose, onRefresh, onCancelled, liveEvent }) => {
  const current = refreshedPending(pending, liveEvent);
  return (
    <>
      <EventCreateDialog pending={createPending(current)} unit={context} onClose={onClose} onCreated={onRefresh} />
      <EventEditDialog pending={editPending(current)} unit={context} onClose={onClose} onSaved={onRefresh} />
      <EventCancelDialog
        pending={cancelPending(current)}
        unit={context}
        onClose={onClose}
        onRefresh={onRefresh}
        onCancel={(summary) => {
          onCancelled(summary);
          return onRefresh();
        }}
      />
    </>
  );
};

function refreshedPending(
  pending: PendingEventAction,
  liveEvent?: (id: string) => GqlShowAndSellAdminFieldsFragment | null,
): PendingEventAction {
  if (!pending || (pending.kind !== 'edit' && pending.kind !== 'cancel')) return pending;
  const fresh = movedRow(pending.event, liveEvent);
  return fresh === null ? pending : { ...pending, event: fresh };
}

function movedRow(
  event: GqlShowAndSellAdminFieldsFragment,
  liveEvent?: (id: string) => GqlShowAndSellAdminFieldsFragment | null,
): GqlShowAndSellAdminFieldsFragment | null {
  if (!liveEvent) return null;
  const fresh = liveEvent(event.showAndSellId);
  return fresh === null || fresh === event ? null : fresh;
}

function createPending(pending: PendingEventAction) {
  if (pending?.kind === 'create' || pending?.kind === 'recreate') return pending;
  return null;
}

function editPending(pending: PendingEventAction) {
  if (pending?.kind === 'edit') return pending;
  return null;
}

function cancelPending(pending: PendingEventAction) {
  if (pending?.kind === 'cancel') return pending;
  return null;
}

function eventOf(
  pending: { event: GqlShowAndSellAdminFieldsFragment } | null,
): GqlShowAndSellAdminFieldsFragment | null {
  return pending?.event ?? null;
}

function firstFieldError(...errors: (string | null)[]): string | null {
  return errors.find((error) => error !== null) ?? null;
}

function formSeedFor(
  pending: Extract<PendingEventAction, { kind: 'create' } | { kind: 'recreate' }> | null,
): FormValues {
  if (pending?.kind !== 'recreate') return emptyForm();
  const words = pending.from;
  return {
    ...emptyForm(),
    locationName: words.locationName,
    address: words.address ?? '',
  };
}

function emptyForm(): FormValues {
  return { locationName: '', address: '', startAt: '', endAt: '', splitMethod: '', weOweEnabled: false };
}

function formOf(event: GqlShowAndSellAdminFieldsFragment, timezone: string): FormValues {
  return {
    locationName: event.locationName,
    address: event.address ?? '',
    startAt: utcToZonedWallClock(event.startAt, timezone),
    endAt: utcToZonedWallClock(event.endAt, timezone),
    splitMethod: event.splitMethod,
    weOweEnabled: event.weOweEnabled,
  };
}

export const EventCreateDialog: React.FC<{
  pending: Extract<PendingEventAction, { kind: 'create' } | { kind: 'recreate' }> | null;
  unit: EventUnitContext;
  onClose: () => void;
  onCreated: () => Promise<unknown> | void;
}> = ({ pending, unit, onClose, onCreated }) => {
  const [form, setForm] = useState<FormValues>(emptyForm);
  const [error, setError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const intent = React.useRef(createWriteIntent());
  const [createEvent, { loading }] = useMutation<GqlCreateShowAndSellMutation>(CREATE_SHOW_AND_SELL);

  useEffect(() => {
    setForm(formSeedFor(pending));
    setError(null);
    setFormError(null);
    intent.current = createWriteIntent();
  }, [pending]);

  const save = async () => {
    const location = parseLocationName(form.locationName);
    const address = parseAddress(form.address);
    const interval = parseInterval(form.startAt, form.endAt, unit.timezone);
    const fieldError = firstFieldError(location, address, interval.error);
    if (fieldError !== null) {
      setFormError(fieldError);
      return;
    }
    setFormError(null);
    const body = createBody(unit, form, interval);
    try {
      await createEvent({ variables: { input: withIdempotency(body, intent.current) } });
    } catch (mutationError) {
      setError(describeShowAndSellFailure(mutationError, 'Could not create the event.'));
      return;
    }
    onClose();
    await refreshQuery(onCreated);
  };

  return (
    <Dialog open={pending !== null} onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle data-testid="create-event-title">{createTitle(pending)}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <RecreateNote pending={pending} />
          <Typography color="text.secondary" data-testid="event-timezone-note">
            Times are entered in {unit.timezone}, the zone this Unit runs in. They are fixed once the event is created:
            to change them, cancel this event and create another.
          </Typography>
          <EventFormFields
            form={form}
            unit={unit}
            timesEditable
            disabled={loading}
            onChange={(changes) => setForm((current) => ({ ...current, ...changes }))}
          />
          <ErrorNote message={formError} />
          <ErrorNote message={error} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} data-testid="cancel-create-event">
          Cancel
        </Button>
        <Button variant="contained" onClick={() => void save()} disabled={loading} data-testid="submit-create-event">
          {loading ? 'Creating…' : 'Create event'}
        </Button>
      </DialogActions>
    </Dialog>
  );
};

function createTitle(pending: Extract<PendingEventAction, { kind: 'create' } | { kind: 'recreate' }> | null): string {
  return pending?.kind === 'recreate' ? 'Create the replacement event' : 'New Show & Sell';
}

const RecreateNote: React.FC<{
  pending: Extract<PendingEventAction, { kind: 'create' } | { kind: 'recreate' }> | null;
}> = ({ pending }) => {
  if (pending?.kind !== 'recreate') return null;
  return (
    <Alert severity="info" data-testid="recreate-note">
      This creates a new event with its own id: “{pending.from.locationName}” stays cancelled with its audit record, and
      nothing — stock, slots, or Scouts — moves to the new one. You re-assign stock and re-open signups yourself.
    </Alert>
  );
};

function createBody(unit: EventUnitContext, form: FormValues, interval: IntervalParse) {
  return {
    unitCampaignId: unit.unitCampaignId,
    locationName: form.locationName.trim(),
    address: trimmedOrNull(form.address),
    startAt: interval.startAt as string,
    endAt: interval.endAt as string,
    splitMethod: splitOverride(form.splitMethod),
    weOweEnabled: form.weOweEnabled,
  };
}

function splitOverride(value: GqlSplitMethod | ''): GqlSplitMethod | null {
  return value === '' ? null : value;
}

const EventFormFields: React.FC<{
  form: FormValues;
  unit: EventUnitContext;
  timesEditable: boolean;
  disabled: boolean;
  onChange: (changes: Partial<FormValues>) => void;
}> = ({ form, unit, timesEditable, disabled, onChange }) => (
  <>
    <TextField
      label="Where is it"
      value={form.locationName}
      onChange={(event) => onChange({ locationName: event.target.value })}
      helperText="Required, short: the name a Scout reads, such as “Kroger on Monroe”."
      disabled={disabled}
      inputProps={{ 'data-testid': 'event-location-input' }}
      fullWidth
    />
    <TextField
      label="Address"
      value={form.address}
      onChange={(event) => onChange({ address: event.target.value })}
      helperText="Optional. Shown on the signup screen and on a downloaded calendar invite."
      disabled={disabled}
      multiline
      minRows={2}
      inputProps={{ 'data-testid': 'event-address-input' }}
      fullWidth
    />
    <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
      <TextField
        label="Starts"
        type="datetime-local"
        value={form.startAt}
        onChange={(event) => onChange({ startAt: event.target.value })}
        disabled={disabled || !timesEditable}
        InputLabelProps={{ shrink: true }}
        inputProps={{ 'data-testid': 'event-start-input' }}
        fullWidth
      />
      <TextField
        label="Ends"
        type="datetime-local"
        value={form.endAt}
        onChange={(event) => onChange({ endAt: event.target.value })}
        disabled={disabled || !timesEditable}
        InputLabelProps={{ shrink: true }}
        inputProps={{ 'data-testid': 'event-end-input' }}
        fullWidth
      />
    </Stack>
    {!timesEditable ? (
      <Alert severity="info" data-testid="times-immutable-note">
        These times are read-only. An event’s interval is fixed when it is created, and the edit write cannot carry a
        new one — cancel the event and create a new one to move it.
      </Alert>
    ) : null}
    <TextField
      select
      label="Earnings split"
      value={form.splitMethod}
      onChange={(event) => onChange({ splitMethod: event.target.value as GqlSplitMethod | '' })}
      disabled={disabled}
      data-testid="event-split-select"
      helperText={`This Unit splits ${splitMethodLabel(unit.splitDefault)}. Overriding here changes this event only.`}
    >
      <MenuItem value="">Inherit the Unit default</MenuItem>
      <MenuItem value="EQUAL">Split equally</MenuItem>
      <MenuItem value="TIME_WORKED">Split by worked time</MenuItem>
    </TextField>
    <FormControlLabel
      control={
        <Switch
          checked={form.weOweEnabled}
          onChange={(event) => onChange({ weOweEnabled: event.target.checked })}
          disabled={disabled}
          data-testid="event-we-owe-switch"
          aria-label="Offer We Owe at this event"
        />
      }
      label="Offer We Owe at this event"
    />
    <Typography variant="body2" color="text.secondary" data-testid="we-owe-note">
      We Owe is off unless a Kernel turns it on for this event. Turning it off again is refused while an obligation is
      still open.
    </Typography>
  </>
);

export const EventEditDialog: React.FC<{
  pending: Extract<PendingEventAction, { kind: 'edit' }> | null;
  unit: EventUnitContext;
  onClose: () => void;
  onSaved: () => Promise<unknown> | void;
}> = ({ pending, unit, onClose, onSaved }) => {
  const event = eventOf(pending);
  const [form, setForm] = useState<FormValues>(emptyForm);
  const [error, setError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const seededFor = React.useRef<string | null>(null);
  const intent = React.useRef(createWriteIntent());
  const [updateEvent, { loading }] = useMutation(UPDATE_SHOW_AND_SELL);

  useEffect(() => {
    if (event === null) {
      seededFor.current = null;
      return;
    }
    if (seededFor.current === event.showAndSellId) return;
    seededFor.current = event.showAndSellId;
    setForm(formOf(event, unit.timezone));
    setError(null);
    setFormError(null);
    intent.current = createWriteIntent();
  }, [event, unit.timezone]);

  const save = async () => {
    if (event === null) return;
    const fieldError = firstFieldError(parseLocationName(form.locationName), parseAddress(form.address));
    if (fieldError !== null) {
      setFormError(fieldError);
      return;
    }
    setFormError(null);
    const body = editBody(unit, event, form);
    try {
      await updateEvent({ variables: { input: withIdempotency(body, intent.current) } });
    } catch (mutationError) {
      setError(await reportWriteFailure(mutationError, 'Could not save the event.', onSaved));
      return;
    }
    onClose();
    await refreshQuery(onSaved);
  };

  return (
    <Dialog open={pending !== null} onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle data-testid="edit-event-title">Edit this Show & Sell</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <EditEventTimes event={event} timezone={unit.timezone} />
          <EventFormFields
            form={form}
            unit={unit}
            timesEditable={false}
            disabled={loading || !editAccepts(event)}
            onChange={(changes) => setForm((current) => ({ ...current, ...changes }))}
          />
          <ErrorNote message={formError} />
          <ErrorNote message={error} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} data-testid="cancel-edit-event">
          Close
        </Button>
        <Button variant="contained" onClick={() => void save()} disabled={loading} data-testid="submit-edit-event">
          {loading ? 'Saving…' : 'Save changes'}
        </Button>
      </DialogActions>
    </Dialog>
  );
};

const CancelEventWhen: React.FC<{ event: GqlShowAndSellAdminFieldsFragment | null; timezone: string }> = ({
  event,
  timezone,
}) => (
  <Typography sx={{ mt: 2 }} data-testid="cancel-event-when">
    {event === null ? '' : intervalLabel(event.startAt, event.endAt, timezone)}
  </Typography>
);

function reasonHelp(reasonError: string | null): string {
  if (reasonError !== null) return reasonError;
  return `Required, and kept in the audit record. At most ${MAX_CANCELLATION_REASON_LENGTH} characters.`;
}

function cancelSummary(
  event: GqlShowAndSellAdminFieldsFragment,
  result: unknown,
): { locationName: string; released: number; signups: number } {
  const payload = (
    result as { data?: { cancelShowAndSell?: { releasedAllocations?: unknown[]; cancelledSignups?: unknown[] } } }
  ).data?.cancelShowAndSell;
  return {
    locationName: event.locationName,
    released: countOf(payload?.releasedAllocations),
    signups: countOf(payload?.cancelledSignups),
  };
}

function countOf(items: unknown[] | undefined): number {
  return items?.length ?? 0;
}

const EditEventTimes: React.FC<{
  event: GqlShowAndSellAdminFieldsFragment | null;
  timezone: string;
}> = ({ event, timezone }) => {
  if (event === null) return null;
  return <Typography data-testid="edit-event-times">{intervalLabel(event.startAt, event.endAt, timezone)}</Typography>;
};

function editBody(unit: EventUnitContext, event: GqlShowAndSellAdminFieldsFragment, form: FormValues) {
  return {
    showAndSellId: event.showAndSellId,
    locationName: form.locationName.trim(),
    address: trimmedOrNull(form.address),
    splitMethod: editSplitMethod(form.splitMethod, unit.splitDefault),
    weOweEnabled: form.weOweEnabled,
    version: { expectedVersion: event.version },
  };
}

function editSplitMethod(value: GqlSplitMethod | '', unitDefault: GqlSplitMethod): GqlSplitMethod {
  return value === '' ? unitDefault : value;
}

function editAccepts(event: GqlShowAndSellAdminFieldsFragment | null): boolean {
  if (event === null) return false;
  return acceptsEventEdits(event.status);
}

export const EventCancelDialog: React.FC<{
  pending: Extract<PendingEventAction, { kind: 'cancel' }> | null;
  unit: EventUnitContext;
  onClose: () => void;
  onCancel: (summary: CancelSummary) => Promise<unknown> | void;
  onRefresh: () => Promise<unknown> | void;
}> = ({ pending, unit, onClose, onCancel, onRefresh }) => {
  const event = eventOf(pending);
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [reasonError, setReasonError] = useState<string | null>(null);
  const intent = React.useRef(createWriteIntent());
  const seededFor = React.useRef<string | null>(null);
  const [cancelEvent, { loading }] = useMutation(CANCEL_SHOW_AND_SELL);

  useEffect(() => {
    if (event === null) {
      seededFor.current = null;
      return;
    }
    if (seededFor.current === event.showAndSellId) return;
    seededFor.current = event.showAndSellId;
    setReason('');
    setError(null);
    setReasonError(null);
    intent.current = createWriteIntent();
  }, [event]);

  const confirm = async () => {
    if (event === null) return;
    const invalid = parseCancellationReason(reason);
    if (invalid !== null) {
      setReasonError(invalid);
      return;
    }
    setReasonError(null);
    const body = {
      showAndSellId: event.showAndSellId,
      reason: reason.trim(),
      version: { expectedVersion: event.version },
    };
    try {
      const result = await cancelEvent({ variables: { input: withIdempotency(body, intent.current) } });
      onClose();
      await refreshQuery(() => onCancel(cancelSummary(event, result)));
    } catch (mutationError) {
      setError(await reportWriteFailure(mutationError, 'Could not cancel the event.', onRefresh));
    }
  };

  return (
    <Dialog open={pending !== null} onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle data-testid="cancel-event-title">Cancel this Show & Sell?</DialogTitle>
      <DialogContent>
        <Box sx={{ pt: 1 }}>
          <Alert severity="warning" data-testid="cancel-consequence">
            Cancelling releases every stock allocation this event still holds back to the campaign, and cancels every
            Scout signup with it. Downloaded calendar invites are snapshots and are not updated. Nothing is deleted: the
            event keeps its reason and who cancelled it, and sales and obligations stay as history. This cannot be
            undone.
          </Alert>
          <CancelEventWhen event={event} timezone={unit.timezone} />
          <TextField
            sx={{ mt: 2 }}
            label="Why is it being cancelled"
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            error={reasonError !== null}
            helperText={reasonHelp(reasonError)}
            disabled={loading}
            multiline
            minRows={3}
            inputProps={{ 'data-testid': 'cancellation-reason-input' }}
            fullWidth
          />
          <ErrorNote message={error} />
        </Box>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} data-testid="keep-event">
          Keep the event
        </Button>
        <Button
          variant="contained"
          color="error"
          onClick={() => void confirm()}
          disabled={loading}
          data-testid="submit-cancel-event"
        >
          {loading ? 'Cancelling…' : 'Cancel the event'}
        </Button>
      </DialogActions>
    </Dialog>
  );
};
