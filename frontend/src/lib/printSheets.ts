/**
 * Print-sheet helpers for Payment Help and settlement printing.
 *
 * Two invariants keep printed sheets trustworthy:
 *
 * - Offline-safe QR codes (PRINT-02): pre-signed S3 QR URLs expire, so the
 *   print pipeline embeds the image bytes as base64 `data:` URLs fetched once
 *   at generation time. The sheet then renders identically forever, with no
 *   network dependency at print time.
 * - Integer-exact splits: the settlement preview mirrors the backend's
 *   `src/domain/money.py` floor division — every share is `Math.floor` of an
 *   integer-cent quotient, never a float-rounded display value, and the
 *   leftover cents are reported explicitly instead of being silently absorbed.
 */

/**
 * Chunk size for binary-safe base64 encoding. 32,768 bytes keeps each
 * `String.fromCharCode(...chunk)` call far below the engine's argument-count
 * limit, so encoding a binary image of any size cannot overflow the stack the
 * way `String.fromCharCode(...bytes)` does on large inputs.
 */
const BASE64_CHUNK_SIZE = 0x8000;

/**
 * Options for the print generation timestamp (PRINT-03): calendar date,
 * wall-clock hour:minute, and a short timezone name, so the sheet states when
 * it was generated and in which zone.
 */
const PRINT_TIMESTAMP_OPTIONS: Intl.DateTimeFormatOptions = {
  year: 'numeric',
  month: 'short',
  day: 'numeric',
  hour: 'numeric',
  minute: '2-digit',
  timeZoneName: 'short',
};

/** Format a date in `timeZone` with the shared print-timestamp options. */
const formatInZone = (date: Date, timeZone: string): string =>
  new Intl.DateTimeFormat('en-US', { ...PRINT_TIMESTAMP_OPTIONS, timeZone }).format(date);

/**
 * Encode raw bytes as standard base64, in chunks so any input size is
 * stack-safe.
 *
 * @param bytes - Raw bytes (e.g. a QR image) to encode
 * @returns The base64 string, identical to `Buffer.from(bytes).toString('base64')`
 */
export function arrayBufferToBase64(bytes: Uint8Array): string {
  const chunks: string[] = [];
  for (let offset = 0; offset < bytes.length; offset += BASE64_CHUNK_SIZE) {
    const chunk = bytes.subarray(offset, offset + BASE64_CHUNK_SIZE);
    chunks.push(String.fromCharCode(...chunk));
  }
  return btoa(chunks.join(''));
}

/** A payment method as far as QR printing cares: an id and whether it has a QR code. */
export interface PaymentQrMethod {
  paymentMethodId: string;
  hasQrCode: boolean;
}

/**
 * Read the response's declared image MIME type for QR embedding.
 *
 * A missing or blank `content-type` defaults to `image/png` (the format the
 * QR generator emits); anything that is not `image/*` yields `null` so the
 * caller skips the payload instead of embedding a non-image body.
 */
const imageMimeType = (response: Response): string | null => {
  const declared = response.headers.get('content-type')?.trim().toLowerCase() || 'image/png';
  return declared.startsWith('image/') ? declared : null;
};

/**
 * Fetch a pre-signed QR URL and encode the image as a base64 `data:` URL
 * (PRINT-02), so printed Payment Help sheets keep their QR codes after the
 * pre-signed URL expires.
 *
 * Fetches with `credentials: 'omit'` — pre-signed URLs carry their own
 * authorization, and browser cookies must not leak to the S3 edge. Returns
 * `null`, never throws, on a network failure, a non-2xx response, or a
 * non-image content type, so one dead QR degrades the sheet to a text entry
 * instead of aborting the whole print.
 *
 * @param url - Pre-signed QR image URL to fetch
 * @param fetchImpl - Optional fetch implementation; defaults to the global fetch
 * @returns `data:<mime>;base64,<payload>`, or `null` when the QR cannot be embedded
 */
