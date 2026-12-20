export const RESERVED_NAMES = ['cash', 'check'] as const;

export const MAX_NAME_LENGTH = 50;

export function isReservedName(name: string): boolean {
  return RESERVED_NAMES.includes(name.toLowerCase() as (typeof RESERVED_NAMES)[number]);
}

export interface ValidationResult {
  valid: boolean;
  error: string | null;
}

/* eslint-disable complexity -- Sequential validation checks */
export function validatePaymentMethodName(
  name: string,
  existingNames: string[],
  currentName?: string,
): ValidationResult {
  const trimmed = name.trim();

  if (!trimmed) {
    return { valid: false, error: 'Name is required' };
  }

  if (trimmed.length > MAX_NAME_LENGTH) {
    return { valid: false, error: `Name must be ${MAX_NAME_LENGTH} characters or less` };
  }

  if (isReservedName(trimmed)) {
    return { valid: false, error: `"${trimmed}" is a reserved payment method name` };
  }

  if (currentName && trimmed.toLowerCase() === currentName.toLowerCase()) {
    return { valid: true, error: null };
  }

  const namesToCheck = currentName
    ? existingNames.filter((n) => n.toLowerCase() !== currentName.toLowerCase())
    : existingNames;

  if (namesToCheck.some((n) => n.toLowerCase() === trimmed.toLowerCase())) {
    return { valid: false, error: `A payment method named "${trimmed}" already exists` };
  }

  return { valid: true, error: null };
}
