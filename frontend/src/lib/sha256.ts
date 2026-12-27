/**
 * SHA-256 hex digests for QR upload integrity (Show & Sell, slice 2).
 *
 * `requestUnitPaymentMethodQrUpload` carries the uploaded file's SHA-256 hex
 * digest and the confirm step re-checks it against what S3 stored, so the
 * client must compute the same digest the browser hashes. The upload flow
 * deals with two shapes of input — the File/Blob picked from disk and raw
 * bytes (e.g. decoded from a QR image) — and both are accepted here.
 */

/**
 * Computes the SHA-256 digest of `input` and returns it as a 64-character
 * lowercase hex string — the exact form the schema documents for
 * `sha256Hex` / `expectedSha256Hex`.
 *
 * The input is copied into a fresh `Uint8Array` before hashing: TypeScript
 * 5.9's DOM typings size `BufferSource` against `ArrayBuffer`
 * (`ArrayBufferView<ArrayBuffer> | ArrayBuffer`), which rejects the generic
 * `Uint8Array<ArrayBufferLike>` a plain `Uint8Array` parameter erases to.
 * Copying through the `ArrayLike<number>` constructor overload produces an
 * `ArrayBuffer`-backed array, so `tsc` passes with no cast.
 */
export async function sha256Hex(input: Blob | Uint8Array): Promise<string> {
  const bytes = input instanceof Blob ? new Uint8Array(await input.arrayBuffer()) : new Uint8Array(input);
  const digest = await crypto.subtle.digest('SHA-256', bytes);
  const view = new Uint8Array(digest);
  let hex = '';
  for (const byte of view) {
    hex += byte.toString(16).padStart(2, '0');
  }
  return hex;
}