export async function fetchQrAsDataUrl(
  url: string,
  fetchImpl?: typeof fetch,
): Promise<string | null> {
  try {
    const doFetch = fetchImpl ?? fetch;
    const response = await doFetch(url, { credentials: 'omit' });
    if (!response.ok) {
      return null;
    }
    const mime = imageMimeType(response);
    if (mime === null) {
      return null;
    }
    const bytes = new Uint8Array(await response.arrayBuffer());
    return `data:${mime};base64,${arrayBufferToBase64(bytes)}`;
  } catch {
    return null;
  }
}

/**
 * Resolve offline-safe QR data URLs for a set of payment methods (PRINT-02).
 *
 * Only methods flagged `hasQrCode` are touched, and all of them resolve in
 * parallel: each method's pre-signed URL comes from `getDownloadUrl`, then is
 * embedded via {@link fetchQrAsDataUrl}. Methods whose URL is missing, or
 * whose QR fetch fails, are simply omitted from the result — the sheet
 * degrades per method instead of failing as a whole.
 *
 * @param methods - Payment methods with their QR availability flags
 * @param getDownloadUrl - Resolves a method's pre-signed QR download URL (or `null`)
 * @param fetchImpl - Optional fetch implementation forwarded to {@link fetchQrAsDataUrl}
 * @returns Map of paymentMethodId -> data URL for every method that embedded cleanly
 */
export async function resolvePaymentQrDataUrls(
  methods: PaymentQrMethod[],
  getDownloadUrl: (paymentMethodId: string) => Promise<string | null>,
  fetchImpl?: typeof fetch,
): Promise<Record<string, string>> {
  const withQrCodes = methods.filter((method) => method.hasQrCode);
  const dataUrls = await Promise.all(
    withQrCodes.map(async (method) => {
      const url = await getDownloadUrl(method.paymentMethodId);
      if (url === null) {
        return null;
      }
      return fetchQrAsDataUrl(url, fetchImpl);
    }),
  );
  const resolved: Record<string, string> = {};
  withQrCodes.forEach((method, index) => {
    const dataUrl = dataUrls[index];
    if (dataUrl !== null) {
      resolved[method.paymentMethodId] = dataUrl;
    }
  });
  return resolved;
}

/**
 * Format a sheet's generation timestamp for PRINT-03.
 *
 * Renders `iso` with `Intl.DateTimeFormat` in `timezone`, including a short
 * timezone name (e.g. `Jun 12, 2026, 9:00 AM CDT`). An invalid timezone falls
 * back to UTC instead of throwing, so a bad unit timezone setting degrades
 * the sheet's stamp rather than breaking the print.
 *
 * @param iso - ISO-8601 generation timestamp
 * @param timezone - Timezone identifier for the sheet's local frame
 * @returns Formatted timestamp in `timezone`, or UTC when `timezone` is invalid
 */
export function formatPrintTimestamp(iso: string, timezone: string): string {
  const date = new Date(iso);
  try {
    return formatInZone(date, timezone);
  } catch {
    return formatInZone(date, 'UTC');
  }
}

/** How a settlement pool is divided among scouts (mirrors the backend's split methods). */
export type SplitMethod = 'EQUAL' | 'TIME_WORKED';

/** One scout's contribution to a settlement split preview. */
export interface SplitPreviewScout {
  profileId: string;
  sellerName?: string | null;
  campaignId: string;
  actualMinutes: number;
}

/** One resolved row of the split preview. */
export interface SplitPreviewRow {
  profileId: string;
  sellerName: string | null;
  campaignId: string;
  actualMinutes: number;
  baseShareCents: number;
  roundingCents: number;
  totalCreditCents: number;
}

/** The full local split preview: rows plus the cents that did not get assigned. */
export interface LocalSplitPreview {
  rows: SplitPreviewRow[];
  unassignedCents: number;
  remainingUnassignedCents: number;
}

/**
 * TIME_WORKED base share: the scout's proportional floor of the pool, in
 * integer cents. A pool with zero total worked minutes divides to zero for
 * everyone — nothing was worked, so nothing is owed — instead of dividing by
 * zero.
 */
const timeWorkedBaseShare = (poolCents: number, minutes: number, totalMinutes: number): number =>
  totalMinutes === 0 ? 0 : Math.floor((poolCents * minutes) / totalMinutes);

