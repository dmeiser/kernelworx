
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  BUYER_EMAIL_MAX_CHARS,
  BUYER_NAME_MAX_CHARS,
  BUYER_PHONE_MAX_CHARS,
  MAX_MONEY_CENTS,
  MAX_PRODUCT_NAME_LENGTH,
  OTHER_DETAILS_MAX_CHARS,
  SALE_REASON_MAX_CHARS,
  SPLIT_PAYMENT_TOOLTIP,
  acceptsSaleEntry,
  closeReasonLabel,
  correctionPlan,
  defaultSaleAt,
  emptySalePlan,
  formatCents,
  fulfillmentPlan,
  fulfillmentSources,
  isBuiltInMethod,
  isDraftOnly,
  isOtherMethodOption,
  noticesOf,
  otherDetailsError,
  paymentMethodCode,
  paymentMethodCodeOf,
  paymentMethodOptions,
  reservationPlan,
  reservationTargetOf,
  saleAtWindowError,
  salePlan,
  saleReasonError,
  saleStatusLabel,
  unitPriceCents,
  validateSaleLine,
  weOweLineError,
  weOweStatusLabel,
  type ExistingLine,
} from '../src/lib/saleDesk';
import type { GqlUnitPaymentMethod, GqlWeOweObligationFieldsFragment } from '../src/types/graphql-generated';

const CATALOG = [
  { productId: 'PROD#caramel', productName: 'Caramel', price: 10 },
  { productId: 'PROD#butter', productName: 'Butter', price: 12.5 },
];

function obligation(overrides: Partial<GqlWeOweObligationFieldsFragment> = {}): GqlWeOweObligationFieldsFragment {
  return {
    __typename: 'WeOweObligation',
    weOweId: 'WEOWE#1',
    unitCampaignId: 'UNITCAMP#pack-3149-fall',
    showAndSellId: 'SSE#library',
    saleId: 'SALE#1',
    lineItemId: 'LINE#1',
    buyerName: 'Avery',
    productId: 'PROD#caramel',
    productNameSnapshot: 'Caramel',
    originalQty: 3,
    fulfilledQty: 0,
    cancelledQty: 0,
    reservedQty: 0,
    remainingQty: 3,
    uncoveredQty: 3,
    valueCentsSnapshot: 300,
    status: 'OPEN',
    closeReason: null,
    version: 1,
    createdAt: '2026-03-28T15:00:00.000Z',
    closedAt: null,
    ...overrides,
  };
}

function method(overrides: Partial<GqlUnitPaymentMethod> = {}): GqlUnitPaymentMethod {
  return {
    __typename: 'UnitPaymentMethod',
    paymentMethodId: 'CASH',
    unitId: 'UNIT#pack-3149',
    displayName: 'Cash',
    createdAt: null,
    updatedAt: null,
    createdByAccountId: null,
    isActive: true,
    ...overrides,
  } as GqlUnitPaymentMethod;
}

describe('sale entry state and instant', () => {
  it('accepts entry only while live or reopened, and treats reopened as draft-only', () => {
    expect(acceptsSaleEntry('SCHEDULED')).toBe(false);
    expect(acceptsSaleEntry('ACTIVE')).toBe(true);
    expect(acceptsSaleEntry('ENDED')).toBe(true);
    expect(acceptsSaleEntry('FINALIZED')).toBe(false);
    expect(acceptsSaleEntry('REOPENED')).toBe(true);
    expect(acceptsSaleEntry('CANCELLED')).toBe(false);
    expect(isDraftOnly('REOPENED')).toBe(true);
    expect(isDraftOnly('ACTIVE')).toBe(false);
  });

  it('starts the sale-at box inside the event interval', () => {
    const event = { startAt: '2026-03-28T15:00:00.000Z', endAt: '2026-03-28T18:30:00.000Z' };
    const now = new Date('2026-03-28T16:00:00.000Z');
    expect(defaultSaleAt(event, now)).toBe('2026-03-28T16:00:00.000Z');
    const early = new Date('2026-03-28T14:00:00.000Z');
    expect(defaultSaleAt(event, early)).toBe('2026-03-28T15:00:00.000Z');
    const late = new Date('2026-03-28T19:00:00.000Z');
    expect(defaultSaleAt(event, late)).toBe('2026-03-28T18:30:00.000Z');
  });

  it('refuses a sale instant outside the interval', () => {
    const event = { startAt: '2026-03-28T15:00:00.000Z', endAt: '2026-03-28T18:30:00.000Z' };
    expect(saleAtWindowError(new Date('2026-03-28T14:59:59.000Z'), event)).toContain('before this Show & Sell started');
    expect(saleAtWindowError(new Date('2026-03-28T18:30:01.000Z'), event)).toContain('after this Show & Sell ended');
    expect(saleAtWindowError(new Date('2026-03-28T16:00:00.000Z'), event)).toBeNull();
    expect(saleAtWindowError(null, event)).toContain('Enter when the sale happened');
  });
});

