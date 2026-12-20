import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  generateTotp,
  resetTotpWindowTracking,
  totpReuseWaitMs,
} from '../integration/setup/totp';

const SECRET_B32 = 'GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ';

const LIVE_SECRET_B32 = 'MZXW6YTBOIJKMZG5AYFK3EEYQ4';

const RFC6238_SHA1_VECTORS: Array<[number, string]> = [
  [59, '287082'],
  [1111111109, '081804'],
  [1111111111, '050471'],
  [1234567890, '005924'],
  [2000000000, '279037'],
  [20000000000, '353130'],
];

describe('generateTotp', () => {
  beforeEach(() => {
    resetTotpWindowTracking(LIVE_SECRET_B32);
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it.each(RFC6238_SHA1_VECTORS.map(([t, expected]) => [t, expected] as const))(
    'matches the RFC 6238 SHA-1 vector at T=%i',
    async (timestampSeconds, expected) => {
      expect(await generateTotp(SECRET_B32, timestampSeconds * 1000)).toBe(expected);
    },
  );

  it('always returns a zero-padded 6-digit code', async () => {
    expect(await generateTotp(SECRET_B32, 59_000)).toMatch(/^\d{6}$/);
  });

  describe('totpReuseWaitMs', () => {
    const nowMs = 1_700_000_000_123_456;
    const currentWindow = Math.floor(nowMs / 1000 / 30);

    it('waits to the window end when the secret already answered the current window', () => {
      const waitMs = totpReuseWaitMs(currentWindow, nowMs);
      expect(waitMs).toBe((currentWindow + 1) * 30_000 - nowMs);
      expect(waitMs).toBeGreaterThan(0);
    });

    it('never waits for an unknown or different window', () => {
      expect(totpReuseWaitMs(undefined, nowMs)).toBe(0);
      expect(totpReuseWaitMs(currentWindow - 1, nowMs)).toBe(0);
      expect(totpReuseWaitMs(currentWindow + 1, nowMs)).toBe(0);
    });
  });

  it('waits out the current window when the code was already consumed', async () => {
    vi.useFakeTimers({ now: 1_700_000_000_010_000 });
    await generateTotp(LIVE_SECRET_B32);
    const pending = generateTotp(LIVE_SECRET_B32);
    await vi.advanceTimersByTimeAsync(0);
    expect(vi.getTimerCount()).toBeGreaterThan(0);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(await pending).toMatch(/^\d{6}$/);
  });
});
