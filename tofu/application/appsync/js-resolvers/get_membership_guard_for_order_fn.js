import { util } from '@aws-appsync/utils';
import { normalizeId } from './lib/ids.js';
import { currentUnitCampaignId, membershipGuardKey, orderOrigin } from './lib/order_origin.js';
import {
    MODE_CONSUME_SCOUT_CUSTODY,
    parseFulfillmentMode,
    idempotencyKeyFor,
    markerKeysFor,
    custodyReadKeys,
    unitAdminGrantKey,
    authorizeCustodySale,
    denyCustodySaleOr,
    isBuiltinUnitPaymentName,
    normalizeUnitPaymentName,
    UNIT_PAYMENT_NAME_MAX_CHARS
} from './lib/custody_sale.js';

// Reads base table directly; campaignId-index GSI is eventually consistent (ADR-0006).

const unitCampaignsTableName = '${unit_campaigns_table_name}';
const inventoryTableName = '${inventory_table_name}';
const orderFulfillmentsTableName = '${order_fulfillments_table_name}';
const unitsTableName = '${units_table_name}';
// DynamoDB BatchGetItem caps at 100 keys across all requested tables.
const MAX_BATCH_GET_KEYS = 100;

function operationTooLarge(totalKeys) {
    util.error(
        'This custody sale needs ' + totalKeys + ' item reads; the limit is ' + MAX_BATCH_GET_KEYS,
        'CONFLICT',
        null,
        {
            errorCode: 'CONFLICT',
            details: {
                subcode: 'OPERATION_TOO_LARGE',
                plannedActions: totalKeys,
                maxActions: MAX_BATCH_GET_KEYS,
                reduction: 'Split the sale into smaller orders with fewer distinct products.'
            }
        }
    );
}

export function request(ctx) {
    const stash = ctx.stash || {};
    const campaignId = normalizeId(stash.campaignId, 'CAMPAIGN#');
    if (!campaignId) {
        denyCustodySaleOr(stash, 'campaignId is required to read the join guard', 'INVALID_INPUT');
    }

    const input = (ctx.args && ctx.args.input) || {};
    const mode = parseFulfillmentMode(input);
    if (mode !== MODE_CONSUME_SCOUT_CUSTODY) {
        return {
            operation: 'GetItem',
            key: membershipGuardKey(campaignId),
            consistentRead: true
        };
    }

    const idempotencyKey = idempotencyKeyFor(mode, input);
    const claims = ctx.identity && ctx.identity.claims ? ctx.identity.claims : null;
    const actorId = claims && typeof claims.sub === 'string' && claims.sub !== '' ? claims.sub : null;
    if (actorId === null) {
        util.error('A signed-in account is required to place a custody sale', 'UNAUTHORIZED');
    }

    const profileId = normalizeId(input.profileId || stash.profileId, 'PROFILE#');
    const linkedUnitCampaignId = stash.campaign && stash.campaign.unitCampaignId != null ? stash.campaign.unitCampaignId + '' : null;
    const keys = custodyReadKeys(linkedUnitCampaignId, profileId, input.lineItems);

    const tables = {};
    tables[unitCampaignsTableName] = { keys: [membershipGuardKey(campaignId)], consistentRead: true };
    if (keys.length > 0) {
        tables[inventoryTableName] = { keys: keys, consistentRead: true };
    }
    tables[orderFulfillmentsTableName] = { keys: [guardMarkerKeyFor(actorId, campaignId, idempotencyKey)], consistentRead: true };

    const linkedUnitId = stash.campaign && stash.campaign.unitId != null ? stash.campaign.unitId + '' : null;
    if (stash.profileWriteAuthorized !== true && linkedUnitId !== null) {
        const unitKeys = [util.dynamodb.toMapValues(unitAdminGrantKey(linkedUnitId, actorId))];
        // WORK-662: a Unit Admin without profile WRITE must never read the Scout parent's
        // personal account payment methods, so the Unit's own payment row substitutes for them.
        const normalizedName = unitPaymentMethodToLookUp(input, stash);
        if (normalizedName !== null) {
            unitKeys.push(util.dynamodb.toMapValues({
                pk: 'UNIT#' + linkedUnitId,
                sk: 'PAYMENT#' + normalizedName
            }));
            ctx.stash.unitPaymentMethodLookup = true;
        }
        tables[unitsTableName] = { keys: unitKeys, consistentRead: true };
    }

    let totalKeys = 0;
    for (const tableName of Object.keys(tables)) {
        totalKeys = totalKeys + tables[tableName].keys.length;
    }
    if (totalKeys > MAX_BATCH_GET_KEYS) {
        if (stash.profileWriteAuthorized !== false) {
            operationTooLarge(totalKeys);
        }
        if (linkedUnitId === null) {
            denyCustodySaleOr(stash, 'This custody sale needs ' + totalKeys + ' item reads; the limit is ' + MAX_BATCH_GET_KEYS, 'CONFLICT');
        }
        // Verify Unit Admin status before surfacing OPERATION_TOO_LARGE so
        // unauthorized callers cannot distinguish joined campaigns by batch size.
        const authTables = {};
        authTables[unitCampaignsTableName] = tables[unitCampaignsTableName];
        authTables[unitsTableName] = tables[unitsTableName];
        ctx.stash.custodySaleRead = {
            unitCampaignId: linkedUnitCampaignId,
            profileId: profileId,
            idempotencyKey: idempotencyKey,
            actorAccountId: actorId,
            deferredTooLarge: totalKeys
        };
        return { operation: 'BatchGetItem', tables: authTables };
    }

    ctx.stash.custodySaleRead = {
        unitCampaignId: linkedUnitCampaignId,
        profileId: profileId,
        idempotencyKey: idempotencyKey,
        actorAccountId: actorId
    };

    return { operation: 'BatchGetItem', tables: tables };
}

