import { MAX_QUANTITY, fulfillmentSourceLabel } from './inventory';
import type {
  GqlShowAndSellStatus,
  GqlUnitPaymentMethod,
  GqlWeOweFulfillmentSource,
  GqlWeOweObligationFieldsFragment,
} from '../types/graphql-generated';

export interface CatalogEntry {
  productId: string;
  productName: string;
  price: number;
}

export const OTHER_METHOD_CODE = 'OTHER';

export const OTHER_DETAILS_MAX_CHARS = 250;
export const BUYER_NAME_MAX_CHARS = 200;
export const BUYER_PHONE_MAX_CHARS = 40;
export const BUYER_EMAIL_MAX_CHARS = 254;
export const SALE_REASON_MAX_CHARS = 500;
// Aligned with backend MAX_MONEY_CENTS (src/utils/show_and_sell_sale_models.py)
// and MAX_NAME_LENGTH / MAX_ID_LENGTH (src/utils/unit_models.py).
export const MAX_MONEY_CENTS = 100_000_000;
export const MAX_PRODUCT_NAME_LENGTH = 100;
const MAX_MONEY_CENTS_DIGITS = 9;
const POW10 = [1, 10, 100, 1000, 10000, 100000, 1000000, 10000000, 100000000] as const;

export const SPLIT_PAYMENT_TOOLTIP = 'For split payments, select Other and enter each payment method and amount.';

export { formatCents } from './api-utils';

export interface PaymentMethodOption {
  value: string;
  label: string;
  isBuiltIn: boolean;
  isOther: boolean;
}

export function isBuiltInMethod(method: GqlUnitPaymentMethod): boolean {
  return method.createdAt == null;
}

export function paymentMethodCodeOf(method: GqlUnitPaymentMethod): string {
  if (isBuiltInMethod(method)) return method.paymentMethodId;
  return `CUSTOM:${method.paymentMethodId}`;
}

export function paymentMethodOptions(methods: readonly GqlUnitPaymentMethod[]): PaymentMethodOption[] {
  return methods
    .filter((method) => isBuiltInMethod(method) || method.isActive)
    .map((method) => {
      const code = paymentMethodCodeOf(method);
      return {
        value: code,
        label: method.displayName,
        isBuiltIn: isBuiltInMethod(method),
        isOther: code === OTHER_METHOD_CODE,
      };
    });
}

export function paymentMethodCode(options: readonly PaymentMethodOption[], value: string | undefined): string | null {
  if (value == null) return null;
  return options.some((option) => option.value === value) ? value : null;
}

export function isOtherMethodOption(options: readonly PaymentMethodOption[], value: string | undefined): boolean {
  return options.some((option) => option.value === value && option.isOther === true);
}

export function otherDetailsError(otherSelected: boolean, otherDetails: string): string | null {
  if (!otherSelected) return null;
  const trimmed = otherDetails.trim();
  if (trimmed === '') return 'Describe how the buyer paid';
  if (trimmed.length > OTHER_DETAILS_MAX_CHARS) {
    return `Other details may not exceed ${OTHER_DETAILS_MAX_CHARS} characters.`;
  }
  return null;
}

export function saleReasonError(reason: string, act: string): string | null {
  const trimmed = reason.trim();
  if (trimmed === '') return `Say why the sale is being ${act}.`;
  if (trimmed.length > SALE_REASON_MAX_CHARS) {
    return `The reason may not exceed ${SALE_REASON_MAX_CHARS} characters.`;
  }
  return null;
}

export function acceptsSaleEntry(status: GqlShowAndSellStatus): boolean {
  return status === 'ACTIVE' || status === 'ENDED' || status === 'REOPENED';
}

export function isDraftOnly(status: GqlShowAndSellStatus): boolean {
  return status === 'REOPENED';
}

export function defaultSaleAt(event: { startAt: string; endAt: string }, now: Date = new Date()): string {
  const start = Date.parse(event.startAt);
  const end = Date.parse(event.endAt);
  const instant = Number.isFinite(start) ? Math.max(start, now.getTime()) : now.getTime();
  const clamped = Number.isFinite(end) ? Math.min(instant, end) : instant;
  return new Date(clamped).toISOString();
}

