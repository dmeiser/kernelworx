/**
 * Join QR payload round-trip test
 *
 * The unit campaign join QR must encode the canonical invite URL
 * (`buildJoinInviteUrl` output) exactly. This test proves the full pipeline
 * with the REAL libraries the app uses: `qrcode` encodes the URL into QR
 * modules (the same encoder `useQrDataUrl`/`QRCode.toDataURL` drives), the
 * modules are rasterized into RGBA pixels, and `jsqr` — the decoder the public
 * order page already relies on — reads them back. The decoded payload must
 * equal the canonical URL byte for byte, so a regression in URL construction
 * (or in the encoder wiring) fails here rather than shipping an unscannable or
 * misdirected QR.
 *
 * The component-level payload capture (the exact string handed to
 * `QRCode.toDataURL`) lives in the dialog test, which mocks the encoder.
 */

// cspell:ignore unscannable Rasterizes

import { describe, test, expect } from 'vitest';
import QRCode from 'qrcode';
import jsQR from 'jsqr';
import { buildJoinInviteUrl } from '../../src/lib/unitCampaignJoin';

/**
 * Paints one scale×scale black module block into the RGBA buffer.
 * Kept separate so the rasterizer's nesting stays within the lint budget.
 */
const paintModule = (rgba: Uint8ClampedArray, side: number, x: number, y: number, scale: number): void => {
  for (let dy = 0; dy < scale; dy += 1) {
    const rowStart = ((y + dy) * side + x) * 4;
    for (let dx = 0; dx < scale; dx += 1) {
      const pixel = rowStart + dx * 4;
      rgba[pixel] = 0;
      rgba[pixel + 1] = 0;
      rgba[pixel + 2] = 0;
    }
  }
};

/**
 * Rasterizes QR modules into an RGBA buffer with a quiet zone, the layout a
 * scanner expects: white background, black modules, 4-module margin. Modules
 * are visited by flat index (row-major) to keep nesting shallow.
 */
const rasterizeModules = (modules: { size: number; data: Uint8Array }, scale = 4, quiet = 4) => {
  const size = modules.size;
  const side = (size + quiet * 2) * scale;
  const rgba = new Uint8ClampedArray(side * side * 4).fill(255);
  const total = size * size;
  for (let i = 0; i < total; i += 1) {
    if (modules.data[i]) {
      const x = i % size;
      const y = Math.floor(i / size);
      paintModule(rgba, side, (x + quiet) * scale, (y + quiet) * scale, scale);
    }
  }
  return { rgba, side };
};

const decodeQrPayload = (text: string): string | null => {
  const qr = QRCode.create(text);
  const { rgba, side } = rasterizeModules(qr.modules);
  const decoded = jsQR(rgba, side, side);
  return decoded?.data ?? null;
};

describe('join QR payload round trip', () => {
  test('the canonical invite URL survives a real encode/decode cycle', () => {
    const url = buildJoinInviteUrl('https://dev.kernelworx.app', 'ABCD2345');
    expect(url).toBe('https://dev.kernelworx.app/join?code=ABCD2345');
    expect(decodeQrPayload(url)).toBe(url);
  });

  test('codes with URL-significant characters stay canonical through the round trip', () => {
    // Join codes come from an unambiguous alphanumeric alphabet, but a
    // hand-typed code with an encoded character must still decode to the same
    // canonical URL the app would open.
    const url = buildJoinInviteUrl('https://x.test', 'A#1 B');
    expect(url).toBe('https://x.test/join?code=A%231%20B');
    expect(decodeQrPayload(url)).toBe(url);
  });
});
