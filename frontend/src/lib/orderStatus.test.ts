import { describe, expect, it } from 'vitest';
import { getOrderFulfillmentStatus, getOrderStatusPresentation } from './orderStatus';

describe('orderStatus', () => {
  it('formats payment status for table and receipt views', () => {
    expect(getOrderStatusPresentation('CONFIRMED')).toEqual({ color: 'success', label: 'Payment confirmed' });
    expect(getOrderStatusPresentation('NEW')).toEqual({ color: 'warning', label: 'New' });
    expect(getOrderStatusPresentation('NEW', 'receipt')).toEqual({
      color: 'warning',
      label: 'Awaiting payment confirmation',
    });
  });

  it('returns null fulfillment status for empty or zero-quantity orders', () => {
    expect(getOrderFulfillmentStatus([])).toBeNull();
    expect(getOrderFulfillmentStatus([{ quantity: 0, fulfilledQuantity: 0 }])).toBeNull();
  });

  it('treats missing, null, and negative fulfilledQuantity as unfulfilled', () => {
    expect(getOrderFulfillmentStatus([{ quantity: 2 }])).toEqual({
      state: 'UNFULFILLED',
      color: 'default',
      label: 'Unfulfilled',
      fulfilledQuantity: 0,
      totalQuantity: 2,
    });
    expect(getOrderFulfillmentStatus([{ quantity: 2, fulfilledQuantity: null }])).toMatchObject({
      state: 'UNFULFILLED',
      fulfilledQuantity: 0,
    });
    expect(getOrderFulfillmentStatus([{ quantity: 2, fulfilledQuantity: -1 }])).toMatchObject({
      state: 'UNFULFILLED',
      fulfilledQuantity: 0,
    });
  });

  it('reports partial fulfillment and clamps over-fulfilled lines so they do not mask unfulfilled lines', () => {
    expect(
      getOrderFulfillmentStatus([
        { quantity: 2, fulfilledQuantity: 5 },
        { quantity: 3, fulfilledQuantity: 0 },
      ]),
    ).toEqual({
      state: 'PARTIAL',
      color: 'info',
      label: 'Partially fulfilled (2/5)',
      fulfilledQuantity: 2,
      totalQuantity: 5,
    });
  });

  it('reports fulfilled when every line meets its ordered quantity', () => {
    expect(
      getOrderFulfillmentStatus([
        { quantity: 2, fulfilledQuantity: 2 },
        { quantity: 1, fulfilledQuantity: 1 },
      ]),
    ).toEqual({
      state: 'FULFILLED',
      color: 'success',
      label: 'Fulfilled',
      fulfilledQuantity: 3,
      totalQuantity: 3,
    });
  });
});
