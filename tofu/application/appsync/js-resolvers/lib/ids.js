export function normalizeId(value, prefix) {
    if (typeof value !== 'string' || !value) {
        return null;
    }
    return value.startsWith(prefix) ? value : prefix + value;
}

export function normalizeIdOrPrefix(value, prefix) {
    const normalized = normalizeId(value, prefix);
    return normalized === null ? prefix : normalized;
}

export function stripIdPrefix(value, prefix) {
    if (typeof value !== 'string' || !value.startsWith(prefix)) {
        return value;
    }
    return value.substring(prefix.length);
}
