import { describe, expect, it } from 'vitest';
import { validateOrderForm } from '../src/lib/orderEntry';

describe('validateOrderForm', () => {
  it('rejects empty and whitespace-only customer names', () => {
    expect(validateOrderForm('', [{ productId: 'PROD#caramel', quantity: 1 }])).toEqual({
      isValid: false,
      error: 'Customer name is required',
      validLineItems: [],
    });

    expect(validateOrderForm('   ', [{ productId: 'PROD#caramel', quantity: 1 }])).toEqual({
      isValid: false,
      error: 'Customer name is required',
      validLineItems: [],
    });
  });

  it('requires at least one valid product line item', () => {
    expect(
      validateOrderForm('Avery Buyer', [
        { productId: '', quantity: 1 },
        { productId: 'PROD#caramel', quantity: 0 },
      ]),
    ).toEqual({
      isValid: false,
      error: 'At least one product is required',
      validLineItems: [],
    });
  });

  it('accepts a valid customer name and keeps only valid line items', () => {
    expect(
      validateOrderForm('Avery Buyer', [
        { productId: 'PROD#caramel', quantity: 2 },
        { productId: '', quantity: 1 },
        { productId: 'PROD#butter', quantity: 0 },
      ]),
    ).toEqual({
      isValid: true,
      validLineItems: [{ productId: 'PROD#caramel', quantity: 2 }],
    });
  });
});