describe('payment method options', () => {
  it('offers built-ins and active customs, and never a retired custom', () => {
    const options = paymentMethodOptions([
      method({ paymentMethodId: 'CASH', displayName: 'Cash' }),
      method({ paymentMethodId: 'CHECK', displayName: 'Check' }),
      method({ paymentMethodId: 'CUSTOM#1', displayName: 'Venmo', createdAt: '2026-01-01T00:00:00.000Z', isActive: true }),
      method({ paymentMethodId: 'CUSTOM#2', displayName: 'Retired Pay', createdAt: '2026-01-01T00:00:00.000Z', isActive: false }),
    ]);
    expect(options.map((option) => option.value)).toEqual(['CASH', 'CHECK', 'CUSTOM:CUSTOM#1']);
    expect(options.map((option) => option.label)).toContain('Venmo');
    expect(options.find((option) => option.value === 'CASH')?.isBuiltIn).toBe(true);
    expect(options.find((option) => option.value === 'CUSTOM:CUSTOM#1')?.isBuiltIn).toBe(false);
  });

  it('flags the Other method only by code', () => {
    const options = paymentMethodOptions([
      method({ paymentMethodId: 'OTHER', displayName: 'Other' }),
      method({ paymentMethodId: 'CASH', displayName: 'Cash' }),
    ]);
    expect(options.find((option) => option.value === 'OTHER')?.isOther).toBe(true);
    expect(options.find((option) => option.value === 'CASH')?.isOther).toBe(false);
  });

  it('recognises the Other option only by its selected value (PAY-05)', () => {
    const options = paymentMethodOptions([
      method({ paymentMethodId: 'OTHER', displayName: 'Other' }),
      method({ paymentMethodId: 'CASH', displayName: 'Cash' }),
    ]);
    expect(isOtherMethodOption(options, 'OTHER')).toBe(true);
    expect(isOtherMethodOption(options, 'CASH')).toBe(false);
    expect(isOtherMethodOption(options, undefined)).toBe(false);
    expect(isOtherMethodOption([], 'OTHER')).toBe(false);
    expect(SPLIT_PAYMENT_TOOLTIP).toContain('split payments');
    expect(SPLIT_PAYMENT_TOOLTIP).toContain('Other');
  });

  it('uses the server-side ceilings verbatim, without a browser-only smaller one', () => {
    expect(OTHER_DETAILS_MAX_CHARS).toBe(250);
    expect(BUYER_NAME_MAX_CHARS).toBe(200);
    expect(BUYER_PHONE_MAX_CHARS).toBe(40);
    expect(BUYER_EMAIL_MAX_CHARS).toBe(254);
    expect(SALE_REASON_MAX_CHARS).toBe(500);
  });

  it('validates Other-method details with one shared rule for entry and correction', () => {
    expect(otherDetailsError(false, '')).toBeNull();
    expect(otherDetailsError(false, 'x'.repeat(OTHER_DETAILS_MAX_CHARS + 1))).toBeNull();
    expect(otherDetailsError(true, '')).toBe('Describe how the buyer paid');
    expect(otherDetailsError(true, '   ')).toBe('Describe how the buyer paid');
    expect(otherDetailsError(true, '  ' + 'x'.repeat(OTHER_DETAILS_MAX_CHARS) + '  ')).toBeNull();
    expect(otherDetailsError(true, 'x'.repeat(OTHER_DETAILS_MAX_CHARS + 1))).toBe(
      `Other details may not exceed ${OTHER_DETAILS_MAX_CHARS} characters.`,
    );
  });

  it('validates correction and void reasons against SALE_REASON_MAX_CHARS', () => {
    expect(saleReasonError('', 'corrected')).toBe('Say why the sale is being corrected.');
    expect(saleReasonError('   ', 'voided')).toBe('Say why the sale is being voided.');
    expect(saleReasonError('  ' + 'r'.repeat(SALE_REASON_MAX_CHARS) + '  ', 'corrected')).toBeNull();
    expect(saleReasonError('r'.repeat(SALE_REASON_MAX_CHARS + 1), 'voided')).toBe(
      `The reason may not exceed ${SALE_REASON_MAX_CHARS} characters.`,
    );
  });

  it('names the code a selection carries, or refuses an unknown one', () => {
    const options = paymentMethodOptions([method({ paymentMethodId: 'CASH', displayName: 'Cash' })]);
    expect(paymentMethodCode(options, 'CASH')).toBe('CASH');
    expect(paymentMethodCode(options, 'OTHER')).toBeNull();
    expect(paymentMethodCode(options, undefined)).toBeNull();
  });
});

