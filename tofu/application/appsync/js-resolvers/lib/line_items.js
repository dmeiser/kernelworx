import { util } from '@aws-appsync/utils';

// Uses for-of + early return: APPSYNC_JS rejects continue/break/Set (ADR-0007).

function has(obj, key) {
    return Object.hasOwn(obj, key);
}

function fulfilledQuantityOf(line) {
    return typeof line.fulfilledQuantity === 'number' ? line.fulfilledQuantity : 0;
}

function resolveLineIdentity(lineItem, maps, consumed, totals) {
    let existing = null;
    const id = lineItem.lineItemId;
    const namedById = typeof id === 'string' && id !== '';
    if (maps) {
        if (namedById) {
            const k = '$' + id;
            existing = !consumed[k] && maps.byId[k] ? maps.byId[k] : null;
        } else {
            const p = '$' + lineItem.productId;
            const list = maps.groups[p];
            if (list) {
                const pos = maps.next[p] || 0;
                if (pos < list.length) {
                    maps.next[p] = pos + 1;
                    existing = list[pos];
                }
            }
        }
    }
    if (existing) {
        const existingFulfilled = fulfilledQuantityOf(existing);
        const hasHistory = existingFulfilled > 0;

        if (hasHistory) {
            if (namedById && existing.productId !== lineItem.productId) {
                util.error(
                    'lineItemId ' + id + ' has already been fulfilled and cannot change product',
                    'INVALID_INPUT'
                );
                return null;
            }
            const ambiguous = (totals.input['$' + lineItem.productId] || 0) > 1 || (totals.existing['$' + existing.productId] || 0) > 1;
            if (ambiguous && !namedById) {
                util.error(
                    'lineItemId is required to change product ' + lineItem.productId + ': this order has more than one line for that product, and one of them already has fulfillment history',
                    'INVALID_INPUT'
                );
                return null;
            }
        }
        if (lineItem.quantity < existingFulfilled) {
            util.error(
                'Quantity of ' + lineItem.quantity + ' is below the line\'s already-fulfilled amount of ' + existingFulfilled,
                'INVALID_INPUT'
            );
            return { lineItemId: existing.lineItemId, fulfilledQuantity: existingFulfilled };
        }
        consumed['$' + existing.lineItemId] = true;
        return { lineItemId: existing.lineItemId, fulfilledQuantity: existingFulfilled };
    }
    return { lineItemId: util.autoId(), fulfilledQuantity: 0 };
}

// Must stay aligned with src/utils/show_and_sell_sale_models.py (MAX_MONEY_CENTS = 100_000_000,
// MAX_LINE_ITEMS = 100) and src/utils/inventory_models.py (MAX_QUANTITY = 1_000_000).
// Named MAX_ORDER_QUANTITY / MAX_ORDER_LINE_ITEMS here: lib/public_order.js exports
// MAX_QUANTITY = 999 and MAX_LINE_ITEMS = 20 for anonymous orders.
// POW10.length and MAX_MONEY_CENTS_DIGITS both match the 9 decimal digits of MAX_MONEY_CENTS.
export const MAX_MONEY_CENTS = 100000000;
export const MAX_ORDER_QUANTITY = 1000000;
export const MAX_ORDER_LINE_ITEMS = 100;

export function checkLineItemCount(lines) {
    const n = Array.isArray(lines) ? lines.length : 0;
    if (n === 0 || n > MAX_ORDER_LINE_ITEMS) {
        util.error(
            n === 0
                ? 'Order must have at least one line item'
                : 'Order must have at most ' + MAX_ORDER_LINE_ITEMS + ' line items',
            'INVALID_INPUT'
        );
        return false;
    }
    return true;
}
const DIGITS = '0123456789';
const POW10 = [1, 10, 100, 1000, 10000, 100000, 1000000, 10000000, 100000000];
const MAX_MONEY_CENTS_DIGITS = 9;

