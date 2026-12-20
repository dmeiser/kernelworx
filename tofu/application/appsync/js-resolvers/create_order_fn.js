import { util, runtime } from '@aws-appsync/utils';
import { validatePhone, validateAddress } from './lib/validation.js';
import { normalizeId } from './lib/ids.js';
import { enrichLineItems } from './lib/line_items.js';
import { buildOrderKey } from './lib/order_keys.js';
import { buildOrderSortKey } from './lib/order_sort_key.js';
import { orderOrigin, membershipGuardCurrencyCheck, cancelledTransactIndexes } from './lib/order_origin.js';
import {
    MODE_CONSUME_SCOUT_CUSTODY,
    MAX_SALE_TRANSACT_ACTIONS,
    MARKER_TTL_SECONDS,
    parseFulfillmentMode,
    idempotencyKeyFor,
    markerKeysFor,
    requestFingerprint,
    authorizeCustodySale,
    replayDecision,
    canonicalMoment,
    planLineConsumption,
    custodyDecrementAction,
    saleFulfillmentAction,
    saleMovementAction,
    saleMarkerAction
} from './lib/custody_sale.js';

const ordersTableName = '${orders_table_name}';
const campaignsTableName = '${campaigns_table_name}';
const unitCampaignsTableName = '${unit_campaigns_table_name}';
const inventoryTableName = '${inventory_table_name}';
const orderFulfillmentsTableName = '${order_fulfillments_table_name}';

function validateCustomer(input) {
    if (!input.customerName || (typeof input.customerName === 'string' && !input.customerName.trim())) {
        util.error('Customer name is required', 'INVALID_INPUT');
        return {};
    }

    // `+ ''` instead of String(): APPSYNC_JS rejects String() (ADR-0007).
    const phoneValue = input.customerPhone != null ? (input.customerPhone + '').trim() : '';
    const hasAddress = input.customerAddress != null;
    let customerPhone = undefined;

    if (phoneValue !== '') {
        const phoneResult = validatePhone(phoneValue);
        if (!phoneResult.valid) {
            util.error(phoneResult.error, 'INVALID_INPUT');
            return { customerPhone: undefined };
        }
        customerPhone = phoneResult.value;
    }

    if (hasAddress) {
        const addressResult = validateAddress(input.customerAddress);
        if (!addressResult.valid) {
            util.error(addressResult.error, 'INVALID_INPUT');
            return { customerPhone };
        }
    }

    return { customerPhone };
}

function validateOrderDate(orderDate) {
    if (!orderDate || typeof orderDate !== 'string' || !orderDate.trim()) {
        util.error('Order date is required', 'INVALID_INPUT');
        return;
    }
}

function callerAccount(ctx) {
    const claims = ctx && ctx.identity ? ctx.identity.claims : null;
    return claims && typeof claims.sub === 'string' && claims.sub !== '' ? claims.sub : null;
}

function replayAnswer(ctx, fingerprint) {
    const decision = replayDecision(ctx.stash.idempotencyMarker || null, fingerprint);
    if (decision.kind === 'ABSENT') {
        return null;
    }
    if (decision.kind === 'REPLAY') {
        return JSON.parse(decision.marker.resultPayload);
    }
    if (decision.kind === 'IN_FLIGHT') {
        util.error('This sale is still being processed for that idempotencyKey', 'RESOURCE_BUSY');
        return null;
    }
    if (decision.kind === 'FINGERPRINT') {
        util.error('That idempotencyKey was already used for a different order', 'INVALID_INPUT');
        return null;
    }
    util.error('The recorded result of this sale could not be read back', 'INTERNAL_ERROR');
    return null;
}

function saleCustodyScope(ctx, unitCampaignId) {
    const read = ctx.stash.custodySaleRead || null;
    if (unitCampaignId === null) {
        return null;
    }
    if (read === null || read.unitCampaignId !== unitCampaignId) {
        util.error('The campaign changed scope while this order was being placed; try again', 'CONFLICT');
        return null;
    }
    return read;
}

function campaignTotalsAction(profileId, campaignId, revenue) {
    return {
        operation: 'UpdateItem',
        table: campaignsTableName,
        key: util.dynamodb.toMapValues({ profileId: profileId, campaignId: campaignId }),
        update: {
            expression: 'ADD #totalOrders :count, #totalRevenue :revenue',
            expressionNames: { '#totalOrders': 'totalOrders', '#totalRevenue': 'totalRevenue' },
            expressionValues: util.dynamodb.toMapValues({ ':count': 1, ':revenue': revenue })
        },
        condition: {
            expression: 'attribute_exists(campaignId)'
        }
    };
}

