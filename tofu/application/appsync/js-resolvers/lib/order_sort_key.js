// Normalized sort key for the orders GSI `unitCampaignId-orderSortKey-index`.
//
// Unit Campaign order-line reports order Orders newest-first by the business
// instant of `orderDate`, breaking ties on `orderId`. Callers supply `orderDate`
// with mixed ISO-8601 spellings (`Z`, `+00:00`, other offsets, naive UTC), and
// `updateOrder` accepts any string, so comparing the raw attribute orders by the
// offset text rather than the instant. The composite key renders the instant in
// fixed-width UTC so DynamoDB's byte-wise sort order equals the Python report
// comparator's order over the same rows:
//
//     YYYY-MM-DDTHH:MM:SS.ffffffZ#<orderId>
//
// `orderSortKey` is a reporting-only denormalization (data model rule 7): the
// base table stays the authority for authorization and invariants, and the
// original `orderDate` payload attribute is stored and returned verbatim.
//
// APPSYNC_JS refuses `Date`, regex literals and `String(...)`, so epoch
// milliseconds come from `util.time.parseISO8601ToEpochMilliSeconds` and the
// sub-millisecond digits are read from the fractional part directly so
// microsecond precision matches Python's `datetime.fromisoformat`. No
// dollar-brace sequences: this module is inlined into templatefile() bundles.

import { util } from '@aws-appsync/utils';

export const ORDER_SORT_KEY_ATTRIBUTE = 'orderSortKey';

// Python's `datetime.min` rendered as fixed-width UTC microseconds: the position
// a missing or unparseable date takes at the end of a newest-first report.
export const MIN_ORDER_INSTANT_ISO = '0001-01-01T00:00:00.000000Z';

// Epoch bounds for the four-digit years `0001` through `9999`, the range Python's
// `datetime.fromisoformat` accepts. JS `Date.parse` also accepts years such as
// `0000` or signed six-digit years, which Python rejects as unparseable.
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

// The three digits after the millisecond part of the fractional seconds, or
// '000' when the timestamp carries no fraction or no more than three digits.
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

// Python's `parse_timestamp` treats a timestamp with no offset as UTC. Appending
// an explicit zone keeps `Date.parse` from interpreting one in local time; a
// date-only value (`YYYY-MM-DD`) is already UTC per ECMAScript.
function withUtcZone(value) {
    if (value.length > 10 && !value.endsWith('Z') && value.indexOf('+') === -1 && value.lastIndexOf('-') <= 10) {
        return value + 'Z';
    }
    return value;
}

const DIGITS = '0123456789';

// Two ASCII digits as a number, or null when either character is not a digit.
// `Number(...)`, `parseInt` and `charCodeAt` are avoided so the coercion is
// explicit and the bundle stays inside APPSYNC_JS's supported String methods
// (`charCodeAt` failed UpdateFunction in deploy run 50662669079).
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

// `datetime.fromisoformat` accepts a comma decimal separator and an offset
// carrying seconds (`+05:30:15`, `-050030`, or hours-only `+05`); JS `Date.parse`
// accepts none of those. Rewrite a comma to a dot, and reduce a seconds-bearing
// offset to `+HHMM`/`-HHMM` for the parser, returning the offset seconds so the
// caller can subtract them back out of the UTC epoch milliseconds.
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
    const iso = util.time.epochMilliSecondsToISO8601(ms);
    return iso.substring(0, iso.length - 1) + subMilliseconds(shape.iso) + 'Z';
}

// `createdAt` is the fallback when `orderDate` is absent or empty, mirroring
// `_text(order, "orderDate", "createdAt")` in the report projection.
export function buildOrderSortKey(orderDate, createdAt, orderId) {
    const moment = typeof orderDate === 'string' && orderDate !== '' ? orderDate : createdAt;
    return normalizeOrderInstantIso(moment) + '#' + orderId;
}
