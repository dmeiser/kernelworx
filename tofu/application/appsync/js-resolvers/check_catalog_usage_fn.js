import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

export function request(ctx) {
    const catalogId = ctx.args.catalogId;
    const dbCatalogId = normalizeIdOrPrefix(catalogId, 'CATALOG#');
    return {
        operation: 'Query',
        index: 'catalogId-index',
        query: {
        expression: 'catalogId = :catalogId',
        expressionValues: util.dynamodb.toMapValues({
            ':catalogId': dbCatalogId
        })
        },
        limit: 5
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    
    const campaigns = ctx.result.items || [];
    
    if (campaigns.length > 0) {
        const message = 'Cannot delete catalog: ' + campaigns.length + ' campaign(s) are using it. Please update or delete those campaigns first.';
        util.error(message, 'CatalogInUse');
    }
    
    return ctx.prev.result;
}
