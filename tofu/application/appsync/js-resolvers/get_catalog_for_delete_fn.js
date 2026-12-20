import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

export function request(ctx) {
    const catalogId = ctx.args.catalogId;
    const dbCatalogId = normalizeIdOrPrefix(catalogId, 'CATALOG#');
    ctx.stash.callerId = ctx.identity.sub;
    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({
        catalogId: dbCatalogId
        })
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    if (!ctx.result) {
        util.error('Catalog not found', 'NOT_FOUND');
    }
    
    const catalog = ctx.result;
    const callerId = ctx.stash.callerId;
    
    const groupsClaim = ctx.identity.claims['cognito:groups'];
    let groups = [];
    if (Array.isArray(groupsClaim)) {
        groups = groupsClaim;
    } else if (typeof groupsClaim === 'string') {
        groups = [groupsClaim];
    }
    const isAdmin = groups.includes('ADMIN');
    const hasMfa = ctx.identity && ctx.identity.claims ? ctx.identity.claims['mfa'] === true : false;
    const isOwner = catalog.ownerAccountId === normalizeIdOrPrefix(callerId, 'ACCOUNT#');
    
    if (isOwner) {
        ctx.stash.authorized = true;
    } else if (isAdmin && hasMfa) {
        ctx.stash.authorized = true;
    } else if (isAdmin) {
        util.error('MFA required', 'FORBIDDEN');
    } else {
        util.error('Not authorized to delete this catalog', 'FORBIDDEN');
    }
    
    ctx.stash.catalog = catalog;
    return catalog;
}
