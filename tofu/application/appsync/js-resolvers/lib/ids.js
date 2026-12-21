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

const SAFE_KEY_ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-';

// APPSYNC_JS has no regular expressions: validate bounded caller keys by character.
export function isSafeKey(value, maxLength = 128) {
    if (typeof value !== 'string' || value.length === 0 || value.length > maxLength) {
        return false;
    }
    for (const character of value) {
        if (SAFE_KEY_ALPHABET.indexOf(character) === -1) {
            return false;
        }
    }
    return true;
}