describe('sale lines', () => {
  it('refuses a line with no product, and the whole batch for one bad line', () => {
    expect(salePlan([{ productId: '', immediateQty: '1', weOweQty: '' }], CATALOG).error).toContain('Choose a product');
    const result = salePlan(
      [
        { productId: 'PROD#caramel', immediateQty: '1', weOweQty: '2' },
        { productId: 'PROD#butter', immediateQty: '1.5', weOweQty: '' },
      ],
      CATALOG,
    );
    expect(result.error).toContain('whole number');
    expect(result.lines).toEqual([]);
  });

  it('refuses a line with nothing to hand over or owe', () => {
    expect(salePlan([{ productId: 'PROD#caramel', immediateQty: '', weOweQty: '' }], CATALOG).error).toContain('at least one item');
  });

  it('prices a line at the whole quantity, handed over plus owed', () => {
    const plan = salePlan([{ productId: 'PROD#butter', immediateQty: '1', weOweQty: '1' }], CATALOG);
    expect(plan.error).toBeNull();
    expect(plan.lines).toEqual([{ productId: 'PROD#butter', immediateQty: 1, weOweQty: 1, subtotalCents: 2500 }]);
    expect(plan.totalCents).toBe(2500);
  });

  it('refuses an empty batch rather than sending zero lines', () => {
    expect(salePlan([], CATALOG).error).toContain('at least one line');
  });

  it('caps each line quantity at the 1,000,000 backend maximum on sale and correction lines', () => {
    expect(validateSaleLine({ productId: 'PROD#caramel', immediateQty: '1000001', weOweQty: '' }, CATALOG)).toEqual({
      error: expect.stringContaining('1,000,000'),
    });
    expect(
      validateSaleLine({ productId: 'PROD#caramel', immediateQty: '3000000000', weOweQty: '1' }, CATALOG),
    ).toEqual({ error: expect.stringContaining('1,000,000') });
    expect(validateSaleLine({ productId: 'PROD#caramel', immediateQty: '', weOweQty: '1000001' }, CATALOG)).toEqual({
      error: expect.stringContaining('1,000,000'),
    });
    const dimeCatalog = [{ productId: 'PROD#dime', productName: 'Dime', price: 0.1 }];
    expect(validateSaleLine({ productId: 'PROD#dime', immediateQty: '1000000', weOweQty: '' }, dimeCatalog)).toEqual({
      line: { productId: 'PROD#dime', immediateQty: 1000000, weOweQty: 0, subtotalCents: 10_000_000 },
    });

    const plan = correctionPlan([], [{ productId: 'PROD#butter', immediateQty: '1000001', weOweQty: '' }], CATALOG);
    expect(plan.error).toEqual(expect.stringContaining('1,000,000'));
  });

  it('caps line subtotals and summed sale totals at MAX_MONEY_CENTS', () => {
    expect(validateSaleLine({ productId: 'PROD#caramel', immediateQty: '100001', weOweQty: '' }, CATALOG)).toEqual({
      error: expect.any(String),
    });
    const exact = validateSaleLine({ productId: 'PROD#caramel', immediateQty: '100000', weOweQty: '' }, CATALOG);
    expect(exact).toEqual({
      line: { productId: 'PROD#caramel', immediateQty: 100000, weOweQty: 0, subtotalCents: MAX_MONEY_CENTS },
    });

    const pricey = [{ productId: 'PROD#big', productName: 'Big', price: 600_000 }];
    const summed = salePlan(
      [
        { productId: 'PROD#big', immediateQty: '1', weOweQty: '' },
        { productId: 'PROD#big', immediateQty: '1', weOweQty: '' },
      ],
      pricey,
    );
    expect(summed.error).toEqual(expect.any(String));
    expect(summed.lines).toEqual([]);
  });

  it('requires the buyer name only for lines that owe', () => {
    const owing = salePlan([{ productId: 'PROD#caramel', immediateQty: '0', weOweQty: '2' }], CATALOG);
    expect(weOweLineError(owing.lines, '', true)).toContain('buyer name');
    expect(weOweLineError(owing.lines, 'Avery', true)).toBeNull();
    const immediate = salePlan([{ productId: 'PROD#caramel', immediateQty: '2', weOweQty: '' }], CATALOG);
    expect(weOweLineError(immediate.lines, '', false)).toBeNull();
  });

  it('refuses We Owe on an event that does not offer it', () => {
    const owing = salePlan([{ productId: 'PROD#caramel', immediateQty: '0', weOweQty: '2' }], CATALOG);
    expect(weOweLineError(owing.lines, 'Avery', false)).toContain('does not offer We Owe');
  });
});