function guardMarkerKeyFor(actorId, campaignId, idempotencyKey) {
    const keys = markerKeysFor(actorId, campaignId, idempotencyKey);
    return util.dynamodb.toMapValues({ pk: keys.pk, sk: keys.sk });
}

// Builtins have no stored row, so a null return means the caller skips the lookup entirely.
function unitPaymentMethodToLookUp(input, stash) {
    const paymentMethod = input && input.paymentMethod != null ? input.paymentMethod + '' : '';
    if (paymentMethod === '') {
        return null;
    }
    if (isBuiltinUnitPaymentName(paymentMethod)) {
        return null;
    }
    // Python's normalize_required_text caps at 100 Unicode code points of the
    // trimmed input before casefolding; JS String.length counts UTF-16 code
    // units, so a name with <=100 code points can carry surrogate pairs and
    // blow the UTF-16 budget. Count code points (for...of iterates code
    // points, not code units) without ++ per ADR-0007.
    const trimmed = paymentMethod.trim();
    let charCount = 0;
    for (const ch of trimmed) {
        charCount = charCount + 1;
    }
    if (charCount > UNIT_PAYMENT_NAME_MAX_CHARS) {
        // Runs before authorizeCustodySale: a raw INVALID_INPUT here would leak that the campaign has a unitId.
        denyCustodySaleOr(stash, 'paymentMethod must be at most ' + UNIT_PAYMENT_NAME_MAX_CHARS + ' characters', 'INVALID_INPUT');
        return null;
    }
    return normalizeUnitPaymentName(trimmed);
}

// Retry/fail on unprocessedKeys (DynamoDB did not read those keys).
function unprocessedKeyCount(result) {
    const unprocessed = result && result.unprocessedKeys ? result.unprocessedKeys : null;
    if (unprocessed === null) {
        return 0;
    }
    let count = 0;
    for (const tableName of Object.keys(unprocessed)) {
        const entry = unprocessed[tableName];
        if (Array.isArray(entry)) {
            count = count + entry.length;
        } else if (entry) {
            count = count + 1;
        }
    }
    return count;
}

function rowsFor(result, tableName) {
    const data = result && result.data ? result.data : null;
    if (data === null) {
        return [];
    }
    const rows = Object.hasOwn(data, tableName) ? data[tableName] : [];
    return rows || [];
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    const wasBatch = !!(ctx.stash && ctx.stash.custodySaleRead);
    if (wasBatch && unprocessedKeyCount(ctx.result) > 0) {
        util.error('The sale reads were only partly served; no order was written', 'RESOURCE_BUSY');
    }
    const guardRows = wasBatch ? rowsFor(ctx.result, unitCampaignsTableName) : ctx.result ? [ctx.result] : [];
    const guard = guardRows.length > 0 ? guardRows[0] : null;
    ctx.stash.membershipGuard = guard;
    ctx.stash.activeUnitCampaignId = currentUnitCampaignId(guard);
    if (wasBatch) {
        ctx.stash.custodyRows = rowsFor(ctx.result, inventoryTableName);
        const markers = rowsFor(ctx.result, orderFulfillmentsTableName);
        ctx.stash.idempotencyMarker = markers.length > 0 ? markers[0] : null;
        const unitRows = rowsFor(ctx.result, unitsTableName);
        const grants = unitRows.filter(function (row) { return row && typeof row.sk === 'string' && row.sk.indexOf('GRANT#') === 0; });
        ctx.stash.unitAdminGrant = grants.length > 0 ? grants[0] : null;
        if (ctx.stash.unitPaymentMethodLookup === true) {
            const payments = unitRows.filter(function (row) { return row && typeof row.sk === 'string' && row.sk.indexOf('PAYMENT#') === 0; });
            ctx.stash.unitPaymentMethodRow = payments.length > 0 ? payments[0] : null;
        }

        authorizeCustodySale(ctx.stash, orderOrigin(guard), ctx.stash.custodySaleRead.actorAccountId);
        if (ctx.stash.custodySaleRead.deferredTooLarge) {
            operationTooLarge(ctx.stash.custodySaleRead.deferredTooLarge);
        }
    }
    return ctx.stash.activeUnitCampaignId;
}
