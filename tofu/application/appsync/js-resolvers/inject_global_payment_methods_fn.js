export function request(ctx) {
    return {};
}

export function response(ctx) {
    const customMethods = ctx.prev.result || [];
    
    const globalMethods = [
        { name: 'Cash', qrCodeUrl: null },
        { name: 'Check', qrCodeUrl: null }
    ];
    
    const allMethods = [...globalMethods, ...customMethods];
    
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
