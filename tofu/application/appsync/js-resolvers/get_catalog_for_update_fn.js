import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

/**
 * First step of the updateCatalog pipeline: read the stored catalog strongly
 * consistently before any write, enforce owner-only access, and stash its
 * product list so the write step can verify that every supplied productId
 * belongs to this catalog.
 */
export function request(ctx) {
    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({
            catalogId: normalizeIdOrPrefix(ctx.args.catalogId, 'CATALOG#'),
        }),
        consistentRead: true,
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    const catalog = ctx.result;
    const callerAccountId = normalizeIdOrPrefix(ctx.identity.sub, 'ACCOUNT#');
    if (!catalog || catalog.isDeleted === true || catalog.ownerAccountId !== callerAccountId) {
        util.error('Catalog not found or access denied', 'FORBIDDEN');
    }
    const hasProductList = Array.isArray(catalog.products);
    ctx.stash.existingCatalogProducts = hasProductList ? catalog.products : [];
    ctx.stash.existingCatalogProductsExisted = hasProductList;
    ctx.stash.existingCatalogUpdatedAt = catalog.updatedAt || null;
    return catalog;
}