// Defensive only: callers feed canonical '' + price digits (digits/dot/exponent),
// so a non-digit or >9-significant-digit input cannot occur there; NaN is
// rejected downstream by the Number.isFinite/cap checks in unitPriceCents.
function parseBoundedDigits(text) {
    let value = 0;
    let significant = 0;
    // split('') per fleet precedent (lib/order_origin.js): string for-of
    // iteration is unverified in the APPSYNC_JS runtime.
    for (const ch of text.split('')) {
        const digit = DIGITS.indexOf(ch);
        if (digit < 0) {
            return NaN;
        }
        if (digit > 0 || significant > 0) {
            significant = significant + 1;
            if (significant > MAX_MONEY_CENTS_DIGITS) {
                return NaN;
            }
        }
        value = value * 10 + digit;
    }
    return value;
}

function parseSignedExponent(text) {
    const negative = text.charAt(0) === '-';
    let value = 0;
    for (const ch of text.substring(1).split('')) {
        value = value * 10 + DIGITS.indexOf(ch);
    }
    return negative ? -value : value;
}

function rejectInvalidPrice() {
    util.error('Product price must be a non-negative finite number within ' + MAX_MONEY_CENTS + ' cents', 'INVALID_INPUT');
    return 0;
}

export function unitPriceCents(price) {
    if (typeof price !== 'number' || !Number.isFinite(price) || price < 0) {
        return rejectInvalidPrice();
    }
    if (price === 0) {
        return 0;
    }
    const raw = '' + price;
    const expIndex = raw.indexOf('e');
    const mantissa = expIndex >= 0 ? raw.substring(0, expIndex) : raw;
    const exponent = expIndex >= 0 ? parseSignedExponent(raw.substring(expIndex + 1)) : 0;
    const dotIndex = mantissa.indexOf('.');
    const intPart = dotIndex >= 0 ? mantissa.substring(0, dotIndex) : mantissa;
    const fracPart = dotIndex >= 0 ? mantissa.substring(dotIndex + 1) : '';
    const digits = intPart + fracPart;
    const shift = exponent + 2 - fracPart.length;
    if (shift >= 0) {
        if (shift >= POW10.length) {
            return rejectInvalidPrice();
        }
        const whole = parseBoundedDigits(digits);
        const cents = whole * POW10[shift];
        if (!Number.isFinite(cents) || cents > MAX_MONEY_CENTS) {
            return rejectInvalidPrice();
        }
        return cents;
    }
    const drop = -shift;
    if (drop > digits.length) {
        return 0;
    }
    const cut = digits.length - drop;
    const whole = parseBoundedDigits(digits.substring(0, cut));
    const roundUp = '56789'.indexOf(digits.charAt(cut)) >= 0;
    const cents = roundUp ? whole + 1 : whole;
    if (!Number.isFinite(cents) || cents > MAX_MONEY_CENTS) {
        return rejectInvalidPrice();
    }
    return cents;
}

