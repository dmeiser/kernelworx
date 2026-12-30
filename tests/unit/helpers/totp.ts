import { createHash, createHmac } from 'node:crypto';
import { mkdirSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import * as os from 'node:os';
import * as path from 'node:path';

const TOTP_PERIOD_SECONDS = 30;
const TOTP_DIGITS = 6;
const BASE32_ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';

const LOCK_TIMEOUT_MS = 120_000;
const LOCK_STALE_MS = 60_000;
const LOCK_RETRY_MIN_MS = 50;
const LOCK_RETRY_JITTER_MS = 100;

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function stateDirFor(secret: string): string {
  const hash = createHash('sha256').update(secret).digest('hex').slice(0, 16);
  return path.join(os.tmpdir(), 'kernelworx-totp', hash);
}

function readLastWindow(secret: string): number | undefined {
  try {
    const raw = readFileSync(path.join(stateDirFor(secret), 'last-window'), 'utf8');
    const parsed = Number(raw.trim());
    return Number.isFinite(parsed) ? parsed : undefined;
  } catch {
    return undefined;
  }
}

function writeLastWindow(secret: string, window: number): void {
  mkdirSync(stateDirFor(secret), { recursive: true });
  writeFileSync(path.join(stateDirFor(secret), 'last-window'), String(window));
}

export function resetTotpWindowTracking(secret: string): void {
  try {
    rmSync(stateDirFor(secret), { recursive: true, force: true });
  } catch {
    // best effort
  }
}

async function acquireWindowLock(secret: string): Promise<void> {
  const lockDir = path.join(stateDirFor(secret), 'lock');
  mkdirSync(stateDirFor(secret), { recursive: true });
  const deadline = Date.now() + LOCK_TIMEOUT_MS;
  for (;;) {
    try {
      mkdirSync(lockDir);
      return;
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== 'EEXIST') {
        throw error;
      }
      let stale = false;
      try {
        stale = Date.now() - statSync(lockDir).mtimeMs > LOCK_STALE_MS;
      } catch {
        // Retry immediately if the lock disappeared during stat.
      }
      if (stale) {
        rmSync(lockDir, { recursive: true, force: true });
        continue;
      }
      if (Date.now() > deadline) {
        throw new Error('Timed out waiting for the TOTP window lock');
      }
      await sleep(LOCK_RETRY_MIN_MS + Math.random() * LOCK_RETRY_JITTER_MS);
    }
  }
}

function releaseWindowLock(secret: string): void {
  try {
    rmSync(path.join(stateDirFor(secret), 'lock'), { recursive: true, force: true });
  } catch {
    // best effort
  }
}

function base32Decode(secret: string): Buffer {
  let bits = 0;
  let value = 0;
  const bytes: number[] = [];
  for (const char of secret.toUpperCase().replace(/=+$/, '')) {
    const index = BASE32_ALPHABET.indexOf(char);
    if (index === -1) {
      continue;
    }
    value = (value << 5) | index;
    bits += 5;
    if (bits >= 8) {
      bytes.push((value >>> (bits - 8)) & 0xff);
      bits -= 8;
    }
  }
  return Buffer.from(bytes);
}

function counterForMs(ms: number): number {
  return Math.floor(ms / 1000 / TOTP_PERIOD_SECONDS);
}

export function totpReuseWaitMs(lastWindow: number | undefined, nowMs: number): number {
  if (lastWindow === undefined) {
    return 0;
  }
  const currentWindow = counterForMs(nowMs);
  if (lastWindow !== currentWindow) {
    return 0;
  }
  return (currentWindow + 1) * TOTP_PERIOD_SECONDS * 1000 - nowMs;
}

export async function generateTotp(secret: string, timestampMs?: number): Promise<string> {
  if (timestampMs === undefined) {
    await acquireWindowLock(secret);
    try {
      const lastWindow = readLastWindow(secret);
      let now = Date.now();
      while (totpReuseWaitMs(lastWindow, now) > 0) {
        await sleep(totpReuseWaitMs(lastWindow, now));
        now = Date.now();
      }
      writeLastWindow(secret, counterForMs(now));
      timestampMs = now;
    } finally {
      releaseWindowLock(secret);
    }
  }
  const counter = counterForMs(timestampMs);
  const message = Buffer.alloc(8);
  message.writeBigUInt64BE(BigInt(counter));
  const hmac = createHmac('sha1', base32Decode(secret)).update(message).digest();
  const offset = hmac[hmac.length - 1] & 0x0f;
  const binary =
    ((hmac[offset] & 0x7f) << 24) |
    (hmac[offset + 1] << 16) |
    (hmac[offset + 2] << 8) |
    hmac[offset + 3];
  return String(binary % 10 ** TOTP_DIGITS).padStart(TOTP_DIGITS, '0');
}