function saleAtWindowErrorOf(instant: number, start: number, end: number): string | null {
  if (Number.isFinite(start) && instant < start) {
    return 'The sale happened before this Show & Sell started. A sale belongs inside the event’s own hours.';
  }
  if (Number.isFinite(end) && instant > end) {
    return 'The sale happened after this Show & Sell ended. A sale belongs inside the event’s own hours.';
  }
  return null;
}

export function saleAtWindowError(saleAt: Date | null, event: { startAt: string; endAt: string }): string | null {
  if (saleAt === null) return 'Enter when the sale happened, as a date and time.';
  const start = Date.parse(event.startAt);
  const end = Date.parse(event.endAt);
  return saleAtWindowErrorOf(saleAt.getTime(), start, end);
}

export interface SaleLineDraft {
  productId: string;
  immediateQty: string;
  weOweQty: string;
}

export interface ValidatedSaleLine {
  productId: string;
  immediateQty: number;
  weOweQty: number;
  subtotalCents: number;
}

export interface SalePlan {
  lines: ValidatedSaleLine[];
  error: string | null;
  totalCents: number;
}

const WHOLE_NUMBER = /^\d+$/;

function wholeQuantity(raw: string): number | null {
  const text = raw.trim();
  if (text === '') return 0;
  return WHOLE_NUMBER.test(text) ? Number(text) : null;
}

type QuantityResult =
  | { immediateQty: number; weOweQty: number }
  | { badField: 'immediate' | 'weOwe' | 'empty' | 'quantityCap' };

function overQuantityLimit(immediateQty: number, weOweQty: number): boolean {
  return immediateQty > MAX_QUANTITY || weOweQty > MAX_QUANTITY;
}

function lineQuantities(immediateRaw: string, weOweRaw: string): QuantityResult {
  const immediateQty = wholeQuantity(immediateRaw);
  if (immediateQty === null) return { badField: 'immediate' };
  const weOweQty = wholeQuantity(weOweRaw);
  if (weOweQty === null) return { badField: 'weOwe' };
  if (overQuantityLimit(immediateQty, weOweQty)) return { badField: 'quantityCap' };
  if (immediateQty + weOweQty < 1) return { badField: 'empty' };
  return { immediateQty, weOweQty };
}

function quantityErrorMessage(badField: 'immediate' | 'weOwe' | 'empty' | 'quantityCap', productName: string): string {
  if (badField === 'immediate') return `Enter a whole number of units handed over at the table for ${productName}.`;
  if (badField === 'weOwe') return `Enter a whole number of units owed later for ${productName}.`;
  if (badField === 'quantityCap') {
    return `Each quantity for ${productName} must be at most ${MAX_QUANTITY.toLocaleString('en-US')} units.`;
  }
  return `${productName} needs at least one item, handed over or owed later.`;
}

function clampCents(cents: number): number | null {
  return Number.isFinite(cents) && cents <= MAX_MONEY_CENTS ? cents : null;
}

function parseBoundedDigits(text: string): number {
  const trimmed = text.replace(/^0+/, '');
  if (trimmed === '') return 0;
  if (!/^\d+$/.test(trimmed) || trimmed.length > MAX_MONEY_CENTS_DIGITS) return Number.NaN;
  return Number(trimmed);
}

function parseDecimalParts(price: number): { digits: string; shift: number } {
  const raw = String(price);
  const expIndex = raw.indexOf('e');
  const mantissa = expIndex >= 0 ? raw.slice(0, expIndex) : raw;
  const exponent = expIndex >= 0 ? Number(raw.slice(expIndex + 1)) : 0;
  const [intPart, fracPart = ''] = mantissa.split('.');
  return { digits: intPart + fracPart, shift: exponent + 2 - fracPart.length };
}

function shiftedCents(digits: string, shift: number): number | null {
  if (shift >= POW10.length) return null;
  return clampCents(parseBoundedDigits(digits) * POW10[shift]);
}

