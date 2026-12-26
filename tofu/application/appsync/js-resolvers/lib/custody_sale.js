import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './ids.js';

// Restricted to APPSYNC_JS 1.0.0 subset (ADR-0007).

export const MODE_NONE = 'NONE';
export const MODE_CONSUME_SCOUT_CUSTODY = 'CONSUME_SCOUT_CUSTODY';

export const RECORD_TYPE_FULFILL = 'FULFILL';
export const SOURCE_SCOUT_CUSTODY = 'SCOUT_CUSTODY';

export const MOVEMENT_SCOUT_SALE_CONSUME = 'SCOUT_SALE_CONSUME';

// Written COMPLETED directly: each APPSYNC_JS function allows one datastore call.
export const MARKER_STATUS_COMPLETED = 'COMPLETED';
export const MARKER_STATUS_IN_FLIGHT = 'IN_FLIGHT';
export const MARKER_TTL_SECONDS = 7 * 24 * 60 * 60;
export const MAX_SALE_TRANSACT_ACTIONS = 90;

// Uses indexOf/split instead of regex: APPSYNC_JS rejects regexes (ADR-0007).
const KEY_SAFE_CHARACTERS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789#:_-.';
const CREATE_ORDER_OPERATION = 'createOrder';
const IDEMPOTENCY_KEY_MAX_CHARS = 128;

export function parseFulfillmentMode(input) {
    const mode = input ? input.fulfillmentMode : null;
    if (mode == null) {
        return MODE_NONE;
    }
    if (mode !== MODE_NONE && mode !== MODE_CONSUME_SCOUT_CUSTODY) {
        util.error('Unknown fulfillment mode: ' + mode, 'INVALID_INPUT');
        return MODE_NONE;
    }
    return mode;
}

export function idempotencyKeyFor(mode, input) {
    if (mode !== MODE_CONSUME_SCOUT_CUSTODY) {
        return null;
    }
    const raw = input && input.idempotencyKey != null ? input.idempotencyKey + '' : '';
    const key = raw.trim();
    if (key === '') {
        util.error('A request key is required when consuming stock with the Scout', 'INVALID_INPUT');
        return null;
    }
    if (key.length > IDEMPOTENCY_KEY_MAX_CHARS || !isKeySafe(key)) {
        util.error('Request key must be 1-128 characters of A-Z a-z 0-9 # : _ - .', 'INVALID_INPUT');
        return null;
    }
    return key;
}

function isKeySafe(value) {
    for (const character of value) {
        if (KEY_SAFE_CHARACTERS.indexOf(character) === -1) {
            return false;
        }
    }
    return true;
}

function escapeKeySegment(value) {
    return (value + '').split('#').join('%23');
}

export function markerKeysFor(actorId, campaignId, idempotencyKey) {
    return {
        pk: 'IDEM#' + escapeKeySegment(actorId) + '#' + CREATE_ORDER_OPERATION + '#' + escapeKeySegment(campaignId),
        sk: 'IDEM#' + idempotencyKey
    };
}

// Deterministic non-hash fingerprint: APPSYNC_JS has no crypto hash API.
export function requestFingerprint(values) {
    const lines = [];
    for (const line of values.lineItems || []) {
        lines.push(line.productId + '|' + line.quantity);
    }
    return JSON.stringify({
        mode: values.mode,
        profileId: values.profileId,
        campaignId: values.campaignId,
        customerName: cleanField(values.customerName),
        customerPhone: cleanField(values.customerPhone),
        customerAddress: canonicalAddress(values.customerAddress),
        orderDate: cleanField(values.orderDate),
        paymentMethod: cleanField(values.paymentMethod),
        notes: cleanField(values.notes),
        lineItems: lines
    });
}

function cleanField(value) {
    return value == null ? null : (value + '').trim();
}

function canonicalAddress(address) {
    if (address == null) {
        return null;
    }
    return {
        street: cleanField(address.street),
        city: cleanField(address.city),
        state: cleanField(address.state),
        zipCode: cleanField(address.zipCode)
    };
}

export function unitAdminGrantKey(unitId, accountId) {
    return { pk: 'UNIT#' + unitId, sk: 'GRANT#' + accountId };
}

