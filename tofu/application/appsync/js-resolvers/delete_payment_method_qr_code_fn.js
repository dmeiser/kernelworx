import { runtime } from '@aws-appsync/utils';

export function request(ctx) {
    if (!ctx.stash.hasQR) {
        return runtime.earlyReturn({ qrDeleted: false });
    }

    return {
        operation: 'Invoke',
        payload: {
            arguments: {
                paymentMethodName: ctx.stash.paymentMethodName,
            },
            identity: {
                sub: ctx.stash.accountId,
            },
            purgeS3Only: true,
        },
    };
}

export function response(ctx) {
    if (ctx.error) {
        console.error(
            `Failed to delete QR code for payment method '${ctx.stash.paymentMethodName}': ${ctx.error.message}`
        );
        ctx.stash.qrCleanupError = ctx.error.message;
        return { qrDeleted: false };
    }

    if (ctx.result && ctx.result.__isError) {
        console.error(
            `Failed to delete QR code for payment method '${ctx.stash.paymentMethodName}': ${ctx.result.message}`
        );
        ctx.stash.qrCleanupError = ctx.result.message;
        return { qrDeleted: false };
    }

    ctx.stash.qrDeleted = true;
    return { qrDeleted: true };
}
