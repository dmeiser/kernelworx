/**
 * UnitSettingsSection - editable unit metadata (Show & Sell, slice 2).
 *
 * Renders the unit's editable settings — type, number, city/state, display
 * name, timezone, default split method, and council-need basis — and saves
 * them through UPDATE_UNIT. The save carries `expectedVersion: unit.version`
 * (the optimistic-locking token the section read) plus a fresh
 * `createIdempotencyKey()`, so a stale or replayed write is refused by the
 * server instead of silently clobbering a concurrent edit.
 *
 * When the unit's `duplicateMetadataWarning` is set, a warning alert names the
 * collision: another unit shares the same type, number, city, and state.
 */

import React, { useEffect, useState } from 'react';
import { useMutation } from '@apollo/client/react';
import {
  Alert,
  Button,
  CircularProgress,
  FormControl,
  InputLabel,
  MenuItem,
  Select,
  Stack,
  TextField,
  type SelectChangeEvent,
} from '@mui/material';

import { UPDATE_UNIT } from '../../lib/unitGraphql';
import { createIdempotencyKey } from '../../lib/idempotency';
import { StateAutocomplete } from '../StateAutocomplete';
import { UNIT_TYPES } from '../../constants/unitTypes';
import type { GqlCouncilNeedBasis, GqlSplitMethod, GqlUnitFieldsFragment } from '../../types';

/** The unit fields the settings form edits; text fields stay strings until save. */
interface SettingsFormState {
  unitType: string;
  unitNumber: string;
  city: string;
  state: string;
  displayName: string;
  timezone: string;
  splitDefault: GqlSplitMethod;
  councilNeedBasis: GqlCouncilNeedBasis;
}

/** Editable unit types (UNIT_TYPES includes a blank 'None' entry). */
const SETTINGS_UNIT_TYPES = UNIT_TYPES.filter((unitType) => unitType.value !== '');

/** Warning copy shown when another unit shares this unit's metadata. */
const DUPLICATE_METADATA_MESSAGE =
  'Another unit shares this type, number, city, and state. Review the metadata above to tell the two units apart.';

/** Builds the form's initial values from the unit the page fetched. */
const buildSettingsFormFromUnit = (unit: GqlUnitFieldsFragment): SettingsFormState => ({
  unitType: unit.unitType,
  unitNumber: String(unit.unitNumber),
  city: unit.city,
  state: unit.state,
  displayName: unit.displayName ?? '',
  timezone: unit.timezone,
  splitDefault: unit.splitDefault,
  councilNeedBasis: unit.councilNeedBasis,
});

/** Returns the selectable unit types, preserving a custom existing value. */
const getUnitTypeOptions = (currentUnitType: string) => {
  if (!currentUnitType || SETTINGS_UNIT_TYPES.some((unitType) => unitType.value === currentUnitType)) {
    return SETTINGS_UNIT_TYPES;
  }
  return [...SETTINGS_UNIT_TYPES, { value: currentUnitType, label: currentUnitType }];
};

/** Validates a unit number as strictly positive whole digits. */
const validateUnitNumber = (text: string): string | null => {
  const trimmed = text.trim();
  if (!/^\d+$/.test(trimmed) || Number(trimmed) <= 0) {
    return 'Unit number must be a positive whole number';
  }
  return null;
};

/** Validates the unit identity fields; returns an error message or null. */
const validateUnitIdentity = (form: SettingsFormState): string | null => {
  if (!form.unitType) {
    return 'Unit type is required';
  }
  return validateUnitNumber(form.unitNumber);
};

/** Validates the location fields; returns an error message or null. */
const validateUnitLocation = (form: SettingsFormState): string | null => {
  if (!form.city.trim()) {
    return 'City is required';
  }
  if (!/^[A-Z]{2}$/.test(form.state.trim())) {
    return 'State must be two uppercase letters, for example CO';
  }
  return null;
};

/** Builds the UPDATE_UNIT input; every save mints a fresh idempotency key. */
const buildUpdateUnitInput = (unit: GqlUnitFieldsFragment, form: SettingsFormState) => ({
  unitId: unit.unitId,
  expectedVersion: unit.version,
  unitType: form.unitType,
  unitNumber: Number(form.unitNumber.trim()),
  city: form.city.trim(),
  state: form.state.trim(),
  displayName: form.displayName.trim() || null,
  timezone: form.timezone.trim(),
  splitDefault: form.splitDefault,
  councilNeedBasis: form.councilNeedBasis,
  idempotencyKey: createIdempotencyKey(),
});

interface SettingsAlertsProps {
  formError: string | null;
  mutationError: string | null;
  successMessage: string | null;
  onDismiss: () => void;
}

/** Stacks the validation, mutation-error, and success alerts. */
const SettingsAlerts: React.FC<SettingsAlertsProps> = ({ formError, mutationError, successMessage, onDismiss }) => (
  <Stack spacing={1}>
    {formError && (
      <Alert severity="error" onClose={onDismiss}>
        {formError}
      </Alert>
    )}
    {mutationError && (
      <Alert severity="error" onClose={onDismiss}>
        {mutationError}
      </Alert>
    )}
    {successMessage && (
      <Alert severity="success" onClose={onDismiss}>
        {successMessage}
      </Alert>
    )}
  </Stack>
);

