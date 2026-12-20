export const MAX_PUBLIC_QUANTITY = 99;

export const MAX_BUYER_NOTES_LENGTH = 500;

export const MAX_EMAIL_LENGTH = 254;
export const MAX_ADDRESS_FIELD_LENGTH = 400;

export function addressStarted(
  address:
    | {
        street?: string;
        city?: string;
        state?: string;
        zipCode?: string;
      }
    | null
    | undefined,
): boolean {
  if (!address) {
    return false;
  }
  return [address.street, address.city, address.state, address.zipCode].some((field) => Boolean(field?.trim()));
}

export interface PublicOrderAddressForm {
  street: string;
  city: string;
  state: string;
  zipCode: string;
}

export type PublicOrderAddressFieldErrors = Partial<Record<keyof PublicOrderAddressForm, string>>;

export interface PublicOrderFieldErrors {
  firstName?: string;
  lastName?: string;
  phone?: string;
  email?: string;
  address?: string;
  addressFields?: PublicOrderAddressFieldErrors;
  lineItems?: string;
  paymentMethod?: string;
  notes?: string;
}

export interface PublicOrderFormState {
  firstName: string;
  lastName: string;
  phone: string;
  email: string;
  address: {
    street: string;
    city: string;
    state: string;
    zipCode: string;
  };
  lineItems: Record<string, number>;
  paymentMethod: string;
  notes: string;
}

export function normalizeUsPhone(raw: string): string | null {
  const digits = raw.replace(/\D/g, '');
  const national = digits.length === 11 && digits.startsWith('1') ? digits.slice(1) : digits;
  return national.length === 10 ? national : null;
}

export function zipCodeIsValid(raw: string): boolean {
  const digits = raw.replace(/\D/g, '');
  return digits.length === 5 || digits.length === 9;
}

const ADDRESS_FIELDS: (keyof PublicOrderAddressForm)[] = ['street', 'city', 'state', 'zipCode'];

export function emailShapeIsValid(raw: string): boolean {
  const parts = raw.trim().split('@');
  if (parts.length !== 2 || parts[0] === '') {
    return false;
  }
  const domainLabels = parts[1].split('.');
  return domainLabels.length >= 2 && domainLabels.every((label) => label !== '');
}

function validateAddressCompleteness(form: PublicOrderFormState, errors: PublicOrderFieldErrors): void {
  const missing = ADDRESS_FIELDS.filter((field) => !form.address[field].trim());
  if (missing.length > 0) {
    errors.address = `Address is missing required fields: ${missing.join(', ')}`;
    const fieldErrors: PublicOrderAddressFieldErrors = {};
    missing.forEach((field) => {
      fieldErrors[field] = 'Required once an address is started.';
    });
    errors.addressFields = fieldErrors;
    return;
  }
  if (!zipCodeIsValid(form.address.zipCode)) {
    errors.address = 'ZIP code must be 5 or 9 digits';
    errors.addressFields = { zipCode: 'ZIP code must be 5 or 9 digits' };
    return;
  }

  const overlong = ADDRESS_FIELDS.filter((field) => form.address[field].trim().length > MAX_ADDRESS_FIELD_LENGTH);
  if (overlong.length > 0) {
    const message = `Address fields must be at most ${MAX_ADDRESS_FIELD_LENGTH} characters`;
    errors.address = message;
    errors.addressFields = overlong.reduce((acc, field) => {
      acc[field] = message;
      return acc;
    }, {} as PublicOrderAddressFieldErrors);
  }
}

function validateOptionalEmail(form: PublicOrderFormState, errors: PublicOrderFieldErrors): void {
  const email = form.email.trim();
  if (!email) {
    return;
  }
  if (email.length > MAX_EMAIL_LENGTH) {
    errors.email = `Email address must be at most ${MAX_EMAIL_LENGTH} characters`;
    return;
  }
  if (!emailShapeIsValid(email)) {
    errors.email = 'Email address is not valid';
  }
}

function validateProvidedPhone(form: PublicOrderFormState, errors: PublicOrderFieldErrors): void {
  if (normalizeUsPhone(form.phone) === null) {
    errors.phone = 'Phone number must be a valid 10-digit US number';
  }
}

function validateContactRequirement(form: PublicOrderFormState, errors: PublicOrderFieldErrors): void {
  const hasPhone = Boolean(form.phone.trim());
  const hasAddress = addressStarted(form.address);
  if (!hasPhone && !hasAddress) {
    errors.phone = 'Phone number or a complete address is required';
    errors.address = 'Phone or a complete address is required';
    return;
  }
  if (hasPhone) {
    validateProvidedPhone(form, errors);
  }
  if (hasAddress) {
    validateAddressCompleteness(form, errors);
  }
}

function hasPositiveLineItems(lineItems: Record<string, number>): boolean {
  return Object.values(lineItems).some((quantity) => quantity > 0);
}

function fieldErrorsAreEmpty(errors: PublicOrderFieldErrors): boolean {
  const scalarErrors = [
    errors.firstName,
    errors.lastName,
    errors.phone,
    errors.email,
    errors.address,
    errors.lineItems,
    errors.paymentMethod,
    errors.notes,
  ];
  return scalarErrors.every((error) => error === undefined) && Object.keys(errors.addressFields ?? {}).length === 0;
}

export function validatePublicOrderForm(form: PublicOrderFormState): {
  isValid: boolean;
  errors: PublicOrderFieldErrors;
} {
  const errors: PublicOrderFieldErrors = {};

  if (!form.firstName.trim()) {
    errors.firstName = 'First name is required';
  }
  if (!form.lastName.trim()) {
    errors.lastName = 'Last name is required';
  }
  validateContactRequirement(form, errors);
  validateOptionalEmail(form, errors);
  if (!hasPositiveLineItems(form.lineItems)) {
    errors.lineItems = 'At least one product with quantity greater than zero is required';
  }
  if (!form.paymentMethod.trim()) {
    errors.paymentMethod = 'Payment method is required';
  }

  return {
    isValid: fieldErrorsAreEmpty(errors),
    errors,
  };
}