function roundedCents(digits: string, drop: number): number | null {
  if (drop > digits.length) return 0;
  const cut = digits.length - drop;
  const whole = parseBoundedDigits(digits.slice(0, cut));
  const roundUp = digits.charCodeAt(cut) >= 53;
  return clampCents(roundUp ? whole + 1 : whole);
}

function isValidUnitPrice(price: number): boolean {
  return typeof price === 'number' && Number.isFinite(price) && price >= 0;
}

/**
 * Converts a dollar price to integer cents using ROUND_HALF_UP on its decimal
 * representation, matching backend `unit_price_cents` and AppSync `unitPriceCents`.
 * Returns `null` when non-finite, negative, or above `MAX_MONEY_CENTS`.
 */
export function unitPriceCents(price: number): number | null {
  if (!isValidUnitPrice(price)) return null;
  if (price === 0) return 0;
  const { digits, shift } = parseDecimalParts(price);
  return shift >= 0 ? shiftedCents(digits, shift) : roundedCents(digits, -shift);
}

export function validateSaleLine(
  draft: SaleLineDraft,
  catalog: readonly CatalogEntry[],
): { line: ValidatedSaleLine } | { error: string } {
  const product = catalog.find((entry) => entry.productId === draft.productId);
  if (product == null) {
    return { error: 'Choose a product for every line.' };
  }
  const quantities = lineQuantities(draft.immediateQty, draft.weOweQty);
  if ('badField' in quantities) {
    return { error: quantityErrorMessage(quantities.badField, product.productName) };
  }
  const unitCents = unitPriceCents(product.price);
  if (unitCents === null) {
    return { error: `${product.productName} has a price outside the allowed range.` };
  }
  const subtotal = clampCents((quantities.immediateQty + quantities.weOweQty) * unitCents);
  if (subtotal === null) {
    return {
      error: `${product.productName} line total must be ${MAX_MONEY_CENTS.toLocaleString('en-US')} cents or less.`,
    };
  }
  return {
    line: {
      productId: product.productId,
      immediateQty: quantities.immediateQty,
      weOweQty: quantities.weOweQty,
      subtotalCents: subtotal,
    },
  };
}

export function salePlan(drafts: readonly SaleLineDraft[], catalog: readonly CatalogEntry[]): SalePlan {
  if (drafts.length === 0) return emptySalePlan();
  const lines: ValidatedSaleLine[] = [];
  for (const draft of drafts) {
    const result = validateSaleLine(draft, catalog);
    if ('error' in result) return { lines: [], error: result.error, totalCents: 0 };
    lines.push(result.line);
  }
  const totalCents = lines.reduce((sum, line) => sum + line.subtotalCents, 0);
  if (clampCents(totalCents) === null) {
    return {
      lines: [],
      error: `The sale total must be ${MAX_MONEY_CENTS.toLocaleString('en-US')} cents or less.`,
      totalCents: 0,
    };
  }
  return { lines, error: null, totalCents };
}

export function emptySalePlan(): SalePlan {
  return { lines: [], error: 'Add at least one line to record a sale.', totalCents: 0 };
}

export interface ExistingLine {
  lineItemId: string;
  productId: string;
  productNameSnapshot: string;
  immediateQty: number;
  weOweQty: number;
}

export interface CorrectionLineDraft {
  lineItemId?: string;
  productId: string;
  immediateQty: string;
  weOweQty: string;
}

export interface CorrectionPlan {
  lines: { lineItemId?: string; productId: string; immediateQty: number; weOweQty: number }[];
  omitted: ExistingLine[];
  error: string | null;
}

function productNameOf(
  original: ExistingLine | undefined,
  draft: CorrectionLineDraft,
  catalog: readonly CatalogEntry[],
): string | null {
  if (original != null) return original.productNameSnapshot;
  return catalog.find((entry) => entry.productId === draft.productId)?.productName ?? null;
}

