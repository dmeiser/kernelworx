
import { util } from '@aws-appsync/utils';

export function currentUnitCampaignId(guard) {
    if (!guard || guard.activeUnitCampaignId == null) {
        return null;
    }
    return asText(guard.activeUnitCampaignId);
}

// `+ ''` instead of String(): APPSYNC_JS rejects String() (ADR-0007).
function asText(value) {
    return typeof value === 'string' ? value : value + '';
}

export function orderOrigin(guard) {
    const unitCampaignId = currentUnitCampaignId(guard);
    const unitId = guard && guard.unitId != null ? asText(guard.unitId) : null;
    return { unitId: unitId, unitCampaignId: unitCampaignId };
}

export function membershipGuardKey(campaignId) {
    return util.dynamodb.toMapValues({ pk: 'SCOUT_CAMPAIGN#' + campaignId, sk: 'MEMBERSHIP_GUARD' });
}

export function membershipGuardCurrencyCheck(unitCampaignsTable, campaignId, guard) {
    const joinedTo = currentUnitCampaignId(guard);
    return {
        operation: 'ConditionCheck',
        table: unitCampaignsTable,
        key: membershipGuardKey(campaignId),
        condition:
            guard == null
                ? {
                      expression: 'attribute_not_exists(#pk)',
                      expressionNames: { '#pk': 'pk' }
                  }
                : joinedTo !== null
                  ? {
                        expression: 'activeUnitCampaignId = :joinedTo',
                        expressionValues: util.dynamodb.toMapValues({ ':joinedTo': joinedTo })
                    }
                  : { expression: 'attribute_not_exists(activeUnitCampaignId)' }
    };
}

// Parses error string via indexOf/split: APPSYNC_JS rejects regex literals (ADR-0007).
export function cancelledTransactIndexes(error) {
    const indexes = [];
    const message = error && typeof error.message === 'string' ? error.message : '';
    const opened = message.indexOf('[');
    if (opened === -1) {
        return indexes;
    }
    const afterOpen = message.substring(opened + 1);
    const closed = afterOpen.indexOf(']');
    if (closed === -1) {
        return indexes;
    }
    let position = 0;
    for (const reason of afterOpen.substring(0, closed).split(',')) {
        const trimmed = reason.trim();
        if (trimmed !== '' && trimmed !== 'None' && trimmed !== 'null') {
            indexes.push(position);
        }
        position = position + 1;
    }
    return indexes;
}

// Retryable transaction/throttling classification, checked before business-rule refusals (ADR-0009 pattern).
export function isRetryableTransactError(error) {
    const type = error && error.type !== undefined ? error.type : '';
    const message = error && typeof error.message === 'string' ? error.message : '';
    return type.indexOf('TransactionConflict') !== -1
        || type.indexOf('TransactionInProgress') !== -1
        || type.indexOf('Throttling') !== -1
        || type.indexOf('ProvisionedThroughput') !== -1
        || type.indexOf('TooManyRequests') !== -1
        || type.indexOf('RequestLimitExceeded') !== -1
        || message.indexOf('TransactionConflict') !== -1
        || message.indexOf('Throttling') !== -1
        || message.indexOf('ProvisionedThroughput') !== -1
        || message.indexOf('RequestLimitExceeded') !== -1;
}
