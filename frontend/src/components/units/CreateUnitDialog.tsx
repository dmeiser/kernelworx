/**
 * CreateUnitDialog - Form dialog for creating a scout unit (Show & Sell, slice 2).
 *
 * Collects the unit's identity (type + number), location (city + state), an
 * optional display name, the timezone its schedules are interpreted in, the
 * default split method, and the council-need basis. Every submit mints a fresh
 * idempotency key via `createIdempotencyKey()` so a retried request replays
 * the original write instead of creating a duplicate unit.
 *
 * When the server answers with `duplicateMetadataWarning` (another unit already
 * shares the same type/number/city/state), the dialog stays open and surfaces a
 * warning alert instead of reporting a plain success.
 */

import React, { useEffect, useRef, useState } from 'react';
import { useMutation } from '@apollo/client/react';
import {
  Alert,
  Button,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControl,
  InputLabel,
  MenuItem,
  Select,
  Stack,
  TextField,
  type SelectChangeEvent,
} from '@mui/material';

import { CREATE_UNIT } from '../../lib/unitGraphql';
import { createIdempotencyKey } from '../../lib/idempotency';
import { grantShowAndSellAccessInCache } from '../../hooks/useShowAndSellAccess';
import { StateAutocomplete } from '../StateAutocomplete';
import { UNIT_TYPES } from '../../constants/unitTypes';
import type { GqlCouncilNeedBasis, GqlSplitMethod, GqlUnitFieldsFragment } from '../../types';

/** The unit fields the dialog collects; text fields stay strings until submit. */
interface CreateUnitFormState {
  unitType: string;
  unitNumber: string;
  city: string;
  state: string;
  displayName: string;
  timezone: string;
  splitDefault: GqlSplitMethod;
  councilNeedBasis: GqlCouncilNeedBasis;
}

/** Unit types offered in the dialog (UNIT_TYPES includes a blank 'None' entry). */
const DIALOG_UNIT_TYPES = UNIT_TYPES.filter((unitType) => unitType.value !== '');

/** The browser's resolved timezone, falling back to America/Denver when absent. */
/* v8 ignore start -- Intl.DateTimeFormat resolves a timezone in any JS runtime; the fallback is a defensive guard */
const resolveDefaultTimezone = (): string =>
  Intl.DateTimeFormat().resolvedOptions().timeZone || 'America/Denver';
/* v8 ignore stop */

/** A fresh, empty form; the timezone pre-fills to the browser's resolved zone. */
const createEmptyUnitForm = (): CreateUnitFormState => ({
  unitType: '',
  unitNumber: '',
  city: '',
  state: '',
  displayName: '',
  timezone: resolveDefaultTimezone(),
  splitDefault: 'EQUAL',
  councilNeedBasis: 'PHYSICAL_STOCK',
});

/** Shown when the server warns that another unit shares this metadata. */
const DUPLICATE_METADATA_MESSAGE =
  'Unit created. Warning: another Unit already shares the same type, number, city, and state. Double-check the unit list before creating another.';

/** Validates the unit identity fields; returns an error message or null. */
const validateUnitIdentity = (form: CreateUnitFormState): string | null => {
  if (!form.unitType) {
    return 'Unit type is required';
  }
  const unitNumber = Number.parseInt(form.unitNumber, 10);
  if (!Number.isInteger(unitNumber) || unitNumber <= 0) {
    return 'Unit number must be a positive whole number';
  }
  return null;
};

/** Validates the location fields; returns an error message or null. */
const validateUnitLocation = (form: CreateUnitFormState): string | null => {
  if (!form.city.trim()) {
    return 'City is required';
  }
  if (!/^[A-Z]{2}$/.test(form.state.trim())) {
    return 'State must be two uppercase letters, for example CO';
  }
  return null;
};

/** Builds the CREATE_UNIT input from the form with the submission's idempotency key. */
const buildCreateUnitInput = (form: CreateUnitFormState, idempotencyKey: string) => ({
  unitType: form.unitType,
  unitNumber: Number.parseInt(form.unitNumber, 10),
  city: form.city.trim(),
  state: form.state.trim(),
  displayName: form.displayName.trim() || undefined,
  timezone: form.timezone.trim(),
  splitDefault: form.splitDefault,
  councilNeedBasis: form.councilNeedBasis,
  idempotencyKey,
});

interface DialogAlertsProps {
  formError: string | null;
  mutationError: string | null;
  duplicateWarning: string | null;
  onDismissMutationError: () => void;
}

