/**
 * Tests for `lib/idempotency.ts`.
 *
 * jsdom's `Crypto` provides both `randomUUID` and `getRandomValues`, so the
 * fallback path is exercised by shadowing `crypto.randomUUID` with
 * `undefined` on the instance (an own property wins over the prototype
 * method) and deleting the shadow afterwards. The deterministic-fill test
 * proves the fallback reads exactly 16 bytes from `getRandomValues` and
 * applies the RFC 4122 version/variant bits; 16 x 0x11 fills to
 * `11111111-1111-4111-9111-111111111111` (version nibble 4, variant 9).
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createIdempotencyKey } from '../../src/lib/idempotency';

/** RFC 4122 version 4 UUID: 8-4-4-4-12 lowercase hex, version nibble 4, variant 10xx. */
const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

describe('createIdempotencyKey', () => {
  describe('native randomUUID path', () => {
    it('delegates to crypto.randomUUID and returns a UUID v4', () => {
      const spy = vi.spyOn(crypto, 'randomUUID');
      const key = createIdempotencyKey();
      expect(spy).toHaveBeenCalledOnce();
      expect(key).toMatch(UUID_V4);
    });

    it('never touches crypto.getRandomValues on the native path', () => {
      const spy = vi.spyOn(crypto, 'getRandomValues');
      createIdempotencyKey();
      expect(spy).not.toHaveBeenCalled();
    });
  });

  describe('getRandomValues fallback path', () => {
    afterEach(() => {
      // Drop the instance-level shadows so the prototype methods show through.
      Reflect.deleteProperty(crypto, 'randomUUID');
      Reflect.deleteProperty(crypto, 'getRandomValues');
    });

    it('mints the UUID the deterministic 16-byte fill formats to', () => {
      Object.defineProperty(crypto, 'randomUUID', { value: undefined, configurable: true });
      Object.defineProperty(crypto, 'getRandomValues', {
        value: (array: Uint8Array) => {
          array.fill(0x11);
          return array;
        },
        configurable: true,
      });
      expect(createIdempotencyKey()).toBe('11111111-1111-4111-9111-111111111111');
    });

    it('mints distinct UUID v4 keys across calls with the real generator', () => {
      Object.defineProperty(crypto, 'randomUUID', { value: undefined, configurable: true });
      const keys = [createIdempotencyKey(), createIdempotencyKey(), createIdempotencyKey()];
      expect(new Set(keys).size).toBe(3);
      for (const key of keys) {
        expect(key).toMatch(UUID_V4);
      }
    });
  });
});
