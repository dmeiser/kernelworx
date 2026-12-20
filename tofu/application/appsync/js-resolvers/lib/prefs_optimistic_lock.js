import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './ids.js';

export function buildPaymentMethodWrite(accountId, readPreferencesExisted, readPreferences, updatedMethods) {
    const conditionExpression = readPreferencesExisted
        ? 'attribute_exists(accountId) AND preferences = :readPrefs'
        : 'attribute_exists(accountId) AND attribute_not_exists(preferences)';

    const conditionValues = {};
    if (readPreferencesExisted) {
        conditionValues[':readPrefs'] = readPreferences;
    }

    return {
        operation: 'UpdateItem',
        key: util.dynamodb.toMapValues({ accountId: normalizeIdOrPrefix(accountId, 'ACCOUNT#') }),
        update: {
            expression: 'SET #prefs.#pm = :methods',
            expressionNames: {
                '#prefs': 'preferences',
                '#pm': 'paymentMethods'
            },
            expressionValues: util.dynamodb.toMapValues({
                ':methods': updatedMethods
            })
        },
        condition: {
            expression: conditionExpression,
            expressionValues: util.dynamodb.toMapValues(conditionValues)
        }
    };
}

export function mapPaymentMethodWriteError(ctx) {
    if (ctx.error) {
        if (ctx.error.type === 'DynamoDB:ConditionalCheckFailedException') {
            util.error('Payment methods were modified by another request. Please retry.', 'ConflictException');
        }
        util.error(ctx.error.message, ctx.error.type);
    }
}
