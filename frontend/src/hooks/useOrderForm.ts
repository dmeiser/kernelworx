/**
 * Custom hook for managing order form state
 */

import { useState, useCallback, type Dispatch, type SetStateAction } from 'react';
import type { GqlAddress } from '../types';

export interface LineItemInput {
  productId: string;
  quantity: number;
  /** Stable id of an existing line; omit on new lines so the backend generates one. */
  lineItemId?: string;
  /** How much of this line's quantity has already been fulfilled from stock. */
  fulfilledQuantity?: number;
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

// ============================================================================
// Helper Functions
// ============================================================================

function updateLineItemInArray(
  items: LineItemInput[],
  index: number,
  field: 'productId' | 'quantity',
  value: string,
): LineItemInput[] {
  const newItems = [...items];
  const updatedItem = { ...newItems[index] };
  if (field === 'quantity') {
    const parsed = parseInt(value, 10) || 1;
    // A partially fulfilled line can never be dragged below what stock
    // already consumed for it.
    const floor = Math.max(1, updatedItem.fulfilledQuantity ?? 0);
    updatedItem[field] = Math.min(Math.max(floor, parsed), 99999);
  } else {
    updatedItem[field] = value;
  }
  newItems[index] = updatedItem;
  return newItems;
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
    lineItemId: item.lineItemId ?? undefined,
    fulfilledQuantity: item.fulfilledQuantity ?? 0,
  }));
}

// ============================================================================
// OrderFormState Interface
// ============================================================================

export interface OrderFormState {
  // Customer info
  customerName: string;
  setCustomerName: (value: string) => void;
  customerPhone: string;
  setCustomerPhone: (value: string) => void;

  // Address
  street: string;
  setStreet: (value: string) => void;
  city: string;
  setCity: (value: string) => void;
  state: string;
  setState: (value: string) => void;
  zipCode: string;
  setZipCode: (value: string) => void;

  // Payment
  paymentMethod: string;
  setPaymentMethod: Dispatch<SetStateAction<string>>;
  notes: string;
  setNotes: (value: string) => void;

  // Fulfillment (create mode only; new orders default to consuming scout
  // custody stock)
  consumeScoutCustody: boolean;
  setConsumeScoutCustody: (value: boolean) => void;

  // Line items
  lineItems: LineItemInput[];
  addLineItem: () => void;
  removeLineItem: (index: number) => void;
  updateLineItem: (index: number, field: 'productId' | 'quantity', value: string) => void;

  // Status
  loading: boolean;
  setLoading: (value: boolean) => void;
  error: string | null;
  setError: (value: string | null) => void;

  // Actions
  loadFromOrder: (order: OrderData) => void;
}

export function useOrderForm(): OrderFormState {
  // Customer info
  const [customerName, setCustomerName] = useState('');
  const [customerPhone, setCustomerPhone] = useState('');

  // Address
  const [street, setStreet] = useState('');
  const [city, setCity] = useState('');
  const [state, setState] = useState('');
  const [zipCode, setZipCode] = useState('');

  // Payment - default empty, set to the default payment method by OrderEditorPage when payment methods load
  const [paymentMethod, setPaymentMethod] = useState('');
  const [notes, setNotes] = useState('');

  // Fulfillment - new orders consume scout custody stock by default
  const [consumeScoutCustody, setConsumeScoutCustody] = useState(true);

  // Line items
  const [lineItems, setLineItems] = useState<LineItemInput[]>([{ productId: '', quantity: 1 }]);

  // Status
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const addLineItem = useCallback(() => {
    setLineItems((prev) => [...prev, { productId: '', quantity: 1 }]);
  }, []);

  const removeLineItem = useCallback((index: number) => {
    setLineItems((prev) => prev.filter((_, i) => i !== index));
  }, []);

  const updateLineItem = useCallback((index: number, field: 'productId' | 'quantity', value: string) => {
    setLineItems((prev) => updateLineItemInArray(prev, index, field, value));
  }, []);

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
    consumeScoutCustody,
    setConsumeScoutCustody,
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
