import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './redeem_invite_atomic_fn.js';

// The source is templatefile()'d at deploy time; in tests the placeholders
// stay literal, which also pins the real-table-name injection: a hardcoded
// logical table name in a transact item targets a nonexistent table (the trap
// that broke create_public_order_fn.js).
function makeCtx(overrides = {}) {
    return Object.assign(
        {
            args: { input: { inviteCode: 'ABC123' } },
            identity: { sub: 'user2' },
            stash: {
                invite: {
                    inviteCode: 'ABC123',
                    profileId: 'PROFILE#p1',
                    ownerAccountId: 'ACCOUNT#old-owner',
                    permissions: ['READ'],
                },
                profile: { ownerAccountId: 'ACCOUNT#old-owner', profileId: 'PROFILE#p1' },
                targetAccountId: 'ACCOUNT#user2',
            },
        },
        overrides
    );
}

describe('redeem_invite_atomic request', () => {
    it('aborts with ALREADY_SHARED before the transaction when a share already exists', () => {
        // The abort must happen in request(), before any transact item runs:
        // a rejected redemption never burns the invite (#436 contract).
        const ctx = makeCtx();
        ctx.stash.existingShare = { profileId: 'PROFILE#p1', targetAccountId: 'ACCOUNT#user2' };
        assert.throws(() => request(ctx), /ALREADY_SHARED: This profile is already shared with this user/);
    });

    it('rejects malformed permission sets', () => {
        // RedeemProfileInviteInput carries no permissions argument: the share
        // inherits the invite's set, so garbage here must never persist.
        const cases = ['READ', [], ['READ', 'DELETE'], [null], ['read', 42]];
        for (const permissions of cases) {
            const ctx = makeCtx();
            ctx.stash.invite.permissions = permissions;
            assert.throws(
                () => request(ctx),
                /INVALID_INPUT: permissions must contain only supported permissions \(READ or WRITE\)/,
                `expected permissions=${JSON.stringify(permissions)} to be rejected`
            );
        }
    });

    it('refuses a stash without an invite code (wiring fault)', () => {
        const ctx = makeCtx();
        delete ctx.stash.invite.inviteCode;
        assert.throws(() => request(ctx), /INTERNAL_ERROR: Invite code is missing/);
    });

    it('refuses a stash without a determinable owner (wiring fault)', () => {
        const ctx = makeCtx();
        delete ctx.stash.profile.ownerAccountId;
        delete ctx.stash.invite.ownerAccountId;
        assert.throws(() => request(ctx), /INTERNAL_ERROR: Failed to determine profile owner/);
    });

    it('normalizes unprefixed ids to their DynamoDB key prefixes', () => {
        const ctx = makeCtx();
        ctx.stash.targetAccountId = 'user2';
        ctx.stash.profile.profileId = 'p1';
        ctx.stash.invite.profileId = 'p1';
        const req = request(ctx);
        assert.deepStrictEqual(req.transactItems[1].key, { profileId: 'PROFILE#p1', targetAccountId: 'ACCOUNT#user2' });
    });

    it('commits the invite delete and the share put as one TransactWriteItems', () => {
        const ctx = makeCtx();
        const req = request(ctx);
        assert.strictEqual(req.operation, 'TransactWriteItems');
        assert.strictEqual(req.transactItems.length, 2);

        // Each transact item MUST carry its own operation field - AppSync
        // rejects an item without one.
        const deleteInvite = req.transactItems[0];
        assert.strictEqual(deleteInvite.operation, 'DeleteItem');
        assert.strictEqual(deleteInvite.table, '${invites_table_name}');
        assert.deepStrictEqual(deleteInvite.key, { inviteCode: 'ABC123' });
        assert.strictEqual(deleteInvite.condition.expression, 'attribute_exists(inviteCode)');

        const putShare = req.transactItems[1];
        assert.strictEqual(putShare.operation, 'PutItem');
        assert.strictEqual(putShare.table, '${shares_table_name}');
        assert.deepStrictEqual(putShare.key, { profileId: 'PROFILE#p1', targetAccountId: 'ACCOUNT#user2' });
        assert.strictEqual(putShare.condition.expression, 'attribute_not_exists(profileId) AND attribute_not_exists(targetAccountId)');

        // The exact row written is stashed for response(), because a
        // TransactWriteItems result carries only item keys.
        assert.deepStrictEqual(ctx.stash.shareItem, {
            profileId: 'PROFILE#p1',
            targetAccountId: 'ACCOUNT#user2',
            shareId: 'SHARE#ACCOUNT#user2',
            permissions: ['READ'],
            ownerAccountId: 'ACCOUNT#old-owner',
            createdByAccountId: 'ACCOUNT#user2',
            createdAt: '2024-01-01T00:00:00Z',
        });
        assert.deepStrictEqual(putShare.attributeValues, ctx.stash.shareItem);
    });
});

