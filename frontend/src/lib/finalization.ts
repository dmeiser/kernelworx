import { formatCents } from './api-utils';
import type {
  GqlFinalizationBaseAllocationFieldsFragment,
  GqlFinalizationPreviewFieldsFragment,
  GqlFinalizationReturnLineFieldsFragment,
} from '../types/graphql-generated';

export const MAX_RETURN_QUANTITY = 1_000_000;
// Aligned with backend MAX_MONEY_CENTS in src/utils/show_and_sell_sale_models.py.
export const MAX_CASH_CENTS = 100_000_000;
export const MAX_FINALIZATION_REASON_LENGTH = 500;

export const FINALIZATION_STATUS_LABELS: Record<string, string> = {
  PENDING: 'Pending',
  APPROVED: 'Approved',
  SUSPENDED: 'Suspended',
  SUPERSEDED: 'Superseded',
};

export function finalizationStateLabel(status: string | null | undefined): string {
  if (status === null || status === undefined || status === '') return 'Pending';
  return FINALIZATION_STATUS_LABELS[status] ?? status;
}

export function centsLabel(cents: number): string {
  return formatCents(cents);
}

export interface IntegerParse {
  value: number | null;
  error: string | null;
}

export function parseWholeNumber(raw: string, label: string, maximum: number): IntegerParse {
  const text = raw.trim();
  if (!/^\d+$/.test(text)) {
    return { value: null, error: `${label} must be a whole number, 0 or more — enter digits only.` };
  }
  const value = Number(text);
  if (!Number.isSafeInteger(value) || value > maximum) {
    return { value: null, error: `${label} cannot be more than ${maximum.toLocaleString('en-US')}.` };
  }
  return { value, error: null };
}

function dollarParts(raw: string): { negative: boolean; dollars: string; fraction: string | undefined } | null {
  const match = /^(-)?\$?(\d*)(?:\.(\d{1,2}))?$/.exec(raw);
  if (match === null) return null;
  if (match[2] === '' && match[3] === undefined) return null;
  return { negative: match[1] === '-', dollars: match[2], fraction: match[3] };
}

function dollarsToCents(parts: { negative: boolean; dollars: string; fraction: string | undefined }): number {
  const magnitude = Number(parts.dollars || '0') * 100 + Number((parts.fraction ?? '').padEnd(2, '0'));
  return parts.negative ? -magnitude : magnitude;
}

function dollarValidation(cents: number, maximumCents: number, allowNegative: boolean, label: string): string | null {
  if (!allowNegative && cents < 0) {
    return `${label} must be a non-negative dollar amount, like 125.50.`;
  }
  if (!Number.isSafeInteger(cents) || Math.abs(cents) > maximumCents) {
    return `${label} must be between ${centsLabel(-maximumCents)} and ${centsLabel(maximumCents)}.`;
  }
  return null;
}

export function parseDollarAmount(
  raw: string,
  label: string,
  maximumCents: number,
  allowNegative = true,
): IntegerParse {
  const parts = dollarParts(raw.trim());
  if (parts === null) {
    return { value: null, error: `${label} must be a dollar amount, like 125.50.` };
  }
  const cents = dollarsToCents(parts);
  const error = dollarValidation(cents, maximumCents, allowNegative, label);
  if (error !== null) {
    return { value: null, error };
  }
  return { value: cents, error: null };
}

export interface ReturnDraft {
  productId: string;
  name: string;
  expectedQty: number;
  actual: string;
  reason: string;
}

export interface ReturnAnswer {
  returns: ReturnEntry[];
  error: string | null;
}

export function returnPlan(
  lines: readonly GqlFinalizationReturnLineFieldsFragment[],
  drafts: ReadonlyMap<string, ReturnDraft>,
  productNames?: ReadonlyMap<string, string>,
): ReturnAnswer {
  const returns: ReturnAnswer['returns'] = [];
  for (const line of lines) {
    const draft = namedReturnDraft(line, drafts, productNames);
    const answer = returnAnswerForLine(line, draft);
    if (!answer.ok) return { returns: [], error: answer.error };
    returns.push(answer.entry);
  }
  return { returns, error: null };
}

function namedReturnDraft(
  line: GqlFinalizationReturnLineFieldsFragment,
  drafts: ReadonlyMap<string, ReturnDraft>,
  productNames?: ReadonlyMap<string, string>,
): ReturnDraft {
  const name = productNames?.get(line.productId)?.trim() || 'this product';
  return { ...(drafts.get(line.productId) ?? emptyReturnOf(line, name)), name };
}

export function emptyReturnOf(line: GqlFinalizationReturnLineFieldsFragment, productName?: string): ReturnDraft {
  return {
    productId: line.productId,
    name: productName?.trim() || 'this product',
    expectedQty: line.expectedQty,
    actual: '',
    reason: '',
  };
}

type LineAnswer = { ok: true; entry: ReturnEntry } | { ok: false; error: string };

export type ReturnEntry = { productId: string; actualQty: number; reason?: string };

function returnAnswerForLine(line: GqlFinalizationReturnLineFieldsFragment, draft: ReturnDraft): LineAnswer {
  const label = `Units returned for ${draft.name}`;
  if (draft.actual.trim() === '') {
    return { ok: false, error: `${label} is missing. Enter the number actually handed back, including zero.` };
  }
  const parsed = parseWholeNumber(draft.actual, label, MAX_RETURN_QUANTITY);
  if (parsed.value === null) {
    return { ok: false, error: parsed.error ?? `${label} is not a whole number.` };
  }
  return varianceOf(line, draft, parsed.value, label);
}

