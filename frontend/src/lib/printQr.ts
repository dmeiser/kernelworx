/**
 * The QR image a printed sheet carries (checklist §7.3.5; BROWSER §6.3).
 *
 * A Kernel printing a payment/help sheet for a store table needs the Unit's payment
 * QR picture *on the paper*, and paper is read offline, hours or days later. So the
 * short-lived pre-signed URL from `unitPaymentMethodQrDownloadUrl` is fetched once,
 * while the browser is online and the link is live, and what reaches the document is
 * the image bytes themselves as a `data:` URL. The link is never written into the
 * document, which is what makes the sheet survive the link expiring — and what keeps
 * a credential that grants read access to that Unit's bucket out of a page that gets
 * handed to strangers and photocopied.
 *
 * Three rules this file owns:
 *
 * - **The read is an Admin read, and it is asked for in the caller's Unit only.**
 *   The server authorizes `unitPaymentMethodQrDownloadUrl` (a Scout gets FORBIDDEN),
 *   and this module adds the client-side tripwire: a method that belongs to another
 *   Unit is refused before the request leaves, so no other Unit's key is ever put in
 *   a query, and a denial — cross-Unit, expired link, missing image — costs the sheet
 *   its picture and nothing else. A printed sheet is still a valid sheet without it.
 * - **An image that is not live is not fetched.** A method with no `qrCodeS3Key`, a
 *   browser that is offline, and an expiry the writer cannot read or that has passed
 *   all stop before the network, so an expired signature never reaches S3 and an
 *   offline Kernel gets an answer rather than a spinner. A link that was tried and
 *   could not be reached is its own answer, so a dropped signal at a store table is
 *   never reported to an Admin as a permissions problem.
 * - **Bytes are checked before they are trusted.** Only `image/png`, `image/jpeg` and
 *   `image/webp` are embedded, the request sends no credentials of this application,
 *   and an image over `MAX_QR_IMAGE_BYTES` is dropped: a print page carries its
 *   picture inline, so one oversized upload would bloat every sheet printed from it.
 */

import type { ApolloClient } from '@apollo/client';
import { GET_UNIT_PAYMENT_METHOD_QR_DOWNLOAD } from './graphql';
import type { PrintPaymentMethod, PrintQrImage } from './printDocuments';
import type { GqlUnitPaymentMethodQrDownloadUrlQuery } from '../types/graphql-generated';

/**
 * The largest QR image this writer embeds.
 *
 * A payment QR is a small PNG; the ceiling is there to refuse an upload mistake (a
 * scanned poster) that would otherwise ride inside every sheet printed from it.
 */
export const MAX_QR_IMAGE_BYTES = 262_144;

/** Media types allowed inside a printed document, mapped to the `data:` prefix that names them. */
const QR_MEDIA_TYPES = new Map([
  ['image/png', 'image/png'],
  ['image/jpeg', 'image/jpeg'],
  ['image/webp', 'image/webp'],
]);

/** What a read of the download link came back as: an answer, or no answer at all. */
type QrRead = { transportFailed: true } | { transportFailed: false; answer: QrDownloadAnswer | null };

/** Why a printed sheet carries no picture for a method, in words the screen can use. */
export type QrLoadReason =
  | 'embedded'
  | 'no-image'
  | 'wrong-unit'
  | 'offline'
  | 'unreachable'
  | 'expired'
  | 'denied'
  | 'too-large'
  | 'unreadable';

export interface QrLoadResult {
  reason: QrLoadReason;
  image: PrintQrImage | null;
}

/** The method as the payment-methods read reports it: the QR key is what says a picture exists. */
export interface QrPaymentMethodRef {
  paymentMethodId: string;
  unitId: string;
  displayName: string;
  qrCodeS3Key?: string | null;
}

/** A short-lived pre-signed GET and the instant it stops working. */
export interface QrDownloadAnswer {
  downloadUrl: string;
  expiresAt: string;
}

