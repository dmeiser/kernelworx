import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

/**
 * Checks whether the catalog is referenced by any Unit Campaign.
 *
 * Queries the Unit Campaigns table's catalogId-index (SHOW_AND_SELL_DATA_MODEL.md
 * §5.5: "catalog-usage delete guard, never authorization"). Unit Campaigns have
 * no delete mutation, so a catalog any Unit Campaign still references cannot be
 * soft-deleted as unused.
 */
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
        limit: 5  // Only need a few to confirm usage
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }

    const unitCampaigns = ctx.result.items || [];

    if (unitCampaigns.length > 0) {
        const message = 'Cannot delete catalog: ' + unitCampaigns.length + ' Unit Campaign(s) are referencing it.';
        util.error(message, 'CatalogInUse');
    }

    return ctx.prev.result;  // Pass through catalog from previous step
}