describe('correction plan', () => {
  const existing: ExistingLine[] = [
    { lineItemId: 'LINE#1', productId: 'PROD#caramel', productNameSnapshot: 'Caramel', immediateQty: 2, weOweQty: 3 },
    { lineItemId: 'LINE#2', productId: 'PROD#butter', productNameSnapshot: 'Butter', immediateQty: 1, weOweQty: 0 },
  ];

  it('sends every kept line whole and reports the lines it omits', () => {
    const plan = correctionPlan(existing, [{ lineItemId: 'LINE#1', productId: 'PROD#caramel', immediateQty: '1', weOweQty: '2' }], CATALOG);
    expect(plan.error).toBeNull();
    expect(plan.lines).toEqual([{ lineItemId: 'LINE#1', productId: 'PROD#caramel', immediateQty: 1, weOweQty: 2 }]);
    expect(plan.omitted.map((line) => line.lineItemId)).toEqual(['LINE#2']);
  });

  it('refuses a line that names another product', () => {
    const plan = correctionPlan(existing, [{ lineItemId: 'LINE#1', productId: 'PROD#butter', immediateQty: '2', weOweQty: '1' }], CATALOG);
    expect(plan.error).toContain('keeps the product it sold');
  });

  it('refuses a kept line below its fulfilled quantity', () => {
    const obligations = [obligation({ lineItemId: 'LINE#1', fulfilledQty: 2, reservedQty: 0, remainingQty: 1 })];
    const plan = correctionPlan(existing, [{ lineItemId: 'LINE#1', productId: 'PROD#caramel', immediateQty: '1', weOweQty: '1' }], CATALOG, obligations);
    expect(plan.error).toBe(
      'Caramel: 2 units are already fulfilled; a correction cannot take back stock the buyer has.',
    );

    const single = [obligation({ lineItemId: 'LINE#1', fulfilledQty: 1, reservedQty: 0, remainingQty: 2 })];
    const singlePlan = correctionPlan(existing, [{ lineItemId: 'LINE#1', productId: 'PROD#caramel', immediateQty: '1', weOweQty: '0' }], CATALOG, single);
    expect(singlePlan.error).toBe(
      'Caramel: 1 unit is already fulfilled; a correction cannot take back stock the buyer has.',
    );
  });

  it('refuses a kept line above the quantity it was entered with', () => {
    const plan = correctionPlan(existing, [{ lineItemId: 'LINE#1', productId: 'PROD#caramel', immediateQty: '1', weOweQty: '4' }], CATALOG);
    expect(plan.error).toContain('cannot exceed the 3 it was entered with');
  });

  it('refuses a line that names an id the sale does not carry', () => {
    const plan = correctionPlan(existing, [{ lineItemId: 'LINE#nope', productId: 'PROD#caramel', immediateQty: '1', weOweQty: '0' }], CATALOG);
    expect(plan.error).toContain('not on this sale');
  });

  it('sends a supplemental line with no id and a catalog product', () => {
    const plan = correctionPlan(existing, [{ productId: 'PROD#butter', immediateQty: '1', weOweQty: '1' }], CATALOG);
    expect(plan.error).toBeNull();
    expect(plan.lines).toEqual([{ productId: 'PROD#butter', immediateQty: 1, weOweQty: 1 }]);
  });

  it('refuses an empty correction rather than sending zero lines', () => {
    const plan = correctionPlan(existing, [], CATALOG);
    expect(plan.error).toContain('at least one line');
    expect(plan.lines).toEqual([]);
    expect(plan.omitted).toEqual([]);
  });

  it('refuses to omit a line whose We Owe the buyer already holds', () => {
    const obligations = [obligation({ lineItemId: 'LINE#2', fulfilledQty: 1, reservedQty: 0, remainingQty: 0 })];
    const plan = correctionPlan(
      existing,
      [{ lineItemId: 'LINE#1', productId: 'PROD#caramel', immediateQty: '2', weOweQty: '3' }],
      CATALOG,
      obligations,
    );
    expect(plan.error).toBe(
      'Butter: 1 unit is already fulfilled; a correction cannot cancel a We Owe the buyer holds.',
    );
    expect(plan.lines).toEqual([]);
    expect(plan.omitted).toEqual([]);

    const plural = [obligation({ lineItemId: 'LINE#2', fulfilledQty: 2, reservedQty: 0, remainingQty: 0 })];
    const pluralPlan = correctionPlan(
      existing,
      [{ lineItemId: 'LINE#1', productId: 'PROD#caramel', immediateQty: '2', weOweQty: '3' }],
      CATALOG,
      plural,
    );
    expect(pluralPlan.error).toBe(
      'Butter: 2 units are already fulfilled; a correction cannot cancel a We Owe the buyer holds.',
    );
  });

  it('explains fulfilled We Owe refusals without spec codes', () => {
    const obligations = [
      obligation({ lineItemId: 'LINE#1', fulfilledQty: 2, reservedQty: 0, remainingQty: 1 }),
      obligation({ lineItemId: 'LINE#2', fulfilledQty: 1, reservedQty: 0, remainingQty: 0 }),
    ];
    const reduced = correctionPlan(
      existing,
      [
        { lineItemId: 'LINE#1', productId: 'PROD#caramel', immediateQty: '1', weOweQty: '1' },
        { lineItemId: 'LINE#2', productId: 'PROD#butter', immediateQty: '1', weOweQty: '0' },
      ],
      CATALOG,
      obligations,
    );
    expect(reduced.error).toBe(
      'Caramel: 2 units are already fulfilled; a correction cannot take back stock the buyer has.',
    );

    const omitted = correctionPlan(
      existing,
      [{ lineItemId: 'LINE#1', productId: 'PROD#caramel', immediateQty: '2', weOweQty: '3' }],
      CATALOG,
      obligations,
    );
    expect(omitted.error).toBe(
      'Butter: 1 unit is already fulfilled; a correction cannot cancel a We Owe the buyer holds.',
    );
  });
});

