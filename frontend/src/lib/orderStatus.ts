export interface OrderStatusPresentation {
  color: 'warning' | 'success';
  label: string;
}

export interface OrderFulfillmentPresentation {
  state: 'UNFULFILLED' | 'PARTIAL' | 'FULFILLED';
  color: 'default' | 'info' | 'success';
  label: string;
  fulfilledQuantity: number;
  totalQuantity: number;
}

export type OrderStatusChipVariant = 'table' | 'receipt';

export const getOrderStatusPresentation = (
  status: string,
  variant: OrderStatusChipVariant = 'table',
): OrderStatusPresentation => {
  if (status === 'CONFIRMED') {
    return { color: 'success', label: 'Payment confirmed' };
  }
  return {
    color: 'warning',
    label: variant === 'receipt' ? 'Awaiting payment confirmation' : 'New',
  };
};

const clampedFulfilled = (quantity: number, fulfilledQuantity?: number | null): number =>
  Math.max(0, Math.min(quantity, fulfilledQuantity ?? 0));

export const getOrderFulfillmentStatus = (
  lineItems: readonly { quantity: number; fulfilledQuantity?: number | null }[],
): OrderFulfillmentPresentation | null => {
  const totalQuantity = lineItems.reduce((sum, item) => sum + item.quantity, 0);
  if (totalQuantity <= 0) return null;
  const fulfilledQuantity = lineItems.reduce(
    (sum, item) => sum + clampedFulfilled(item.quantity, item.fulfilledQuantity),
    0,
  );
  if (fulfilledQuantity >= totalQuantity) {
    return { state: 'FULFILLED', color: 'success', label: 'Fulfilled', fulfilledQuantity, totalQuantity };
  }
  if (fulfilledQuantity > 0) {
    return {
      state: 'PARTIAL',
      color: 'info',
      label: `Partially fulfilled (${fulfilledQuantity}/${totalQuantity})`,
      fulfilledQuantity,
      totalQuantity,
    };
  }
  return { state: 'UNFULFILLED', color: 'default', label: 'Unfulfilled', fulfilledQuantity, totalQuantity };
};

export default getOrderStatusPresentation;