// Write path keys rows by Python's str.casefold() (src/utils/unit_payment_models.py), which has no
// JS equivalent and differs from toLowerCase() on final sigma, ligatures, Cherokee and newer code
// points. Keyed by the JS-lowercased char (or kept original in CASEFOLD_KEEP_LOWER); substring
// lookup avoids regex and banned char-code methods, which APPSYNC_JS 1.0.0 rejects (ADR-0007).
const CASEFOLD_MAP = {
    '\u00b5': '\u03bc', '\u00df': 'ss', '\u0149': '\u02bcn', '\u017f': 's',
    '\u01f0': 'j\u030c', '\u0345': '\u03b9', '\u0390': '\u03b9\u0308\u0301', '\u03b0': '\u03c5\u0308\u0301',
    '\u03c2': '\u03c3', '\u03d0': '\u03b2', '\u03d1': '\u03b8', '\u03d5': '\u03c6',
    '\u03d6': '\u03c0', '\u03f0': '\u03ba', '\u03f1': '\u03c1', '\u03f5': '\u03b5',
    '\u0587': '\u0565\u0582', '\u13f8': '\u13f0', '\u13f9': '\u13f1', '\u13fa': '\u13f2',
    '\u13fb': '\u13f3', '\u13fc': '\u13f4', '\u13fd': '\u13f5', '\u1c80': '\u0432',
    '\u1c81': '\u0434', '\u1c82': '\u043e', '\u1c83': '\u0441', '\u1c84': '\u0442',
    '\u1c85': '\u0442', '\u1c86': '\u044a', '\u1c87': '\u0463', '\u1c88': '\ua64b',
    '\u1e96': 'h\u0331', '\u1e97': 't\u0308', '\u1e98': 'w\u030a', '\u1e99': 'y\u030a',
    '\u1e9a': 'a\u02be', '\u1e9b': '\u1e61', '\u1f50': '\u03c5\u0313', '\u1f52': '\u03c5\u0313\u0300',
    '\u1f54': '\u03c5\u0313\u0301', '\u1f56': '\u03c5\u0313\u0342', '\u1f80': '\u1f00\u03b9', '\u1f81': '\u1f01\u03b9',
    '\u1f82': '\u1f02\u03b9', '\u1f83': '\u1f03\u03b9', '\u1f84': '\u1f04\u03b9', '\u1f85': '\u1f05\u03b9',
    '\u1f86': '\u1f06\u03b9', '\u1f87': '\u1f07\u03b9', '\u1f90': '\u1f20\u03b9', '\u1f91': '\u1f21\u03b9',
    '\u1f92': '\u1f22\u03b9', '\u1f93': '\u1f23\u03b9', '\u1f94': '\u1f24\u03b9', '\u1f95': '\u1f25\u03b9',
    '\u1f96': '\u1f26\u03b9', '\u1f97': '\u1f27\u03b9', '\u1fa0': '\u1f60\u03b9', '\u1fa1': '\u1f61\u03b9',
    '\u1fa2': '\u1f62\u03b9', '\u1fa3': '\u1f63\u03b9', '\u1fa4': '\u1f64\u03b9', '\u1fa5': '\u1f65\u03b9',
    '\u1fa6': '\u1f66\u03b9', '\u1fa7': '\u1f67\u03b9', '\u1fb2': '\u1f70\u03b9', '\u1fb3': '\u03b1\u03b9',
    '\u1fb4': '\u03ac\u03b9', '\u1fb6': '\u03b1\u0342', '\u1fb7': '\u03b1\u0342\u03b9', '\u1fbe': '\u03b9',
    '\u1fc2': '\u1f74\u03b9', '\u1fc3': '\u03b7\u03b9', '\u1fc4': '\u03ae\u03b9', '\u1fc6': '\u03b7\u0342',
    '\u1fc7': '\u03b7\u0342\u03b9', '\u1fd2': '\u03b9\u0308\u0300', '\u1fd3': '\u03b9\u0308\u0301', '\u1fd6': '\u03b9\u0342',
    '\u1fd7': '\u03b9\u0308\u0342', '\u1fe2': '\u03c5\u0308\u0300', '\u1fe3': '\u03c5\u0308\u0301', '\u1fe4': '\u03c1\u0313',
    '\u1fe6': '\u03c5\u0342', '\u1fe7': '\u03c5\u0308\u0342', '\u1ff2': '\u1f7c\u03b9', '\u1ff3': '\u03c9\u03b9',
    '\u1ff4': '\u03ce\u03b9', '\u1ff6': '\u03c9\u0342', '\u1ff7': '\u03c9\u0342\u03b9', '\uab70': '\u13a0',
    '\uab71': '\u13a1', '\uab72': '\u13a2', '\uab73': '\u13a3', '\uab74': '\u13a4',
    '\uab75': '\u13a5', '\uab76': '\u13a6', '\uab77': '\u13a7', '\uab78': '\u13a8',
    '\uab79': '\u13a9', '\uab7a': '\u13aa', '\uab7b': '\u13ab', '\uab7c': '\u13ac',
    '\uab7d': '\u13ad', '\uab7e': '\u13ae', '\uab7f': '\u13af', '\uab80': '\u13b0',
    '\uab81': '\u13b1', '\uab82': '\u13b2', '\uab83': '\u13b3', '\uab84': '\u13b4',
    '\uab85': '\u13b5', '\uab86': '\u13b6', '\uab87': '\u13b7', '\uab88': '\u13b8',
    '\uab89': '\u13b9', '\uab8a': '\u13ba', '\uab8b': '\u13bb', '\uab8c': '\u13bc',
    '\uab8d': '\u13bd', '\uab8e': '\u13be', '\uab8f': '\u13bf', '\uab90': '\u13c0',
    '\uab91': '\u13c1', '\uab92': '\u13c2', '\uab93': '\u13c3', '\uab94': '\u13c4',
    '\uab95': '\u13c5', '\uab96': '\u13c6', '\uab97': '\u13c7', '\uab98': '\u13c8',
    '\uab99': '\u13c9', '\uab9a': '\u13ca', '\uab9b': '\u13cb', '\uab9c': '\u13cc',
    '\uab9d': '\u13cd', '\uab9e': '\u13ce', '\uab9f': '\u13cf', '\uaba0': '\u13d0',
    '\uaba1': '\u13d1', '\uaba2': '\u13d2', '\uaba3': '\u13d3', '\uaba4': '\u13d4',
    '\uaba5': '\u13d5', '\uaba6': '\u13d6', '\uaba7': '\u13d7', '\uaba8': '\u13d8',
    '\uaba9': '\u13d9', '\uabaa': '\u13da', '\uabab': '\u13db', '\uabac': '\u13dc',
    '\uabad': '\u13dd', '\uabae': '\u13de', '\uabaf': '\u13df', '\uabb0': '\u13e0',
    '\uabb1': '\u13e1', '\uabb2': '\u13e2', '\uabb3': '\u13e3', '\uabb4': '\u13e4',
    '\uabb5': '\u13e5', '\uabb6': '\u13e6', '\uabb7': '\u13e7', '\uabb8': '\u13e8',
    '\uabb9': '\u13e9', '\uabba': '\u13ea', '\uabbb': '\u13eb', '\uabbc': '\u13ec',
    '\uabbd': '\u13ed', '\uabbe': '\u13ee', '\uabbf': '\u13ef', '\ufb00': 'ff',
    '\ufb01': 'fi', '\ufb02': 'fl', '\ufb03': 'ffi', '\ufb04': 'ffl',
    '\ufb05': 'st', '\ufb06': 'st', '\ufb13': '\u0574\u0576', '\ufb14': '\u0574\u0565',
    '\ufb15': '\u0574\u056b', '\ufb16': '\u057e\u0576', '\ufb17': '\u0574\u056d'
};