describe('We Owe rules', () => {
  it('reads an empty target as the reservation already held', () => {
    expect(reservationTargetOf('', obligation({ reservedQty: 2 }))).toBe(2);
    expect(reservationTargetOf(' 3 ', obligation({ reservedQty: 2 }))).toBe(3);
    expect(reservationTargetOf('-1', obligation({ reservedQty: 2 }))).toBeNull();
    expect(reservationTargetOf('4', obligation({ reservedQty: 2, remainingQty: 3 }))).toBeNull();
  });

  it('plans a release, a new hold, an unchanged blank target, and the zero release', () => {
    const held = obligation({ reservedQty: 2, remainingQty: 3 });
    expect(reservationPlan('', held)).toEqual({ target: 2, error: null, current: 2, isRelease: false });
    expect(reservationPlan('   ', held)).toEqual({ target: 2, error: null, current: 2, isRelease: false });
    expect(reservationPlan('1', held).isRelease).toBe(true);
    expect(reservationPlan('0', held).isRelease).toBe(true);
    expect(reservationPlan('3', held).isRelease).toBe(false);
    const empty = obligation({ reservedQty: 0, remainingQty: 3 });
    expect(reservationPlan('0', empty).isRelease).toBe(false);
    expect(reservationPlan('abc', empty).error).toBe('Enter a whole number of units.');
    expect(reservationPlan('-1', empty).error).toBe('Enter a whole number of units.');
    expect(reservationPlan('4', empty).error).toContain('owes 3 more');
  });

  it('bounds fulfillment by the source and the remaining quantity', () => {
    const reserved = obligation({ reservedQty: 2, remainingQty: 3, uncoveredQty: 1 });
    expect(fulfillmentPlan('2', 'KERNEL_STOCK', reserved)).toMatchObject({ quantity: 2, maxBySource: 2, blocked: false });
    expect(fulfillmentPlan('3', 'KERNEL_STOCK', reserved).error).toBe(
      'Only 2 units are reserved for this obligation; release the reservation first or enter the uncovered portion as a separate fulfillment using "Direct from Council (uncovered)".',
    );
    const singleReserved = obligation({ reservedQty: 1, remainingQty: 3, uncoveredQty: 2 });
    expect(fulfillmentPlan('2', 'KERNEL_STOCK', singleReserved).error).toBe(
      'Only 1 unit is reserved for this obligation; release the reservation first or enter the uncovered portion as a separate fulfillment using "Direct from Council (uncovered)".',
    );
    expect(fulfillmentPlan('1', 'EXTERNAL_COUNCIL', reserved).quantity).toBe(1);
    expect(fulfillmentPlan('2', 'EXTERNAL_COUNCIL', reserved).error).toContain('Only 1 is uncovered');
    expect(fulfillmentPlan('0', 'KERNEL_STOCK', reserved).error).toBe('Enter at least one unit to fulfill.');
    expect(fulfillmentPlan('4', 'EXTERNAL_COUNCIL', reserved).error).toContain('owes 3 more');
    expect(fulfillmentPlan('x', 'KERNEL_STOCK', reserved).error).toBe('Enter a whole number of units to fulfill.');
  });

  it('offers the sources an obligation can draw on, in order', () => {
    expect(fulfillmentSources(obligation({ reservedQty: 2, uncoveredQty: 1 }))).toEqual(['KERNEL_STOCK', 'EXTERNAL_COUNCIL']);
    expect(fulfillmentSources(obligation({ reservedQty: 0, uncoveredQty: 1 }))).toEqual(['EXTERNAL_COUNCIL']);
    expect(fulfillmentSources(obligation({ reservedQty: 0, uncoveredQty: 0 }))).toEqual([]);
  });

  it('labels status and close reason in words', () => {
    expect(closeReasonLabel('FULFILLED')).toBe('Fulfilled');
    expect(closeReasonLabel('CANCELLED')).toBe('Cancelled');
    expect(closeReasonLabel(null)).toBe('');
    expect(weOweStatusLabel('OPEN')).toBe('Open');
    expect(weOweStatusLabel('CLOSED')).toBe('Closed');
    expect(saleStatusLabel('ACTIVE')).toBe('Active');
    expect(saleStatusLabel('VOIDED')).toBe('Voided');
    expect(saleStatusLabel('OTHER')).toBe('OTHER');
  });

  it('shows the server’s over-assignment warnings without duplicating or leaking raw product IDs', () => {
    const names = new Map([['PROD#caramel', 'Caramel Corn']]);
    expect(noticesOf([{ productId: 'PROD#caramel', message: '3 more Kernels sold than were allocated' }])).toEqual([
      '3 more Kernels sold than were allocated',
    ]);
    expect(noticesOf([{ productId: 'PRODUCT#1', message: 'Caramel Corn: 6 units are assigned' }])).toEqual([
      'Caramel Corn: 6 units are assigned',
    ]);
    expect(
      noticesOf([{ productId: 'PROD#caramel', message: 'Caramel Corn: 6 Kernels are assigned' }], names),
    ).toEqual(['Caramel Corn: 6 Kernels are assigned']);
    expect(
      noticesOf([{ productId: 'PROD#caramel', message: 'PROD#caramel: 6 Kernels are assigned' }], names),
    ).toEqual(['Caramel Corn: 6 Kernels are assigned']);
    expect(noticesOf([{ productId: 'PROD#caramel', message: 'Over-assigned.' }], names)).toEqual([
      'Caramel Corn: Over-assigned.',
    ]);
    expect(
      noticesOf([{ productId: 'PROD#caramel', message: 'Caramel: 6 Kernels are assigned' }], names),
    ).toEqual(['Caramel: 6 Kernels are assigned']);
    expect(
      noticesOf([{ productId: 'PROD#caramel', message: 'PROD#caramel: 6 Kernels are assigned' }]),
    ).toEqual(['6 Kernels are assigned']);
    expect(noticesOf(undefined)).toEqual([]);
    expect(noticesOf([])).toEqual([]);
  });

  it('refuses a fulfillment a source cannot cover at all', () => {
    const nothingHeld = obligation({ reservedQty: 0, uncoveredQty: 4, remainingQty: 4 });
    expect(fulfillmentPlan('1', 'KERNEL_STOCK', nothingHeld).error).toContain('release the reservation first');
    const allCovered = obligation({ reservedQty: 4, uncoveredQty: 0, remainingQty: 4 });
    expect(fulfillmentPlan('1', 'EXTERNAL_COUNCIL', allCovered).error).toContain('release the reservation on the covered portion');
    expect(fulfillmentPlan('0', 'KERNEL_STOCK', nothingHeld)).toMatchObject({ quantity: null, blocked: true, maxBySource: 0 });
  });
});