/**
 * Reads one method's download answer.
 *
 * The contract carries the difference between the two ways a read comes back empty:
 * `null` means the server answered and refused (not an Admin, not this Unit, no such
 * method), and a **thrown** error means the transport failed — no answer arrived.
 * Collapsing them means telling an Admin whose network dropped that they lack a role.
 */
export type QrDownloadReader = (unitId: string, paymentMethodId: string) => Promise<QrDownloadAnswer | null>;

export interface QrLoadOptions {
  /** The instant the link is judged against; defaults to now. */
  now?: Date;
  /** Whether the browser can reach the network at all; defaults to `navigator.onLine`. */
  online?: boolean;
  /** The transport, so a test can hand over bytes without a network. */
  fetchImage?: typeof fetch;
}

/** A GraphQL answer from the server is a refusal; anything else is the transport. */
function wasRefusedByServer(error: unknown): boolean {
  const graphQLErrors = (error as { graphQLErrors?: unknown[] } | undefined)?.graphQLErrors;
  return Array.isArray(graphQLErrors) && graphQLErrors.length > 0;
}

/** The download answer a GraphQL payload carries, or `null` when it carries none. */
function payloadAnswer(data: GqlUnitPaymentMethodQrDownloadUrlQuery | undefined): QrDownloadAnswer | null {
  const payload = data?.unitPaymentMethodQrDownloadUrl;
  return payload ? { downloadUrl: payload.downloadUrl, expiresAt: payload.expiresAt } : null;
}

/** One read of the link. A server refusal arrives as a GraphQL error and answers `null`. */
async function readDownloadAnswer(
  client: ApolloClient,
  unitId: string,
  paymentMethodId: string,
): Promise<QrDownloadAnswer | null> {
  const { data, error } = await client.query<GqlUnitPaymentMethodQrDownloadUrlQuery>({
    query: GET_UNIT_PAYMENT_METHOD_QR_DOWNLOAD,
    variables: { unitId, paymentMethodId },
    fetchPolicy: 'network-only',
  });
  if (error !== undefined) {
    if (!wasRefusedByServer(error)) throw error;
    return null;
  }
  return payloadAnswer(data);
}

/**
 * The Admin read behind a {@link QrDownloadReader}.
 *
 * `network-only` because the answer is a credential with an expiry baked into its
 * signature: a cached copy is an expired link the next print would fetch against.
 *
 * The reader's contract is kept whole. A GraphQL error means the server answered and
 * refused (a Scout, a method from another Unit, a deleted key) and answers `null`, the
 * same shape as "there is no picture", which is what the sheet prints either way.
 * Anything else — a dropped connection, a failed fetch — is thrown: no answer arrived,
 * and the copy the screen shows says the link could not be reached instead of naming a
 * role the Admin already has.
 */
export function apolloQrDownloadReader(client: ApolloClient): QrDownloadReader {
  return async (unitId, paymentMethodId) => {
    try {
      return await readDownloadAnswer(client, unitId, paymentMethodId);
    } catch (error) {
      if (wasRefusedByServer(error)) return null;
      throw error;
    }
  };
}

/** The media type a response claims, or `''` when it is not one this writer embeds. */
function mediaTypeOf(header: string): string {
  const declared = header.split(';')[0].trim().toLowerCase();
  return QR_MEDIA_TYPES.get(declared) ?? '';
}

/** Base64 in 8 KiB slices: a spread over the whole array can overflow the argument list. */
function base64Of(bytes: Uint8Array): string {
  let binary = '';
  for (let offset = 0; offset < bytes.length; offset += 0x2000) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x2000));
  }
  return btoa(binary);
}

/** A pre-signed link is live only while its expiry is in the future; an unreadable expiry is not live. */
function linkIsLive(expiresAt: string, now: Date): boolean {
  const expiry = new Date(expiresAt);
  if (Number.isNaN(expiry.getTime())) return false;
  return expiry.getTime() > now.getTime();
}

function isOnline(online: boolean | undefined): boolean {
  if (online !== undefined) return online;
  // A host with no navigator (a worker, a server render) has no connection state to
  // report, so it is not treated as offline.
  return (globalThis.navigator?.onLine ?? true) !== false;
}