export function enrichLineItems(lineItems, catalog, existingLineItems) {
    if (!checkLineItemCount(lineItems)) {
        return { enrichedLineItems: [], totalAmountCents: 0 };
    }
    const productsMap = {};
    for (const product of (catalog && catalog.products) || []) {
        if (product && typeof product.productId === 'string') {
            productsMap[product.productId] = product;
        }
    }

    // Prefix map keys with '$' so "__proto__" creates an own property rather
    // than hitting the inherited setter (APPSYNC_JS subset, ADR-0007).
    const named = {};
    const counts = {};
    for (const line of lineItems) {
        const id = line.lineItemId;
        if (typeof id === 'string' && id !== '') {
            const k = '$' + id;
            if (named[k]) {
                util.error(
                    'lineItemId ' + id + ' appears more than once in this update; one row replaces one stored line',
                    'INVALID_INPUT'
                );
            }
            named[k] = true;
        }
        if (typeof line.productId === 'string') {
            const p = '$' + line.productId;
            counts[p] = (counts[p] || 0) + 1;
        }
    }

    let maps = null;
    let totals = { input: {}, existing: {} };
    if (existingLineItems) {
        const byId = {};
        const groups = {};
        const stored = {};
        for (const row of existingLineItems) {
            if (row && typeof row === 'object') {
                const id = row.lineItemId;
                if (typeof id === 'string' && id !== '') {
                    const k = '$' + id;
                    if (!byId[k]) {
                        byId[k] = row;
                    }
                }
                if (typeof row.productId === 'string') {
                    const p = '$' + row.productId;
                    stored[p] = (stored[p] || 0) + 1;
                    if (id !== null && id !== undefined && !named['$' + id]) {
                        if (!groups[p]) {
                            groups[p] = [];
                        }
                        groups[p].push(row);
                    }
                }
            }
        }
        for (const line of lineItems) {
            const id = line.lineItemId;
            if (typeof id === 'string' && id !== '' && !byId['$' + id]) {
                util.error('Unknown lineItemId ' + id + ' for this order', 'INVALID_INPUT');
            }
        }
        maps = { byId, groups, next: {} };
        totals = { input: counts, existing: stored };
    }

    const enrichedLineItems = [];
    let totalAmountCents = 0;
    const consumed = {};

    for (const lineItem of lineItems) {
        const productId = lineItem.productId;
        const quantity = lineItem.quantity;

        if (typeof quantity !== 'number' || !Number.isFinite(quantity) || quantity < 1) {
            util.error('Quantity must be at least 1 (got ' + quantity + ')', 'INVALID_INPUT');
            return { enrichedLineItems: [], totalAmountCents: 0 };
        }
        // GraphQL Int! already guarantees integrality on the wire; this is
        // defense-in-depth for direct callers of this exported helper.
        if (Math.floor(quantity) !== quantity || quantity > MAX_ORDER_QUANTITY) {
            util.error('Quantity must be an integer between 1 and ' + MAX_ORDER_QUANTITY + ' (got ' + quantity + ')', 'INVALID_INPUT');
            return { enrichedLineItems: [], totalAmountCents: 0 };
        }

        if (!has(productsMap, productId)) {
            util.error('Product ' + productId + ' not found in catalog', 'INVALID_INPUT');
            return { enrichedLineItems: [], totalAmountCents: 0 };
        }

        const product = productsMap[productId];
        if (!product || typeof product.price !== 'number' || !Number.isFinite(product.price) || product.price < 0) {
            util.error('Product ' + productId + ' has no valid price', 'INVALID_INPUT');
            return { enrichedLineItems: [], totalAmountCents: 0 };
        }
        const pricePerUnitCents = unitPriceCents(product.price);
        const pricePerUnit = pricePerUnitCents / 100;
        const subtotalCents = pricePerUnitCents * quantity;
        if (!Number.isFinite(subtotalCents) || subtotalCents > MAX_MONEY_CENTS) {
            util.error('Line subtotal exceeds maximum allowed amount of ' + MAX_MONEY_CENTS + ' cents', 'INVALID_INPUT');
            return { enrichedLineItems: [], totalAmountCents: 0 };
        }
        totalAmountCents += subtotalCents;
        if (!Number.isFinite(totalAmountCents) || totalAmountCents > MAX_MONEY_CENTS) {
            util.error('Order total exceeds maximum allowed amount of ' + MAX_MONEY_CENTS + ' cents', 'INVALID_INPUT');
            return { enrichedLineItems: [], totalAmountCents: 0 };
        }
        const subtotal = subtotalCents / 100;

        const identity = resolveLineIdentity(lineItem, maps, consumed, totals);

        enrichedLineItems.push({
            productId: productId,
            productName: product.productName,
            quantity: quantity,
            pricePerUnit: pricePerUnit,
            subtotal: subtotal,
            lineItemId: identity.lineItemId,
            fulfilledQuantity: identity.fulfilledQuantity
        });
    }

    if (existingLineItems) {
        for (const existing of existingLineItems) {
            if (existing && typeof existing === 'object' && existing.lineItemId != null
                && fulfilledQuantityOf(existing) > 0 && !consumed['$' + existing.lineItemId]) {
                util.error(
                    'lineItemId ' + existing.lineItemId + ' has ' + fulfilledQuantityOf(existing) + ' fulfilled item(s) and cannot be removed from the order; set its quantity instead',
                    'INVALID_INPUT'
                );
            }
        }
    }

    return { enrichedLineItems: enrichedLineItems, totalAmountCents: totalAmountCents };
}