describe('money and method codes', () => {
  it('writes money the way the desk reads it, including a negative discrepancy', () => {
    expect(formatCents(0)).toBe('$0.00');
    expect(formatCents(5)).toBe('$0.05');
    expect(formatCents(123_456)).toBe('$1,234.56');
    expect(formatCents(-500)).toBe('-$5.00');
  });

  it('codes a built-in by its own code and a custom method by its id', () => {
    expect(isBuiltInMethod(method({ paymentMethodId: 'CASH', createdAt: null }))).toBe(true);
    expect(paymentMethodCodeOf(method({ paymentMethodId: 'CASH', createdAt: null }))).toBe('CASH');
    const custom = method({ paymentMethodId: 'CUSTOM#1', displayName: 'Venmo', createdAt: '2026-01-01T00:00:00.000Z' });
    expect(isBuiltInMethod(custom)).toBe(false);
    expect(paymentMethodCodeOf(custom)).toBe('CUSTOM:CUSTOM#1');
  });
});

describe('an event with no interval to clamp to', () => {
  it('starts the sale-at box at now when the event carries no usable bounds', () => {
    const event = { startAt: '', endAt: '' };
    const now = new Date('2026-03-28T16:00:00.000Z');
    expect(defaultSaleAt(event, now)).toBe('2026-03-28T16:00:00.000Z');
    expect(saleAtWindowError(now, event)).toBeNull();
  });

  it('bounds a sale on only one side when the event names only that side', () => {
    const openEnded = { startAt: '2026-03-28T15:00:00.000Z', endAt: '' };
    expect(saleAtWindowError(new Date('2026-04-28T15:00:00.000Z'), openEnded)).toBeNull();
    expect(saleAtWindowError(new Date('2026-03-28T14:59:59.000Z'), openEnded)).toContain('before this Show & Sell started');
    const openStarted = { startAt: '', endAt: '2026-03-28T18:30:00.000Z' };
    expect(saleAtWindowError(new Date('2026-03-28T18:30:01.000Z'), openStarted)).toContain('after this Show & Sell ended');
    expect(defaultSaleAt(openStarted, new Date('2026-03-28T19:00:00.000Z'))).toBe('2026-03-28T18:30:00.000Z');
  });
});

