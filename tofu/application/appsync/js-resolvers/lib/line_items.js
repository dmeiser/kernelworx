import { util } from '@aws-appsync/utils';

/**
 * Shared order line-item enrichment (originally #535, extended by Show &
 * Sell slice 3A). The authenticated createOrder/updateOrder pipelines used
 * to carry their own copies of this price/total math; a one-character
 * divergence (round vs floor, a dropped `/ 100`) could make an order's
 * total disagree with the other pipeline and with the CSV/XLSX reports
 * that reconcile against it. One owner for the money math, pinned by
 * lib/line_items.test.js. Slice 3A moved the authenticated writes to the
 * order-operations Lambda; this shared core still stamps the two fields
 * the fulfillment surface needs on every line: a generated `lineItemId`
 * (stable so fulfillments can address the line across updates) and
 * `fulfilledQuantity: 0` (nothing fulfilled until a fulfillment record
 * consumes it).
 *
 * Money is integer cents end to end: catalog products carry priceCents (a
 * whole number), every derived value is an integer multiple of cents, and no
 * step divides by 100 or rounds a float. The integer check rides on `% 1`
 * because APPSYNC_JS 1.0.0 rejects Number.isInteger at CreateFunction time.
 */
export function enrichLineItems(lineItems, catalog) {
    const productsMap = {};
    for (const product of (catalog && catalog.products) || []) {
        if (product && typeof product.productId === 'string') {
            productsMap[product.productId] = product;
        }
    }

    const enrichedLineItems = [];
    let totalAmountCents = 0;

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
        if (!product || typeof product.priceCents !== 'number' || !Number.isFinite(product.priceCents) || product.priceCents % 1 !== 0 || product.priceCents < 0) {
            util.error('Product ' + productId + ' has no valid price', 'INVALID_INPUT');
        }

        const pricePerUnitCents = product.priceCents;
        const subtotalCents = pricePerUnitCents * quantity;
        totalAmountCents += subtotalCents;

        enrichedLineItems.push({
            lineItemId: util.autoId(),
            productId: productId,
            productName: product.productName,
            quantity: quantity,
            fulfilledQuantity: 0,
            pricePerUnitCents: pricePerUnitCents,
            subtotalCents: subtotalCents
        });
    }

    return { enrichedLineItems: enrichedLineItems, totalAmountCents: totalAmountCents };
}