function varianceOf(
  line: GqlFinalizationReturnLineFieldsFragment,
  draft: ReturnDraft,
  actualQty: number,
  label: string,
): LineAnswer {
  const reason = draft.reason.trim();
  if (actualQty !== line.expectedQty && reason === '') {
    return {
      ok: false,
      error: `${label} differs from the expected ${line.expectedQty}. Say why so the stock-only adjustment is explained.`,
    };
  }
  if (reason.length > MAX_FINALIZATION_REASON_LENGTH) {
    return {
      ok: false,
      error: `${label}’s reason is too long (${MAX_FINALIZATION_REASON_LENGTH} characters maximum).`,
    };
  }
  return {
    ok: true,
    entry: reason === '' ? { productId: line.productId, actualQty } : { productId: line.productId, actualQty, reason },
  };
}

export interface RoundingAnswer {
  assignments: { profileId: string; cents: number }[];
  error: string | null;
  remainingCents: number;
}

export function roundingPlan(
  shares: readonly GqlFinalizationBaseAllocationFieldsFragment[],
  unassignedCents: number,
  drafts: ReadonlyMap<string, string>,
  scoutNames?: ReadonlyMap<string, string>,
): RoundingAnswer {
  const rows = roundingRows(shares, unassignedCents, drafts, scoutNames);
  const applied = rows.rows.reduce((total, row) => total + row.cents, 0);
  if (rows.error !== null) {
    return { assignments: [], remainingCents: unassignedCents - applied, error: rows.error };
  }
  if (applied > unassignedCents) {
    return {
      assignments: [],
      remainingCents: unassignedCents - applied,
      error: `The rounding draft assigns ${applied} cents but the split left ${unassignedCents}. Lower one of the amounts.`,
    };
  }
  return { assignments: rows.rows, remainingCents: unassignedCents - applied, error: null };
}

function roundingRows(
  shares: readonly GqlFinalizationBaseAllocationFieldsFragment[],
  unassignedCents: number,
  drafts: ReadonlyMap<string, string>,
  scoutNames?: ReadonlyMap<string, string>,
): { rows: { profileId: string; cents: number }[]; error: string | null } {
  const rows: { profileId: string; cents: number }[] = [];
  for (const share of shares) {
    const raw = drafts.get(share.profileId) ?? String(share.roundingCreditCents);
    const label = roundingLabelFor(share.profileId, scoutNames);
    const parsed = parseWholeNumber(raw, label, unassignedCents);
    if (parsed.value === null) return { rows: [], error: parsed.error };
    if (parsed.value > 0) rows.push({ profileId: share.profileId, cents: parsed.value });
  }
  return { rows, error: null };
}

function roundingLabelFor(profileId: string, scoutNames?: ReadonlyMap<string, string>): string {
  const name = scoutNames?.get(profileId)?.trim();
  return name ? `Rounding cents for Scout ${name}` : 'Rounding cents for this Scout';
}

export interface CashDraft {
  actual: string;
  adjustment: string;
  adjustmentReason: string;
  explanation: string;
}

export interface CashAnswer {
  cash: {
    actualCashCents: number;
    manualAdjustmentCents?: number;
    manualAdjustmentReason?: string;
    discrepancyExplanation?: string;
  };
  error: string | null;
  discrepancyCents: number;
}

export function cashPlan(expectedCents: number, draft: CashDraft): CashAnswer {
  const numbers = cashNumbers(draft);
  if (numbers.error !== null || numbers.actual === null) {
    return { cash: { actualCashCents: 0 }, error: numbers.error, discrepancyCents: 0 };
  }
  const adjusted = expectedCents + numbers.adjustment;
  const discrepancy = numbers.actual - adjusted;
  const missing = explanationRequiredFor(numbers.adjustment, adjusted, discrepancy, draft);
  if (missing !== null) {
    return { cash: { actualCashCents: numbers.actual }, error: missing, discrepancyCents: discrepancy };
  }
  return { cash: assembledCash(numbers, draft), error: null, discrepancyCents: discrepancy };
}

function cashNumbers(draft: CashDraft): { actual: number | null; adjustment: number; error: string | null } {
  const actual = parseDollarAmount(draft.actual, 'Cash counted', MAX_CASH_CENTS, false);
  if (actual.value === null) return { actual: null, adjustment: 0, error: actual.error };
  const adjustmentRaw = draft.adjustment.trim() === '' ? '0' : draft.adjustment.trim();
  const adjustment = parseDollarAmount(adjustmentRaw, 'Cash adjustment', MAX_CASH_CENTS);
  if (adjustment.value === null) return { actual: actual.value, adjustment: 0, error: adjustment.error };
  return { actual: actual.value, adjustment: adjustment.value, error: null };
}

function explanationRequiredFor(
  adjustment: number,
  adjusted: number,
  discrepancy: number,
  draft: CashDraft,
): string | null {
  if (adjustment !== 0 && draft.adjustmentReason.trim() === '') {
    return 'A manual cash adjustment needs a reason. Say what the adjustment is for.';
  }
  if (discrepancy !== 0 && draft.explanation.trim() === '') {
    return `The counted cash differs from the expected ${centsLabel(adjusted)}. Explain the difference before approval.`;
  }
  return null;
}

function assembledCash(numbers: { actual: number | null; adjustment: number }, draft: CashDraft): CashAnswer['cash'] {
  const cash: CashAnswer['cash'] = { actualCashCents: numbers.actual ?? 0 };
  if (numbers.adjustment !== 0) {
    cash.manualAdjustmentCents = numbers.adjustment;
    cash.manualAdjustmentReason = draft.adjustmentReason.trim();
  }
  if (draft.explanation.trim() !== '') cash.discrepancyExplanation = draft.explanation.trim();
  return cash;
}

export function approvalIssues(preview: GqlFinalizationPreviewFieldsFragment): string[] {
  return preview.issues.map((issue) => issue.message);
}