interface FormFieldsProps {
  form: SettingsFormState;
  currentUnitType: string;
  disabled: boolean;
  onFieldChange: (field: keyof SettingsFormState, value: string) => void;
  onSplitDefaultChange: (value: GqlSplitMethod) => void;
  onCouncilNeedBasisChange: (value: GqlCouncilNeedBasis) => void;
}

/** The settings form's editable fields. */
const FormFields: React.FC<FormFieldsProps> = ({
  form,
  currentUnitType,
  disabled,
  onFieldChange,
  onSplitDefaultChange,
  onCouncilNeedBasisChange,
}) => {
  const unitTypeOptions = getUnitTypeOptions(currentUnitType);
  return (
    <Stack spacing={2}>
      <FormControl fullWidth required disabled={disabled}>
        <InputLabel id="unit-settings-type-label">Unit Type</InputLabel>
        <Select
          labelId="unit-settings-type-label"
          value={form.unitType}
          onChange={(event: SelectChangeEvent<string>) => onFieldChange('unitType', event.target.value)}
          label="Unit Type"
        >
          {unitTypeOptions.map((unitType) => (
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
      label="Display Name"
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
      <InputLabel id="unit-settings-split-label">Default Split Method</InputLabel>
      <Select
        labelId="unit-settings-split-label"
        value={form.splitDefault}
        onChange={(event: SelectChangeEvent<string>) => onSplitDefaultChange(event.target.value as GqlSplitMethod)}
        label="Default Split Method"
      >
        <MenuItem value="EQUAL">Equal</MenuItem>
        <MenuItem value="TIME_WORKED">Time Worked</MenuItem>
      </Select>
    </FormControl>
    <FormControl fullWidth disabled={disabled}>
      <InputLabel id="unit-settings-council-label">Council Need Basis</InputLabel>
      <Select
        labelId="unit-settings-council-label"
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
};

export interface UnitSettingsSectionProps {
  unit: GqlUnitFieldsFragment;
  /** Refreshes the parent page after a successful save. */
  onUnitChanged: () => void;
}

export const UnitSettingsSection: React.FC<UnitSettingsSectionProps> = ({ unit, onUnitChanged }) => {
  const [form, setForm] = useState<SettingsFormState>(() => buildSettingsFormFromUnit(unit));
  const [formError, setFormError] = useState<string | null>(null);
  const [mutationError, setMutationError] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);

  // Resync the form whenever the page refetches the unit (after this save or
  // any other write), so unsaved edits never drift from the server record.
  useEffect(() => {
    setForm(buildSettingsFormFromUnit(unit));
  }, [unit]);

  const [updateUnit, { loading }] = useMutation<{ updateUnit: GqlUnitFieldsFragment }>(UPDATE_UNIT, {
    onCompleted: () => {
      setSuccessMessage('Unit settings saved');
      onUnitChanged();
    },
    onError: (error) => {
      setMutationError(error.message);
      onUnitChanged();
    },
  });

  const handleFieldChange = (field: keyof SettingsFormState, value: string) => {
    setForm((current) => ({ ...current, [field]: value }));
  };

  const handleSplitDefaultChange = (value: GqlSplitMethod) => {
    setForm((current) => ({ ...current, splitDefault: value }));
  };

  const handleCouncilNeedBasisChange = (value: GqlCouncilNeedBasis) => {
    setForm((current) => ({ ...current, councilNeedBasis: value }));
  };

  const handleSave = async () => {
    setSuccessMessage(null);
    setMutationError(null);
    const identityError = validateUnitIdentity(form);
    const locationError = identityError ?? validateUnitLocation(form);
    if (locationError) {
      setFormError(locationError);
      return;
    }
    setFormError(null);
    try {
      await updateUnit({ variables: { input: buildUpdateUnitInput(unit, form) } });
    } catch {
      // onError already surfaced the message; swallow the rejection so it does
      // not surface as an unhandled promise rejection.
    }
  };

  return (
    <Stack spacing={2}>
      {unit.duplicateMetadataWarning && (
        <Alert severity="warning">{DUPLICATE_METADATA_MESSAGE}</Alert>
      )}
      <SettingsAlerts
        formError={formError}
        mutationError={mutationError}
        successMessage={successMessage}
        onDismiss={() => {
          setFormError(null);
          setMutationError(null);
          setSuccessMessage(null);
        }}
      />
      <FormFields
        form={form}
        currentUnitType={unit.unitType}
        disabled={loading}
        onFieldChange={handleFieldChange}
        onSplitDefaultChange={handleSplitDefaultChange}
        onCouncilNeedBasisChange={handleCouncilNeedBasisChange}
      />
      <Button onClick={() => { void handleSave(); }} variant="contained" disabled={loading}>
        {loading ? <CircularProgress size={20} /> : 'Save Settings'}
      </Button>
    </Stack>
  );
};
