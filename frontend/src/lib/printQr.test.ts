import { describe, expect, it, vi } from 'vitest';
import { CombinedGraphQLErrors } from '@apollo/client/errors';
import {
  MAX_QR_IMAGE_BYTES,
  apolloQrDownloadReader,
  attachQrImages,
  describeQrLoad,
  loadPaymentQrImage,
  methodsWithoutImage,
  type QrDownloadAnswer,
  type QrDownloadReader,
  type QrPaymentMethodRef,
} from './printQr';
import { buildPaymentHelpHtml, type PrintEventIdentity } from './printDocuments';

const PNG_BASE64 = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAADElEQVR4nGNgYGAAAAAEAAH2FzhVAAAAAElFTkSuQmCC';
const PNG_BYTES = Uint8Array.from(atob(PNG_BASE64), (character) => character.charCodeAt(0));
const PNG_SIGNATURE = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];

const UNIT_ID = 'UNIT#troop-7';
const SIGNED_URL =
  'https://kernelworx-uploads.s3.us-east-2.amazonaws.com/units/UNIT%23troop-7/qr/wise.png' +
  '?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Credential=AKIAIOSFODNN7EXAMPLE/20261114/us-east-2/s3/aws4_request' +
  '&X-Amz-Date=20261114T150000Z&X-Amz-Expires=300&X-Amz-SignedHeaders=host&X-Amz-Signature=6f1d2a9c0b7e';
const NOW = new Date('2026-11-14T15:00:00.000Z');
const LIVE: QrDownloadAnswer = { downloadUrl: SIGNED_URL, expiresAt: '2026-11-14T15:05:00.000Z' };

const wise: QrPaymentMethodRef = {
  paymentMethodId: 'WISE',
  unitId: UNIT_ID,
  displayName: 'Park Market QR',
  qrCodeS3Key: 'units/UNIT#troop-7/qr/wise.png',
};

const EVENT: PrintEventIdentity = {
  unitId: UNIT_ID,
  unitDisplayName: 'Troop 7',
  unitCampaignId: 'uc-7',
  unitCampaignName: 'Fall popcorn 2026',
  showAndSellId: 'ss-7',
  locationName: 'Park Market',
  address: '1200 Park Blvd, Denver, CO',
  startAt: '2026-11-14T15:00:00.000Z',
  endAt: '2026-11-14T18:30:00.000Z',
  timezone: 'America/Denver',
  splitMethod: 'TIME_WORKED',
  weOweEnabled: true,
};

function reader(answer: QrDownloadAnswer | null, error?: Error): { read: QrDownloadReader; calls: [string, string][] } {
  const calls: [string, string][] = [];
  const read: QrDownloadReader = async (unitId, paymentMethodId) => {
    calls.push([unitId, paymentMethodId]);
    if (error) throw error;
    return answer;
  };
  return { read, calls };
}

function response(ok: boolean, status: number, contentType: string, bytes: Uint8Array): Response {
  return {
    ok,
    status,
    headers: { get: (name: string) => (name.toLowerCase() === 'content-type' ? contentType : null) },
    arrayBuffer: async () => bytes.slice().buffer,
  } as Response;
}

function transport(result: Response | Error): { fetchImage: typeof fetch; urls: string[]; init: RequestInit[] } {
  const urls: string[] = [];
  const init: RequestInit[] = [];
  const fetchImage = (async (url: unknown, options?: RequestInit) => {
    urls.push(String(url));
    if (options) init.push(options);
    if (result instanceof Error) throw result;
    return result;
  }) as typeof fetch;
  return { fetchImage, urls, init };
}

const okPng = response(true, 200, 'image/png', PNG_BYTES);

function embeddedSrc(html: string): string {
  const doc = new DOMParser().parseFromString(html, 'text/html');
  const image = doc.querySelector('figure img');
  if (!image) throw new Error('the sheet carries no picture');
  return image.getAttribute('src') ?? '';
}

