/**
 * Tests for the print-sheet helpers: offline-safe QR embedding (PRINT-02),
 * the generation timestamp (PRINT-03), and the integer-cent settlement
 * preview that mirrors the backend's money domain.
 */
// cspell:ignore AQID

import { describe, it, expect, vi } from 'vitest';
import { Buffer } from 'node:buffer';
import {
  arrayBufferToBase64,
  fetchQrAsDataUrl,
  resolvePaymentQrDataUrls,
  formatPrintTimestamp,
  computeLocalSplitPreview,
  type PaymentQrMethod,
  type SplitPreviewScout,
} from '../../src/lib/printSheets';

/** The canonical PNG signature bytes plus a trailing chunk boundary. */
const pngBytes = [137, 80, 78, 71, 13, 10, 26, 10];

const base64Of = (bytes: Uint8Array | number[]): string => Buffer.from(bytes).toString('base64');

const bytesToResponseBuffer = (bytes: number[]): ArrayBuffer => {
  const buffer = new ArrayBuffer(bytes.length);
  new Uint8Array(buffer).set(bytes);
  return buffer;
};

interface FakeResponseInit {
  ok?: boolean;
  contentType?: string | null;
  bytes?: number[];
  bodyError?: Error;
}

/** A Response-shaped stub carrying just enough for fetchQrAsDataUrl. */
const qrResponse = (init: FakeResponseInit = {}): Response =>
  ({
    ok: init.ok ?? true,
    headers: {
      get: (name: string): string | null =>
        name.toLowerCase() === 'content-type' ? (init.contentType ?? null) : null,
    },
    arrayBuffer: async (): Promise<ArrayBuffer> => {
      if (init.bodyError !== undefined) {
        throw init.bodyError;
      }
      return bytesToResponseBuffer(init.bytes ?? pngBytes);
    },
  }) as unknown as Response;

/** A fetch stub that answers every call with a QR-image response. */
const pngFetch = (contentType?: string | null): typeof fetch =>
  vi.fn().mockResolvedValue(qrResponse({ contentType })) as unknown as typeof fetch;

const QR_URL = 'https://exports.example.com/qr/pm-a.png?signature=abc';

const timestampOptions = {
  year: 'numeric' as const,
  month: 'short' as const,
  day: 'numeric' as const,
  hour: 'numeric' as const,
  minute: '2-digit' as const,
  timeZoneName: 'short' as const,
};

/** The same Intl rendering the module should produce, computed independently. */
const referenceStamp = (iso: string, timeZone: string): string =>
  new Intl.DateTimeFormat('en-US', { ...timestampOptions, timeZone }).format(new Date(iso));

const scout = (profileId: string, overrides: Partial<SplitPreviewScout> = {}): SplitPreviewScout => ({
  profileId,
  campaignId: 'camp-1',
  actualMinutes: 30,
  ...overrides,
});

const qrMethod = (paymentMethodId: string, hasQrCode = true): PaymentQrMethod => ({
  paymentMethodId,
  hasQrCode,
});