function correctionIdentityError(
  original: ExistingLine | undefined,
  draft: CorrectionLineDraft,
  catalog: readonly CatalogEntry[],
): string | null {
  if (draft.lineItemId != null && original == null) {
    return 'One of the lines being corrected is not on this sale.';
  }
  if (original == null && productNameOf(original, draft, catalog) == null) {
    return 'Choose a product for every line.';
  }
  return null;
}

function fulfilledQtyOf(
  lineItemId: string | undefined,
  obligations: readonly GqlWeOweObligationFieldsFragment[],
): number {
  /* v8 ignore next -- a line that reaches here kept its stable id: a draft without one is a supplemental line, which never arrives */
  if (lineItemId == null) return 0;
  return obligations.find((entry) => entry.lineItemId === lineItemId)?.fulfilledQty ?? 0;
}

function supplementalLine(
  draft: CorrectionLineDraft,
  quantities: { immediateQty: number; weOweQty: number },
): { line: CorrectionPlan['lines'][number] } {
  return {
    line: {
      productId: draft.productId,
      immediateQty: quantities.immediateQty,
      weOweQty: quantities.weOweQty,
    },
  };
}

function keptLine(
  original: ExistingLine,
  draft: CorrectionLineDraft,
  quantities: { immediateQty: number; weOweQty: number },
  obligations: readonly GqlWeOweObligationFieldsFragment[],
): { line: CorrectionPlan['lines'][number] } | { error: string } {
  if (draft.productId !== original.productId) {
    return {
      error: `${original.productNameSnapshot}: a corrected line keeps the product it sold; move the quantity by omitting this line and adding a supplemental line for the other product.`,
    };
  }
  const fulfilled = fulfilledQtyOf(draft.lineItemId, obligations);
  if (quantities.weOweQty < fulfilled) {
    return {
      error: `${original.productNameSnapshot}: ${fulfilled} ${fulfilled === 1 ? 'unit is' : 'units are'} already fulfilled; a correction cannot take back stock the buyer has.`,
    };
  }
  if (quantities.weOweQty > original.weOweQty) {
    return {
      error: `${original.productNameSnapshot}: an existing line's We Owe quantity cannot exceed the ${original.weOweQty} it was entered with; add a new line for the extra.`,
    };
  }
  return {
    line: {
      lineItemId: draft.lineItemId as string,
      productId: draft.productId,
      immediateQty: quantities.immediateQty,
      weOweQty: quantities.weOweQty,
    },
  };
}

function correctionLine(
  original: ExistingLine | undefined,
  draft: CorrectionLineDraft,
  catalog: readonly CatalogEntry[],
  obligations: readonly GqlWeOweObligationFieldsFragment[],
): { line: CorrectionPlan['lines'][number] } | { error: string } {
  const identity = correctionIdentityError(original, draft, catalog);
  if (identity !== null) return { error: identity };
  const quantities = lineQuantities(draft.immediateQty, draft.weOweQty);
  if ('badField' in quantities) {
    /* v8 ignore next -- the identity check above already refused a line whose product cannot be named; the raw id is the last thing to name */
    const productName = productNameOf(original, draft, catalog) ?? draft.productId;
    return { error: quantityErrorMessage(quantities.badField, productName) };
  }
  if (original == null) return supplementalLine(draft, quantities);
  return keptLine(original, draft, quantities, obligations);
}

function correctionOutcome(
  existing: readonly ExistingLine[],
  draft: CorrectionLineDraft,
  catalog: readonly CatalogEntry[],
  obligations: readonly GqlWeOweObligationFieldsFragment[],
): { line: CorrectionPlan['lines'][number] } | { error: string } {
  const original = draft.lineItemId == null ? undefined : existing.find((line) => line.lineItemId === draft.lineItemId);
  return correctionLine(original, draft, catalog, obligations);
}

