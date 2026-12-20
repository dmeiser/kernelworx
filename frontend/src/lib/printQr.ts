import type { ApolloClient } from '@apollo/client';
import { GET_UNIT_PAYMENT_METHOD_QR_DOWNLOAD } from './graphql';
import type { PrintPaymentMethod, PrintQrImage } from './printDocuments';
import type { GqlUnitPaymentMethodQrDownloadUrlQuery } from '../types/graphql-generated';

export const MAX_QR_IMAGE_BYTES = 262_144;

const QR_MEDIA_TYPES = new Map([
  ['image/png', 'image/png'],
  ['image/jpeg', 'image/jpeg'],
  ['image/webp', 'image/webp'],
]);

type QrRead = { transportFailed: true } | { transportFailed: false; answer: QrDownloadAnswer | null };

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

export interface QrPaymentMethodRef {
  paymentMethodId: string;
  unitId: string;
  displayName: string;
  qrCodeS3Key?: string | null;
}

export interface QrDownloadAnswer {
  downloadUrl: string;
  expiresAt: string;
}

export type QrDownloadReader = (unitId: string, paymentMethodId: string) => Promise<QrDownloadAnswer | null>;

export interface QrLoadOptions {
  now?: Date;
  online?: boolean;
  fetchImage?: typeof fetch;
}

function wasRefusedByServer(error: unknown): boolean {
  const graphQLErrors = (error as { graphQLErrors?: unknown[] } | undefined)?.graphQLErrors;
  return Array.isArray(graphQLErrors) && graphQLErrors.length > 0;
}

function payloadAnswer(data: GqlUnitPaymentMethodQrDownloadUrlQuery | undefined): QrDownloadAnswer | null {
  const payload = data?.unitPaymentMethodQrDownloadUrl;
  return payload ? { downloadUrl: payload.downloadUrl, expiresAt: payload.expiresAt } : null;
}

async function readDownloadAnswer(
  client: ApolloClient,
  unitId: string,
  paymentMethodId: string,
): Promise<QrDownloadAnswer | null> {
  const { data, error } = await client.query<GqlUnitPaymentMethodQrDownloadUrlQuery>({
    query: GET_UNIT_PAYMENT_METHOD_QR_DOWNLOAD,
    variables: { unitId, paymentMethodId },
    fetchPolicy: 'no-cache',
  });
  if (error !== undefined) {
    if (!wasRefusedByServer(error)) throw error;
    return null;
  }
  return payloadAnswer(data);
}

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

function mediaTypeOf(header: string): string {
  const declared = header.split(';')[0].trim().toLowerCase();
  return QR_MEDIA_TYPES.get(declared) ?? '';
}

function base64Of(bytes: Uint8Array): string {
  let binary = '';
  for (let offset = 0; offset < bytes.length; offset += 0x2000) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x2000));
  }
  return btoa(binary);
}

function linkIsLive(expiresAt: string, now: Date): boolean {
  const expiry = new Date(expiresAt);
  if (Number.isNaN(expiry.getTime())) return false;
  return expiry.getTime() > now.getTime();
}

function isOnline(online: boolean | undefined): boolean {
  if (online !== undefined) return online;
  return (globalThis.navigator?.onLine ?? true) !== false;
}

function declaredBytes(response: Response): number | null {
  const declared = Number.parseInt(response.headers?.get('content-length') ?? '', 10);
  return Number.isFinite(declared) ? declared : null;
}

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
  if (!response) return { reason: 'unreachable', image: null };
  if (!response.ok) return { reason: 'denied', image: null };
  if (declaredTooLarge(response)) return { reason: 'too-large', image: null };
  const loaded = await readImageBytes(response).catch(() => null);
  if (!loaded) return { reason: 'unreadable', image: null };
  return embeddedResult(method, loaded);
}

function blockedReason(method: QrPaymentMethodRef, actorUnitId: string, options: QrLoadOptions): QrLoadReason | null {
  if (!method.qrCodeS3Key) return 'no-image';
  if (method.unitId !== actorUnitId) return 'wrong-unit';
  return isOnline(options.online) ? null : 'offline';
}

function loadContext(options: QrLoadOptions): { now: Date; fetchImage: typeof fetch } {
  return { now: options.now ?? new Date(), fetchImage: options.fetchImage ?? fetch };
}

async function attemptRead(read: QrDownloadReader, unitId: string, paymentMethodId: string): Promise<QrRead> {
  return read(unitId, paymentMethodId).then(
    (answer) => ({ transportFailed: false, answer }),
    () => ({ transportFailed: true, answer: null }),
  );
}

function usableAnswer(answer: QrDownloadAnswer | null): answer is QrDownloadAnswer {
  return Boolean(answer && answer.downloadUrl);
}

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

export interface QrSnapshot {
  methods: PrintPaymentMethod[];
  results: QrLoadResult[];
}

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

export function describeQrLoad(reason: QrLoadReason): string {
  return QR_LOAD_COPY[reason];
}