function custodySaleActions(scope, opts) {
    const plan = planLineConsumption(opts.enrichedLineItems, opts.custodyRows);
    if (plan.consumed.length === 0) {
        return null;
    }

    const actions = [];
    const custodyOffsets = [];
    for (const entry of plan.custody) {
        custodyOffsets.push(actions.length);
        actions.push(custodyDecrementAction(inventoryTableName, opts.unitCampaignId, entry.productId, scope.profileId, entry, opts.occurredAt));
    }
    for (const line of plan.consumed) {
        const movementId = util.autoId();
        const fulfillmentId = util.autoId();
        const fulfilled = {
            orderId: opts.orderId,
            fulfillmentId: fulfillmentId,
            movementId: movementId,
            campaignId: opts.campaignId,
            profileId: opts.profileId,
            unitId: opts.unitId,
            unitCampaignId: opts.unitCampaignId,
            lineItemId: line.lineItemId,
            productId: line.productId,
            quantity: line.quantity,
            actorAccountId: opts.actorAccountId,
            occurredAt: opts.occurredAt
        };
        actions.push(saleFulfillmentAction(orderFulfillmentsTableName, fulfilled));
        actions.push(
            saleMovementAction(inventoryTableName, {
                unitCampaignId: opts.unitCampaignId,
                productId: line.productId,
                movementId: movementId,
                occurredAt: opts.occurredAt,
                actorAccountId: opts.actorAccountId,
                idempotencyKey: opts.idempotencyKey,
                quantity: line.quantity,
                profileId: opts.profileId,
                orderId: opts.orderId,
                fulfillmentId: fulfillmentId
            })
        );
    }
    return { actions: actions, custodyOffsets: custodyOffsets };
}

