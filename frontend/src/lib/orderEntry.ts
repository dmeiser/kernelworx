/**
 * Pure validation, input builders, and types for the shared Order-entry form.
 */

import type { OrderFormState, LineItemInput } from '../hooks/useOrderForm';
import { MAX_QUANTITY } from './inventory';

/** The product fields an Order-entry line prices against. */
export interface OrderEntryProduct {
  productId: string;
  productName: string;
  price: number;
}

export interface PaymentMethodOption {
  name: string;
  qrCodeUrl?: string | null;
}

export interface AddressInput {
  street: string | null;
  city: string | null;
  state: string | null;
  zipCode: string | null;
}

export interface ValidationResult {
  isValid: boolean;
  error?: string;
  validLineItems: LineItemInput[];
}

export const PHONE_ERROR_MESSAGE = 'Phone number must be a valid 10-digit US number';

export function calculateTotal(lineItems: readonly LineItemInput[], products: readonly OrderEntryProduct[]): number {
  return lineItems.reduce((sum, item) => {
    const product = products.find((p) => p.productId === item.productId);
    return sum + (product?.price || 0) * item.quantity;
  }, 0);
}

function belowFulfilledFloor(item: LineItemInput): string | null {
  const fulfilled = item.fulfilledQuantity ?? 0;
  if (item.quantity > 0 && item.quantity < fulfilled) {
    const min = fulfilled.toLocaleString('en-US');
    return `Quantity must be at least ${min} (cannot be reduced below the fulfilled quantity of ${min}).`;
  }
  return null;
}

function lineQuantityRangeError(item: LineItemInput): string | null {
  if (!item.productId || item.quantity === 0) {
    return null;
  }
  if (item.quantity < 0 || item.quantity > MAX_QUANTITY) {
    return `Quantity must be between 1 and ${MAX_QUANTITY.toLocaleString('en-US')}.`;
  }
  return belowFulfilledFloor(item);
}

export function validateOrderForm(customerName: string, lineItems: LineItemInput[]): ValidationResult {
  if (!customerName.trim()) {
    return { isValid: false, error: 'Customer name is required', validLineItems: [] };
  }

  // Reject any selected line that violates the fulfilled floor or MAX_QUANTITY
  // instead of filtering it out and silently dropping it on updateOrder.
  for (const item of lineItems) {
    const rangeError = lineQuantityRangeError(item);
    if (rangeError) {
      return { isValid: false, error: rangeError, validLineItems: [] };
    }
  }

  const validLineItems = lineItems.filter((item) => item.productId && item.quantity > 0);
  if (validLineItems.length === 0) {
    return { isValid: false, error: 'At least one product is required', validLineItems: [] };
  }
  return { isValid: true, validLineItems };
}

/**
 * Check whether a phone number looks like a valid US phone.
 * Accepts 10 digits or 11 digits starting with 1, ignoring formatting chars.
 */
export function isValidPhoneNumber(phone: string): boolean {
  if (!phone.trim()) {
    return true;
  }
  const digits = phone.replace(/\D/g, '');
  return digits.length === 10 || (digits.length === 11 && digits.startsWith('1'));
}

/** Prefers "Cash" if available, otherwise uses the first method. */
export function getDefaultPaymentMethodName(paymentMethods: readonly PaymentMethodOption[]): string {
  const cashMethod = paymentMethods.find((m) => m.name === 'Cash');
  if (cashMethod) return 'Cash';
  return paymentMethods[0]?.name ?? '';
}

export function trimOrNull(value: string): string | null {
  const trimmed = value.trim();
  return trimmed || null;
}

export function buildAddressInput(formState: OrderFormState): AddressInput | null {
  const street = trimOrNull(formState.street);
  const city = trimOrNull(formState.city);
  const state = trimOrNull(formState.state);
  const zipCode = trimOrNull(formState.zipCode);
  if (!street && !city && !state && !zipCode) {
    return null;
  }
  // Backend validateAddress enforces field completeness and ZIP format on any
  // non-null address; null omits it on create and means "no change" on update.
  return { street, city, state, zipCode };
}

export function hasWriteInPermissions(permissions: readonly string[] | null | undefined): boolean {
  return permissions?.includes('WRITE') ?? false;
}

export function getQRModalData(selectedMethod: PaymentMethodOption | null): {
  qrCodeUrl: string | null;
  methodName: string;
} {
  return {
    qrCodeUrl: selectedMethod?.qrCodeUrl ?? null,
    methodName: selectedMethod?.name ?? '',
  };
}

export interface OrderEntryTestIds {
  customerName?: string;
  customerPhone?: string;
  street?: string;
  city?: string;
  state?: string;
  zipCode?: string;
  paymentMethod?: string;
  notes?: string;
  addLine?: string;
  lineProduct: (index: number) => string | undefined;
  lineQuantity: (index: number) => string | undefined;
  removeLine: (index: number) => string | undefined;
}

const NO_LINE_ID = (): string | undefined => undefined;

/** Fills unset line-id factories once so row renderers stay branch-free. */
export function resolveOrderEntryTestIds(partial?: Partial<OrderEntryTestIds>): OrderEntryTestIds {
  const ids = partial ?? {};
  return {
    ...ids,
    lineProduct: ids.lineProduct ?? NO_LINE_ID,
    lineQuantity: ids.lineQuantity ?? NO_LINE_ID,
    removeLine: ids.removeLine ?? NO_LINE_ID,
  };
}

export function paymentMethodForName(
  paymentMethods: readonly PaymentMethodOption[],
  name: string,
): PaymentMethodOption | null {
  return paymentMethods.find((m) => m.name === name) ?? null;
}
