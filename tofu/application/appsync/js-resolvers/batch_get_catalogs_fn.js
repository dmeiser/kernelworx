import { util, runtime } from '@aws-appsync/utils';
import { extractUniqueCatalogIds, attachCatalogs } from './lib/batch_catalogs.js';

const tableName = '${table_name}';

const BATCH_GET_LIMIT = 100;

export function request(ctx) {
    const connection = ctx.prev.result || null;
    const campaigns = connection && Array.isArray(connection.campaigns) ? connection.campaigns : [];
    const catalogIds = extractUniqueCatalogIds(campaigns);

    if (catalogIds.length === 0) {
        return runtime.earlyReturn(connection);
    }

    if (catalogIds.length > BATCH_GET_LIMIT) {
        util.error('Too many catalogs to batch fetch (' + catalogIds.length + ')', 'BadRequest');
    }

    const keys = [];
    for (const catalogId of catalogIds) {
        keys.push(util.dynamodb.toMapValues({ catalogId: catalogId }));
    }

    return {
        operation: 'BatchGetItem',
        tables: {
            [tableName]: { keys: keys }
        }
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }

    const tableData = ctx.result && ctx.result.data ? ctx.result.data[tableName] : null;
    const unprocessed = ctx.result && ctx.result.unprocessedKeys ? ctx.result.unprocessedKeys[tableName] : null;
    if (unprocessed && unprocessed.length > 0) {
        util.error('Failed to fetch ' + unprocessed.length + ' catalog(s)', 'InternalError');
    }

    const connection = ctx.prev.result || null;
    const campaigns = connection && Array.isArray(connection.campaigns) ? connection.campaigns : [];
    const mapped = attachCatalogs(campaigns, tableData, false);
    if (connection && Array.isArray(connection.campaigns)) {
        return { ...connection, campaigns: mapped };
    }
    return mapped;
}
