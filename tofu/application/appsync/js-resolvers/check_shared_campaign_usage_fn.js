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

    const sharedCampaigns = ctx.result.items || [];

    if (sharedCampaigns.length > 0) {
        const message = 'Cannot delete catalog: ' + sharedCampaigns.length + ' shared campaign(s) are referencing it. Please delete those shared campaigns first.';
        util.error(message, 'CatalogInUse');
    }

    return ctx.prev.result;
}
