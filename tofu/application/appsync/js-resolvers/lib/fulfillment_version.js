import { util } from '@aws-appsync/utils';

// Must match src/utils/order_fulfillment_models.py.
export function fulfillmentVersionGuard(expectedVersion) {
    const placeholder = '#fulfillmentVersion';
    const equality = placeholder + ' = :expectedFulfillmentVersion';
    const versionTest = expectedVersion === 0
        ? '(attribute_not_exists(' + placeholder + ') OR ' + equality + ')'
        : equality;
    return {
        expression: versionTest + ' AND attribute_exists(#orderId)',
        expressionNames: { '#fulfillmentVersion': 'fulfillmentVersion', '#orderId': 'orderId' },
        expressionValues: { ':expectedFulfillmentVersion': expectedVersion }
    };
}

export function nextFulfillmentVersion(current) {
    if (current !== null && current !== undefined && typeof current !== 'number') {
        util.error('fulfillmentVersion must be a number: pass currentFulfillmentVersion(row), not the row', 'INTERNAL_ERROR');
    }
    const observed = typeof current === 'number' && Number.isFinite(current) ? current : 0;
    return observed + 1;
}

export function currentFulfillmentVersion(row) {
    if (!row || typeof row.fulfillmentVersion !== 'number' || !Number.isFinite(row.fulfillmentVersion)) {
        return 0;
    }
    return row.fulfillmentVersion;
}