const CASEFOLD_KEEP_LOWER = "\ua7ce\ua7d2\ua7d4\ud81b\udea0\ud81b\udea1\ud81b\udea2\ud81b\udea3\ud81b\udea4\ud81b\udea5\ud81b\udea6\ud81b\udea7\ud81b\udea8\ud81b\udea9\ud81b\udeaa\ud81b\udeab\ud81b\udeac\ud81b\udead\ud81b\udeae\ud81b\udeaf\ud81b\udeb0\ud81b\udeb1\ud81b\udeb2\ud81b\udeb3\ud81b\udeb4\ud81b\udeb5\ud81b\udeb6\ud81b\udeb7\ud81b\udeb8";

export function normalizeUnitPaymentName(value) {
    const text = (value + '').trim();
    let out = '';
    for (const ch of text) {
        const lower = CASEFOLD_KEEP_LOWER.indexOf(ch) !== -1 ? ch : ch.toLowerCase();
        out = out + (Object.hasOwn(CASEFOLD_MAP, lower) ? CASEFOLD_MAP[lower] : lower);
    }
    return out;
}

export const UNIT_PAYMENT_NAME_MAX_CHARS = 100;

// BUILTIN_PAYMENT_METHODS in src/utils/unit_payment_models.py; builtins are
// computed, never stored as PAYMENT# rows, and their names are reserved.
export function isBuiltinUnitPaymentName(value) {
    const normalized = normalizeUnitPaymentName(value);
    return normalized === 'cash' || normalized === 'check' || normalized === 'other';
}

