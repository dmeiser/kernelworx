import { useState, useCallback, type Dispatch, type SetStateAction } from 'react';
import type { GqlAddress } from '../types';

export interface LineItemInput {
  productId: string;
  quantity: number;
  /** Raw text entered for quantity when the caller validates instead of coercing. */
  rawQuantity?: string;
  lineItemId?: string;
  fulfilledQuantity?: number;
}

export interface UseOrderFormOptions {
  /** Keep raw quantity input so callers can reject fractional, blank, or zero entries. */
  preserveRawQuantity?: boolean;
}

interface OrderLineItem {
  productId: string;
  quantity: number;
  lineItemId?: string | null;
  fulfilledQuantity?: number | null;
}

interface OrderData {
  orderId: string;
  customerName?: string;
  customerPhone?: string;
  customerAddress?: GqlAddress;
  paymentMethod?: string;
  notes?: string;
  lineItems: OrderLineItem[];
}

function parseStrictQuantity(value: string): number {
  const trimmed = value.trim();
  if (!/^\d+$/.test(trimmed)) return 0;
  const parsed = Number(trimmed);
  return parsed >= 1 && parsed <= 99999 ? parsed : 0;
}

function updateLineItemInArray(
  items: LineItemInput[],
  index: number,
  field: 'productId' | 'quantity',
  value: string,
  preserveRawQuantity = false,
): LineItemInput[] {
  const newItems = [...items];
  const updatedItem = { ...newItems[index] };
  // Extracted into a helper to keep this function's eslint complexity <= 5.
  const quantityUpdate = field === 'quantity' ? updateQuantity : () => {};
  quantityUpdate(updatedItem, value, preserveRawQuantity);
  if (field !== 'quantity') {
    updatedItem[field] = value;
  }
  newItems[index] = updatedItem;
  return newItems;
}

function updateQuantity(
  updatedItem: LineItemInput,
  value: string,
  preserveRawQuantity: boolean,
): void {
  if (preserveRawQuantity) {
    updatedItem.rawQuantity = value;
    updatedItem.quantity = parseStrictQuantity(value);
    return;
  }
  const parsed = parseInt(value, 10) || 1;
  // A fulfilled line cannot drop below its fulfilled count, so clamp typed
  // input to the floor the updateOrder mutation enforces anyway.
  const floor = Math.max(1, updatedItem.fulfilledQuantity ?? 0);
  updatedItem.quantity = Math.min(Math.max(floor, parsed), 99999);
}

function loadCustomerInfo(
  order: OrderData,
  setCustomerName: (v: string) => void,
  setCustomerPhone: (v: string) => void,
): void {
  setCustomerName(order.customerName ?? '');
  setCustomerPhone(order.customerPhone ?? '');
}

function getOrDefault(value: string | null | undefined): string {
  return value ?? '';
}

function loadAddressInfo(
  address: GqlAddress | undefined,
  setStreet: (v: string) => void,
  setCity: (v: string) => void,
  setState: (v: string) => void,
  setZipCode: (v: string) => void,
): void {
  const safeAddress = address ?? {};
  setStreet(getOrDefault(safeAddress.street));
  setCity(getOrDefault(safeAddress.city));
  setState(getOrDefault(safeAddress.state));
  setZipCode(getOrDefault(safeAddress.zipCode));
}

function mapLineItems(items: OrderLineItem[]): LineItemInput[] {
  return items.map((item) => ({
    productId: item.productId,
    quantity: item.quantity,
    ...(item.lineItemId ? { lineItemId: item.lineItemId } : {}),
    ...(item.fulfilledQuantity != null ? { fulfilledQuantity: item.fulfilledQuantity } : {}),
  }));
}

export interface OrderFormState {
  customerName: string;
  setCustomerName: (value: string) => void;
  customerPhone: string;
  setCustomerPhone: (value: string) => void;

  street: string;
  setStreet: (value: string) => void;
  city: string;
  setCity: (value: string) => void;
  state: string;
  setState: (value: string) => void;
  zipCode: string;
  setZipCode: (value: string) => void;

  paymentMethod: string;
  setPaymentMethod: Dispatch<SetStateAction<string>>;
  notes: string;
  setNotes: (value: string) => void;

  lineItems: LineItemInput[];
  addLineItem: () => void;
  removeLineItem: (index: number) => void;
  updateLineItem: (index: number, field: 'productId' | 'quantity', value: string) => void;

  loading: boolean;
  setLoading: (value: boolean) => void;
  error: string | null;
  setError: (value: string | null) => void;

  loadFromOrder: (order: OrderData) => void;
}

export function useOrderForm(options: UseOrderFormOptions = {}): OrderFormState {
  const { preserveRawQuantity = false } = options;
  const [customerName, setCustomerName] = useState('');
  const [customerPhone, setCustomerPhone] = useState('');

  const [street, setStreet] = useState('');
  const [city, setCity] = useState('');
  const [state, setState] = useState('');
  const [zipCode, setZipCode] = useState('');

  const [paymentMethod, setPaymentMethod] = useState('');
  const [notes, setNotes] = useState('');

  const [lineItems, setLineItems] = useState<LineItemInput[]>([{ productId: '', quantity: 1 }]);

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const addLineItem = useCallback(() => {
    setLineItems((prev) => [...prev, { productId: '', quantity: 1 }]);
  }, []);

  const removeLineItem = useCallback((index: number) => {
    setLineItems((prev) => prev.filter((_, i) => i !== index));
  }, []);

  const updateLineItem = useCallback(
    (index: number, field: 'productId' | 'quantity', value: string) => {
      setLineItems((prev) => updateLineItemInArray(prev, index, field, value, preserveRawQuantity));
    },
    [preserveRawQuantity],
  );

  const loadFromOrder = useCallback((order: OrderData) => {
    loadCustomerInfo(order, setCustomerName, setCustomerPhone);
    loadAddressInfo(order.customerAddress, setStreet, setCity, setState, setZipCode);
    setPaymentMethod(order.paymentMethod || 'CASH');
    setNotes(order.notes || '');
    setLineItems(mapLineItems(order.lineItems));
  }, []);

  return {
    customerName,
    setCustomerName,
    customerPhone,
    setCustomerPhone,
    street,
    setStreet,
    city,
    setCity,
    state,
    setState,
    zipCode,
    setZipCode,
    paymentMethod,
    setPaymentMethod,
    notes,
    setNotes,
    lineItems,
    addLineItem,
    removeLineItem,
    updateLineItem,
    loading,
    setLoading,
    error,
    setError,
    loadFromOrder,
  };
}
