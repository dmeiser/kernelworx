import { unitDisplayName } from './units';
import type { GqlCouncilNeedBasis, GqlSplitMethod, GqlUnit } from '../types/graphql-generated';

export interface UnitFormValues {
  unitType: string;
  unitNumber: string;
  city: string;
  state: string;
  displayName: string;
  timezone: string;
  splitDefault: GqlSplitMethod;
  councilNeedBasis: GqlCouncilNeedBasis;
}

export function emptyUnitForm(): UnitFormValues {
  return {
    unitType: '',
    unitNumber: '',
    city: '',
    state: '',
    displayName: '',
    timezone: 'America/Chicago',
    splitDefault: 'EQUAL',
    councilNeedBasis: 'PHYSICAL_STOCK',
  };
}

export function unitFormFromUnit(unit: GqlUnit): UnitFormValues {
  return {
    unitType: unit.unitType,
    unitNumber: String(unit.unitNumber),
    city: unit.city,
    state: unit.state,
    displayName: unit.displayName ?? '',
    timezone: unit.timezone,
    splitDefault: unit.splitDefault,
    councilNeedBasis: unit.councilNeedBasis,
  };
}

const REQUIRED_TEXT_FIELDS: ReadonlyArray<keyof UnitFormValues> = ['unitType', 'city', 'state', 'timezone'];

function unitNumberError(raw: string): string | undefined {
  if (!raw.trim()) return 'Required';
  const parsed = Number(raw);
  if (!Number.isInteger(parsed) || parsed < 1) return 'Enter a whole number';
  return undefined;
}

export function unitFormErrors(values: UnitFormValues): Partial<Record<keyof UnitFormValues, string>> {
  const errors: Partial<Record<keyof UnitFormValues, string>> = {};
  for (const field of REQUIRED_TEXT_FIELDS) {
    if (!String(values[field]).trim()) errors[field] = 'Required';
  }
  const numberError = unitNumberError(values.unitNumber);
  if (numberError) errors.unitNumber = numberError;
  return errors;
}

export function previewUnitDisplayName(values: UnitFormValues): string {
  return unitDisplayName({
    unitType: values.unitType.trim() || 'Unit',
    unitNumber: Number(values.unitNumber) || 0,
    city: values.city.trim() || 'City',
    state: values.state.trim() || 'ST',
    displayName: values.displayName,
  });
}

interface UnitFieldRule {
  key: string;
  fromForm: (values: UnitFormValues) => unknown;
  fromUnit: (unit: GqlUnit) => unknown;
}

const UNIT_FIELD_RULES: ReadonlyArray<UnitFieldRule> = [
  { key: 'unitType', fromForm: (values) => values.unitType.trim(), fromUnit: (unit) => unit.unitType },
  { key: 'unitNumber', fromForm: (values) => Number(values.unitNumber), fromUnit: (unit) => unit.unitNumber },
  { key: 'city', fromForm: (values) => values.city.trim(), fromUnit: (unit) => unit.city },
  { key: 'state', fromForm: (values) => values.state.trim(), fromUnit: (unit) => unit.state },
  {
    key: 'displayName',
    fromForm: (values) => values.displayName.trim() || null,
    fromUnit: (unit) => unit.displayName ?? null,
  },
  { key: 'timezone', fromForm: (values) => values.timezone, fromUnit: (unit) => unit.timezone },
  { key: 'splitDefault', fromForm: (values) => values.splitDefault, fromUnit: (unit) => unit.splitDefault },
  {
    key: 'councilNeedBasis',
    fromForm: (values) => values.councilNeedBasis,
    fromUnit: (unit) => unit.councilNeedBasis,
  },
];

export function changedUnitFields(values: UnitFormValues, unit: GqlUnit): Record<string, unknown> {
  const changes: Record<string, unknown> = {};
  for (const rule of UNIT_FIELD_RULES) {
    const next = rule.fromForm(values);
    if (!Object.is(next, rule.fromUnit(unit))) changes[rule.key] = next;
  }
  return changes;
}

export function createUnitInput(
  values: UnitFormValues,
  idempotencyKey: string,
  duplicateConfirmed: boolean,
): Record<string, unknown> {
  return {
    unitType: values.unitType.trim(),
    unitNumber: Number(values.unitNumber),
    city: values.city.trim(),
    state: values.state.trim(),
    timezone: values.timezone,
    splitDefault: values.splitDefault,
    councilNeedBasis: values.councilNeedBasis,
    displayName: values.displayName.trim() || null,
    duplicateConfirmed,
    idempotency: { idempotencyKey },
  };
}