// RESERVED_NAMES in src/utils/payment_methods.py: the account-level builtins are
// only cash and check. 'other' is a Unit builtin (BUILTIN_PAYMENT_METHODS), not
// an account builtin — accounts may legitimately carry a custom method named
// 'Other', so the account-scope skip must not treat it as reserved.
export function isAccountReservedPaymentName(value) {
    const normalized = normalizeUnitPaymentName(value);
    return normalized === 'cash' || normalized === 'check';
}

export function grantNamesUnit(grant, unitId, accountId) {
    if (grant == null || unitId == null || accountId == null) {
        return false;
    }
    return grant.pk === 'UNIT#' + unitId && grant.sk === 'GRANT#' + accountId;
}

const DENIED = 'Forbidden: a custody sale needs the profile owner, an account with WRITE permission on the profile, or an admin of the campaign Unit';

export function authorizeCustodySale(stash, origin, actorAccountId) {
    if (stash && stash.profileWriteAuthorized === true) {
        return;
    }
    if (origin === null || origin.unitId === null || actorAccountId === null || !grantNamesUnit(stash ? stash.unitAdminGrant : null, origin.unitId, actorAccountId)) {
        util.error(DENIED, 'FORBIDDEN');
    }
}

export function denyCustodySaleOr(stash, message, errorType) {
    const hideDetails = stash && stash.profileWriteAuthorized === false;
    util.error(hideDetails ? DENIED : message, hideDetails ? 'FORBIDDEN' : errorType);
}

export function replayDecision(marker, fingerprint) {
    if (!marker) {
        return { kind: 'ABSENT' };
    }
    const status = marker.status;
    if (status === MARKER_STATUS_IN_FLIGHT) {
        return { kind: 'IN_FLIGHT' };
    }
    if (status !== MARKER_STATUS_COMPLETED) {
        return { kind: 'CORRUPT' };
    }
    if (marker.fingerprint !== fingerprint) {
        return { kind: 'FINGERPRINT' };
    }
    if (typeof marker.resultPayload !== 'string') {
        return { kind: 'CORRUPT' };
    }
    return { kind: 'REPLAY', marker: marker };
}

export function custodyPartitionKey(unitCampaignId) {
    return 'UNIT_CAMPAIGN#' + unitCampaignId;
}

export function custodySortKey(productId, profileId) {
    return 'PRODUCT#' + productId + '#CUSTODY#' + profileId;
}

export function movementSortKey(moment, movementId) {
    return 'MOVEMENT#' + moment + '#' + movementId;
}

export function fulfillmentPartitionKey(orderId) {
    return normalizeIdOrPrefix(orderId, 'ORDER#');
}

export function canonicalMoment(iso8601) {
    const value = iso8601 + '';
    if (value.length > 1 && value.indexOf('Z') === value.length - 1) {
        return value.substring(0, value.length - 1) + '+00:00';
    }
    return value;
}

export function custodyReadKeys(unitCampaignId, profileId, lineItems) {
    const keys = [];
    const seen = {};
    if (typeof unitCampaignId !== 'string' || unitCampaignId === '') {
        return keys;
    }
    for (const line of lineItems || []) {
        if (line && typeof line.productId === 'string' && !Object.hasOwn(seen, line.productId)) {
            seen[line.productId] = true;
            keys.push(
                util.dynamodb.toMapValues({
                    pk: custodyPartitionKey(unitCampaignId),
                    sk: custodySortKey(line.productId, profileId)
                })
            );
        }
    }
    return keys;
}

function quantityOrZero(value) {
    return typeof value === 'number' && Number.isFinite(value) ? value : 0;
}

export function planLineConsumption(enrichedLineItems, custodyRows) {
    const available = {};
    for (const row of custodyRows || []) {
        if (row && typeof row.productId === 'string') {
            available[row.productId] = {
                qty: quantityOrZero(row.withScoutQty),
                version: quantityOrZero(row.version)
            };
        }
    }

    const lineItems = [];
    const consumed = [];
    const perProduct = {};
    for (const line of enrichedLineItems) {
        const hold = Object.hasOwn(available, line.productId) ? available[line.productId] : null;
        const take = hold === null ? 0 : Math.min(quantityOrZero(line.quantity), hold.qty);
        lineItems.push(take > 0 ? { ...line, fulfilledQuantity: take } : { ...line });
        if (take > 0) {
            consumed.push({ lineItemId: line.lineItemId, productId: line.productId, quantity: take });
            if (!Object.hasOwn(perProduct, line.productId)) {
                perProduct[line.productId] = {
                    productId: line.productId,
                    expectedVersion: hold.version,
                    delta: 0
                };
            }
            perProduct[line.productId].delta = perProduct[line.productId].delta - take;
            hold.qty = hold.qty - take;
        }
    }

    const custody = [];
    for (const productId of Object.keys(perProduct)) {
        custody.push(perProduct[productId]);
    }
    return { lineItems: lineItems, consumed: consumed, custody: custody };
}

