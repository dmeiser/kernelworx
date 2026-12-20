import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './ids.js';

export function expectedOwnerKey(sub) {
    return normalizeIdOrPrefix(sub, 'ACCOUNT#');
}

export function ownerGetItemRequest(sub, profileId) {
    const dbProfileId = normalizeIdOrPrefix(profileId, 'PROFILE#');
    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({ ownerAccountId: expectedOwnerKey(sub), profileId: dbProfileId }),
        consistentRead: true
    };
}
