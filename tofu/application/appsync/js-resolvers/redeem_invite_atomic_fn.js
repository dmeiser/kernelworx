import { util } from '@aws-appsync/utils';
import { normalizeId, normalizeIdOrPrefix, stripIdPrefix } from './lib/ids.js';

// redeemProfileInvite used to stamp the share (create_share) and consume the
// invite (mark_invite_used) as two separate pipeline operations: a failure
// between them could consume the invite without stamping the share, and two
// concurrent redemptions could both pass the single-use checks before either
// write landed - one invite, two shares. This step runs the DeleteItem and
// the PutItem inside ONE TransactWriteItems so they commit or cancel
// together, closing that window while preserving the #436 contract (a
// rejected redemption never burns the invite).
//
// The table names are injected by templatefile() (functions_sharing.tf)
// because a transact item's `table` field is the literal AWS table name, not
// the datasource's logical name - hardcoding them targets a nonexistent
// table (the trap that broke create_public_order_fn.js). ADR-0007: every
// dollar-brace sequence in this file is a Terraform interpolation, so the
// ONLY two allowed are the placeholders below; never use a JS template
// literal or put a dollar-brace sequence in a comment here.

const invitesTableName = '${invites_table_name}';
const sharesTableName = '${shares_table_name}';

export function request(ctx) {
    // check_existing_share already found a share for this caller: abort
    // BEFORE the transaction runs, so the invite stays unconsumed and the
    // redemption is retryable once the share is revoked.
    if (ctx.stash && ctx.stash.existingShare) {
        util.error('This profile is already shared with this user.', 'ALREADY_SHARED');
    }

    const invite = ctx.stash && ctx.stash.invite;
    const profile = ctx.stash && ctx.stash.profile;
    const rawTarget = ctx.stash ? ctx.stash.targetAccountId : undefined;
    const profileId = (profile && profile.profileId) || (invite && invite.profileId);
    const permissions = invite && invite.permissions;
    const ownerAccountId = (profile && profile.ownerAccountId) || (invite && invite.ownerAccountId);

    // RedeemProfileInviteInput carries no permissions argument (schema): the
    // share inherits the invite's set, so a malformed set must be rejected
    // here rather than persisted - the same rule create_share_fn.js enforces.
    const permissionsValid =
        Array.isArray(permissions) &&
        permissions.length > 0 &&
        permissions.every(permission => typeof permission === 'string' && ['READ', 'WRITE'].includes(permission.toUpperCase()));
    if (!permissionsValid) {
        util.error('permissions must contain only supported permissions (READ or WRITE)', 'INVALID_INPUT');
    }

    if (!invite || !invite.inviteCode) {
        // Wiring fault, not a caller error: lookup_invite stashes the invite
        // or aborts the pipeline before this step runs.
        util.error('Invite code is missing', 'INTERNAL_ERROR');
    }
    if (!ownerAccountId) {
        // Same wiring class: verify_invite_owner_current stashes the profile
        // it verified; the invite's creation-time stamp is the fallback.
        util.error('Failed to determine profile owner', 'INTERNAL_ERROR');
    }

    const targetAccountId = rawTarget ? normalizeId(rawTarget, 'ACCOUNT#') : rawTarget;
    const dbProfileId = normalizeIdOrPrefix(profileId, 'PROFILE#');
    const callerSub = ctx.identity && ctx.identity.sub ? ctx.identity.sub : '';

    // The shareId keeps create_share_fn.js's format (SHARE# + the prefixed
    // target) so rows written by either path stay interchangeable. String
    // concatenation, not a template literal, keeps templatefile() out of
    // this file (ADR-0007).
    const shareItem = {
        profileId: dbProfileId,
        targetAccountId: targetAccountId,
        shareId: 'SHARE#' + targetAccountId,
        permissions: permissions,
        ownerAccountId: ownerAccountId,
        createdByAccountId: normalizeIdOrPrefix(callerSub, 'ACCOUNT#'),
        createdAt: util.time.nowISO8601(),
    };
    // A TransactWriteItems result carries only item keys, so response()
    // reuses this stashed copy - atomicity makes it exactly what was stored.
    ctx.stash.shareItem = shareItem;

    return {
        operation: 'TransactWriteItems',
        transactItems: [
            {
                // Consume the invite. The condition keeps it single-use: a
                // concurrent redemption that already deleted it cancels the
                // whole transaction instead of double-consuming.
                operation: 'DeleteItem',
                table: invitesTableName,
                key: util.dynamodb.toMapValues({ inviteCode: invite.inviteCode }),
                condition: { expression: 'attribute_exists(inviteCode)' },
            },
            {
                // Stamp the share. The condition keeps one share per
                // (profile, target) pair: the loser of a concurrent
                // redemption cancels here instead of overwriting.
                operation: 'PutItem',
                table: sharesTableName,
                key: util.dynamodb.toMapValues({ profileId: dbProfileId, targetAccountId: targetAccountId }),
                attributeValues: util.dynamodb.toMapValues(shareItem),
                condition: { expression: 'attribute_not_exists(profileId) AND attribute_not_exists(targetAccountId)' },
            },
        ],
    };
}

export function response(ctx) {
    if (ctx.error) {
        // A cancelled transaction names WHICH item's condition failed:
        // reasons[1] is the share PutItem - the share already exists, a
        // concurrent redemption won it - while reasons[0] is the invite
        // DeleteItem - the invite was already consumed. Either way the
        // transaction rolled back BOTH writes, so the invite is never burned
        // silently.
        if (
            ctx.error.type === 'DynamoDB:TransactionCanceledException' ||
            ctx.error.type === 'TransactionCanceledException' ||
            (typeof ctx.error.message === 'string' && ctx.error.message.includes('TransactionCanceled'))
        ) {
            // AppSync surfaces transaction cancellation reasons on ctx.result
            // with type 'ConditionCheckFailed', while direct DynamoDB shapes
            // use ctx.error and 'ConditionalCheckFailed'; accept both so the
            // duplicate-share branch is never misclassified as a spent invite.
            const resultReasons = ctx.result && Array.isArray(ctx.result.cancellationReasons)
                ? ctx.result.cancellationReasons
                : null;
            const reasons = resultReasons || (Array.isArray(ctx.error.cancellationReasons) ? ctx.error.cancellationReasons : []);
            const shareReason = reasons[1] ? (reasons[1].type || reasons[1].code || '') : '';
            if (shareReason === 'ConditionalCheckFailed' || shareReason === 'ConditionCheckFailed') {
                util.error('This profile is already shared with this user.', 'ALREADY_SHARED');
            }
            util.error('Invite has already been used', 'ConflictException');
        }
        util.error(ctx.error.message, ctx.error.type);
    }

    // targetAccountId loses its ACCOUNT# prefix at the API boundary, matching
    // create_share_fn.js's response shape (profileId keeps its PROFILE#
    // prefix, as there).
    const shareItem = (ctx.stash && ctx.stash.shareItem) ? ctx.stash.shareItem : (ctx.result || {});
    return { ...shareItem, targetAccountId: stripIdPrefix(shareItem.targetAccountId, 'ACCOUNT#') };
}