/**
 * Base share for one scout under the chosen split method, using the same
 * integer-cent floor division as the backend's `src/domain/money.py`: EQUAL
 * gives every scout `floor(pool / scoutCount)`; TIME_WORKED gives
 * `floor(pool * minutes / totalMinutes)`.
 */
const baseShareFor = (
  splitMethod: SplitMethod,
  scout: SplitPreviewScout,
  poolCents: number,
  scoutCount: number,
  totalMinutes: number,
): number =>
  splitMethod === 'EQUAL'
    ? Math.floor(poolCents / scoutCount)
    : timeWorkedBaseShare(poolCents, scout.actualMinutes, totalMinutes);

/**
 * Compare two rows by profileId in code point order — the same order Python's
 * `sorted(..., key=profileId)` produces in `src/domain/money.py` — so sheet
 * rows are deterministic across browsers and ICU versions. The
 * boolean-to-number subtraction yields -1 / 0 / 1 without branching.
 */
const compareProfileId = (a: SplitPreviewRow, b: SplitPreviewRow): number =>
  Number(a.profileId > b.profileId) - Number(a.profileId < b.profileId);

/**
 * Build one preview row: the scout's identity, its base share, its rounding
 * credit from `roundingByProfileId` (0 when the profile has no adjustment),
 * and the combined total credit.
 */
const buildPreviewRow = (
  scout: SplitPreviewScout,
  poolCents: number,
  splitMethod: SplitMethod,
  scoutCount: number,
  totalMinutes: number,
  roundingByProfileId: Record<string, number>,
): SplitPreviewRow => {
  const baseShareCents = baseShareFor(splitMethod, scout, poolCents, scoutCount, totalMinutes);
  const roundingCents = roundingByProfileId[scout.profileId] ?? 0;
  return {
    profileId: scout.profileId,
    sellerName: scout.sellerName ?? null,
    campaignId: scout.campaignId,
    actualMinutes: scout.actualMinutes,
    baseShareCents,
    roundingCents,
    totalCreditCents: baseShareCents + roundingCents,
  };
};

/**
 * Compute the local (client-side) settlement split preview — pure integer
 * cents, no network, no rounding drift.
 *
 * Mirrors `src/domain/money.py` byte-for-byte: every base share is the floor
 * of an integer-cent quotient (`Math.floor(pool / n)` for EQUAL,
 * `Math.floor(pool * minutes / totalMinutes)` for TIME_WORKED), and rows are
 * sorted by profileId for deterministic sheet output.
 *
 * `unassignedCents` is the pool's leftover after all base shares — the cents
 * floor division cannot place. `remainingUnassignedCents` is what is still
 * unplaced after the `roundingByProfileId` adjustments have been applied:
 * `unassignedCents - sum(roundingCents)`.
 *
 * @param wholePoolCents - Total pool to split, in integer cents
 * @param splitMethod - EQUAL or TIME_WORKED
 * @param scouts - The scouts to split among
 * @param roundingByProfileId - Per-profile rounding adjustments in cents (0 when absent)
 * @returns Sorted preview rows plus the unassigned and remaining-unassigned cents
 */
export function computeLocalSplitPreview(
  wholePoolCents: number,
  splitMethod: SplitMethod,
  scouts: SplitPreviewScout[],
  roundingByProfileId: Record<string, number>,
): LocalSplitPreview {
  const totalMinutes = scouts.reduce((sum, scout) => sum + scout.actualMinutes, 0);
  const rows = scouts
    .map((scout) =>
      buildPreviewRow(scout, wholePoolCents, splitMethod, scouts.length, totalMinutes, roundingByProfileId),
    )
    .sort(compareProfileId);
  const baseShareTotal = rows.reduce((sum, row) => sum + row.baseShareCents, 0);
  const roundingTotal = rows.reduce((sum, row) => sum + row.roundingCents, 0);
  const unassignedCents = wholePoolCents - baseShareTotal;
  return {
    rows,
    unassignedCents,
    remainingUnassignedCents: unassignedCents - roundingTotal,
  };
}
