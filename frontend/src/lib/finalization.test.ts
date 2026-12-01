/**
 * The approval screen's completeness rules, tested as arithmetic rather than as
 * pixels (finalization §5.4.1, on §5.1-§5.2).
 *
 * Each case is a refusal the server would also refuse, checked here because the
 * screen must refuse it *before* a write exists: an incomplete return set, a
 * leftover cent with no Scout, an adjustment with no reason. The shape that matters
 * is that a refusal names the field, and that a complete answer carries exactly the
 * fields the input asks for — nothing assumed on the Kernel's behalf.
 */

import { describe, expect, it } from 'vitest';
import {
  MAX_CASH_CENTS,
  MAX_RETURN_QUANTITY,
  approvalIssues,
  cashPlan,
  centsLabel,
  emptyReturnOf,
  finalizationStateLabel,
  parseSignedNumber,
  parseWholeNumber,
  returnPlan,
  roundingPlan,
  type CashDraft,
  type ReturnDraft,
} from './finalization';
import type {
  GqlFinalizationBaseAllocationFieldsFragment,
  GqlFinalizationPreviewFieldsFragment,
  GqlFinalizationReturnLineFieldsFragment,
} from '../types/graphql-generated';

const CARAMEL = 'PROD#caramel';
const BUTTER = 'PROD#butter';
const AVERY = 'PROFILE#avery';
const BRIDGE = 'PROFILE#bridge';

function returnLine(productId: string, expectedQty: number): GqlFinalizationReturnLineFieldsFragment {
  return {
    __typename: 'FinalizationReturnPreviewLine',
    productId,
    allocatedQty: expectedQty + 2,
    soldQty: 2,
    expectedQty,
  };
}

function share(
  profileId: string,
  baseAmountCents: number,
  roundingCreditCents = 0,
): GqlFinalizationBaseAllocationFieldsFragment {
  return {
    __typename: 'FinalizationBaseAllocation',
    profileId,
    campaignId: 'UNITCAMP#pack-3149-fall',
    actualMinutes: 120,
    baseAmountCents,
    roundingCreditCents,
    amountCents: baseAmountCents + roundingCreditCents,
  };
}

function draft(overrides: Partial<ReturnDraft> = {}): ReturnDraft {
  return { productId: CARAMEL, name: CARAMEL, expectedQty: 4, actual: '4', reason: '', ...overrides };
}

function cashDraft(overrides: Partial<CashDraft> = {}): CashDraft {
  return { actual: '12000', adjustment: '', adjustmentReason: '', explanation: '', ...overrides };
}

describe('cents labels', () => {
  it('prints whole cents without floating point', () => {
    expect(centsLabel(0)).toBe('$0.00');
    expect(centsLabel(10001)).toBe('$100.01');
    expect(centsLabel(-1)).toBe('-$0.01');
    expect(centsLabel(3333)).toBe('$33.33');
  });
});

describe('the four history states', () => {
  it('names each state, and calls the absence of a version pending', () => {
    expect(finalizationStateLabel('APPROVED')).toBe('Approved');
    expect(finalizationStateLabel('SUSPENDED')).toBe('Suspended');
    expect(finalizationStateLabel('SUPERSEDED')).toBe('Superseded');
    expect(finalizationStateLabel(null)).toBe('Pending');
    expect(finalizationStateLabel(undefined)).toBe('Pending');
  });

  it('prints a state it has no name for instead of blanking the chip', () => {
    // A state the server adds later must still be readable on screen. Falling back to
    // the raw value keeps the fact; falling back to a name this file invented would
    // rename a state nobody approved.
    expect(finalizationStateLabel('WAITING_FOR_AUDIT')).toBe('WAITING_FOR_AUDIT');
  });
});

