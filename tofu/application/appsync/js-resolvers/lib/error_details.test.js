import { describe, it } from 'node:test';
import assert from 'node:assert';
import { buildErrorInfo } from './error_details.js';

describe('buildErrorInfo', () => {
    it('forwards only authorized details for an allowlisted pair', () => {
        assert.deepStrictEqual(
            buildErrorInfo({
                errorCode: 'CONFLICT',
                details: {
                    subcode: 'OPERATION_TOO_LARGE',
                    plannedActions: 95,
                    internalHint: 'secret-table',
                },
            }),
            {
                errorCode: 'CONFLICT',
                details: { subcode: 'OPERATION_TOO_LARGE', plannedActions: 95 },
            },
        );
    });

    it('does not walk the prototype chain for errorCode or subcode lookups', () => {
        for (const subcode of ['constructor', '__proto__', 'toString']) {
            assert.deepStrictEqual(buildErrorInfo({ errorCode: 'CONFLICT', details: { subcode } }), {
                errorCode: 'CONFLICT',
            });
        }
        assert.deepStrictEqual(
            buildErrorInfo({ errorCode: 'constructor', details: { subcode: 'OPERATION_TOO_LARGE' } }),
            { errorCode: 'constructor' },
        );
    });

    it('forwards only subcode for stale-version conflict subcodes', () => {
        for (const subcode of ['VERSION_MISMATCH', 'STALE_SALE_REVISION', 'WE_OWE_VERSION_STALE']) {
            assert.deepStrictEqual(
                buildErrorInfo({
                    errorCode: 'CONFLICT',
                    details: { subcode, expectedVersion: 1, currentVersion: 2 },
                }),
                { errorCode: 'CONFLICT', details: { subcode } },
            );
        }
    });

    it('drops unauthorized subcodes and non-object details', () => {
        for (const details of [{ subcode: 'INTERNAL_REASON' }, { userId: 'u1' }, 'raw-string', { subcode: 123 }, null]) {
            assert.deepStrictEqual(buildErrorInfo({ errorCode: 'CONFLICT', details }), { errorCode: 'CONFLICT' });
        }
    });
});