function correctionRefusal(
  drafts: readonly CorrectionLineDraft[],
  omitted: readonly ExistingLine[],
  obligations: readonly GqlWeOweObligationFieldsFragment[],
): string | null {
  if (drafts.length === 0) return 'A correction needs at least one line.';
  for (const line of omitted) {
    const fulfilled = fulfilledQtyOf(line.lineItemId, obligations);
    if (fulfilled > 0) {
      return `${line.productNameSnapshot}: ${fulfilled} ${fulfilled === 1 ? 'unit is' : 'units are'} already fulfilled; a correction cannot cancel a We Owe the buyer holds.`;
    }
  }
  return null;
}

function correctionLines(
  existing: readonly ExistingLine[],
  drafts: readonly CorrectionLineDraft[],
  catalog: readonly CatalogEntry[],
  obligations: readonly GqlWeOweObligationFieldsFragment[],
): { lines: CorrectionPlan['lines'][number][]; kept: Set<string> } | { error: string } {
  const lines: CorrectionPlan['lines'][number][] = [];
  const kept = new Set<string>();
  for (const draft of drafts) {
    const outcome = correctionOutcome(existing, draft, catalog, obligations);
    if ('error' in outcome) return { error: outcome.error };
    if (outcome.line.lineItemId != null) kept.add(outcome.line.lineItemId);
    lines.push(outcome.line);
  }
  return { lines, kept };
}

export function correctionPlan(
  existing: readonly ExistingLine[],
  drafts: readonly CorrectionLineDraft[],
  catalog: readonly CatalogEntry[],
  obligations: readonly GqlWeOweObligationFieldsFragment[] = [],
): CorrectionPlan {
  const built = correctionLines(existing, drafts, catalog, obligations);
  if ('error' in built) return { lines: [], omitted: [], error: built.error };
  const omitted = existing.filter((line) => !built.kept.has(line.lineItemId));
  const refusal = correctionRefusal(drafts, omitted, obligations);
  if (refusal !== null) return { lines: [], omitted: [], error: refusal };
  return { lines: built.lines, omitted, error: null };
}

type ParsedReservationTarget = { target: number } | { error: string };

function parseReservationTarget(raw: string, obligation: GqlWeOweObligationFieldsFragment): ParsedReservationTarget {
  const text = raw.trim();
  if (text === '') return { target: obligation.reservedQty };
  if (!WHOLE_NUMBER.test(text)) return { error: 'Enter a whole number of units.' };
  const target = Number(text);
  if (target > obligation.remainingQty) {
    return { error: `This obligation owes ${obligation.remainingQty} more; a reservation may not exceed that.` };
  }
  return { target };
}

export function reservationTargetOf(raw: string, obligation: GqlWeOweObligationFieldsFragment): number | null {
  const parsed = parseReservationTarget(raw, obligation);
  return 'target' in parsed ? parsed.target : null;
}

export interface ReservationPlan {
  target: number | null;
  error: string | null;
  current: number;
  isRelease: boolean;
}

export function reservationPlan(raw: string, obligation: GqlWeOweObligationFieldsFragment): ReservationPlan {
  const current = obligation.reservedQty;
  const parsed = parseReservationTarget(raw, obligation);
  if ('error' in parsed) {
    return { target: null, error: parsed.error, current, isRelease: false };
  }
  return { target: parsed.target, error: null, current, isRelease: parsed.target < current };
}

export interface FulfillmentPlan {
  quantity: number | null;
  error: string | null;
  maxBySource: number;
  source: GqlWeOweFulfillmentSource;
  blocked: boolean;
}

function sourceCapacityOf(source: GqlWeOweFulfillmentSource, obligation: GqlWeOweObligationFieldsFragment): number {
  return source === 'KERNEL_STOCK' ? obligation.reservedQty : obligation.uncoveredQty;
}

function overSourceError(source: GqlWeOweFulfillmentSource, obligation: GqlWeOweObligationFieldsFragment): string {
  if (source === 'KERNEL_STOCK') {
    return `Only ${obligation.reservedQty} ${obligation.reservedQty === 1 ? 'unit is' : 'units are'} reserved for this obligation; release the reservation first or enter the uncovered portion as a separate fulfillment using "${fulfillmentSourceLabel('EXTERNAL_COUNCIL')} (uncovered)".`;
  }
  return `Only ${obligation.uncoveredQty} is uncovered; release the reservation on the covered portion before a Council supplies it.`;
}