function decodeDataUrl(dataUrl: string): Uint8Array {
  const [head, body] = dataUrl.split(',');
  expect(head).toBe('data:image/png;base64');
  return Uint8Array.from(atob(body), (character) => character.charCodeAt(0));
}

describe('the QR image a printed sheet carries', () => {
  it('embeds the picture so the sheet can be read offline, byte for byte', async () => {
    const snapshot = await attachQrImages(reader(LIVE).read, UNIT_ID, [wise], {
      now: NOW,
      fetchImage: transport(okPng).fetchImage,
    });
    const html = buildPaymentHelpHtml(EVENT, snapshot.methods, { generatedAt: NOW });
    const bytes = decodeDataUrl(embeddedSrc(html));
    expect(Array.from(bytes)).toEqual(Array.from(PNG_BYTES));
    expect(Array.from(bytes.slice(0, 8))).toEqual(PNG_SIGNATURE);
    expect(String.fromCharCode(...bytes.slice(12, 16))).toBe('IHDR');
    expect(html).toContain('Scan this code to pay by Park Market QR.');
    expect(html).toContain('alt="QR code for Park Market QR"');
  });

  it('asks the Admin read for exactly the method it was handed, once per method', async () => {
    const { read, calls } = reader(LIVE);
    const other: QrPaymentMethodRef = { ...wise, paymentMethodId: 'CASH-QR', displayName: 'Corner Store QR' };
    await attachQrImages(read, UNIT_ID, [wise, other], { now: NOW, fetchImage: transport(okPng).fetchImage });
    expect(calls).toEqual([
      [UNIT_ID, 'WISE'],
      [UNIT_ID, 'CASH-QR'],
    ]);
  });

  it('sends nothing of this application with the request, and never caches the answer', async () => {
    const { fetchImage, urls, init } = transport(okPng);
    await loadPaymentQrImage(reader(LIVE).read, UNIT_ID, wise, { now: NOW, fetchImage });
    expect(urls).toEqual([SIGNED_URL]);
    expect(init[0]).toMatchObject({ method: 'GET', cache: 'no-store', credentials: 'omit' });
  });
  it("uses the browser's own clock and transport when the caller names neither", async () => {
    const future = new Date(Date.now() + 60_000).toISOString();
    vi.stubGlobal('fetch', transport(okPng).fetchImage);
    try {
      const result = await loadPaymentQrImage(
        reader({ downloadUrl: SIGNED_URL, expiresAt: future }).read,
        UNIT_ID,
        wise,
      );
      expect(result.reason).toBe('embedded');
      expect(result.image?.dataUrl).toBe(`data:image/png;base64,${PNG_BASE64}`);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('reads a response that names no media type at all as no picture', async () => {
    const noHeaders = { ok: true, status: 200, arrayBuffer: async () => PNG_BYTES.slice().buffer } as Response;
    const result = await loadPaymentQrImage(reader(LIVE).read, UNIT_ID, wise, {
      now: NOW,
      fetchImage: transport(noHeaders).fetchImage,
    });
    expect(result.reason).toBe('unreadable');
  });

  it('treats a host with no connection state as unknown, not offline', async () => {
    const injected = vi.fn();
    const saved = window.navigator;
    Object.defineProperty(window, 'navigator', { value: undefined, configurable: true });
    try {
      const result = await loadPaymentQrImage(reader(LIVE).read, UNIT_ID, wise, {
        now: NOW,
        fetchImage: transport(okPng).fetchImage,
      });
      expect(result.reason).toBe('embedded');
      expect(injected).not.toHaveBeenCalled();
    } finally {
      Object.defineProperty(window, 'navigator', { value: saved, configurable: true });
    }
  });
});

describe('a picture that is not available is a sheet without a picture', () => {
  it('does not ask for a QR image a method never had', async () => {
    const { read, calls } = reader(LIVE);
    const fetchImage = vi.fn();
    const result = await loadPaymentQrImage(read, UNIT_ID, { ...wise, qrCodeS3Key: null }, { now: NOW, fetchImage });
    expect(result.reason).toBe('no-image');
    expect(result.image).toBeNull();
    expect(calls).toEqual([]);
    expect(fetchImage).not.toHaveBeenCalled();
  });

  it('refuses a method from another Unit before the request leaves', async () => {
    const { read, calls } = reader(LIVE);
    const fetchImage = vi.fn();
    const result = await loadPaymentQrImage(
      read,
      UNIT_ID,
      { ...wise, unitId: 'UNIT#other-42' },
      { now: NOW, fetchImage },
    );
    expect(result).toEqual({ reason: 'wrong-unit', image: null });
    expect(calls).toEqual([]);
    expect(fetchImage).not.toHaveBeenCalled();
  });

  it('does not reach the network when the browser is offline', async () => {
    const { read, calls } = reader(LIVE);
    const fetchImage = vi.fn();
    expect((await loadPaymentQrImage(read, UNIT_ID, wise, { now: NOW, online: false, fetchImage })).reason).toBe(
      'offline',
    );
    expect(calls).toEqual([]);
    expect(fetchImage).not.toHaveBeenCalled();
    Object.defineProperty(window.navigator, 'onLine', { value: false, configurable: true });
    try {
      expect((await loadPaymentQrImage(read, UNIT_ID, wise, { now: NOW, fetchImage })).reason).toBe('offline');
    } finally {
      Object.defineProperty(window.navigator, 'onLine', { value: true, configurable: true });
    }
  });

  it('refuses an expired link and one whose expiry cannot be read, without fetching it', async () => {
    const fetchImage = vi.fn();
    const expired = await loadPaymentQrImage(
      reader({ downloadUrl: SIGNED_URL, expiresAt: '2026-11-14T14:59:00.000Z' }).read,
      UNIT_ID,
      wise,
      { now: NOW, fetchImage },
    );
    const unreadable = await loadPaymentQrImage(
      reader({ downloadUrl: SIGNED_URL, expiresAt: 'tomorrow' }).read,
      UNIT_ID,
      wise,
      { now: NOW, fetchImage },
    );
    expect(expired.reason).toBe('expired');
    expect(unreadable.reason).toBe('expired');
    expect(fetchImage).not.toHaveBeenCalled();
  });

  it('treats a refused or empty read the way it treats no picture at all', async () => {
    const fetchImage = vi.fn();
    expect((await loadPaymentQrImage(reader(null).read, UNIT_ID, wise, { now: NOW, fetchImage })).reason).toBe(
      'denied',
    );
    expect(
      (
        await loadPaymentQrImage(
          reader({ downloadUrl: '', expiresAt: '2026-11-14T15:05:00.000Z' }).read,
          UNIT_ID,
          wise,
          { now: NOW, fetchImage },
        )
      ).reason,
    ).toBe('denied');
    expect((await loadPaymentQrImage(reader(null).read, UNIT_ID, wise, { now: NOW, fetchImage })).reason).toBe(
      'denied',
    );
    const disconnected = await loadPaymentQrImage(reader(null, new TypeError('Failed to fetch')).read, UNIT_ID, wise, {
      now: NOW,
      fetchImage,
    });
    expect(disconnected.reason).toBe('unreachable');
    expect(describeQrLoad(disconnected.reason)).not.toContain('Unit Admin');
    expect(fetchImage).not.toHaveBeenCalled();
  });

  it('reads a storage refusal as a refusal, not a retry, and a network failure as one too', async () => {
    const refused = await loadPaymentQrImage(reader(LIVE).read, UNIT_ID, wise, {
      now: NOW,
      fetchImage: transport(response(false, 403, 'application/xml', PNG_BYTES)).fetchImage,
    });
    const dropped = await loadPaymentQrImage(reader(LIVE).read, UNIT_ID, wise, {
      now: NOW,
      fetchImage: transport(new Error('signal lost')).fetchImage,
    });
    expect(refused.reason).toBe('denied');
    expect(dropped.reason).toBe('unreachable');
    expect(describeQrLoad('unreachable')).toContain('signal');
    expect(describeQrLoad('unreachable')).not.toContain('Admin');
  });

  it('treats a body that fails mid-read as no picture, not as a failed sheet', async () => {
    const torn = {
      ok: true,
      status: 200,
      headers: { get: () => 'image/png' },
      arrayBuffer: async () => {
        throw new Error('stream reset');
      },
    } as unknown as Response;
    const single = await loadPaymentQrImage(reader(LIVE).read, UNIT_ID, wise, {
      now: NOW,
      fetchImage: transport(torn).fetchImage,
    });
    expect(single).toEqual({ reason: 'unreadable', image: null });
    const snapshot = await attachQrImages(
      reader(LIVE).read,
      UNIT_ID,
      [wise, { ...wise, paymentMethodId: 'OTHER-QR' }],
      {
        now: NOW,
        fetchImage: transport(torn).fetchImage,
      },
    );
    expect(snapshot.results.map((result) => result.reason)).toEqual(['unreadable', 'unreadable']);
    expect(snapshot.methods).toHaveLength(2);
  });

  it('refuses an oversized object by its declared length, before buffering it', async () => {
    let bodyRead = false;
    const huge = {
      ok: true,
      status: 200,
      headers: { get: (name: string) => (name === 'content-length' ? String(MAX_QR_IMAGE_BYTES + 1) : 'image/png') },
      arrayBuffer: async () => {
        bodyRead = true;
        return new Uint8Array(4).buffer;
      },
    } as Response;
    const result = await loadPaymentQrImage(reader(LIVE).read, UNIT_ID, wise, {
      now: NOW,
      fetchImage: transport(huge).fetchImage,
    });
    expect(result.reason).toBe('too-large');
    expect(bodyRead).toBe(false);
  });

  it('embeds only image bytes, and only within the size a printed page can carry', async () => {
    const svg = await loadPaymentQrImage(reader(LIVE).read, UNIT_ID, wise, {
      now: NOW,
      fetchImage: transport(response(true, 200, 'image/svg+xml', PNG_BYTES)).fetchImage,
    });
    const htmlAnswer = await loadPaymentQrImage(reader(LIVE).read, UNIT_ID, wise, {
      now: NOW,
      fetchImage: transport(response(true, 200, 'text/html; charset=utf-8', PNG_BYTES)).fetchImage,
    });
    const empty = await loadPaymentQrImage(reader(LIVE).read, UNIT_ID, wise, {
      now: NOW,
      fetchImage: transport(response(true, 200, 'image/png', new Uint8Array(0))).fetchImage,
    });
    const huge = await loadPaymentQrImage(reader(LIVE).read, UNIT_ID, wise, {
      now: NOW,
      fetchImage: transport(response(true, 200, 'image/png', new Uint8Array(MAX_QR_IMAGE_BYTES + 1))).fetchImage,
    });
    expect(svg.reason).toBe('unreadable');
    expect(htmlAnswer.reason).toBe('unreadable');
    expect(empty.reason).toBe('unreadable');
    expect(huge.reason).toBe('too-large');
    for (const result of [svg, htmlAnswer, empty, huge]) expect(result.image).toBeNull();
    const jpeg = await loadPaymentQrImage(reader(LIVE).read, UNIT_ID, wise, {
      now: NOW,
      fetchImage: transport(response(true, 200, 'image/jpeg;charset=utf-8', PNG_BYTES)).fetchImage,
    });
    expect(jpeg.image?.dataUrl.startsWith('data:image/jpeg;base64,')).toBe(true);
    expect(jpeg.image?.altText).toBe('QR code for Park Market QR');
  });
});

describe('the link behind the picture leaks nowhere', () => {
  it('keeps the pre-signed URL out of the result, the snapshot, and the document', async () => {
    const snapshot = await attachQrImages(reader(LIVE).read, UNIT_ID, [wise], {
      now: NOW,
      fetchImage: transport(okPng).fetchImage,
    });
    const html = buildPaymentHelpHtml(EVENT, snapshot.methods, { generatedAt: NOW });
    const everything = `${JSON.stringify(snapshot)}${JSON.stringify(await loadPaymentQrImage(reader(LIVE).read, UNIT_ID, wise, { now: NOW, fetchImage: transport(okPng).fetchImage }))}${html}`;
    for (const marker of ['X-Amz', 'amazonaws.com', 'AKIAIOSFODNN7EXAMPLE', '6f1d2a9c0b7e', SIGNED_URL]) {
      expect(everything).not.toContain(marker);
    }
    const createObjectURL = vi.fn();
    vi.stubGlobal('URL', Object.assign(Object.create(URL), URL, { createObjectURL }));
    try {
      await attachQrImages(reader(LIVE).read, UNIT_ID, [wise], { now: NOW, fetchImage: transport(okPng).fetchImage });
      expect(createObjectURL).not.toHaveBeenCalled();
    } finally {
      vi.unstubAllGlobals();
    }
    expect(html).toContain('data:image/png;base64,');
  });

  it('names the reason without naming the link', () => {
    for (const reason of [
      'embedded',
      'no-image',
      'wrong-unit',
      'offline',
      'unreachable',
      'expired',
      'denied',
      'too-large',
      'unreadable',
    ] as const) {
      const copy = describeQrLoad(reason);
      expect(copy.length).toBeGreaterThan(0);
      expect(copy).not.toContain('X-Amz');
      expect(copy).not.toContain('http');
    }
    expect(describeQrLoad('denied')).toContain('Unit Admin');
    expect(describeQrLoad('offline')).toContain('offline');
    expect(describeQrLoad('unreachable')).not.toContain('Unit Admin');
    expect(
      methodsWithoutImage([
        { reason: 'embedded', image: { dataUrl: 'data:image/png;base64,', altText: 'x' } },
        { reason: 'expired', image: null },
      ]),
    ).toEqual(['expired']);
  });
});

describe('a built sheet is a snapshot', () => {
  it('is unchanged when the method is renamed or its QR replaced afterwards', async () => {
    const snapshot = await attachQrImages(reader(LIVE).read, UNIT_ID, [wise], {
      now: NOW,
      fetchImage: transport(okPng).fetchImage,
    });
    const html = buildPaymentHelpHtml(EVENT, snapshot.methods, { generatedAt: NOW });
    const later = { ...wise, displayName: 'Renamed after printing', qrCodeS3Key: null };
    snapshot.methods[0].displayName = 'Mutated in place';
    expect(html).toContain('Park Market QR');
    expect(html).not.toContain('Renamed after printing');
    expect(embeddedSrc(html)).toBe(embeddedSrc(buildPaymentHelpHtml(EVENT, snapshot.methods, { generatedAt: NOW })));
    const next = await attachQrImages(reader(null).read, UNIT_ID, [later], {
      now: NOW,
      fetchImage: transport(okPng).fetchImage,
    });
    expect(next.methods).toEqual([{ paymentMethodId: 'WISE', displayName: 'Renamed after printing', qr: null }]);
    expect(next.results.map((result) => result.reason)).toEqual(['no-image']);
  });
});

describe('the Admin read behind the writer', () => {
  function client(answer: QrDownloadAnswer | null, error?: unknown) {
    const calls: unknown[] = [];
    return {
      calls,
      query: vi.fn(async (options: unknown) => {
        calls.push(options);
        if (error instanceof Error) throw error;
        return error
          ? { error }
          : {
              data: answer
                ? { unitPaymentMethodQrDownloadUrl: { ...answer, __typename: 'UnitPaymentMethodQrDownload' } }
                : {},
            };
      }),
    };
  }

  it('asks for the download with no cache, so a stale signature is never reused', async () => {
    const apollo = client(LIVE);
    const answer = await apolloQrDownloadReader(apollo as never)(UNIT_ID, 'WISE');
    expect(answer).toEqual(LIVE);
    const options = apollo.calls[0] as { variables: Record<string, string>; fetchPolicy: string };
    expect(options.variables).toEqual({ unitId: UNIT_ID, paymentMethodId: 'WISE' });
    expect(options.fetchPolicy).toBe('no-cache');
  });

  it('answers nothing when the server refused, and throws when the transport failed', async () => {
    const refusedByServer = Object.assign(new Error('FORBIDDEN'), { graphQLErrors: [{ message: 'FORBIDDEN' }] });
    expect(await apolloQrDownloadReader(client(null, refusedByServer) as never)(UNIT_ID, 'WISE')).toBeNull();
    expect(
      await apolloQrDownloadReader(client(null, { graphQLErrors: [{ message: 'FORBIDDEN' }] }) as never)(
        UNIT_ID,
        'WISE',
      ),
    ).toBeNull();
    expect(await apolloQrDownloadReader(client(null) as never)(UNIT_ID, 'WISE')).toBeNull();
    await expect(
      apolloQrDownloadReader(client(null, new TypeError('Failed to fetch')) as never)(UNIT_ID, 'WISE'),
    ).rejects.toThrow('Failed to fetch');
    await expect(
      apolloQrDownloadReader(client(null, { networkError: new Error('socket hang up') }) as never)(UNIT_ID, 'WISE'),
    ).rejects.toThrow();
  });

  it('says the link could not be reached, not that the Admin lacks a role', async () => {
    const fetchImage = vi.fn();
    const dropped = await loadPaymentQrImage(
      apolloQrDownloadReader(client(null, new TypeError('Failed to fetch')) as never),
      UNIT_ID,
      wise,
      { now: NOW, fetchImage },
    );
    const refused = await loadPaymentQrImage(
      apolloQrDownloadReader(client(null, { graphQLErrors: [{ message: 'FORBIDDEN' }] }) as never),
      UNIT_ID,
      wise,
      { now: NOW, fetchImage },
    );
    expect(dropped.reason).toBe('unreachable');
    expect(refused.reason).toBe('denied');
    expect(fetchImage).not.toHaveBeenCalled();
  });

  it('reads an Apollo v4 refusal on .errors as a refusal, and a transport failure as a lost signal', async () => {
    const fetchImage = vi.fn();
    const v4ResolvedRefusal = {
      errors: [{ message: 'FORBIDDEN', locations: [], path: ['unitPaymentMethodQrDownloadUrl'] }],
    };
    expect(await apolloQrDownloadReader(client(null, v4ResolvedRefusal) as never)(UNIT_ID, 'WISE')).toBeNull();
    const resolvedRefusal = await loadPaymentQrImage(
      apolloQrDownloadReader(client(null, v4ResolvedRefusal) as never),
      UNIT_ID,
      wise,
      { now: NOW, fetchImage },
    );
    expect(resolvedRefusal.reason).toBe('denied');

    const v4ThrownRefusal = new CombinedGraphQLErrors({
      data: null,
      errors: [{ message: 'FORBIDDEN', locations: [], path: ['unitPaymentMethodQrDownloadUrl'] }],
    });
    expect(await apolloQrDownloadReader(client(null, v4ThrownRefusal) as never)(UNIT_ID, 'WISE')).toBeNull();
    const thrownRefusal = await loadPaymentQrImage(
      apolloQrDownloadReader(client(null, v4ThrownRefusal) as never),
      UNIT_ID,
      wise,
      { now: NOW, fetchImage },
    );
    expect(thrownRefusal.reason).toBe('denied');

    const emptyErrors = { errors: [] };
    const networkOnly = { networkError: new Error('socket hang up') };
    const unreachableEmpty = await loadPaymentQrImage(
      apolloQrDownloadReader(client(null, emptyErrors) as never),
      UNIT_ID,
      wise,
      { now: NOW, fetchImage },
    );
    const unreachableNetwork = await loadPaymentQrImage(
      apolloQrDownloadReader(client(null, networkOnly) as never),
      UNIT_ID,
      wise,
      { now: NOW, fetchImage },
    );
    expect(unreachableEmpty.reason).toBe('unreachable');
    expect(unreachableNetwork.reason).toBe('unreachable');
    expect(fetchImage).not.toHaveBeenCalled();
    expect(describeQrLoad('unreachable')).not.toContain('Admin');
  });
});