/**
 * Fetch the picture and carry it as bytes.
 *
 * The signed URL is used here and nowhere else: it is not stored, not returned, and
 * not written into the document. `credentials: 'omit'` keeps this application's own
 * cookies and auth out of a request to a bucket, and a non-2xx answer (an expired
 * signature is a 403) is reported as a refusal rather than retried.
 */
/** The size the storage layer claims the object has, or `null` when it says nothing. */
function declaredBytes(response: Response): number | null {
  const declared = Number.parseInt(response.headers?.get('content-length') ?? '', 10);
  return Number.isFinite(declared) ? declared : null;
}

/** Whether the length the storage layer declares is already over the ceiling. */
function declaredTooLarge(response: Response): boolean {
  const declared = declaredBytes(response);
  return declared !== null && declared > MAX_QR_IMAGE_BYTES;
}

async function readImageBytes(response: Response): Promise<{ media: string; bytes: Uint8Array } | null> {
  const media = mediaTypeOf(response.headers?.get('content-type') ?? '');
  if (!media) return null;
  const bytes = new Uint8Array(await response.arrayBuffer());
  return bytes.byteLength === 0 ? null : { media, bytes };
}

function embeddedResult(method: QrPaymentMethodRef, loaded: { media: string; bytes: Uint8Array }): QrLoadResult {
  if (loaded.bytes.byteLength > MAX_QR_IMAGE_BYTES) return { reason: 'too-large', image: null };
  return {
    reason: 'embedded',
    image: {
      dataUrl: `data:${loaded.media};base64,${base64Of(loaded.bytes)}`,
      altText: `QR code for ${method.displayName}`,
    },
  };
}

async function embedImage(
  answer: QrDownloadAnswer,
  method: QrPaymentMethodRef,
  fetchImage: typeof fetch,
): Promise<QrLoadResult> {
  const response = await fetchImage(answer.downloadUrl, {
    method: 'GET',
    cache: 'no-store',
    credentials: 'omit',
  }).catch(() => null);
  // A link that could not be reached is weather, not a permissions answer: an Admin at a
  // store table with no signal must not be pointed at a role they already hold.
  if (!response) return { reason: 'unreachable', image: null };
  if (!response.ok) return { reason: 'denied', image: null };
  // Refuse an oversized object by the length the storage layer declares, before
  // buffering it: the ceiling exists to keep a mis-uploaded poster out of every printed
  // sheet, and reading the body first would pay for a download the answer refuses.
  if (declaredTooLarge(response)) return { reason: 'too-large', image: null };
  // A body that fails mid-read (a stream reset over a weak connection) costs the sheet
  // this one picture. Through `attachQrImages` it must not sink the whole snapshot.
  const loaded = await readImageBytes(response).catch(() => null);
  if (!loaded) return { reason: 'unreadable', image: null };
  return embeddedResult(method, loaded);
}

/** Why the picture is already out before anything is read, or `null` when it is not. */
function blockedReason(method: QrPaymentMethodRef, actorUnitId: string, options: QrLoadOptions): QrLoadReason | null {
  if (!method.qrCodeS3Key) return 'no-image';
  if (method.unitId !== actorUnitId) return 'wrong-unit';
  return isOnline(options.online) ? null : 'offline';
}

/** The clock and the transport the write runs against, defaulted once. */
function loadContext(options: QrLoadOptions): { now: Date; fetchImage: typeof fetch } {
  return { now: options.now ?? new Date(), fetchImage: options.fetchImage ?? fetch };
}

/**
 * Runs the read and keeps the difference the contract carries: `null` is a read the
 * server answered and refused, a thrown error is a read that never got an answer.
 * They are different failures, and the copy the screen shows says which.
 */
async function attemptRead(read: QrDownloadReader, unitId: string, paymentMethodId: string): Promise<QrRead> {
  return read(unitId, paymentMethodId).then(
    (answer) => ({ transportFailed: false, answer }),
    () => ({ transportFailed: true, answer: null }),
  );
}

