/**
 * Idempotency keys for the Show & Sell unit mutations (slice 2).
 *
 * Every unit mutation input carries a required `idempotencyKey` so a retried
 * request replays the original write instead of creating a duplicate. The key
 * only has to be unique per logical operation, so a random UUID is exactly
 * the right shape. `crypto.randomUUID` is the fast path; environments without
 * it (older browsers, non-secure contexts that still expose
 * `crypto.getRandomValues`) fall back to formatting 16 random bytes as an
 * RFC 4122 version 4 UUID by hand.
 */

/** Formats 16 random bytes as a lowercase RFC 4122 version 4 UUID. */
function formatUuidV4(bytes: Uint8Array): string {
  // RFC 4122 §4.4: the seventh byte carries the version (0100 = v4) and the
  // ninth byte carries the variant (10xx), so mask and OR those bits in.
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

/**
 * Creates a fresh idempotency key for one unit mutation attempt. Each retry
 * of the same logical write must reuse the key minted for that write; call
 * this once per logical operation, not once per HTTP attempt.
 */
export function createIdempotencyKey(): string {
  if (typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return formatUuidV4(crypto.getRandomValues(new Uint8Array(16)));
}
