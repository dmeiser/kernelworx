import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';
import { unitPriceCents } from './lib/line_items.js';

const MAX_PRODUCT_NAME_LENGTH = 100;

function isNonBlankString(value) {
    return typeof value === 'string' && value.trim().length > 0;
}

function isValidPrice(value) {
    return typeof value === 'number' && Number.isFinite(value) && value >= 0;
}

export function request(ctx) {
    const input = ctx.args.input || {};
    if (!isNonBlankString(input.catalogName)) {
        util.error('Catalog name is required', 'INVALID_INPUT');
    }
    if (!Array.isArray(input.products) || input.products.length === 0) {
        util.error('Products array cannot be empty', 'INVALID_INPUT');
    }

    const existingProducts = (ctx.stash && ctx.stash.existingCatalogProducts) || [];
    const existingIds = {};
    for (const existing of existingProducts) {
        if (existing && typeof existing.productId === 'string') {
            existingIds[existing.productId] = true;
        }
    }

    const seenIds = {};
    const products = input.products.map((product, index) => {
        if (!product || !isNonBlankString(product.productName)) {
            util.error('Product name is required', 'INVALID_INPUT');
        }
        if (product.productName.trim().length > MAX_PRODUCT_NAME_LENGTH) {
            util.error('Product name must not exceed ' + MAX_PRODUCT_NAME_LENGTH + ' characters', 'INVALID_INPUT');
        }
        if (!isValidPrice(product.price)) {
            util.error('Valid product price is required', 'INVALID_INPUT');
        }
        unitPriceCents(product.price);

        let productId;
        if (product.productId !== undefined && product.productId !== null) {
            if (!isNonBlankString(product.productId)) {
                util.error('Valid productId is required', 'INVALID_INPUT');
            }
            if (!Object.hasOwn(existingIds, product.productId)) {
                util.error('Unknown productId for this catalog', 'INVALID_INPUT');
            }
            if (Object.hasOwn(seenIds, product.productId)) {
                util.error('Duplicate productId in catalog update', 'INVALID_INPUT');
            }
            seenIds[product.productId] = true;
            productId = product.productId;
        } else {
            productId = 'PRODUCT#' + util.autoId();
        }

        const stored = {
            productId,
            productName: product.productName,
            price: product.price,
            sortOrder: typeof product.sortOrder === 'number' ? product.sortOrder : index,
        };
        if (product.description) {
            stored.description = product.description;
        }
        return stored;
    });

    const isPublic = input.isPublic === true;
    const conditions = [
        'attribute_exists(catalogId)',
        'ownerAccountId = :ownerId',
        '(attribute_not_exists(isDeleted) OR isDeleted = :notDeleted)',
    ];
    const conditionValues = {
        ':ownerId': normalizeIdOrPrefix(ctx.identity.sub, 'ACCOUNT#'),
        ':notDeleted': false,
    };
    if (ctx.stash && ctx.stash.existingCatalogProductsExisted === true) {
        conditions.push('products = :expectedProducts');
        conditionValues[':expectedProducts'] = existingProducts;
    } else {
        conditions.push('(attribute_not_exists(products) OR attribute_type(products, :nullType))');
        conditionValues[':nullType'] = 'NULL';
    }
    const storedUpdatedAt = ctx.stash ? ctx.stash.existingCatalogUpdatedAt : null;
    if (typeof storedUpdatedAt === 'string' && storedUpdatedAt.length > 0) {
        conditions.push('updatedAt = :expectedUpdatedAt');
        conditionValues[':expectedUpdatedAt'] = storedUpdatedAt;
    }

    return {
        operation: 'UpdateItem',
        key: util.dynamodb.toMapValues({
            catalogId: normalizeIdOrPrefix(ctx.args.catalogId, 'CATALOG#'),
        }),
        update: {
            expression: 'SET catalogName = :catalogName, isPublic = :isPublic, isPublicStr = :isPublicStr, products = :products, updatedAt = :updatedAt',
            expressionValues: util.dynamodb.toMapValues({
                ':catalogName': input.catalogName,
                ':isPublic': isPublic,
                ':isPublicStr': isPublic ? 'true' : 'false',
                ':products': products,
                ':updatedAt': util.time.nowISO8601(),
            }),
        },
        condition: {
            expression: conditions.join(' AND '),
            expressionValues: util.dynamodb.toMapValues(conditionValues),
        },
    };
}

export function response(ctx) {
    if (ctx.error) {
        if (ctx.error.type === 'DynamoDB:ConditionalCheckFailedException') {
            util.error('Catalog was modified or deleted; reload and try again', 'CONFLICT');
        }
        if (ctx.error.type && ctx.error.type.startsWith('DynamoDB:')) {
            util.error('Catalog update failed; please try again', 'INTERNAL_ERROR');
        }
        util.error(ctx.error.message, ctx.error.type);
    }
    return ctx.result;
}
