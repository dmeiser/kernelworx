export function request(ctx) {
    return {};
}

export function response(ctx) {
    const customPaymentMethods = ctx.prev.result || [];
    const canSeeQR = ctx.stash.canSeeQR;

    const filteredMethods = customPaymentMethods.map(method => {
        const filtered = { ...method };
        if (!canSeeQR && filtered.qrCodeUrl) {
            filtered.qrCodeUrl = null;
        }
        return filtered;
    });

    const globalMethods = [
        { name: 'Cash', qrCodeUrl: null },
        { name: 'Check', qrCodeUrl: null }
    ];

    const allMethods = [...globalMethods, ...filteredMethods];

    // Workaround: APPSYNC_JS rejects .sort() comparators (ADR-0007).
    const byKey = {};
    for (const m of allMethods) {
        byKey[m.name.toLowerCase()] = m;
    }
    const sortedKeys = Object.keys(byKey);
    sortedKeys.sort();

    const result = sortedKeys.map(k => ({
        name: byKey[k].name,
        qrCodeUrl: byKey[k].qrCodeUrl,
    }));

    return result;
}
