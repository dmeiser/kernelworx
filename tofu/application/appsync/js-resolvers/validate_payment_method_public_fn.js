import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';
import { GLOBAL_PAYMENT_METHODS, PUBLIC_METHOD_UNAVAILABLE } from './lib/public_order.js';

// Step 5 of the publicCreateOrder pipeline (#679 write slice, spec §5.3): a
// CLONE of validate_payment_method_fn.js, not a reuse.
//
// The authenticated original cannot be reused unchanged because its
// not-in-preferences rejection embeds the submitted method name ("Payment
// method 'X' does not exist for this account"), and a pipeline cannot catch and
// rewrite a reused function's util.error. Iterating publicCreateOrder would then
// enumerate the owner's real stored method names - including stale names the
// offer deliberately filters out of the buyer's view. Both rejections here are
// the identical message, and the submitted name never appears in one.
//
// Allowlist membership was already decided in step 2; this step answers only
// "does this method still exist on the owner's account". Cash and Check are
// global pseudo-methods that never live in preferences, so no accounts read
// runs for them.
//
// SHOULD-4: this step also reads the campaign's unit-campaign join guard row
// (pk CAMPAIGN_JOIN#<campaignId>, sk GUARD on the units table) in the SAME
// BatchGetItem, and stashes its activeUnitCampaignId for the write step. One
// datastore call per order keeps the pipeline inside its per-step budget and
// the guard read inside the strongly-consistent window the write's
// ConditionCheck re-verifies.
//
// Loaded via Terraform templatefile() (functions_orders.tf): every
// dollar-brace sequence in this source is interpolated by Terraform, so the
// only ones allowed are the two declared placeholders (enforced by
// tests/unit/check_templatefile_escaping.test.ts, comments included). The
// real table names MUST be injected: the BatchGetItem spans the units table
// AND the accounts table, and a BatchGetItem tables key is the LITERAL AWS
// table name - the same rule the create_public_order TransactWriteItems
// items follow.
const accountsTableName = '${accounts_table_name}';
const unitsTableName = '${units_table_name}';

// The well-formed placeholder normalizeIdOrPrefix keeps for a missing or
// empty id (lib/ids.js): a DynamoDB key attribute may never be null, so a
// blank campaign id normalizes to the bare prefix instead. Comparing against
// it detects "no real campaign id" while routing the prefix literal through
// its single owner (#534 ID-prefix normalization guard).
const BARE_CAMPAIGN_ID = normalizeIdOrPrefix('', 'CAMPAIGN#');

export function request(ctx) {
    const mapped = ctx.stash ? ctx.stash.publicOrder : null;
    const paymentMethod = mapped ? mapped.paymentMethod : null;

    if (typeof paymentMethod !== 'string' || paymentMethod === '') {
        // Step 2 already required a non-empty method; a miss here is wiring.
        util.error(PUBLIC_METHOD_UNAVAILABLE, 'INVALID_INPUT');
        return null;
    }

    // Cap-burn guard: every pre-datastore caller-input rejection stays here
    // (before step 6's atomic ADD), so a rejected order never consumes the
    // campaign's lifetime order cap.
    const catalog = ctx.stash ? ctx.stash.catalog : null;
    if (catalog) {
        if (catalog.isDeleted === true) {
            util.error('Catalog is not available for this campaign', 'INVALID_INPUT');
            return null;
        }
        const productsMap = {};
        for (const product of catalog.products || []) {
            if (product && typeof product.productId === 'string') {
                productsMap[product.productId] = product;
            }
        }
        for (const lineItem of mapped.lineItems || []) {
            if (!Object.hasOwn(productsMap, lineItem.productId)) {
                util.error('Product ' + lineItem.productId + ' not found in catalog', 'INVALID_INPUT');
                return null;
            }
            const product = productsMap[lineItem.productId];
            if (!product || typeof product.priceCents !== 'number' || !Number.isFinite(product.priceCents) || product.priceCents % 1 !== 0 || product.priceCents < 0) {
                util.error('Product ' + lineItem.productId + ' has no valid price', 'INVALID_INPUT');
                return null;
            }
        }
    }

    // The guard read is unconditional: every public order carries the
    // unit-link stamp decision, Cash/Check included. Step 2 stashes the
    // normalized campaignId; a blank one normalizes to the bare placeholder,
    // and reading the guard under that placeholder would silently miss the
    // real row - a wiring fault, so fail closed.
    const rawCampaignId = ctx.stash ? ctx.stash.campaignId : '';
    const campaignId = normalizeIdOrPrefix(rawCampaignId, 'CAMPAIGN#');
    if (!campaignId || campaignId === BARE_CAMPAIGN_ID) {
        util.error('Order could not be placed', 'INTERNAL_ERROR');
        return null;
    }

    const tables = {
        [unitsTableName]: {
            keys: [util.dynamodb.toMapValues({ pk: 'CAMPAIGN_JOIN#' + campaignId, sk: 'GUARD' })],
            consistentRead: true,
        },
    };

    if (GLOBAL_PAYMENT_METHODS.includes(paymentMethod.toLowerCase())) {
        // Cash and Check are global pseudo-methods: they never live in
        // preferences, so the accounts read is skipped entirely - the guard
        // read above still runs.
        ctx.stash.skipPaymentMethodValidation = true;
    } else {
        const ownerAccountId = ctx.stash ? ctx.stash.ownerAccountId : null;
        if (!ownerAccountId) {
            util.error(PUBLIC_METHOD_UNAVAILABLE, 'INVALID_INPUT');
            return null;
        }
        tables[accountsTableName] = {
            keys: [util.dynamodb.toMapValues({ accountId: normalizeIdOrPrefix(ownerAccountId, 'ACCOUNT#') })],
            consistentRead: true,
        };
    }

    return { operation: 'BatchGetItem', tables: tables };
}

