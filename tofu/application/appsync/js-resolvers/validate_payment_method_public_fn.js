import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';
import { GLOBAL_PAYMENT_METHODS, PUBLIC_METHOD_UNAVAILABLE } from './lib/public_order.js';

export function request(ctx) {
    const mapped = ctx.stash ? ctx.stash.publicOrder : null;
    const paymentMethod = mapped ? mapped.paymentMethod : null;

    if (typeof paymentMethod !== 'string' || paymentMethod === '') {
        util.error(PUBLIC_METHOD_UNAVAILABLE, 'INVALID_INPUT');
        return null;
    }

    const catalog = ctx.stash ? ctx.stash.catalog : null;
    if (catalog) {
        if (catalog.isDeleted === true) {
            util.error('Catalog is not available for this campaign', 'INVALID_INPUT');
            return null;
        }
        const productsMap = {};
        for (const product of catalog.products || []) {
            if (product && typeof product.productId === 'string') {
                productsMap[product.productId] = product;
            }
        }
        for (const lineItem of mapped.lineItems || []) {
            if (!Object.hasOwn(productsMap, lineItem.productId)) {
                util.error('Product ' + lineItem.productId + ' not found in catalog', 'INVALID_INPUT');
                return null;
            }
            const product = productsMap[lineItem.productId];
            if (!product || typeof product.price !== 'number' || !Number.isFinite(product.price) || product.price < 0) {
                util.error('Product ' + lineItem.productId + ' has no valid price', 'INVALID_INPUT');
                return null;
            }
        }
    }

    if (GLOBAL_PAYMENT_METHODS.includes(paymentMethod.toLowerCase())) {
        ctx.stash.skipPaymentMethodValidation = true;
        return {
            operation: 'GetItem',
            key: util.dynamodb.toMapValues({ accountId: 'NOOP' })
        };
    }

    const ownerAccountId = ctx.stash ? ctx.stash.ownerAccountId : null;
    if (!ownerAccountId) {
        util.error(PUBLIC_METHOD_UNAVAILABLE, 'INVALID_INPUT');
        return null;
    }

    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({ accountId: normalizeIdOrPrefix(ownerAccountId, 'ACCOUNT#') }),
        consistentRead: true
    };
}

export function response(ctx) {
    if (ctx.stash && ctx.stash.skipPaymentMethodValidation) {
        return ctx.prev ? ctx.prev.result : null;
    }

    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
        return null;
    }

    const account = ctx.result;
    const preferences = account && account.preferences ? account.preferences : null;
    const stored = preferences && Array.isArray(preferences.paymentMethods) ? preferences.paymentMethods : [];
    const mapped = ctx.stash.publicOrder;
    const target = mapped.paymentMethod.toLowerCase();

    let found = false;
    for (const method of stored) {
        if (method && typeof method.name === 'string' && method.name.toLowerCase() === target) {
            found = true;
        }
    }

    if (!found) {
        util.error(PUBLIC_METHOD_UNAVAILABLE, 'INVALID_INPUT');
        return null;
    }

    return ctx.prev ? ctx.prev.result : null;
}
