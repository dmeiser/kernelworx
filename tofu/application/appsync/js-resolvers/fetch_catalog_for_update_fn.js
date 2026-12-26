import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

export function request(ctx) {
    if (ctx.stash.skipCatalog) {
        return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({ catalogId: 'NOOP' })
        };
    }
    
    const rawCatalogId = ctx.stash.catalogId;
    if (!rawCatalogId) {
        util.error('Catalog ID not found in stash', 'INVALID_INPUT');
    }
    const catalogId = normalizeIdOrPrefix(rawCatalogId, 'CATALOG#');
    ctx.stash.catalogId = catalogId;
    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({ catalogId: catalogId }),
        consistentRead: true
    };
}

export function response(ctx) {
    if (ctx.stash.skipCatalog) {
        return null;
    }
    
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    
    if (!ctx.result) {
        util.error('Catalog not found for id: ' + ctx.stash.catalogId, 'NOT_FOUND');
    }
    
    ctx.stash.catalog = ctx.result;
    return ctx.result;
}