describe('whole-number entry', () => {
  it('refuses the shapes the server refuses, and names what it wanted', () => {
    expect(parseWholeNumber('', 'Boxes returned', MAX_RETURN_QUANTITY).error).toMatch(/whole number/);
    expect(parseWholeNumber('1.5', 'Boxes returned', MAX_RETURN_QUANTITY).error).toMatch(/whole number/);
    expect(parseWholeNumber('-2', 'Boxes returned', MAX_RETURN_QUANTITY).error).toMatch(/whole number/);
    expect(parseWholeNumber('1e3', 'Boxes returned', MAX_RETURN_QUANTITY).error).toMatch(/whole number/);
  });

  it('refuses an oversize figure instead of letting it reach the input', () => {
    const answer = parseWholeNumber(String(MAX_RETURN_QUANTITY + 1), 'Boxes returned', MAX_RETURN_QUANTITY);
    expect(answer.value).toBeNull();
    expect(answer.error).toMatch(/cannot be more than/);
  });

  it('bounds a signed figure in both directions, and past the last safe integer', () => {
    // An adjustment may be negative, but not beyond the cash ceiling in either
    // direction, and a figure past Number.MAX_SAFE_INTEGER is not a cent count at all —
    // it arrives already rounded, so it cannot be sent as the exact amount (§11.2).
    expect(parseSignedNumber('-500', 'Manual cash adjustment', MAX_CASH_CENTS).value).toBe(-500);
    expect(parseSignedNumber('-10000001', 'Manual cash adjustment', MAX_CASH_CENTS).error).toMatch(/must be between/);
    expect(parseSignedNumber('99999999999999999999', 'Manual cash adjustment', MAX_CASH_CENTS).error).toMatch(
      /must be between/,
    );
  });

  it('takes a figure inside the bound as a number', () => {
    expect(parseWholeNumber('0', 'Boxes returned', MAX_RETURN_QUANTITY)).toEqual({ value: 0, error: null });
    expect(parseWholeNumber(String(MAX_RETURN_QUANTITY), 'Boxes returned', MAX_RETURN_QUANTITY).value).toBe(
      MAX_RETURN_QUANTITY,
    );
  });
});

describe('the return count', () => {
  it('refuses an uncounted product instead of reading it as zero', () => {
    const plan = returnPlan([returnLine(CARAMEL, 4)], new Map());
    expect(plan.returns).toEqual([]);
    expect(plan.error).toContain('is missing');
    expect(plan.error).toContain(CARAMEL);
  });

  it('refuses a decimal without discarding the other lines typed', () => {
    const drafts = new Map<string, ReturnDraft>([
      [CARAMEL, draft({ actual: '4' })],
      [BUTTER, draft({ productId: BUTTER, name: BUTTER, actual: '2.5' })],
    ]);
    const plan = returnPlan([returnLine(CARAMEL, 4), returnLine(BUTTER, 2)], drafts);
    expect(plan.returns).toEqual([]);
    expect(plan.error).toMatch(/whole number/);
  });

  it('requires the reason exactly where the count differs', () => {
    const withoutReason = new Map<string, ReturnDraft>([[CARAMEL, draft({ actual: '3' })]]);
    expect(returnPlan([returnLine(CARAMEL, 4)], withoutReason).error).toMatch(/differs from the expected 4/);

    const withReason = new Map<string, ReturnDraft>([[CARAMEL, draft({ actual: '3', reason: 'Crushed in transit' })]]);
    expect(returnPlan([returnLine(CARAMEL, 4)], withReason).returns).toEqual([
      { productId: CARAMEL, actualQty: 3, reason: 'Crushed in transit' },
    ]);
  });

  it('sends no reason when the count matches, so the server sees no variance', () => {
    const drafts = new Map<string, ReturnDraft>([[CARAMEL, draft({ actual: '0' })]]);
    expect(returnPlan([returnLine(CARAMEL, 0)], drafts).returns).toEqual([{ productId: CARAMEL, actualQty: 0 }]);
  });

  it('refuses a reason long enough to be pasted whole sale stock', () => {
    const drafts = new Map<string, ReturnDraft>([[CARAMEL, draft({ actual: '3', reason: 'x'.repeat(501) })]]);
    expect(returnPlan([returnLine(CARAMEL, 4)], drafts).error).toMatch(/too long/);
  });

  it('treats an uncounted line as an empty draft, so zero still has to be typed', () => {
    expect(emptyReturnOf(returnLine(CARAMEL, 4)).actual).toBe('');
  });
});

