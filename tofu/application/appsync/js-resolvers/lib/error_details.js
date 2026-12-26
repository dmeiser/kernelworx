// Mirror of _AUTHORIZED_ERROR_DETAILS in src/utils/handlers.py — keep in sync.
// Also mirrored as AUTHORIZED_SUBCODES in frontend/src/lib/api-utils.ts.
// tests/unit/test_authorized_error_details_sync.py asserts all three agree.
const AUTHORIZED_ERROR_DETAILS = {
    CONFLICT: {
        OPERATION_TOO_LARGE: ['subcode', 'plannedActions', 'maxActions', 'reduction'],
        DUPLICATE_PAYMENT_METHOD_NAME: ['subcode'],
        PAYMENT_METHOD_LIMIT_REACHED: ['subcode'],
        ORDER_INDEX_INCOMPLETE: ['subcode'],
        VERSION_MISMATCH: ['subcode'],
        STALE_SALE_REVISION: ['subcode'],
        WE_OWE_VERSION_STALE: ['subcode'],
    },
    INVALID_INPUT: {
        DUPLICATE_UNIT_METADATA: ['subcode'],
    },
};

export function buildErrorInfo(result) {
    const errorInfo = { errorCode: result.errorCode };
    const details = result.details;
    if (!details || typeof details !== 'object') {
        return errorInfo;
    }
    const byCode = Object.hasOwn(AUTHORIZED_ERROR_DETAILS, result.errorCode)
        ? AUTHORIZED_ERROR_DETAILS[result.errorCode]
        : null;
    const allowedKeys =
        byCode && typeof details.subcode === 'string' && Object.hasOwn(byCode, details.subcode)
            ? byCode[details.subcode]
            : null;
    if (!Array.isArray(allowedKeys)) {
        return errorInfo;
    }
    const safeDetails = {};
    for (const key of allowedKeys) {
        if (details[key] !== undefined && details[key] !== null) {
            safeDetails[key] = details[key];
        }
    }
    errorInfo.details = safeDetails;
    return errorInfo;
}