describe('redeem_invite_atomic response', () => {
    it('maps a cancelled transaction whose invite delete failed to ConflictException', () => {
        // reasons[0] is the DeleteItem: the invite was already consumed by a
        // concurrent redemption, so nothing was written and nothing may be.
        assert.throws(
            () => response({
                error: {
                    type: 'DynamoDB:TransactionCanceledException',
                    message: 'Transaction cancelled, please refer cancellation reasons for specific errors',
                    cancellationReasons: [{ code: 'ConditionalCheckFailed' }, { code: 'None' }],
                },
            }),
            /ConflictException: Invite has already been used/
        );
    });

    it('maps a cancelled transaction whose share put failed to ALREADY_SHARED', () => {
        // reasons[1] is the PutItem: the share already exists (a concurrent
        // redemption won it). The `type` spelling and the message-only shape
        // take the same branch as `code`.
        const canceled = (reasons, errorShape) =>
            assert.throws(
                () => response({ error: Object.assign({ cancellationReasons: reasons }, errorShape) }),
                /ALREADY_SHARED: This profile is already shared with this user/
            );
        canceled(
            [{ code: 'None' }, { code: 'ConditionalCheckFailed' }],
            { type: 'DynamoDB:TransactionCanceledException', message: 'Transaction cancelled' }
        );
        canceled([{ code: 'None' }, { type: 'ConditionalCheckFailed' }], {
            type: 'DynamoDB:TransactionCanceledException',
            message: 'Transaction cancelled',
        });
        canceled([{ code: 'None' }, { code: 'ConditionalCheckFailed' }], {
            type: 'SomethingElse',
            message: 'TransactionCanceledException: transaction was cancelled',
        });
        assert.throws(
            () =>
                response({
                    error: { type: 'DynamoDB:TransactionCanceledException', message: 'Transaction cancelled' },
                    result: {
                        keys: null,
                        cancellationReasons: [{ type: 'None' }, { type: 'ConditionCheckFailed' }],
                    },
                }),
            /ALREADY_SHARED: This profile is already shared with this user/
        );
    });

    it('propagates any other datastore error', () => {
        assert.throws(() => response({ error: { message: 'boom', type: 'DynamoDB:InternalServerError' } }), /DynamoDB:InternalServerError: boom/);
    });

    it('returns the stashed share row with targetAccountId stripped of its ACCOUNT# prefix', () => {
        // A successful TransactWriteItems returns only item keys, so the
        // response reuses the row request() stashed; the prefix is stripped
        // at the API boundary, matching create_share_fn.js's shape.
        const shareItem = {
            profileId: 'PROFILE#p1',
            targetAccountId: 'ACCOUNT#user2',
            shareId: 'SHARE#ACCOUNT#user2',
            permissions: ['READ'],
            ownerAccountId: 'ACCOUNT#old-owner',
            createdByAccountId: 'ACCOUNT#user2',
            createdAt: '2024-01-01T00:00:00Z',
        };
        assert.deepStrictEqual(response({ stash: { shareItem } }), {
            profileId: 'PROFILE#p1',
            targetAccountId: 'user2',
            shareId: 'SHARE#ACCOUNT#user2',
            permissions: ['READ'],
            ownerAccountId: 'ACCOUNT#old-owner',
            createdByAccountId: 'ACCOUNT#user2',
            createdAt: '2024-01-01T00:00:00Z',
        });
    });

    it('falls back to the transaction result when nothing was stashed', () => {
        assert.deepStrictEqual(response({ result: { targetAccountId: 'ACCOUNT#user2' } }), { targetAccountId: 'user2' });
    });
});