/** Stacks the validation, mutation-error, and duplicate-metadata alerts. */
const DialogAlerts: React.FC<DialogAlertsProps> = ({
  formError,
  mutationError,
  duplicateWarning,
  onDismissMutationError,
}) => (
  <Stack spacing={1}>
    {formError && (
      <Alert severity="error" onClose={onDismissMutationError}>
        {formError}
      </Alert>
    )}
    {mutationError && (
      <Alert severity="error" onClose={onDismissMutationError}>
        {mutationError}
      </Alert>
    )}
    {duplicateWarning && <Alert severity="warning">{duplicateWarning}</Alert>}
  </Stack>
);

interface FormFieldsProps {
  form: CreateUnitFormState;
  disabled: boolean;
  onFieldChange: (field: keyof CreateUnitFormState, value: string) => void;
  onSplitDefaultChange: (value: GqlSplitMethod) => void;
  onCouncilNeedBasisChange: (value: GqlCouncilNeedBasis) => void;
}

/** The dialog's editable fields; every change routes through the parent's setters. */
const FormFields: React.FC<FormFieldsProps> = ({
  form,
  disabled,
  onFieldChange,
  onSplitDefaultChange,
  onCouncilNeedBasisChange,
}) => (
  <Stack spacing={2}>
    <FormControl fullWidth required disabled={disabled}>
      <InputLabel id="create-unit-type-label">Unit Type</InputLabel>
      <Select
        labelId="create-unit-type-label"
        value={form.unitType}
        onChange={(event: SelectChangeEvent<string>) => onFieldChange('unitType', event.target.value)}
        label="Unit Type"
      >
        {DIALOG_UNIT_TYPES.map((unitType) => (
          <MenuItem key={unitType.value} value={unitType.value}>
            {unitType.label}
          </MenuItem>
        ))}
      </Select>
    </FormControl>
    <TextField
      label="Unit Number"
      type="number"
      value={form.unitNumber}
      onChange={(event) => onFieldChange('unitNumber', event.target.value)}
      disabled={disabled}
      required
      inputProps={{ min: 1, step: 1 }}
    />
    <TextField
      label="City"
      value={form.city}
      onChange={(event) => onFieldChange('city', event.target.value)}
      disabled={disabled}
      required
    />
    <StateAutocomplete
      value={form.state}
      onChange={(value) => onFieldChange('state', value)}
      disabled={disabled}
      required
      label="State"
      fullWidth
    />
    <TextField
      label="Display Name (optional)"
      value={form.displayName}
      onChange={(event) => onFieldChange('displayName', event.target.value)}
      disabled={disabled}
    />
    <TextField
      label="Timezone"
      value={form.timezone}
      onChange={(event) => onFieldChange('timezone', event.target.value)}
      disabled={disabled}
      required
      helperText="Schedules for this unit's campaigns are interpreted in this timezone."
    />
    <FormControl fullWidth disabled={disabled}>
      <InputLabel id="create-unit-split-label">Default Split Method</InputLabel>
      <Select
        labelId="create-unit-split-label"
        value={form.splitDefault}
        onChange={(event: SelectChangeEvent<string>) => onSplitDefaultChange(event.target.value as GqlSplitMethod)}
        label="Default Split Method"
      >
        <MenuItem value="EQUAL">Equal</MenuItem>
        <MenuItem value="TIME_WORKED">Time Worked</MenuItem>
      </Select>
    </FormControl>
    <FormControl fullWidth disabled={disabled}>
      <InputLabel id="create-unit-council-label">Council Need Basis</InputLabel>
      <Select
        labelId="create-unit-council-label"
        value={form.councilNeedBasis}
        onChange={(event: SelectChangeEvent<string>) =>
          onCouncilNeedBasisChange(event.target.value as GqlCouncilNeedBasis)}
        label="Council Need Basis"
      >
        <MenuItem value="PHYSICAL_STOCK">Physical Stock</MenuItem>
        <MenuItem value="AFTER_ASSIGNMENTS">After Assignments</MenuItem>
      </Select>
    </FormControl>
  </Stack>
);

export interface CreateUnitDialogProps {
  open: boolean;
  /** Closes the dialog (Cancel button, or after a clean create). */
  onClose: () => void;
  /** Called after a successful create so the parent can refresh its list. */
  onCreated: () => void;
}

interface DialogFooterActionsProps {
  createdWithWarning: boolean;
  loading: boolean;
  onClose: () => void;
  onSubmit: () => void;
}

