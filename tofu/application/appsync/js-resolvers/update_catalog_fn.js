import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';
import { isConditionFailure } from './lib/public_order.js';

// Step 2 of the updateCatalog pipeline (VTL -> APPSYNC_JS): validate and
// write, using update_catalog_request.vtl's error vocabulary plus two
// cents-migration rules: priceCents must be a whole non-negative number and
// sortOrder an integer (`% 1 === 0` checks integer-ness; APPSYNC_JS 1.0.0
// rejects the ES integer predicate at CreateFunction time). A carried
// productId is preserved only when it names a product on the catalog step 1
// stashed and is not carried twice; anything else mints PRODUCT#<autoId>.
// description rides only when present. The write condition re-checks owner
// and not-deleted at write time; the isDeleted leg is new and closes the
// delete-race window the step-1 read opens.
export function request(ctx) {
    const input = ctx.args.input || ctx.args;

    if (typeof input.catalogName !== 'string' || input.catalogName.trim() === '') {
        util.error('Catalog name is required', 'INVALID_INPUT');
    }

    if (!Array.isArray(input.products) || input.products.length === 0) {
        util.error('Products array cannot be empty', 'INVALID_INPUT');
    }

    const existing = ctx.stash.existingCatalog;
    const existingProducts = (existing && existing.products) || [];
    const existingProductIds = {};
    for (const product of existingProducts) {
        if (product && typeof product.productId === 'string') {
            existingProductIds[product.productId] = true;
        }
    }
    const seenProductIds = {};

    const productsWithIds = [];
    for (const product of input.products) {
        if (!product || typeof product.productName !== 'string' || product.productName.trim() === '') {
            util.error('Product name is required', 'INVALID_INPUT');
        }

        if (typeof product.priceCents !== 'number' || !Number.isFinite(product.priceCents) || product.priceCents % 1 !== 0 || product.priceCents < 0) {
            util.error('Valid product price is required', 'INVALID_INPUT');
        }

        if (typeof product.sortOrder !== 'number' || !Number.isFinite(product.sortOrder) || product.sortOrder % 1 !== 0) {
            util.error('sortOrder must be a valid integer', 'INVALID_INPUT');
        }

        const productId = product.productId;
        const productWithId = {};
        if (productId !== undefined && productId !== null && productId !== '') {
            if (typeof productId !== 'string') {
                util.error('Product id must be a string', 'INVALID_INPUT');
            }
            if (!Object.hasOwn(existingProductIds, productId)) {
                util.error('Product ' + productId + ' does not exist in this catalog', 'INVALID_INPUT');
            }
            if (Object.hasOwn(seenProductIds, productId)) {
                util.error('Duplicate product id ' + productId, 'INVALID_INPUT');
            }
            seenProductIds[productId] = true;
            productWithId.productId = productId;
        } else {
            productWithId.productId = 'PRODUCT#' + util.autoId();
        }

        productWithId.productName = product.productName;
        productWithId.priceCents = product.priceCents;
        productWithId.sortOrder = product.sortOrder;
        if (product.description) {
            productWithId.description = product.description;
        }

        productsWithIds.push(productWithId);
    }

    const isPublicStr = input.isPublic ? 'true' : 'false';
    const now = util.time.nowISO8601();

    return {
        operation: 'UpdateItem',
        key: util.dynamodb.toMapValues({ catalogId: ctx.args.catalogId }),
        update: {
            expression: 'SET catalogName = :catalogName, isPublic = :isPublic, isPublicStr = :isPublicStr, products = :products, updatedAt = :updatedAt',
            expressionValues: util.dynamodb.toMapValues({
                ':catalogName': input.catalogName,
                ':isPublic': input.isPublic,
                ':isPublicStr': isPublicStr,
                ':products': productsWithIds,
                ':updatedAt': now
            })
        },
        condition: {
            expression: 'attribute_exists(catalogId) AND ownerAccountId = :owner AND (attribute_not_exists(isDeleted) OR isDeleted = :false)',
            expressionValues: util.dynamodb.toMapValues({
                ':owner': normalizeIdOrPrefix(ctx.identity.sub, 'ACCOUNT#'),
                ':false': false
            })
        }
    };
}

export function response(ctx) {
    if (ctx.error) {
        // Condition failure = the catalog changed between the steps (the VTL
        // mapped its single condition failure exactly this way); any other
        // error fails closed, verbatim.
        if (isConditionFailure(ctx.error)) {
            util.error('Catalog not found or access denied', 'FORBIDDEN');
            return null;
        }
        util.error(ctx.error.message, ctx.error.type);
        return null;
    }
    return ctx.result;
}