export function request(ctx) {
    const input = ctx.args.input;
    const campaign = ctx.stash.campaign;
    const catalog = ctx.stash.catalog;

    const mode = parseFulfillmentMode(input);

    const { customerPhone } = validateCustomer(input);
    validateOrderDate(input.orderDate);

    const profileIdRaw = input.profileId || ctx.stash.profileId;
    const profileId = normalizeId(profileIdRaw, 'PROFILE#');
    if (!profileId) {
        util.error('Invalid profileId', 'INVALID_INPUT');
    }

    const campaignIdRaw = input.campaignId || ctx.stash.campaignId;
    const campaignId = normalizeId(campaignIdRaw, 'CAMPAIGN#');
    if (!campaignId) {
        util.error('Invalid campaignId', 'INVALID_INPUT');
    }

    const idempotencyKey = idempotencyKeyFor(mode, input);
    const actorAccountId = callerAccount(ctx);
    if (idempotencyKey !== null && actorAccountId === null) {
        util.error('A signed-in account is required to place a custody sale', 'UNAUTHORIZED');
    }

    if (!campaign || !campaign.profileId) {
        util.error('Campaign profile association missing', 'INVALID_INPUT');
    }
    const normalizedCampaignProfileId = normalizeId(campaign.profileId, 'PROFILE#');
    if (normalizedCampaignProfileId !== profileId) {
        util.error('Campaign does not belong to the specified profile', 'UNAUTHORIZED');
    }

    if (!input.lineItems || input.lineItems.length === 0) {
        util.error('Order must have at least one line item', 'INVALID_INPUT');
    }

    if (!catalog) {
        util.error('Catalog could not be loaded for this campaign', 'INVALID_INPUT');
    }

    const origin = orderOrigin(ctx.stash.membershipGuard);
    if (mode === MODE_CONSUME_SCOUT_CUSTODY) {
        authorizeCustodySale(ctx.stash, origin, actorAccountId);
    }

    const { enrichedLineItems, totalAmountCents } = enrichLineItems(input.lineItems, catalog);

    const fingerprint = requestFingerprint({
        mode: mode,
        profileId: profileId,
        campaignId: campaignId,
        customerName: input.customerName,
        customerPhone: customerPhone,
        customerAddress: input.customerAddress,
        orderDate: input.orderDate,
        paymentMethod: input.paymentMethod,
        notes: input.notes,
        lineItems: enrichedLineItems
    });

    if (idempotencyKey !== null) {
        const replayed = replayAnswer(ctx, fingerprint);
        if (replayed !== null) {
            return runtime.earlyReturn(replayed);
        }
    }

    const totalAmount = totalAmountCents / 100;

    const orderId = buildOrderKey(campaignId, util.autoId());
    const now = util.time.nowISO8601();

    const orderItem = {
        orderId: orderId,
        profileId: profileId,
        campaignId: campaignId,
        customerName: input.customerName,
        orderDate: input.orderDate,
        paymentMethod: input.paymentMethod,
        lineItems: enrichedLineItems,
        totalAmount: totalAmount,
        createdAt: now,
        updatedAt: now,
        fulfillmentVersion: 0
    };

    if (origin.unitCampaignId !== null && origin.unitCampaignId !== '') {
        orderItem.unitId = origin.unitId;
        orderItem.unitCampaignId = origin.unitCampaignId;
        orderItem.orderSortKey = buildOrderSortKey(orderItem.orderDate, now, orderId);
    }

    if (customerPhone) {
        orderItem.customerPhone = customerPhone;
    }
    if (input.customerAddress) {
        orderItem.customerAddress = input.customerAddress;
    }
    if (input.notes) {
        orderItem.notes = input.notes;
    }

    if (!campaignId || typeof campaignId !== 'string') {
        util.error('Invalid campaignId for PutItem: ' + campaignId, 'INVALID_INPUT');
    }
    if (!orderId || typeof orderId !== 'string') {
        util.error('Invalid orderId for PutItem: ' + orderId, 'INVALID_INPUT');
    }

    for (const li of enrichedLineItems) {
        if (typeof li.productName !== 'string') {
            li.productName = null;
        }
    }

    let sale = null;
    if (mode === MODE_CONSUME_SCOUT_CUSTODY) {
        const scope = saleCustodyScope(ctx, origin.unitCampaignId);
        if (scope !== null) {
            sale = custodySaleActions(scope, {
                enrichedLineItems: enrichedLineItems,
                custodyRows: ctx.stash.custodyRows || [],
                orderId: orderId,
                campaignId: campaignId,
                profileId: profileId,
                unitId: origin.unitId,
                unitCampaignId: origin.unitCampaignId,
                actorAccountId: actorAccountId,
                idempotencyKey: idempotencyKey,
                occurredAt: canonicalMoment(now)
            });
        }
    }

    let markerAction = null;
    if (idempotencyKey !== null) {
        markerAction = saleMarkerAction(orderFulfillmentsTableName, markerKeysFor(actorAccountId, campaignId, idempotencyKey), {
            fingerprint: fingerprint,
            expiresAtEpoch: util.time.nowEpochSeconds() + MARKER_TTL_SECONDS,
            orderId: orderId,
            orderItem: orderItem
        });
    }

    let totalsAction = null;
    if (mode === MODE_CONSUME_SCOUT_CUSTODY) {
        totalsAction = campaignTotalsAction(profileId, campaignId, totalAmount);
    } else {
        ctx.stash.totalsDelta = { profileId: profileId, campaignId: campaignId, count: 1, revenue: totalAmount };
    }

    const guardPin = membershipGuardCurrencyCheck(unitCampaignsTableName, campaignId, ctx.stash.membershipGuard);

    const transactItems = [];
    const markerIndex = markerAction === null ? -1 : transactItems.length;
    if (markerAction !== null) {
        transactItems.push(markerAction);
    }
    transactItems.push({
        operation: 'PutItem',
        table: ordersTableName,
        key: util.dynamodb.toMapValues({ campaignId: campaignId, orderId: orderId }),
        attributeValues: util.dynamodb.toMapValues(orderItem)
    });
    if (guardPin !== null) {
        transactItems.push(guardPin);
    }
    const totalsIndex = totalsAction === null ? -1 : transactItems.length;
    if (totalsAction !== null) {
        transactItems.push(totalsAction);
    }
    const custodyOffset = transactItems.length;
    if (sale !== null) {
        for (const action of sale.actions) {
            transactItems.push(action);
        }
    }
    if (transactItems.length > MAX_SALE_TRANSACT_ACTIONS) {
        util.error(
            'This order needs ' + transactItems.length + ' conditional writes; the limit is ' + MAX_SALE_TRANSACT_ACTIONS,
            'CONFLICT'
        );
    }
    const custodyIndexes = sale === null ? [] : sale.custodyOffsets.map(function (offset) { return custodyOffset + offset; });
    ctx.stash.orderWriteIndexes = { marker: markerIndex, custody: custodyIndexes, totals: totalsIndex };

    ctx.stash.orderItem = orderItem;
    return {
        operation: 'TransactWriteItems',
        transactItems: transactItems
    };
}

export function response(ctx) {
    if (ctx.error) {
        if (ctx.error.type === 'DynamoDB:TransactionCanceledException') {
            const indexes = cancelledTransactIndexes(ctx.error);
            const written = (ctx.stash && ctx.stash.orderWriteIndexes) || { marker: -1, custody: [], totals: -1 };
            if (written.marker >= 0 && indexes.indexOf(written.marker) !== -1) {
                util.error('This sale is already being processed for that idempotencyKey', 'RESOURCE_BUSY');
                return null;
            }
            if (written.totals >= 0 && indexes.indexOf(written.totals) !== -1) {
                util.error('The campaign was removed while this order was being placed; try again', 'CONFLICT');
                return null;
            }
            for (const index of indexes) {
                if (written.custody.indexOf(index) !== -1) {
                    util.error('Scout custody changed while this order was being placed; try again', 'CONFLICT');
                    return null;
                }
            }
            util.error('The campaign changed while this order was being placed; try again', 'CONFLICT');
            return null;
        }
        util.error(ctx.error.message, ctx.error.type);
        return null;
    }
    if (ctx.stash && ctx.stash.orderItem) {
        return ctx.stash.orderItem;
    }
    const order = ctx.result;
    return order;
}
