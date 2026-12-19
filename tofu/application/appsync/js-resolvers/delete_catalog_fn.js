import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

export function request(ctx) {
    const catalogId = ctx.args.catalogId;
    const dbCatalogId = normalizeIdOrPrefix(catalogId, 'CATALOG#');
    // Soft delete: mark isDeleted = true, keep record in table for orphan detection
    return {
        operation: 'UpdateItem',
        key: util.dynamodb.toMapValues({
            catalogId: dbCatalogId
        }),
        update: {
            expression: 'SET isDeleted = :true',
            expressionValues: util.dynamodb.toMapValues({
                ':true': true
            })
        },
        // Shared guard with createUnitCampaign's transactional counter increment:
        // catches a Unit Campaign that committed after the catalogId-index read.
        condition: {
            expression: 'attribute_exists(catalogId) AND (attribute_not_exists(unitCampaignCount) OR unitCampaignCount = :zero)',
            expressionValues: util.dynamodb.toMapValues({
                ':zero': 0
            })
        }
    };
}

export function response(ctx) {
    if (ctx.error) {
        if (ctx.error.type === 'DynamoDB:ConditionalCheckFailedException' || (ctx.error.message && ctx.error.message.indexOf('ConditionalCheckFailed') !== -1)) {
            util.error('Cannot delete catalog: 1 or more Unit Campaign(s) are referencing it.', 'CatalogInUse');
        }
        util.error(ctx.error.message, ctx.error.type);
    }
    return true;
}
