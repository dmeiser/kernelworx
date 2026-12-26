import { util } from '@aws-appsync/utils';
import { normalizeId, stripIdPrefix } from './ids.js';

export function parseEmbeddedCampaignId(orderId) {
    if (typeof orderId !== 'string' || stripIdPrefix(orderId, 'ORDER#') === orderId) {
        return null;
    }
    const parts = orderId.split('#');
    if (parts.length !== 3 || !parts[1] || !parts[2]) {
        return null;
    }
    return normalizeId(parts[1], 'CAMPAIGN#');
}

export function buildOrderLookupRequest(orderId) {
    const embeddedCampaignId = parseEmbeddedCampaignId(orderId);
    if (embeddedCampaignId) {
        return {
            operation: 'GetItem',
            key: util.dynamodb.toMapValues({ campaignId: embeddedCampaignId, orderId: orderId }),
            consistentRead: true
        };
    }
    return {
        operation: 'Query',
        index: 'orderId-index',
        query: {
        expression: 'orderId = :orderId',
        expressionValues: util.dynamodb.toMapValues({ ':orderId': orderId })
        },
        limit: 1
    };
}
