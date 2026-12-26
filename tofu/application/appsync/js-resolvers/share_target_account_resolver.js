import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

const PUBLIC_ACCOUNT_FIELDS = [
    'accountId',
    'email',
    'givenName',
    'familyName',
    'city',
    'state',
    'unitType',
    'unitNumber',
    'createdAt',
    'updatedAt',
];

export function request(ctx) {
    const targetAccountId = ctx.source.targetAccountId;

    const dbAccountId = normalizeIdOrPrefix(targetAccountId, 'ACCOUNT#');

    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({
            accountId: dbAccountId
        })
    };
}

export function response(ctx) {
    if (ctx.error) {
        return null;
    }
    if (!ctx.result) {
        return null;
    }

    // Explicit field copy avoids APPSYNC_JS spread limitations (ADR-0007).
    const account = {};
    for (const field of PUBLIC_ACCOUNT_FIELDS) {
        if (ctx.result[field] !== undefined) {
            account[field] = ctx.result[field];
        }
    }
    return account;
}