describe('one typed line, on its own', () => {
  it('refuses each thing a line can get wrong, naming the product', () => {
    expect(validateSaleLine({ productId: 'PROD#nope', immediateQty: '1', weOweQty: '' }, CATALOG)).toEqual({
      error: 'Choose a product for every line.',
    });
    expect(validateSaleLine({ productId: 'PROD#caramel', immediateQty: '2.5', weOweQty: '' }, CATALOG)).toEqual({
      error: 'Enter a whole number of units handed over at the table for Caramel.',
    });
    expect(validateSaleLine({ productId: 'PROD#caramel', immediateQty: '2', weOweQty: 'x' }, CATALOG)).toEqual({
      error: 'Enter a whole number of units owed later for Caramel.',
    });
    expect(validateSaleLine({ productId: 'PROD#caramel', immediateQty: '0', weOweQty: '0' }, CATALOG)).toEqual({
      error: 'Caramel needs at least one item, handed over or owed later.',
    });
    expect(validateSaleLine({ productId: 'PROD#caramel', immediateQty: ' 2 ', weOweQty: ' 1 ' }, CATALOG)).toEqual({
      line: { productId: 'PROD#caramel', immediateQty: 2, weOweQty: 1, subtotalCents: 3000 },
    });
  });

  it('has no plan for an empty batch, in words that say what to add', () => {
    expect(emptySalePlan()).toEqual({
      lines: [],
      error: 'Add at least one line to record a sale.',
      totalCents: 0,
    });
    expect(salePlan([], CATALOG).error).toBe(emptySalePlan().error);
  });
});

