/**
 * Tests for `lib/sha256.ts`.
 *
 * jsdom's `Crypto` does not implement SubtleCrypto, so the suite splices
 * Node's WebCrypto (`node:crypto`'s `webcrypto`) into `globalThis.crypto`
 * for the duration of the run and restores the original descriptor after.
 * The known-answer vectors are the FIPS 180-4 examples; the multi-block
 * cross-check oracle is `node:crypto`'s `createHash`, an independent
 * implementation from the `webcrypto.subtle` path under test.
 */
import { createHash, webcrypto } from 'node:crypto';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { sha256Hex } from '../../src/lib/sha256';

/** SHA-256 of the empty input (FIPS 180-4 example). */
const EMPTY_SHA256 = 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855';
/** SHA-256 of "abc" (FIPS 180-4 example). */
const ABC_SHA256 = 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad';

const ORIGINAL_SUBTLE_DESCRIPTOR = Object.getOwnPropertyDescriptor(globalThis.crypto, 'subtle');

beforeAll(() => {
  Object.defineProperty(globalThis.crypto, 'subtle', {
    value: webcrypto.subtle,
    configurable: true,
  });
});

afterAll(() => {
  if (ORIGINAL_SUBTLE_DESCRIPTOR) {
    Object.defineProperty(globalThis.crypto, 'subtle', ORIGINAL_SUBTLE_DESCRIPTOR);
  } else {
    Reflect.deleteProperty(globalThis.crypto, 'subtle');
  }
});

describe('sha256Hex', () => {
  it('matches the FIPS 180-4 vector for the empty input', async () => {
    expect(await sha256Hex(new Uint8Array(0))).toBe(EMPTY_SHA256);
  });

  it('matches the FIPS 180-4 vector for "abc" given a Uint8Array', async () => {
    expect(await sha256Hex(new TextEncoder().encode('abc'))).toBe(ABC_SHA256);
  });

  it('hashes Blob input to the same digest as its bytes', async () => {
    // jsdom's Blob only implements slice/size/type — no arrayBuffer() — while
    // the browser Blob the module targets does. Give this instance the missing
    // method, backed by the bytes it was constructed from, so the real branch
    // (instanceof -> arrayBuffer -> copy -> digest) runs against real bytes.
    const blob = new Blob(['abc']);
    Object.defineProperty(blob, 'arrayBuffer', {
      value: async () => new TextEncoder().encode('abc').buffer,
      configurable: true,
    });
    expect(await sha256Hex(blob)).toBe(ABC_SHA256);
  });

  it('returns a 64-character lowercase hex string', async () => {
    const digest = await sha256Hex(new Uint8Array([0, 255, 128]));
    expect(digest).toMatch(/^[0-9a-f]{64}$/);
  });

  it('is deterministic for the same input', async () => {
    const bytes = new Uint8Array([1, 2, 3, 4, 5]);
    expect(await sha256Hex(bytes)).toBe(await sha256Hex(new Uint8Array([1, 2, 3, 4, 5])));
  });

  it('leaves the caller\'s Uint8Array untouched (the copy is internal)', async () => {
    const bytes = new Uint8Array([97, 98, 99]);
    const digest = await sha256Hex(bytes);
    expect(bytes).toEqual(new Uint8Array([97, 98, 99]));
    expect(digest).toBe(ABC_SHA256);
  });

  it('cross-checks a multi-block input against node:crypto createHash', async () => {
    const bytes = new Uint8Array(1000);
    for (let index = 0; index < bytes.length; index += 1) {
      bytes[index] = index % 251;
    }
    expect(await sha256Hex(bytes)).toBe(createHash('sha256').update(bytes).digest('hex'));
  });
});