describe('the rounding answer, at $100.00 across three Scouts', () => {
  const shares = [share(AVERY, 3333), share(BRIDGE, 3333), share('PROFILE#chen', 3333)];
  const unassigned = 1;

  it('leaves the leftover cent unplaced, which is what blocks approval', () => {
    const plan = roundingPlan(shares, unassigned, new Map());
    expect(plan.assignments).toEqual([]);
    expect(plan.remainingCents).toBe(1);
    expect(plan.error).toBeNull();
  });

  it('places the cent on one Scout when the Kernel types it', () => {
    const plan = roundingPlan(shares, unassigned, new Map([[BRIDGE, '1']]));
    expect(plan.assignments).toEqual([{ profileId: BRIDGE, cents: 1 }]);
    expect(plan.remainingCents).toBe(0);
  });

  it('refuses one Scout asking for more than the residue', () => {
    const plan = roundingPlan(shares, unassigned, new Map([[BRIDGE, '2']]));
    expect(plan.assignments).toEqual([]);
    expect(plan.error).toMatch(/Rounding cents for Scout .* cannot be more than 1/);
  });

  it('refuses two Scouts taking the same cent twice', () => {
    const plan = roundingPlan(
      shares,
      unassigned,
      new Map([
        [BRIDGE, '1'],
        [AVERY, '1'],
      ]),
    );
    expect(plan.assignments).toEqual([]);
    expect(plan.error).toMatch(/assigns 2 cents but the split left 1/);
  });

  it('carries a saved draft from the preview instead of starting over', () => {
    const saved = [share(AVERY, 3333, 1), share(BRIDGE, 3333), share('PROFILE#chen', 3333)];
    expect(roundingPlan(saved, unassigned, new Map()).assignments).toEqual([{ profileId: AVERY, cents: 1 }]);
  });

  it('refuses a fractional cent before anything is written', () => {
    expect(roundingPlan(shares, unassigned, new Map([[BRIDGE, '0.5']])).error).toMatch(/whole number/);
  });
});

describe('the cash count', () => {
  it('requires an explanation exactly when the count differs from the expected', () => {
    const differing = cashPlan(12000, cashDraft({ actual: '11850' }));
    expect(differing.error).toMatch(/differs from the expected \$120\.00/);
    expect(differing.discrepancyCents).toBe(-150);

    const explained = cashPlan(12000, cashDraft({ actual: '11850', explanation: 'Two $0.75 sales were cash refunds' }));
    expect(explained.error).toBeNull();
    expect(explained.cash).toEqual({
      actualCashCents: 11850,
      discrepancyExplanation: 'Two $0.75 sales were cash refunds',
    });
  });

  it('requires a reason for an adjustment, and carries both figures', () => {
    expect(cashPlan(12000, cashDraft({ adjustment: '-500' })).error).toMatch(/needs a reason/);
    const answer = cashPlan(
      12000,
      cashDraft({ actual: '11500', adjustment: '-500', adjustmentReason: 'Float returned to the Unit' }),
    );
    expect(answer.error).toBeNull();
    expect(answer.cash.manualAdjustmentCents).toBe(-500);
    expect(answer.cash.manualAdjustmentReason).toBe('Float returned to the Unit');
  });

  it('refuses a non-integer count, and one past the input ceiling', () => {
    expect(cashPlan(12000, cashDraft({ actual: '120.5' })).error).toMatch(/whole number/);
    expect(cashPlan(12000, cashDraft({ actual: String(MAX_CASH_CENTS + 1) })).error).toMatch(/cannot be more than/);
  });

  it('sends a matching count with no explanation fields at all', () => {
    expect(cashPlan(12000, cashDraft()).cash).toEqual({ actualCashCents: 12000 });
  });
});

describe('blockers carried through to the button', () => {
  it('quotes the preview blockers verbatim, so the screen cannot soften one', () => {
    const preview = {
      issues: [
        {
          __typename: 'ValidationIssue' as const,
          code: 'ROUNDING_CENTS_UNASSIGNED',
          field: 'roundingDraft',
          message: 'every leftover cent must be assigned before approval (SPLIT-10)',
        },
      ],
    } as unknown as GqlFinalizationPreviewFieldsFragment;
    expect(approvalIssues(preview)).toEqual(['every leftover cent must be assigned before approval (SPLIT-10)']);
  });
});