describe('a correction line, on its own', () => {
  const existing: ExistingLine[] = [
    { lineItemId: 'LINE#1', productId: 'PROD#caramel', productNameSnapshot: 'Caramel', immediateQty: 2, weOweQty: 3 },
  ];

  it('names the product of the line it is refusing, using the snapshot for a kept line', () => {
    expect(correctionPlan(existing, [{ lineItemId: 'LINE#1', productId: 'PROD#caramel', immediateQty: '1.5', weOweQty: '' }], CATALOG).error)
      .toContain('handed over at the table for Caramel');
    expect(correctionPlan(existing, [{ productId: 'PROD#butter', immediateQty: '1', weOweQty: 'x' }], CATALOG).error)
      .toContain('owed later for Butter');
    expect(correctionPlan(existing, [{ productId: 'PROD#butter', immediateQty: '', weOweQty: '' }], CATALOG).error)
      .toContain('Butter needs at least one item');
  });

  it('refuses a supplemental line that names no catalog product', () => {
    expect(correctionPlan(existing, [{ productId: 'PROD#gone', immediateQty: '1', weOweQty: '' }], CATALOG).error)
      .toContain('Choose a product for every line.');
  });

  it('counts a fulfilled quantity only from the obligation that line created', () => {
    const obligations = [obligation({ lineItemId: 'LINE#other', fulfilledQty: 5 })];
    const plan = correctionPlan(existing, [{ lineItemId: 'LINE#1', productId: 'PROD#caramel', immediateQty: '2', weOweQty: '0' }], CATALOG, obligations);
    expect(plan.error).toBeNull();
    expect(plan.lines).toEqual([{ lineItemId: 'LINE#1', productId: 'PROD#caramel', immediateQty: 2, weOweQty: 0 }]);
  });
});

describe('unitPriceCents ROUND_HALF_UP parity', () => {
  const vectorsPath = resolve(process.cwd(), '..', 'tests', 'unit', 'fixtures', 'price_to_cents_vectors.json');
  const vectors = JSON.parse(readFileSync(vectorsPath, 'utf8')) as {
    price: number;
    expectedCents: number;
    note: string;
  }[];

  it('exposes the canonical backend money and product-name bounds', () => {
    expect(MAX_MONEY_CENTS).toBe(100_000_000);
    expect(MAX_PRODUCT_NAME_LENGTH).toBe(100);
  });

  it('matches every shared Python/JS ROUND_HALF_UP vector', () => {
    for (const vector of vectors) {
      expect(unitPriceCents(vector.price), `${vector.price} (${vector.note})`).toBe(vector.expectedCents);
    }
  });

  it('rejects non-finite, negative, and over-bound prices', () => {
    for (const bad of [NaN, Infinity, -Infinity, -0.004, -1, 1000000.005, 1000000.01, 1e21, 1e308]) {
      expect(unitPriceCents(bad), String(bad)).toBeNull();
    }
  });

  it('prices sale lines by rounding unit price to cents first', () => {
    const halfCentCatalog = [{ productId: 'PROD#half', productName: 'Half Cent', price: 1.005 }];
    // IEEE-754 Math.round(1 * 1.005 * 100) === 100; ROUND_HALF_UP unit cents gives 101.
    expect(salePlan([{ productId: 'PROD#half', immediateQty: '1', weOweQty: '' }], halfCentCatalog).totalCents).toBe(101);
    // Math.round(3 * 1.005 * 100) === 302; 3 * 101 === 303.
    expect(salePlan([{ productId: 'PROD#half', immediateQty: '2', weOweQty: '1' }], halfCentCatalog).totalCents).toBe(303);
    expect(
      validateSaleLine(
        { productId: 'PROD#over', immediateQty: '1', weOweQty: '' },
        [{ productId: 'PROD#over', productName: 'Too Expensive', price: 1000000.005 }],
      ),
    ).toEqual({ error: 'Too Expensive has a price outside the allowed range.' });
  });
});
