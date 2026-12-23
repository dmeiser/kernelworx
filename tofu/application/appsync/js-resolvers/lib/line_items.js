import { util } from '@aws-appsync/utils';

// Uses for-of + early return: APPSYNC_JS rejects continue/break/Set (ADR-0007).

// Pre-indexed once per call so enrichLineItems stays O(L) instead of the
// O(L^2) nested scans it replaced; existingLineItems can be as large as
// MAX_ORDER_LINE_ITEMS rows per stored order.
function indexExistingLines(existingLineItems) {
    const byLineItemId = {};
    const byProductId = {};
    for (const existing of (existingLineItems || [])) {
        if (existing && typeof existing === 'object') {
            const id = existing.lineItemId;
            const presentId = id !== undefined && id !== null;
            const productId = typeof existing.productId === 'string' ? existing.productId : null;
            if (typeof id === 'string' && id !== '') {
                const idKey = '$' + id;
                const byIdBucket = Object.hasOwn(byLineItemId, idKey) ? byLineItemId[idKey] : [];
                byIdBucket.push(existing);
                byLineItemId[idKey] = byIdBucket;
            }
            if (presentId && productId !== null) {
                const productKey = '$' + productId;
                const byProductBucket = Object.hasOwn(byProductId, productKey) ? byProductId[productKey] : [];
                byProductBucket.push(existing);
                byProductId[productKey] = byProductBucket;
            }
        }
    }
    return { byLineItemId: byLineItemId, byProductId: byProductId };
}

function firstUnconsumed(bucket, consumed) {
    for (const candidate of bucket) {
        if (!Object.hasOwn(consumed, '$' + candidate.lineItemId)) {
            return candidate;
        }
    }
    return null;
}

function countByProduct(lines) {
    const counts = {};
    for (const line of lines || []) {
        if (line && typeof line === 'object' && typeof line.productId === 'string') {
            const productKey = '$' + line.productId;
            counts[productKey] = (Object.hasOwn(counts, productKey) ? counts[productKey] : 0) + 1;
        }
    }
    return counts;
}

function fulfilledQuantityOf(line) {
    return typeof line.fulfilledQuantity === 'number' ? line.fulfilledQuantity : 0;
}

function matchExistingLine(lineItem, existingIndex, consumed) {
    const namedById = typeof lineItem.lineItemId === 'string' && lineItem.lineItemId !== '';
    const table = namedById ? existingIndex.byLineItemId : existingIndex.byProductId;
    const key = namedById ? lineItem.lineItemId : lineItem.productId;
    const prefixedKey = '$' + key;
    const bucket = Object.hasOwn(table, prefixedKey) ? table[prefixedKey] : [];
    return firstUnconsumed(bucket, consumed);
}

function resolveLineIdentity(lineItem, existingIndex, consumed, productCounts) {
    const existing = matchExistingLine(lineItem, existingIndex, consumed);
    if (existing) {
        const existingFulfilled = fulfilledQuantityOf(existing);
        const hasHistory = existingFulfilled > 0;
        const namedById = typeof lineItem.lineItemId === 'string' && lineItem.lineItemId !== '';

        if (hasHistory) {
            if (namedById && existing.productId !== lineItem.productId) {
                util.error(
                    'lineItemId ' + lineItem.lineItemId + ' has already been fulfilled and cannot change product',
                    'INVALID_INPUT'
                );
                return null;
            }
            const ambiguous = (productCounts.input['$' + lineItem.productId] || 0) > 1 || (productCounts.existing['$' + existing.productId] || 0) > 1;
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

// Must stay aligned with src/utils/show_and_sell_sale_models.py (MAX_MONEY_CENTS = 100_000_000)
// and src/utils/inventory_models.py (MAX_QUANTITY = 1_000_000). Named MAX_ORDER_QUANTITY
// here: lib/public_order.js exports a different MAX_QUANTITY = 999 for anonymous orders.
// POW10.length and MAX_MONEY_CENTS_DIGITS both match the 9 decimal digits of MAX_MONEY_CENTS.
// Named MAX_ORDER_LINE_ITEMS here: lib/public_order.js exports a different
// MAX_LINE_ITEMS = 20 for anonymous orders, and the two must not collide in
// the create_public_order_fn.js bundle that imports both modules.
export const MAX_MONEY_CENTS = 100000000;
export const MAX_ORDER_QUANTITY = 1000000;
export const MAX_ORDER_LINE_ITEMS = 100;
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
    if (lineItems && lineItems.length > MAX_ORDER_LINE_ITEMS) {
        util.error('Order must have at most ' + MAX_ORDER_LINE_ITEMS + ' line items', 'INVALID_INPUT');
    }

    const productsMap = {};
    for (const product of (catalog && catalog.products) || []) {
        if (product && typeof product.productId === 'string') {
            productsMap['$' + product.productId] = product;
        }
    }

    const existingIndex = indexExistingLines(existingLineItems);

    if (existingLineItems) {
        for (const lineItem of lineItems) {
            if (typeof lineItem.lineItemId === 'string' && lineItem.lineItemId !== ''
                && !Object.hasOwn(existingIndex.byLineItemId, '$' + lineItem.lineItemId)) {
                util.error('Unknown lineItemId ' + lineItem.lineItemId + ' for this order', 'INVALID_INPUT');
            }
        }
    }

    const namedById = {};
    for (const lineItem of lineItems) {
        if (typeof lineItem.lineItemId === 'string' && lineItem.lineItemId !== '') {
            const idKey = '$' + lineItem.lineItemId;
            if (Object.hasOwn(namedById, idKey)) {
                util.error(
                    'lineItemId ' + lineItem.lineItemId + ' appears more than once in this update; one row replaces one stored line',
                    'INVALID_INPUT'
                );
            }
            namedById[idKey] = true;
        }
    }

    const productCounts = existingLineItems
        ? { input: countByProduct(lineItems), existing: countByProduct(existingLineItems) }
        : { input: {}, existing: {} };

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

        if (!Object.hasOwn(productsMap, '$' + productId)) {
            util.error('Product ' + productId + ' not found in catalog', 'INVALID_INPUT');
            return { enrichedLineItems: [], totalAmountCents: 0 };
        }

        const product = productsMap['$' + productId];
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

        const identity = resolveLineIdentity(lineItem, existingIndex, consumed, productCounts);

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
            if (existing && typeof existing === 'object' && existing.lineItemId !== null && existing.lineItemId !== undefined
                && fulfilledQuantityOf(existing) > 0 && !Object.hasOwn(consumed, '$' + existing.lineItemId)) {
                util.error(
                    'lineItemId ' + existing.lineItemId + ' has ' + fulfilledQuantityOf(existing) + ' fulfilled item(s) and cannot be removed from the order; set its quantity instead',
                    'INVALID_INPUT'
                );
            }
        }
    }

    return { enrichedLineItems: enrichedLineItems, totalAmountCents: totalAmountCents };
}