describe('lib/printSheets', () => {
  describe('arrayBufferToBase64', () => {
    it('encodes known bytes to standard base64', () => {
      expect(arrayBufferToBase64(Uint8Array.from([1, 2, 3]))).toBe('AQID');
      expect(arrayBufferToBase64(Uint8Array.from(pngBytes))).toBe('iVBORw0KGgo=');
    });

    it('pads partial three-byte groups', () => {
      expect(arrayBufferToBase64(Uint8Array.from([255]))).toBe('/w==');
      expect(arrayBufferToBase64(Uint8Array.from([1, 2]))).toBe('AQI=');
    });

    it('encodes an empty buffer as an empty string', () => {
      expect(arrayBufferToBase64(new Uint8Array(0))).toBe('');
    });

    it('encodes binary payloads spanning many chunks without a stack overflow', () => {
      const bytes = new Uint8Array(300_000);
      for (let index = 0; index < bytes.length; index += 1) {
        bytes[index] = (index * 31 + 7) % 256;
      }
      expect(arrayBufferToBase64(bytes)).toBe(base64Of(bytes));
    });
  });

  describe('fetchQrAsDataUrl', () => {
    it('embeds a png response as an offline-safe data URL, omitting credentials', async () => {
      const fetchImpl = pngFetch('image/png');
      const result = await fetchQrAsDataUrl(QR_URL, fetchImpl);
      expect(result).toBe(`data:image/png;base64,${base64Of(pngBytes)}`);
      expect(fetchImpl).toHaveBeenCalledWith(QR_URL, { credentials: 'omit' });
    });

    it('defaults a missing content-type to image/png', async () => {
      const result = await fetchQrAsDataUrl(QR_URL, pngFetch(null));
      expect(result).toBe(`data:image/png;base64,${base64Of(pngBytes)}`);
    });

    it('defaults a blank content-type to image/png', async () => {
      const result = await fetchQrAsDataUrl(QR_URL, pngFetch('   '));
      expect(result).toBe(`data:image/png;base64,${base64Of(pngBytes)}`);
    });

    it('accepts other image content types, case-insensitively', async () => {
      const result = await fetchQrAsDataUrl(QR_URL, pngFetch('IMAGE/JPEG'));
      expect(result).toBe(`data:image/jpeg;base64,${base64Of(pngBytes)}`);
    });

    it('returns null for a non-image content type', async () => {
      const result = await fetchQrAsDataUrl(QR_URL, pngFetch('application/json'));
      expect(result).toBeNull();
    });

    it('returns null for a failed response', async () => {
      const fetchImpl = vi.fn().mockResolvedValue(qrResponse({ ok: false })) as unknown as typeof fetch;
      const result = await fetchQrAsDataUrl(QR_URL, fetchImpl);
      expect(result).toBeNull();
    });

    it('returns null when the fetch rejects (network failure)', async () => {
      const fetchImpl = vi.fn().mockRejectedValue(new Error('network down')) as unknown as typeof fetch;
      const result = await fetchQrAsDataUrl(QR_URL, fetchImpl);
      expect(result).toBeNull();
    });

    it('returns null when the response body fails to read', async () => {
      const fetchImpl =
        vi.fn().mockResolvedValue(qrResponse({ bodyError: new Error('body read failed') })) as unknown as typeof fetch;
      const result = await fetchQrAsDataUrl(QR_URL, fetchImpl);
      expect(result).toBeNull();
    });

    it('falls back to the global fetch when no implementation is injected', async () => {
      const mockFetch = vi.fn().mockResolvedValue(qrResponse({ contentType: 'image/png' }));
      vi.stubGlobal('fetch', mockFetch);
      try {
        const result = await fetchQrAsDataUrl(QR_URL);
        expect(result).toBe(`data:image/png;base64,${base64Of(pngBytes)}`);
        expect(mockFetch).toHaveBeenCalledWith(QR_URL, { credentials: 'omit' });
      } finally {
        vi.unstubAllGlobals();
      }
    });
  });

  describe('resolvePaymentQrDataUrls', () => {
    it('resolves only the methods flagged with a QR code, keyed by paymentMethodId', async () => {
      const getDownloadUrl = vi.fn(async (paymentMethodId: string): Promise<string | null> => {
        return `https://exports.example.com/qr/${paymentMethodId}.png`;
      });
      const result = await resolvePaymentQrDataUrls(
        [qrMethod('pm-a'), qrMethod('pm-b', false), qrMethod('pm-c')],
        getDownloadUrl,
        pngFetch('image/png'),
      );
      expect(Object.keys(result)).toEqual(['pm-a', 'pm-c']);
      expect(result['pm-a']).toBe(`data:image/png;base64,${base64Of(pngBytes)}`);
      expect(getDownloadUrl).not.toHaveBeenCalledWith('pm-b');
    });

    it('omits a method whose download URL is missing', async () => {
      const getDownloadUrl = async (paymentMethodId: string): Promise<string | null> =>
        paymentMethodId === 'pm-b' ? null : `https://exports.example.com/qr/${paymentMethodId}.png`;
      const result = await resolvePaymentQrDataUrls(
        [qrMethod('pm-a'), qrMethod('pm-b')],
        getDownloadUrl,
        pngFetch('image/png'),
      );
      expect(Object.keys(result)).toEqual(['pm-a']);
    });

    it('omits a method whose QR fetch fails', async () => {
      const fetchImpl = vi.fn(async (input: RequestInfo | URL): Promise<Response> => {
        const url = String(input);
        if (url.includes('expired')) {
          return qrResponse({ ok: false });
        }
        return qrResponse({ contentType: 'image/png' });
      }) as unknown as typeof fetch;
      const getDownloadUrl = async (paymentMethodId: string): Promise<string | null> =>
        `https://exports.example.com/qr/${paymentMethodId}${paymentMethodId === 'pm-b' ? '-expired' : ''}.png`;
      const result = await resolvePaymentQrDataUrls(
        [qrMethod('pm-a'), qrMethod('pm-b')],
        getDownloadUrl,
        fetchImpl,
      );
      expect(Object.keys(result)).toEqual(['pm-a']);
    });

    it('resolves every QR method in parallel', async () => {
      let inFlight = 0;
      let maxInFlight = 0;
      const getDownloadUrl = async (paymentMethodId: string): Promise<string | null> => {
        inFlight += 1;
        maxInFlight = Math.max(maxInFlight, inFlight);
        await new Promise((resolve) => setTimeout(resolve, 10));
        inFlight -= 1;
        return `https://exports.example.com/qr/${paymentMethodId}.png`;
      };
      const methods = [qrMethod('pm-a'), qrMethod('pm-b'), qrMethod('pm-c')];
      const result = await resolvePaymentQrDataUrls(methods, getDownloadUrl, pngFetch('image/png'));
      expect(maxInFlight).toBe(3);
      expect(Object.keys(result)).toHaveLength(3);
    });
  });

  describe('formatPrintTimestamp', () => {
    it('formats the timestamp in the requested timezone with its short name', () => {
      const iso = '2026-06-12T14:00:00Z';
      const result = formatPrintTimestamp(iso, 'America/Chicago');
      expect(result).toBe(referenceStamp(iso, 'America/Chicago'));
      expect(result).toContain('Jun 12, 2026');
    });

    it('falls back to UTC when the timezone is invalid', () => {
      const iso = '2026-01-02T03:04:05Z';
      const result = formatPrintTimestamp(iso, 'Not/AZone');
      expect(result).toBe(referenceStamp(iso, 'UTC'));
      expect(result).toContain('UTC');
    });
  });

  describe('computeLocalSplitPreview', () => {
    it('splits a pool equally with floor division and reports the leftover cents', () => {
      const scouts = [scout('p-b'), scout('p-a', { sellerName: 'Ada' }), scout('p-c', { sellerName: null })];
      const preview = computeLocalSplitPreview(100, 'EQUAL', scouts, {});
      expect(preview.rows.map((row) => row.profileId)).toEqual(['p-a', 'p-b', 'p-c']);
      expect(preview.rows.map((row) => row.baseShareCents)).toEqual([33, 33, 33]);
      expect(preview.rows.map((row) => row.sellerName)).toEqual(['Ada', null, null]);
      expect(preview.rows.map((row) => row.campaignId)).toEqual(['camp-1', 'camp-1', 'camp-1']);
      expect(preview.rows.map((row) => row.actualMinutes)).toEqual([30, 30, 30]);
      expect(preview.unassignedCents).toBe(1);
      expect(preview.remainingUnassignedCents).toBe(1);
    });

    it('divides evenly when the pool splits cleanly', () => {
      const preview = computeLocalSplitPreview(100, 'EQUAL', [scout('p-a'), scout('p-b')], {});
      expect(preview.rows.map((row) => row.baseShareCents)).toEqual([50, 50]);
      expect(preview.unassignedCents).toBe(0);
      expect(preview.remainingUnassignedCents).toBe(0);
    });

    it('splits by time worked proportionally, flooring each share', () => {
      const preview = computeLocalSplitPreview(
        100,
        'TIME_WORKED',
        [scout('p-a', { actualMinutes: 60 }), scout('p-b', { actualMinutes: 30 })],
        {},
      );
      expect(preview.rows.map((row) => row.baseShareCents)).toEqual([66, 33]);
      expect(preview.unassignedCents).toBe(1);
      expect(preview.remainingUnassignedCents).toBe(1);
    });

    it('applies per-profile rounding credits and reduces the remaining unassigned cents', () => {
      const preview = computeLocalSplitPreview(
        100,
        'EQUAL',
        [scout('p-a'), scout('p-b'), scout('p-c')],
        { 'p-b': 1 },
      );
      expect(preview.rows.map((row) => row.roundingCents)).toEqual([0, 1, 0]);
      expect(preview.rows.map((row) => row.totalCreditCents)).toEqual([33, 34, 33]);
      expect(preview.unassignedCents).toBe(1);
      expect(preview.remainingUnassignedCents).toBe(0);
    });

    it('normalizes an all-zero minute pool to zero shares with the whole pool unassigned', () => {
      const preview = computeLocalSplitPreview(
        500,
        'TIME_WORKED',
        [scout('p-a', { actualMinutes: 0 }), scout('p-b', { actualMinutes: 0 })],
        {},
      );
      expect(preview.rows.map((row) => row.baseShareCents)).toEqual([0, 0]);
      expect(preview.unassignedCents).toBe(500);
      expect(preview.remainingUnassignedCents).toBe(500);
    });

    it('returns an empty preview for no scouts', () => {
      const preview = computeLocalSplitPreview(75, 'EQUAL', [], {});
      expect(preview.rows).toEqual([]);
      expect(preview.unassignedCents).toBe(75);
      expect(preview.remainingUnassignedCents).toBe(75);
    });

    it('sorts rows by profileId regardless of input order', () => {
      const preview = computeLocalSplitPreview(100, 'EQUAL', [scout('p-c'), scout('p-a'), scout('p-b')], {});
      expect(preview.rows.map((row) => row.profileId)).toEqual(['p-a', 'p-b', 'p-c']);
    });
  });
});
