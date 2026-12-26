
import { util } from '@aws-appsync/utils';

export const ORDER_SORT_KEY_ATTRIBUTE = 'orderSortKey';

export const MIN_ORDER_INSTANT_ISO = '0001-01-01T00:00:00.000000Z';

const MIN_EPOCH_MS = -62135596800000;
const MAX_EPOCH_MS = 253402300799999;

function padThree(value) {
    if (value.length >= 3) {
        return value.substring(0, 3);
    }
    if (value.length === 2) {
        return value + '0';
    }
    if (value.length === 1) {
        return value + '00';
    }
    return '000';
}

function subMilliseconds(value) {
    const dot = value.indexOf('.', 10);
    if (dot === -1) {
        return '000';
    }
    let end = value.length;
    const zoneStart = value.indexOf('Z', dot);
    const plus = value.indexOf('+', dot);
    const minus = value.indexOf('-', dot);
    if (zoneStart !== -1 && zoneStart < end) {
        end = zoneStart;
    }
    if (plus !== -1 && plus < end) {
        end = plus;
    }
    if (minus !== -1 && minus < end) {
        end = minus;
    }
    const fraction = value.substring(dot + 1, end);
    if (fraction.length <= 3) {
        return '000';
    }
    return padThree(fraction.substring(3, 6));
}

function withUtcZone(value) {
    if (value.length > 10 && !value.endsWith('Z') && value.indexOf('+') === -1 && value.lastIndexOf('-') <= 10) {
        return value + 'Z';
    }
    return value;
}

const DIGITS = '0123456789';

// Avoids charCodeAt: failed UpdateFunction in deploy run 50662669079 (ADR-0007).
function twoDigits(value) {
    if (value.length !== 2) {
        return null;
    }
    const high = DIGITS.indexOf(value.charAt(0));
    const low = DIGITS.indexOf(value.charAt(1));
    if (high === -1 || low === -1) {
        return null;
    }
    return high * 10 + low;
}

function parseableIsoShape(value) {
    const comma = value.indexOf(',', 10);
    const text = comma === -1 ? value : value.substring(0, comma) + '.' + value.substring(comma + 1);
    const plus = text.indexOf('+', 10);
    const minus = text.indexOf('-', 10);
    let offsetAt = -1;
    let sign = 1;
    if (plus !== -1) {
        offsetAt = plus;
    } else if (minus !== -1) {
        offsetAt = minus;
        sign = -1;
    }
    if (offsetAt === -1) {
        return { iso: withUtcZone(text), offsetSeconds: 0 };
    }
    const zone = text.substring(offsetAt).split(':').join('');
    if (zone.length === 3) {
        return { iso: text.substring(0, offsetAt) + zone + '00', offsetSeconds: 0 };
    }
    if (zone.length === 7) {
        const seconds = twoDigits(zone.substring(5, 7));
        if (seconds === null) {
            return { iso: text, offsetSeconds: 0 };
        }
        return { iso: text.substring(0, offsetAt) + zone.substring(0, 5), offsetSeconds: sign * seconds };
    }
    return { iso: text, offsetSeconds: 0 };
}

export function normalizeOrderInstantIso(value) {
    if (typeof value !== 'string' || value === '') {
        return MIN_ORDER_INSTANT_ISO;
    }
    const shape = parseableIsoShape(value);
    const parsedMs = util.time.parseISO8601ToEpochMilliSeconds(shape.iso);
    if (parsedMs === null || parsedMs === undefined || isNaN(parsedMs)) {
        return MIN_ORDER_INSTANT_ISO;
    }
    const ms = parsedMs - shape.offsetSeconds * 1000;
    if (ms < MIN_EPOCH_MS || ms > MAX_EPOCH_MS) {
        return MIN_ORDER_INSTANT_ISO;
    }
    const body = util.time.epochMilliSecondsToISO8601(ms).slice(0, -1);
    const dot = body.indexOf('.', 10);
    return (dot === -1 ? body + '.000' : body.slice(0, dot) + '.' + padThree(body.slice(dot + 1))) + subMilliseconds(shape.iso) + 'Z';
}

export function buildOrderSortKey(orderDate, createdAt, orderId) {
    const moment = typeof orderDate === 'string' && orderDate !== '' ? orderDate : createdAt;
    return normalizeOrderInstantIso(moment) + '#' + orderId;
}
