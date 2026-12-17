/**
 * The rules the approval screen obeys, stated once instead of being re-derived in
 * the markup (finalization §5.4.1, on §5.1-§5.2).
 *
 * Nothing here computes a share, a cash expectation or a return expectation: those
 * are the preview's answers, and a browser that re-did that arithmetic could approve
 * a picture the Unit never saw (SEC-05). What lives here is the *completeness* of the
 * Kernel's answer — one integer for every return line, every leftover cent assigned
 * to an eligible Scout, and a reason wherever the answer differs from what the
 * server expected — plus the labels the four history states are printed under.
 */

import { createWriteIntent, refreshQuery, type WriteIntent } from './units';
import type {
  GqlFinalizationBaseAllocationFieldsFragment,
  GqlFinalizationPreviewFieldsFragment,
  GqlFinalizationReturnLineFieldsFragment,
} from '../types/graphql-generated';

/** The largest quantity a ProductReturnInput accepts, from the server's own bound. */
export const MAX_RETURN_QUANTITY = 1_000_000;
/** The largest signed cash figure the input accepts (about $100,000 in cents). */
export const MAX_CASH_CENTS = 10_000_000;
/** The reason a variance or an adjustment must carry, bounded like the other reasons. */
export const MAX_FINALIZATION_REASON_LENGTH = 500;

export const FINALIZATION_STATUS_LABELS: Record<string, string> = {
  APPROVED: 'Approved',
  SUSPENDED: 'Suspended',
  SUPERSEDED: 'Superseded',
};

/** Pending is not a stored state: it is what an event with no current approval shows. */
export function finalizationStateLabel(status: string | null | undefined): string {
  if (status === null || status === undefined || status === '') return 'Pending';
  return FINALIZATION_STATUS_LABELS[status] ?? status;
}

/** Whole cents, without floating point: 10001 -> $100.01, -1 -> -$0.01. */
export function centsLabel(cents: number): string {
  const sign = cents < 0 ? '-' : '';
  const magnitude = Math.abs(Math.trunc(cents));
  return `${sign}$${Math.floor(magnitude / 100)}.${String(magnitude % 100).padStart(2, '0')}`;
}

export interface IntegerParse {
  value: number | null;
  error: string | null;
}

/**
 * One whole, non-negative integer, never a decimal, a blank or a pasted sign.
 *
 * The browser refuses the same things the server would refuse with INVALID_INPUT;
 * doing it here keeps an idempotency key unspent and the other fields untouched.
 */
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