/** Footer actions: only Close after a duplicate-warning create so it cannot re-submit. */
const DialogFooterActions: React.FC<DialogFooterActionsProps> = ({
  createdWithWarning,
  loading,
  onClose,
  onSubmit,
}) =>
  createdWithWarning ? (
    <Button onClick={onClose} variant="contained">
      Close
    </Button>
  ) : (
    <>
      <Button onClick={onClose} disabled={loading}>
        Cancel
      </Button>
      <Button onClick={onSubmit} variant="contained" disabled={loading}>
        {loading ? <CircularProgress size={20} /> : 'Create Unit'}
      </Button>
    </>
  );

export const CreateUnitDialog: React.FC<CreateUnitDialogProps> = ({ open, onClose, onCreated }) => {
  const [form, setForm] = useState<CreateUnitFormState>(createEmptyUnitForm);
  const [formError, setFormError] = useState<string | null>(null);
  const [mutationError, setMutationError] = useState<string | null>(null);
  const [duplicateWarning, setDuplicateWarning] = useState<string | null>(null);
  const idempotencyKeyRef = useRef<string | null>(null);

  const rotateIdempotencyKey = () => {
    idempotencyKeyRef.current = null;
  };

  const getIdempotencyKey = (): string => {
    idempotencyKeyRef.current ??= createIdempotencyKey();
    return idempotencyKeyRef.current;
  };

  // Reset every field, alert, and idempotency key whenever the dialog opens.
  useEffect(() => {
    if (open) {
      setForm(createEmptyUnitForm());
      setFormError(null);
      setMutationError(null);
      setDuplicateWarning(null);
      rotateIdempotencyKey();
    }
  }, [open]);

  const [createUnit, { loading }] = useMutation<{ createUnit: GqlUnitFieldsFragment }>(CREATE_UNIT, {
    // Creating a unit makes the caller its admin: stamp the sidebar's access
    // gate directly in the cache instead of refetching `MyShowAndSellAccess`.
    // A refetch races the DynamoDB GSI behind the query and can briefly re-read
    // the pre-grant row, overwriting the fresh `true` with a stale `false`;
    // the stamp is immune to that lag.
    update: (cache, result) => {
      if (result.data?.createUnit) {
        grantShowAndSellAccessInCache(cache, { isUnitAdmin: true });
      }
    },
    onCompleted: (data) => {
      onCreated();
      rotateIdempotencyKey();
      if (data.createUnit.duplicateMetadataWarning) {
        setDuplicateWarning(DUPLICATE_METADATA_MESSAGE);
        return;
      }
      onClose();
    },
    onError: (error) => {
      setMutationError(error.message);
    },
  });

  const handleClose = () => {
    if (!loading) {
      onClose();
    }
  };

  const handleFieldChange = (field: keyof CreateUnitFormState, value: string) => {
    rotateIdempotencyKey();
    setForm((current) => ({ ...current, [field]: value }));
  };

  const handleSplitDefaultChange = (value: GqlSplitMethod) => {
    rotateIdempotencyKey();
    setForm((current) => ({ ...current, splitDefault: value }));
  };

  const handleCouncilNeedBasisChange = (value: GqlCouncilNeedBasis) => {
    rotateIdempotencyKey();
    setForm((current) => ({ ...current, councilNeedBasis: value }));
  };

  const handleSubmit = async () => {
    if (duplicateWarning !== null) {
      return;
    }
    const identityError = validateUnitIdentity(form);
    const locationError = identityError ?? validateUnitLocation(form);
    if (locationError) {
      setFormError(locationError);
      return;
    }
    setFormError(null);
    setMutationError(null);
    try {
      await createUnit({ variables: { input: buildCreateUnitInput(form, getIdempotencyKey()) } });
    } catch {
      // onError already surfaced the message; swallow the rejection so it does
      // not surface as an unhandled promise rejection.
    }
  };

  const createdWithWarning = duplicateWarning !== null;

  return (
    <Dialog open={open} onClose={handleClose} fullWidth>
      <DialogTitle>Create Unit</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <DialogAlerts
            formError={formError}
            mutationError={mutationError}
            duplicateWarning={duplicateWarning}
            onDismissMutationError={() => {
              setFormError(null);
              setMutationError(null);
            }}
          />
          <FormFields
            form={form}
            disabled={loading || createdWithWarning}
            onFieldChange={handleFieldChange}
            onSplitDefaultChange={handleSplitDefaultChange}
            onCouncilNeedBasisChange={handleCouncilNeedBasisChange}
          />
        </Stack>
      </DialogContent>
      <DialogActions>
        <DialogFooterActions
          createdWithWarning={createdWithWarning}
          loading={loading}
          onClose={handleClose}
          onSubmit={() => { void handleSubmit(); }}
        />
      </DialogActions>
    </Dialog>
  );
};