export function response(ctx) {
    // Fail closed FIRST - including when validation was skipped for the
    // global pseudo-methods: a failed guard read must never let an order
    // proceed with an unstamped unit link.
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
        return null;
    }

    // BatchGetItem may come back with unprocessed keys: a partial answer
    // would silently skip either the membership guard or the payment-method
    // check, so both tables fail closed with a retryable error.
    const unprocessed = ctx.result && ctx.result.unprocessedKeys ? ctx.result.unprocessedKeys : null;
    if (unprocessed) {
        const unitsPending = unprocessed[unitsTableName];
        const accountsPending = unprocessed[accountsTableName];
        if (
            (Array.isArray(unitsPending) && unitsPending.length > 0)
            || (Array.isArray(accountsPending) && accountsPending.length > 0)
        ) {
            util.error('Please retry submitting your order', 'RESOURCE_BUSY');
            return null;
        }
    }

    const data = (ctx.result && ctx.result.data) || {};

    // The guard row decides the unit link: a hit stashes the trimmed
    // activeUnitCampaignId for the write step (null when the campaign has
    // no active membership or the row is missing), a miss stashes null.
    const unitRows = Array.isArray(data[unitsTableName]) ? data[unitsTableName] : [];
    const guard = unitRows.length > 0 ? unitRows[0] : null;
    const activeUc = guard && typeof guard.activeUnitCampaignId === 'string' ? guard.activeUnitCampaignId.trim() : '';
    if (ctx.stash) {
        ctx.stash.activeUnitCampaignId = activeUc !== '' ? activeUc : null;
    }

    if (ctx.stash && ctx.stash.skipPaymentMethodValidation) {
        return ctx.prev ? ctx.prev.result : null;
    }

    const accountRows = Array.isArray(data[accountsTableName]) ? data[accountsTableName] : [];
    const account = accountRows.length > 0 ? accountRows[0] : null;
    const preferences = account && account.preferences ? account.preferences : null;
    const stored = preferences && Array.isArray(preferences.paymentMethods) ? preferences.paymentMethods : [];
    const mapped = ctx.stash.publicOrder;
    const target = mapped.paymentMethod.toLowerCase();

    let found = false;
    for (const method of stored) {
        if (method && typeof method.name === 'string' && method.name.toLowerCase() === target) {
            found = true;
        }
    }

    // One message for "the account row is gone" and "the method is not on the
    // account": neither may name the method.
    if (!found) {
        util.error(PUBLIC_METHOD_UNAVAILABLE, 'INVALID_INPUT');
        return null;
    }

    return ctx.prev ? ctx.prev.result : null;
}
