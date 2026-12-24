import { describe, it } from 'node:test';
import assert from 'node:assert';
import { validateOrderDate } from './validation.js';

describe('validateOrderDate', () => {
    it('returns true for a non-empty date string', () => {
        assert.strictEqual(validateOrderDate('2026-12-23T00:00:00Z'), true);
        assert.strictEqual(validateOrderDate('2026-12-23'), true);
    });

    it('throws INVALID_INPUT for missing, blank, or non-string order dates', () => {
        for (const invalid of [undefined, null, '', '   ', 12345]) {
            assert.throws(
                () => validateOrderDate(invalid),
                /INVALID_INPUT: Order date is required/
            );
        }
    });
});