export function custodyDecrementAction(inventoryTable, unitCampaignId, productId, profileId, entry, occurredAt) {
    const floor = -entry.delta;
    const expressionValues = {
        ':one': 1,
        ':updatedAt': occurredAt,
        ':expectedVersion': entry.expectedVersion,
        ':scoutDelta': entry.delta
    };
    let condition = '#version = :expectedVersion';
    if (floor > 0) {
        expressionValues[':scoutFloor'] = floor;
        condition = condition + ' AND #withScoutQty >= :scoutFloor';
    }
    return {
        operation: 'UpdateItem',
        table: inventoryTable,
        key: util.dynamodb.toMapValues({
            pk: custodyPartitionKey(unitCampaignId),
            sk: custodySortKey(productId, profileId)
        }),
        update: {
            expression: 'SET #version = #version + :one, #updatedAt = :updatedAt, #withScoutQty = #withScoutQty + :scoutDelta',
            expressionNames: {
                '#version': 'version',
                '#updatedAt': 'updatedAt',
                '#withScoutQty': 'withScoutQty'
            },
            expressionValues: util.dynamodb.toMapValues(expressionValues)
        },
        condition: {
            expression: condition,
            expressionNames: {
                '#version': 'version',
                '#updatedAt': 'updatedAt',
                '#withScoutQty': 'withScoutQty'
            },
            expressionValues: util.dynamodb.toMapValues(expressionValues)
        }
    };
}

export function saleFulfillmentAction(fulfillmentTable, opts) {
    const moment = opts.occurredAt;
    return {
        operation: 'PutItem',
        table: fulfillmentTable,
        key: util.dynamodb.toMapValues({
            pk: fulfillmentPartitionKey(opts.orderId),
            sk: 'FULFILLMENT#' + moment + '#' + opts.fulfillmentId
        }),
        attributeValues: util.dynamodb.toMapValues({
            entityType: 'OrderFulfillment',
            fulfillmentId: opts.fulfillmentId,
            orderId: opts.orderId,
            campaignId: opts.campaignId,
            profileId: opts.profileId,
            unitId: opts.unitId,
            unitCampaignId: opts.unitCampaignId,
            lineItemId: opts.lineItemId,
            productId: opts.productId,
            recordType: RECORD_TYPE_FULFILL,
            quantity: opts.quantity,
            source: SOURCE_SCOUT_CUSTODY,
            inventoryMovementId: opts.movementId,
            actorAccountId: opts.actorAccountId,
            createdAt: moment
        })
    };
}

export function saleMovementAction(inventoryTable, opts) {
    const moment = opts.occurredAt;
    return {
        operation: 'PutItem',
        table: inventoryTable,
        key: util.dynamodb.toMapValues({
            pk: custodyPartitionKey(opts.unitCampaignId),
            sk: movementSortKey(moment, opts.movementId)
        }),
        attributeValues: util.dynamodb.toMapValues({
            entityType: 'InventoryMovement',
            unitCampaignId: opts.unitCampaignId,
            movementId: opts.movementId,
            productId: opts.productId,
            campaignProductId: opts.unitCampaignId + '#' + opts.productId,
            movementType: MOVEMENT_SCOUT_SALE_CONSUME,
            occurredAt: moment,
            actorAccountId: opts.actorAccountId,
            idempotencyKey: opts.idempotencyKey,
            kernelPhysicalDelta: 0,
            soldPossessionDelta: 0,
            withScoutDelta: -opts.quantity,
            assignedDelta: 0,
            councilOnOrderDelta: 0,
            profileId: opts.profileId,
            orderId: opts.orderId,
            fulfillmentId: opts.fulfillmentId
        })
    };
}

export function saleMarkerAction(fulfillmentTable, keys, opts) {
    return {
        operation: 'PutItem',
        table: fulfillmentTable,
        key: util.dynamodb.toMapValues({ pk: keys.pk, sk: keys.sk }),
        attributeValues: util.dynamodb.toMapValues({
            fingerprint: opts.fingerprint,
            status: MARKER_STATUS_COMPLETED,
            expiresAtEpoch: opts.expiresAtEpoch,
            resultId: opts.orderId,
            resultPayload: JSON.stringify(opts.orderItem)
        }),
        condition: {
            expression: 'attribute_not_exists(#pk) AND attribute_not_exists(#sk)',
            expressionNames: { '#pk': 'pk', '#sk': 'sk' }
        }
    };
}
