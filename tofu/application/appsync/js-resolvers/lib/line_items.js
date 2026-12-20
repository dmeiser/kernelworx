import { util } from '@aws-appsync/utils';

// Uses for-of + early return: APPSYNC_JS rejects continue/break/Set (ADR-0007).

function hasExistingId(existingLineItems, lineItemId) {
    for (const existing of (existingLineItems || [])) {
        if (existing && typeof existing === 'object' && existing.lineItemId === lineItemId) {
            return true;
        }
    }
    return false;
}

function countByProduct(lines) {
    const counts = {};
    for (const line of lines || []) {
        if (line && typeof line === 'object' && typeof line.productId === 'string') {
            counts[line.productId] = (Object.hasOwn(counts, line.productId) ? counts[line.productId] : 0) + 1;
        }
    }
    return counts;
}

function fulfilledQuantityOf(line) {
    return typeof line.fulfilledQuantity === 'number' ? line.fulfilledQuantity : 0;
}

function matchExistingLine(lineItem, existingLineItems, consumed) {
    for (const existing of (existingLineItems || [])) {
        if (existing && typeof existing === 'object') {
            if (typeof lineItem.lineItemId === 'string' && lineItem.lineItemId !== '') {
                if (existing.lineItemId === lineItem.lineItemId && !Object.hasOwn(consumed, existing.lineItemId)) {
                    return existing;
                }
            } else if (existing.lineItemId !== undefined && existing.lineItemId !== null
                && !Object.hasOwn(consumed, existing.lineItemId)
                && existing.productId === lineItem.productId) {
                return existing;
            }
        }
    }
    return null;
}

function resolveLineIdentity(lineItem, existingLineItems, consumed, productCounts) {
    const existing = matchExistingLine(lineItem, existingLineItems, consumed);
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
            const ambiguous = (productCounts.input[lineItem.productId] || 0) > 1 || (productCounts.existing[existing.productId] || 0) > 1;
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
        consumed[existing.lineItemId] = true;
        return { lineItemId: existing.lineItemId, fulfilledQuantity: existingFulfilled };
    }
    return { lineItemId: util.autoId(), fulfilledQuantity: 0 };
}

export function enrichLineItems(lineItems, catalog, existingLineItems) {
    const productsMap = {};
    for (const product of (catalog && catalog.products) || []) {
        if (product && typeof product.productId === 'string') {
            productsMap[product.productId] = product;
        }
    }

    if (existingLineItems) {
        for (const lineItem of lineItems) {
            if (typeof lineItem.lineItemId === 'string' && lineItem.lineItemId !== ''
                && !hasExistingId(existingLineItems, lineItem.lineItemId)) {
                util.error('Unknown lineItemId ' + lineItem.lineItemId + ' for this order', 'INVALID_INPUT');
            }
        }
    }

    const namedById = {};
    for (const lineItem of lineItems) {
        if (typeof lineItem.lineItemId === 'string' && lineItem.lineItemId !== '') {
            if (Object.hasOwn(namedById, lineItem.lineItemId)) {
                util.error(
                    'lineItemId ' + lineItem.lineItemId + ' appears more than once in this update; one row replaces one stored line',
                    'INVALID_INPUT'
                );
            }
            namedById[lineItem.lineItemId] = true;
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
        }

        if (!Object.hasOwn(productsMap, productId)) {
            util.error('Product ' + productId + ' not found in catalog', 'INVALID_INPUT');
        }

        const product = productsMap[productId];
        if (!product || typeof product.price !== 'number' || !Number.isFinite(product.price) || product.price < 0) {
            util.error('Product ' + productId + ' has no valid price', 'INVALID_INPUT');
        }
        const pricePerUnitCents = Math.round(product.price * 100);
        const pricePerUnit = pricePerUnitCents / 100;
        const subtotalCents = pricePerUnitCents * quantity;
        totalAmountCents += subtotalCents;
        const subtotal = subtotalCents / 100;

        const identity = resolveLineIdentity(lineItem, existingLineItems, consumed, productCounts);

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
                && fulfilledQuantityOf(existing) > 0 && !Object.hasOwn(consumed, existing.lineItemId)) {
                util.error(
                    'lineItemId ' + existing.lineItemId + ' has ' + fulfilledQuantityOf(existing) + ' fulfilled item(s) and cannot be removed from the order; set its quantity instead',
                    'INVALID_INPUT'
                );
            }
        }
    }

    return { enrichedLineItems: enrichedLineItems, totalAmountCents: totalAmountCents };
}