/** A read that answered nothing, or answered with no URL, is a refusal in every shape. */
function usableAnswer(answer: QrDownloadAnswer | null): answer is QrDownloadAnswer {
  return Boolean(answer && answer.downloadUrl);
}

/**
 * The read, classified: a link that is still live, or the reason there is no picture.
 *
 * The expiry is judged before anything is fetched. A pre-signed link outlives the read
 * that produced it, and fetching through a link this sheet has already decided is dead
 * puts a credential to use for nothing.
 */
async function readLiveAnswer(
  read: QrDownloadReader,
  actorUnitId: string,
  method: QrPaymentMethodRef,
  now: Date,
): Promise<{ answer: QrDownloadAnswer } | { reason: QrLoadReason }> {
  const attempt = await attemptRead(read, actorUnitId, method.paymentMethodId);
  if (attempt.transportFailed) return { reason: 'unreachable' };
  if (!usableAnswer(attempt.answer)) return { reason: 'denied' };
  if (!linkIsLive(attempt.answer.expiresAt, now)) return { reason: 'expired' };
  return { answer: attempt.answer };
}

export async function loadPaymentQrImage(
  read: QrDownloadReader,
  actorUnitId: string,
  method: QrPaymentMethodRef,
  options: QrLoadOptions = {},
): Promise<QrLoadResult> {
  const blocked = blockedReason(method, actorUnitId, options);
  if (blocked) return { reason: blocked, image: null };
  const context = loadContext(options);
  const answer = await readLiveAnswer(read, actorUnitId, method, context.now);
  if ('reason' in answer) return { reason: answer.reason, image: null };
  return embedImage(answer.answer, method, context.fetchImage);
}

/**
 * The payment methods a print snapshot names, each with its picture attached.
 *
 * The array and its rows are new, and a `PrintPaymentMethod` carries the bytes rather
 * than a reference to the method, so a snapshot built here cannot change underneath
 * whoever is holding it: renaming the method, replacing the QR, or retiring the method
 * afterwards reaches only a snapshot built afterwards.
 */
export interface QrSnapshot {
  methods: PrintPaymentMethod[];
  results: QrLoadResult[];
}

/**
 * The snapshot and the reasons behind it, from one pass.
 *
 * Both halves come back because a screen printing this sheet has to say *why* a
 * method lost its picture — offline, too large, refused — and a second pass to learn
 * that would be another GraphQL read and another image fetch for every method.
 */
export async function attachQrImages(
  read: QrDownloadReader,
  actorUnitId: string,
  methods: readonly QrPaymentMethodRef[],
  options: QrLoadOptions = {},
): Promise<QrSnapshot> {
  const results = await Promise.all(methods.map((method) => loadPaymentQrImage(read, actorUnitId, method, options)));
  return {
    methods: methods.map((method, index) => ({
      paymentMethodId: method.paymentMethodId,
      displayName: method.displayName,
      qr: results[index].image,
    })),
    results,
  };
}

/** Which methods carried no picture, so the screen can say why before a sheet is printed. */
export function methodsWithoutImage(results: readonly QrLoadResult[]): QrLoadReason[] {
  return results.filter((result) => result.reason !== 'embedded').map((result) => result.reason);
}

const QR_LOAD_COPY: Record<QrLoadReason, string> = {
  embedded: 'The QR image is on the sheet.',
  'no-image': 'This method has no QR image attached, so the sheet names it without a picture.',
  'wrong-unit': 'That method belongs to another Unit, and its QR image is not available here.',
  offline: 'This device is offline, so the QR image could not be loaded. Everything else on the sheet still prints.',
  unreachable:
    'The QR image could not be reached from here — the signal may have dropped. Everything else on the sheet still prints.',
  expired: 'The link to the QR image had expired; open the payment methods and try again.',
  denied: 'The QR image could not be read. Only a Unit Admin can open it.',
  'too-large': 'The stored QR image is too large to print; upload a smaller picture.',
  unreadable: 'The stored QR image is not a picture this browser can read.',
};

/** The sentence a screen shows for one reason. */
export function describeQrLoad(reason: QrLoadReason): string {
  return QR_LOAD_COPY[reason];
}
