import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './ids.js';

// Restricted to APPSYNC_JS 1.0.0 subset (ADR-0007).

export const MODE_NONE = 'NONE';
export const MODE_CONSUME_SCOUT_CUSTODY = 'CONSUME_SCOUT_CUSTODY';

export const RECORD_TYPE_FULFILL = 'FULFILL';
export const SOURCE_SCOUT_CUSTODY = 'SCOUT_CUSTODY';

export const MOVEMENT_INDIVIDUAL_FULFILL = 'INDIVIDUAL_FULFILL';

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
        util.error('Unknown fulfillmentMode: ' + mode, 'INVALID_INPUT');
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
        util.error('idempotencyKey is required when fulfillmentMode = CONSUME_SCOUT_CUSTODY', 'INVALID_INPUT');
        return null;
    }
    if (key.length > IDEMPOTENCY_KEY_MAX_CHARS || !isKeySafe(key)) {
        util.error('idempotencyKey must be 1-128 characters of A-Z a-z 0-9 # : _ - .', 'INVALID_INPUT');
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

// Mirrors src/utils/unit_payment_models.py: the write path stores payment names
// with str.casefold(), which JS lacks. toLowerCase() first maps 'ẞ' (U+1E9E) to
// 'ß', then the multi-character expansions catch both forms; split/join is used
// because APPSYNC_JS rejects regexes (ADR-0007). Python casefold() also maps
// 'ς'→'σ', Greek symbol variants (ϐ→β, ϑ→θ, ϕ→φ, ϖ→π, ϰ→κ, ϱ→ρ, ϵ→ε), and
// Cherokee syllabary letters; those single-char mappings are listed below.
// This is still a subset of Python casefold() — other less common mappings
// (e.g. ligature-adjacent forms, Mongolian) can diverge, so the comment noting
// this is a subset is helpful.
const CASEFOLD_EXPANSIONS = [
    ['ß', 'ss'],
    ['ﬀ', 'ff'],
    ['ﬁ', 'fi'],
    ['ﬂ', 'fl'],
    ['ﬃ', 'ffi'],
    ['ﬄ', 'ffl'],
    ['ﬅ', 'st'],
    ['ﬆ', 'st'],
    ['ς', 'σ'],
    ['ϐ', 'β'],
    ['ϑ', 'θ'],
    ['ϕ', 'φ'],
    ['ϖ', 'π'],
    ['ϰ', 'κ'],
    ['ϱ', 'ρ'],
    ['ϵ', 'ε'],
    ['ꭰ', 'Ꭰ'],
    ['ꭱ', 'Ꭱ'],
    ['ꭲ', 'Ꭲ'],
    ['ꭴ', 'Ꭴ'],
    ['ꭶ', 'Ꭶ'],
    ['ꭸ', 'Ꭸ'],
    ['ꭼ', 'Ꭼ'],
    ['ꭾ', 'Ꭾ'],
    ['ꮀ', 'Ꮀ'],
    ['ꮂ', 'Ꮂ'],
    ['ꮄ', 'Ꮄ'],
    ['ꮈ', 'Ꮈ'],
    ['ꮊ', 'Ꮊ'],
    ['ꮌ', 'Ꮌ'],
    ['ꮎ', 'Ꮎ']
];

export const UNIT_PAYMENT_NAME_MAX_CHARS = 100;

export function normalizeUnitPaymentName(value) {
    let text = (value + '').trim().toLowerCase();
    for (const expansion of CASEFOLD_EXPANSIONS) {
        if (text.indexOf(expansion[0]) !== -1) {
            text = text.split(expansion[0]).join(expansion[1]);
        }
    }
    return text;
}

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

export function denyCustodySaleOr(s, m, t) {
    const f = s && s.profileWriteAuthorized === false;
    util.error(f ? DENIED : m, f ? 'FORBIDDEN' : t);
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

export function movementSortKey(productId, moment, movementId) {
    return 'PRODUCT#' + productId + '#MOVEMENT#' + moment + '#' + movementId;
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

    const consumed = [];
    const perProduct = {};
    for (const line of enrichedLineItems) {
        const hold = Object.hasOwn(available, line.productId) ? available[line.productId] : null;
        const take = hold === null ? 0 : Math.min(quantityOrZero(line.quantity), hold.qty);
        if (take > 0) {
            line.fulfilledQuantity = take;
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
    return { consumed: consumed, custody: custody };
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
            sk: movementSortKey(opts.productId, moment, opts.movementId)
        }),
        attributeValues: util.dynamodb.toMapValues({
            entityType: 'InventoryMovement',
            unitCampaignId: opts.unitCampaignId,
            movementId: opts.movementId,
            productId: opts.productId,
            movementType: MOVEMENT_INDIVIDUAL_FULFILL,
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