export function fulfillmentPlan(
  raw: string,
  source: GqlWeOweFulfillmentSource,
  obligation: GqlWeOweObligationFieldsFragment,
): FulfillmentPlan {
  const text = raw.trim();
  if (!WHOLE_NUMBER.test(text)) {
    return {
      quantity: null,
      error: 'Enter a whole number of units to fulfill.',
      maxBySource: 0,
      source,
      blocked: false,
    };
  }
  const quantity = Number(text);
  const maxBySource = sourceCapacityOf(source, obligation);
  if (quantity < 1) {
    return {
      quantity: null,
      error: 'Enter at least one unit to fulfill.',
      maxBySource,
      source,
      blocked: maxBySource < 1,
    };
  }
  if (quantity > obligation.remainingQty) {
    return {
      quantity: null,
      error: `This obligation owes ${obligation.remainingQty} more; ${quantity} cannot be fulfilled against it.`,
      maxBySource,
      source,
      blocked: false,
    };
  }
  if (quantity > maxBySource) {
    return {
      quantity: null,
      error: overSourceError(source, obligation),
      maxBySource,
      source,
      blocked: maxBySource < 1,
    };
  }
  return { quantity, error: null, maxBySource, source, blocked: maxBySource < 1 };
}

export function fulfillmentSources(obligation: GqlWeOweObligationFieldsFragment): GqlWeOweFulfillmentSource[] {
  const sources: GqlWeOweFulfillmentSource[] = [];
  if (obligation.reservedQty > 0) sources.push('KERNEL_STOCK');
  if (obligation.uncoveredQty > 0) sources.push('EXTERNAL_COUNCIL');
  return sources;
}

export const SALE_STATUS_LABELS: Record<string, string> = {
  ACTIVE: 'Active',
  VOIDED: 'Voided',
};

export function saleStatusLabel(status: string): string {
  return SALE_STATUS_LABELS[status] ?? status;
}

export function weOweStatusLabel(status: GqlWeOweObligationFieldsFragment['status']): string {
  return status === 'CLOSED' ? 'Closed' : 'Open';
}

export function closeReasonLabel(reason?: string | null): string {
  if (reason === 'FULFILLED') return 'Fulfilled';
  if (reason === 'CANCELLED') return 'Cancelled';
  return '';
}

function stripRawProductPrefix(message: string, productId: string): { body: string; stripped: boolean } {
  const rawPrefix = `${productId}: `;
  return message.startsWith(rawPrefix)
    ? { body: message.slice(rawPrefix.length), stripped: true }
    : { body: message, stripped: false };
}

function labelWarningBody(body: string, name: string, stripped: boolean): string {
  if (body.startsWith(`${name}: `)) return body;
  if (stripped || !body.includes(': ')) return `${name}: ${body}`;
  return body;
}

function formatWarningNotice(
  warning: { productId: string; message: string },
  productNames?: ReadonlyMap<string, string>,
): string {
  const { body, stripped } = stripRawProductPrefix(warning.message, warning.productId);
  const name = productNames?.get(warning.productId)?.trim();
  return name ? labelWarningBody(body, name, stripped) : body;
}

export function noticesOf(
  warnings: readonly { productId: string; message: string }[] | undefined,
  productNames?: ReadonlyMap<string, string>,
): string[] {
  return (warnings ?? []).map((warning) => formatWarningNotice(warning, productNames));
}

export function weOweLineError(
  lines: readonly ValidatedSaleLine[],
  buyerName: string,
  weOweEnabled: boolean,
): string | null {
  const owing = lines.filter((line) => line.weOweQty > 0);
  if (owing.length === 0) return null;
  if (!weOweEnabled) {
    return 'This event does not offer We Owe. Sell the quantities immediately or reopen the event with We Owe enabled.';
  }
  if (buyerName.trim() === '') {
    return 'Enter the buyer name: a line that creates We Owe requires it.';
  }
  return null;
}