/** A signed integer: cash adjustments may be negative, counted cash may not. */
export function parseSignedNumber(raw: string, label: string, maximum: number): IntegerParse {
  const text = raw.trim();
  if (!/^-?\d+$/.test(text)) {
    return { value: null, error: `${label} must be a whole number of cents, with an optional minus sign.` };
  }
  const value = Number(text);
  if (!Number.isSafeInteger(value) || Math.abs(value) > maximum) {
    return {
      value: null,
      error: `${label} must be between -${maximum.toLocaleString('en-US')} and ${maximum.toLocaleString('en-US')}.`,
    };
  }
  return { value, error: null };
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

/**
 * One complete return answer: every line the preview listed, once, with a reason
 * wherever the count differs. A missing line is refused here rather than treated as
 * zero — zero is an answer the Kernel has to type, not a default someone assumed.
 */
export function returnPlan(
  lines: readonly GqlFinalizationReturnLineFieldsFragment[],
  drafts: ReadonlyMap<string, ReturnDraft>,
): ReturnAnswer {
  const returns: ReturnAnswer['returns'] = [];
  for (const line of lines) {
    const draft = drafts.get(line.productId) ?? emptyReturnOf(line);
    const answer = returnAnswerForLine(line, draft);
    if (!answer.ok) return { returns: [], error: answer.error };
    returns.push(answer.entry);
  }
  return { returns, error: null };
}

/** An uncounted product is an empty draft, not a special arm of every rule below it. */
export function emptyReturnOf(line: GqlFinalizationReturnLineFieldsFragment): ReturnDraft {
  return { productId: line.productId, name: line.productId, expectedQty: line.expectedQty, actual: '', reason: '' };
}

/** One product's count: present, whole, and explained wherever it differs. */
type LineAnswer = { ok: true; entry: ReturnEntry } | { ok: false; error: string };

export type ReturnEntry = { productId: string; actualQty: number; reason?: string };

function returnAnswerForLine(line: GqlFinalizationReturnLineFieldsFragment, draft: ReturnDraft): LineAnswer {
  const label = `Boxes returned for ${draft.name}`;
  if (draft.actual.trim() === '') {
    return { ok: false, error: `${label} is missing. Enter the number actually handed back, including zero.` };
  }
  const parsed = parseWholeNumber(draft.actual, label, MAX_RETURN_QUANTITY);
  if (parsed.value === null) {
    return { ok: false, error: parsed.error ?? `${label} is not a whole number.` };
  }
  return varianceOf(line, draft, parsed.value, label);
}

/** The reason the count differs, required exactly when it does (FIN-04). */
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

/**
 * The complete rounding answer, bounded against the split's original residue.
 *
 * The preview reports that residue once and carries any already-drafted cents on
 * the participant rows; it does not shrink the residue. So the browser adds up the
 * drafts it can see and names the leftover, never a different ceiling of its own.
 */
export function roundingPlan(
  shares: readonly GqlFinalizationBaseAllocationFieldsFragment[],
  unassignedCents: number,
  drafts: ReadonlyMap<string, string>,
): RoundingAnswer {
  const rows = roundingRows(shares, unassignedCents, drafts);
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

/**
 * One whole cent figure per eligible Scout, read from the draft or from the cents
 * the preview already carries. A Scout with no cents is left out of the assignment
 * list: an empty entry and no entry mean the same thing to the server, and the
 * shorter one cannot be misread as a placement.
 */
function roundingRows(
  shares: readonly GqlFinalizationBaseAllocationFieldsFragment[],
  unassignedCents: number,
  drafts: ReadonlyMap<string, string>,
): { rows: { profileId: string; cents: number }[]; error: string | null } {
  const rows: { profileId: string; cents: number }[] = [];
  for (const share of shares) {
    const raw = drafts.get(share.profileId) ?? String(share.roundingCreditCents);
    const parsed = parseWholeNumber(raw, `Rounding cents for Scout ${share.profileId}`, unassignedCents);
    if (parsed.value === null) return { rows: [], error: parsed.error };
    if (parsed.value > 0) rows.push({ profileId: share.profileId, cents: parsed.value });
  }
  return { rows, error: null };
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

/** The counted cash and both explanations, exactly as FinalizationCashInput asks for them. */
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

/** The two figures themselves, before any rule about what they must come with. */
function cashNumbers(draft: CashDraft): { actual: number | null; adjustment: number; error: string | null } {
  const actual = parseWholeNumber(draft.actual, 'Cash counted', MAX_CASH_CENTS);
  if (actual.value === null) return { actual: null, adjustment: 0, error: actual.error };
  const adjustmentRaw = draft.adjustment.trim() === '' ? '0' : draft.adjustment.trim();
  const adjustment = parseSignedNumber(adjustmentRaw, 'Manual cash adjustment', MAX_CASH_CENTS);
  if (adjustment.value === null) return { actual: actual.value, adjustment: 0, error: adjustment.error };
  return { actual: actual.value, adjustment: adjustment.value, error: null };
}

/** An adjustment needs its reason; a difference between counted and expected needs an explanation. */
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

/** The input shape, with only the parts the Kernel actually filled in. */
function assembledCash(numbers: { actual: number | null; adjustment: number }, draft: CashDraft): CashAnswer['cash'] {
  const cash: CashAnswer['cash'] = { actualCashCents: numbers.actual ?? 0 };
  if (numbers.adjustment !== 0) {
    cash.manualAdjustmentCents = numbers.adjustment;
    cash.manualAdjustmentReason = draft.adjustmentReason.trim();
  }
  if (draft.explanation.trim() !== '') cash.discrepancyExplanation = draft.explanation.trim();
  return cash;
}

/** The preview's blockers, as sentences attached to the field the admin must change. */
export function approvalIssues(preview: GqlFinalizationPreviewFieldsFragment): string[] {
  return preview.issues.map((issue) => issue.message);
}

/** The write intent carried by the approval: one key for the whole answer. */
export function finalizationIntent(): WriteIntent {
  return createWriteIntent();
}

/** Refresh both the event (version, status, pointers) and the pending preview. */
export async function refreshAfterFinalization(
  onChanged: () => Promise<unknown>,
  refetchPreview: () => Promise<unknown>,
): Promise<void> {
  await refreshQuery(onChanged);
  await refreshQuery(refetchPreview);
}
