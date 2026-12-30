import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import QRCode from 'qrcode';
import * as authUtils from '../lib/authUtils';
import * as qrDecode from '../lib/qrDecode';
import * as bridge from '../shell/htmxBridge';
import * as router from '../shell/router';
import {
  KwAccountPurgeStepper,
  KwJoinQr,
  KwQrPayment,
  KwQrUploader,
  KwShareQr,
  registerMediaAdminIslands,
} from './media-admin-island';

vi.mock('htmx.org', () => ({
  default: { ajax: vi.fn().mockResolvedValue(undefined), config: {} },
}));

vi.mock('qrcode', () => ({
  default: { toDataURL: vi.fn().mockResolvedValue('data:image/png;base64,SHARE_QR') },
}));

const VALID_PRESIGNED_URL = 'https://bucket.s3.us-east-1.amazonaws.com';

type QrDataUrlAsyncMock = ReturnType<typeof vi.fn<(...args: unknown[]) => Promise<string>>>;
const qrToDataUrlSpy = (): QrDataUrlAsyncMock =>
  vi.spyOn(QRCode, 'toDataURL') as unknown as QrDataUrlAsyncMock;

function stubBlobUrlMethods(createObjectURL: (...args: any[]) => any, revokeObjectURL: (...args: any[]) => any): void {
  const OrigURL = globalThis.URL;
  vi.stubGlobal(
    'URL',
    class extends OrigURL {
      static createObjectURL = createObjectURL as typeof URL.createObjectURL;
      static revokeObjectURL = revokeObjectURL as typeof URL.revokeObjectURL;
    },
  );
}

describe('islands/media-admin-island', () => {
  const origShowModal = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, 'showModal');
  const origClose = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, 'close');
  const origGetContext = Object.getOwnPropertyDescriptor(HTMLCanvasElement.prototype, 'getContext');
  const origClipboard = Object.getOwnPropertyDescriptor(navigator, 'clipboard');

  const restoreProto = (proto: object, name: string, descriptor: PropertyDescriptor | undefined): void => {
    if (descriptor) {
      Object.defineProperty(proto, name, descriptor);
    } else {
      delete (proto as Record<string, unknown>)[name];
    }
  };

  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    registerMediaAdminIslands();
    vi.spyOn(router, 'navigate').mockImplementation(() => {});
    vi.spyOn(authUtils, 'attemptSignOut').mockResolvedValue(undefined);
    vi.spyOn(authUtils, 'handleSignOutAndRedirect').mockResolvedValue(undefined);
  });

  afterEach(() => {
    restoreProto(HTMLDialogElement.prototype, 'showModal', origShowModal);
    restoreProto(HTMLDialogElement.prototype, 'close', origClose);
    restoreProto(HTMLCanvasElement.prototype, 'getContext', origGetContext);
    restoreProto(navigator, 'clipboard', origClipboard);
    document.body.innerHTML = '';
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('registers all media/admin custom elements idempotently', () => {
    registerMediaAdminIslands();
    expect(customElements.get('kw-qr-uploader')).toBe(KwQrUploader);
    expect(customElements.get('kw-qr-payment')).toBe(KwQrPayment);
    expect(customElements.get('kw-share-qr')).toBe(KwShareQr);
    expect(customElements.get('kw-account-purge-stepper')).toBe(KwAccountPurgeStepper);
    expect(customElements.get('kw-join-qr')).toBe(KwJoinQr);
  });

  it('renders a 220x220 join invite QR image for a root-relative path with no inline style', async () => {
    qrToDataUrlSpy().mockResolvedValueOnce('data:image/png;base64,JOIN_QR');
    const qr = document.createElement('kw-join-qr') as KwJoinQr;
    qr.setAttribute('data-join-path', '/join/ABCD1234');
    qr.setAttribute('data-alt', 'Join invite QR code for Fall 2026 (2026)');
    document.body.appendChild(qr);

    await vi.waitFor(() => expect(qr.querySelector('img')).not.toBeNull());
    expect(QRCode.toDataURL).toHaveBeenCalledWith(`${window.location.origin}/join/ABCD1234`, {
      width: 220,
      margin: 2,
    });
    const img = qr.querySelector('img')!;
    expect(img.getAttribute('src')).toBe('data:image/png;base64,JOIN_QR');
    expect(img.getAttribute('class')).toBe('kw-qr-img kw-join-qr__img');
    expect(img.getAttribute('width')).toBe('220');
    expect(img.getAttribute('height')).toBe('220');
    expect(img.getAttribute('alt')).toBe('Join invite QR code for Fall 2026 (2026)');
    expect(img.hasAttribute('style')).toBe(false);
  });

  it('uses default alt text for missing or empty data-alt on join QR', async () => {
    qrToDataUrlSpy().mockResolvedValue('data:image/png;base64,JOIN_DEFAULT');
    for (const altAttr of [null, '']) {
      const qr = document.createElement('kw-join-qr') as KwJoinQr;
      qr.setAttribute('data-join-path', '/join/CODE99');
      if (altAttr !== null) qr.setAttribute('data-alt', altAttr);
      document.body.appendChild(qr);
      await vi.waitFor(() => expect(qr.querySelector('img')).not.toBeNull());
      expect(qr.querySelector('img')!.getAttribute('alt')).toBe('Join invite QR code');
      qr.remove();
    }
  });

  it('rejects external or non-root-relative join paths without generating a QR', () => {
    qrToDataUrlSpy().mockClear();
    const paths: Array<string | null> = [null, '', 'https://evil.example/join/1', '//evil.example/join/1', 'join/1', '\\evil'];
    for (const p of paths) {
      const qr = document.createElement('kw-join-qr') as KwJoinQr;
      if (p !== null) qr.setAttribute('data-join-path', p);
      document.body.appendChild(qr);
      expect(qr.querySelector('img')).toBeNull();
      expect(qr.querySelector('[data-testid="join-qr-error"]')).not.toBeNull();
      qr.remove();
    }
    expect(QRCode.toDataURL).not.toHaveBeenCalled();
  });

  it('renders an error fallback when join QR generation fails and ignores stale resolutions', async () => {
    qrToDataUrlSpy().mockRejectedValueOnce(new Error('qr generation failed'));
    const failQr = document.createElement('kw-join-qr');
    failQr.setAttribute('data-join-path', '/join/FAIL1');
    document.body.appendChild(failQr);
    await vi.waitFor(() => expect(failQr.querySelector('[data-testid="join-qr-error"]')).not.toBeNull());

    // Stale success resolution (after reconnect) must not overwrite the newer QR image.
    let resolveFirst!: (value: string) => void;
    qrToDataUrlSpy()
      .mockImplementationOnce(() => new Promise<string>((r) => (resolveFirst = r)))
      .mockResolvedValueOnce('data:image/png;base64,FRESH_QR');
    const reconnectQr = document.createElement('kw-join-qr') as KwJoinQr;
    reconnectQr.setAttribute('data-join-path', '/join/FRESH1');
    document.body.appendChild(reconnectQr);
    reconnectQr.connectedCallback();
    await vi.waitFor(() =>
      expect(reconnectQr.querySelector('img')?.getAttribute('src')).toBe('data:image/png;base64,FRESH_QR'),
    );
    resolveFirst('data:image/png;base64,STALE_QR');
    await Promise.resolve();
    await Promise.resolve();
    expect(reconnectQr.querySelector('img')?.getAttribute('src')).toBe('data:image/png;base64,FRESH_QR');

    // Stale rejection after a newer render must not clobber the newer fallback node.
    let rejectFirst!: (err: Error) => void;
    qrToDataUrlSpy()
      .mockImplementationOnce(() => new Promise<string>((_r, rej) => (rejectFirst = rej)))
      .mockRejectedValueOnce(new Error('fresh failure'));
    const staleFailQr = document.createElement('kw-join-qr') as KwJoinQr;
    staleFailQr.setAttribute('data-join-path', '/join/STALE2');
    document.body.appendChild(staleFailQr);
    staleFailQr.connectedCallback();
    await vi.waitFor(() => expect(staleFailQr.querySelector('[data-testid="join-qr-error"]')).not.toBeNull());
    const currentError = staleFailQr.querySelector('[data-testid="join-qr-error"]');
    rejectFirst(new Error('stale failure'));
    await Promise.resolve();
    await Promise.resolve();
    expect(staleFailQr.querySelector('[data-testid="join-qr-error"]')).toBe(currentError);

    // Disconnected element ignores an in-flight QR resolution.
    let resolveDisconnected!: (value: string) => void;
    qrToDataUrlSpy().mockImplementationOnce(
      () => new Promise<string>((r) => (resolveDisconnected = r)),
    );
    const removedQr = document.createElement('kw-join-qr') as KwJoinQr;
    removedQr.setAttribute('data-join-path', '/join/REMOVED');
    document.body.appendChild(removedQr);
    removedQr.remove();
    resolveDisconnected('data:image/png;base64,LATE_QR');
    await Promise.resolve();
    await Promise.resolve();
    expect(removedQr.querySelector('img')).toBeNull();
  });

  it('uploads QR code via presigned URL and dispatches refresh event', async () => {
    const main = document.createElement('div');
    main.id = bridge.MAIN_CONTENT_ID;
    const refreshSpy = vi.fn();
    main.addEventListener('kw:payment-methods-refresh', refreshSpy);
    document.body.appendChild(main);

    const createUrl = vi.fn().mockReturnValue('blob:preview-1');
    const revokeUrl = vi.fn();
    stubBlobUrlMethods(createUrl, revokeUrl);

    const authFetch = vi
      .spyOn(bridge, 'authenticatedFetch')
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            uploadUrl: VALID_PRESIGNED_URL,
            fields: { key: 'k' },
            s3Key: 'payment-qr-codes/k.png',
          }),
          { status: 200 },
        ),
      )
      .mockResolvedValueOnce(new Response(null, { status: 200 }));
    const fetchMock = vi.fn().mockResolvedValueOnce(new Response(null, { status: 204 }));
    vi.stubGlobal('fetch', fetchMock);

    const parentDialog = document.createElement('dialog');
    parentDialog.setAttribute('open', '');
    const el = document.createElement('kw-qr-uploader');
    el.setAttribute('data-method-name', 'Venmo');
    parentDialog.appendChild(el);
    document.body.appendChild(parentDialog);

    const input = el.querySelector('input[type="file"]') as HTMLInputElement;
    expect(input.getAttribute('aria-label')).toBe('Select QR code image');
    const dropzone = el.querySelector('.kw-qr-dropzone') as HTMLElement;
    const clickSpy = vi.spyOn(input, 'click');
    dropzone.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    dropzone.click();
    expect(clickSpy).toHaveBeenCalledTimes(2);

    // Reject missing MIME, unsupported MIME, and oversized files.
    const uploadBtn = Array.from(el.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Upload'),
    ) as HTMLButtonElement;
    const noMimeFile = new File(['x'], 'no-mime.png', { type: '' });
    Object.defineProperty(input, 'files', { value: [noMimeFile], configurable: true });
    input.dispatchEvent(new Event('change'));
    expect(el.textContent).toContain('PNG, JPG, or WEBP');
    expect(uploadBtn.disabled).toBe(true);

    const bigFile = new File(['x'], 'big.png', { type: 'image/png' });
    Object.defineProperty(bigFile, 'size', { value: 5 * 1024 * 1024 + 1 });
    Object.defineProperty(input, 'files', { value: [bigFile], configurable: true });
    input.dispatchEvent(new Event('change'));
    expect(el.textContent).toContain('5 MB');
    expect(uploadBtn.disabled).toBe(true);

    const file = new File(['png'], 'venmo.png', { type: 'image/png' });
    Object.defineProperty(input, 'files', { value: [file], configurable: true });
    input.dispatchEvent(new Event('change'));
    expect(createUrl).toHaveBeenCalledWith(file);

    // Replace triggers file picker; Clear resets preview & revokes blob.
    (el.querySelector('[data-qr-replace]') as HTMLButtonElement).click();
    expect(clickSpy).toHaveBeenCalledTimes(3);
    (el.querySelector('[data-qr-clear]') as HTMLButtonElement).click();
    expect(revokeUrl).toHaveBeenCalledWith('blob:preview-1');
    expect(uploadBtn.disabled).toBe(true);

    Object.defineProperty(input, 'files', { value: [file], configurable: true });
    input.dispatchEvent(new Event('change'));
    uploadBtn.click();
    expect(uploadBtn.disabled).toBe(true);
    await vi.waitFor(() => expect(refreshSpy).toHaveBeenCalledTimes(1));
    expect(parentDialog.hasAttribute('open')).toBe(false);
    expect(fetchMock).toHaveBeenCalledWith(
      VALID_PRESIGNED_URL,
      expect.objectContaining({ method: 'POST', credentials: 'omit', mode: 'cors' }),
    );
    expect(authFetch).toHaveBeenNthCalledWith(1, '/api/v1/payments/methods/Venmo/qr-upload', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ contentType: 'image/png' }),
    });
    expect(authFetch).toHaveBeenNthCalledWith(2, '/api/v1/payments/methods/Venmo/qr-confirm', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ s3Key: 'payment-qr-codes/k.png' }),
    });

    Object.defineProperty(input, 'files', { value: [file], configurable: true });
    input.dispatchEvent(new Event('change'));
    parentDialog.dispatchEvent(new Event('close'));
    expect(uploadBtn.disabled).toBe(true);
    el.remove();
    expect(revokeUrl).toHaveBeenCalled();
  });

  it('renders kw-qr-payment states for missing QR, decoded link, and fallback hint', () => {
    const empty = document.createElement('kw-qr-payment');
    document.body.appendChild(empty);
    expect(empty.querySelector('[data-testid="payment-no-qr"]')).not.toBeNull();

    vi.spyOn(qrDecode, 'decodeQrLink').mockReturnValueOnce('https://pay.example.com/alice');
    const withQr = document.createElement('kw-qr-payment');
    withQr.setAttribute('data-qr-url', 'https://bucket.s3.us-east-1.amazonaws.com/qr.png');
    withQr.setAttribute('data-method-name', 'Venmo');
    document.body.appendChild(withQr);
    const img = withQr.querySelector('img') as HTMLImageElement;
    expect(img.referrerPolicy).toBe('no-referrer');
    expect(img.getAttribute('crossorigin')).toBe('anonymous');
    img.dispatchEvent(new Event('load'));
    expect(withQr.querySelector('[data-testid="decoded-payment-link"]')?.textContent).toBe(
      'https://pay.example.com/alice',
    );

    vi.spyOn(qrDecode, 'decodeQrLink').mockReturnValueOnce(null);
    img.dispatchEvent(new Event('load'));
    expect(withQr.querySelector('[data-testid="qr-no-link-hint"]')).not.toBeNull();
  });

  it('renders kw-share-qr with copy success/failure and fullscreen dialog', async () => {
    const empty = document.createElement('kw-share-qr');
    document.body.appendChild(empty);
    expect(empty.textContent).toContain('Share link not available');

    const writeText = vi.fn().mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error('denied'));
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });

    const el = document.createElement('kw-share-qr');
    el.setAttribute('data-share-url', 'https://kernelworx.app/o/camp/tok');
    document.body.appendChild(el);
    await vi.waitFor(() => expect(QRCode.toDataURL).toHaveBeenCalled());
    expect(el.querySelector('[data-testid="share-url"]')?.textContent).toBe('https://kernelworx.app/o/camp/tok');
    expect(el.querySelector('[data-testid="share-qr"]')).not.toBeNull();

    const copyBtn = Array.from(el.querySelectorAll('button')).find(
      (b) => b.textContent === 'Copy Link',
    ) as HTMLButtonElement;
    copyBtn.click();
    await vi.waitFor(() => expect(el.querySelector('[data-testid="copy-copied"]')).not.toBeNull());
    copyBtn.click();
    await vi.waitFor(() => expect(el.querySelector('[data-testid="copy-failed"]')).not.toBeNull());

    const fullBtn = Array.from(el.querySelectorAll('button')).find(
      (b) => b.textContent === 'Fullscreen QR',
    ) as HTMLButtonElement;
    fullBtn.click();
    expect(el.querySelector('[data-testid="fullscreen-share-qr"]')).not.toBeNull();
    (el.querySelector('button[aria-label="Close"]') as HTMLButtonElement).click();
  });

  it('runs admin account purge stepper in order while preserving catalogs', async () => {
    const authFetch = vi
      .spyOn(bridge, 'authenticatedFetch')
      .mockResolvedValueOnce(new Response(JSON.stringify({ profiles: [{ profileId: 'p-1' }] }), { status: 200 }))
      .mockResolvedValueOnce(new Response(null, { status: 200 }))
      .mockResolvedValueOnce(new Response(null, { status: 200 }))
      .mockResolvedValueOnce(new Response(null, { status: 200 }))
      .mockResolvedValueOnce(new Response(null, { status: 200 }))
      .mockResolvedValueOnce(new Response(null, { status: 200 }));

    const el = document.createElement('kw-account-purge-stepper');
    el.setAttribute('data-mode', 'admin');
    el.setAttribute('data-account-id', 'acct-1');
    el.setAttribute('data-email', 'user@example.com');
    const refreshSpy = vi.fn();
    el.addEventListener('kw:admin-users-refresh', refreshSpy);
    document.body.appendChild(el);

    (el.querySelector('button') as HTMLButtonElement).click();
    expect(el.textContent).toContain('Their custom catalogs are preserved and will not be deleted.');

    const confirmBtn = Array.from(el.querySelectorAll('button')).find(
      (b) => b.textContent === 'Delete User' && Boolean(b.closest('dialog')),
    ) as HTMLButtonElement;
    confirmBtn.click();

    await vi.waitFor(() => expect(refreshSpy).toHaveBeenCalledTimes(1));
    expect(authFetch.mock.calls.map((call) => call[0])).toEqual([
      '/api/v1/admin/users/acct-1/profiles',
      '/api/v1/admin/users/acct-1/delete-orders',
      '/api/v1/admin/users/acct-1/delete-campaigns',
      '/api/v1/admin/users/acct-1/delete-shares',
      '/api/v1/admin/users/acct-1/delete-profiles',
      '/api/v1/admin/users/acct-1/purge',
    ]);
    expect(authFetch.mock.calls[1][1]).toEqual({ method: 'POST' });
    expect(authFetch.mock.calls[2][1]).toEqual({ method: 'POST' });
    expect(authFetch.mock.calls[3][1]).toEqual({ method: 'POST' });
    expect(authFetch.mock.calls[4][1]).toEqual({ method: 'POST' });
  });

  it('runs self-service account deletion stepper with DELETE confirmation', async () => {
    const authFetch = vi
      .spyOn(bridge, 'authenticatedFetch')
      .mockResolvedValueOnce(new Response(JSON.stringify([{ profileId: 'p-1', sellerName: 'Avery' }]), { status: 200 }))
      .mockResolvedValueOnce(new Response(null, { status: 200 }));

    const el = document.createElement('kw-account-purge-stepper');
    el.setAttribute('data-mode', 'self');
    document.body.appendChild(el);

    (el.querySelector('button') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(el.textContent).toContain('Avery'));
    expect(el.textContent).toContain('Confirm Account Deletion');

    const input = el.querySelector('input[placeholder="Type DELETE to confirm"]') as HTMLInputElement;
    const deleteBtn = Array.from(el.querySelectorAll('button')).find(
      (b) => b.textContent === 'Delete Account',
    ) as HTMLButtonElement;
    expect(deleteBtn.disabled).toBe(true);

    input.value = 'DELETE';
    input.dispatchEvent(new Event('input'));
    expect(deleteBtn.disabled).toBe(false);

    deleteBtn.click();
    await vi.waitFor(() => expect(authUtils.handleSignOutAndRedirect).toHaveBeenCalledTimes(1));
    expect(el.textContent).toContain('Account Deleted');
    expect(authFetch.mock.calls.map((call) => call[0])).toEqual(['/api/v1/profiles', '/api/v1/account/delete']);
  });

  it('covers uploader error paths, share QR error, dialog showModal/close, and purge error paths', async () => {
    const showModal = vi.fn();
    const close = vi.fn();
    HTMLDialogElement.prototype.showModal = showModal;
    HTMLDialogElement.prototype.close = close;

    const createUrl = vi.fn().mockReturnValue('blob:p2');
    const revokeUrl = vi.fn();
    stubBlobUrlMethods(createUrl, revokeUrl);

    const uploader = document.createElement('kw-qr-uploader');
    document.body.appendChild(uploader);
    const input = uploader.querySelector('input[type="file"]') as HTMLInputElement;
    input.dispatchEvent(new Event('change'));
    const file = new File(['x'], 'a.png', { type: 'image/png' });
    Object.defineProperty(input, 'files', { value: [file], configurable: true });
    input.dispatchEvent(new Event('change'));
    input.dispatchEvent(new Event('change'));

    const uploadBtn = Array.from(uploader.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Upload'),
    ) as HTMLButtonElement;
    const cancelBtnInUploader = Array.from(uploader.querySelectorAll('button')).find(
      (b) => b.textContent === 'Cancel',
    ) as HTMLButtonElement;
    cancelBtnInUploader.click();

    vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValueOnce(new Response(null, { status: 500 }));
    uploadBtn.click();
    await vi.waitFor(() => expect(uploader.textContent).toContain('500'));

    vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValueOnce(
      new Response(JSON.stringify({ uploadUrl: VALID_PRESIGNED_URL, fields: {}, s3Key: 'k.png' }), {
        status: 200,
      }),
    );
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(new Response(null, { status: 403 })));
    uploadBtn.click();
    await vi.waitFor(() => expect(uploader.textContent).toContain('403'));

    vi.spyOn(bridge, 'authenticatedFetch')
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ uploadUrl: VALID_PRESIGNED_URL, fields: {}, s3Key: 'k.png' }), {
          status: 200,
        }),
      )
      .mockResolvedValueOnce(new Response(null, { status: 500 }));
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(new Response(null, { status: 204 })));
    uploadBtn.click();
    await vi.waitFor(() => expect(uploader.textContent).toContain('Request failed (500)'));

    qrToDataUrlSpy().mockRejectedValueOnce(new Error('qr fail'));
    const share = document.createElement('kw-share-qr');
    share.setAttribute('data-share-url', 'https://kernelworx.app/o/c/t');
    document.body.appendChild(share);
    await vi.waitFor(() => expect(QRCode.toDataURL).toHaveBeenCalled());
    const fullBtn = Array.from(share.querySelectorAll('button')).find(
      (b) => b.textContent === 'Fullscreen QR',
    ) as HTMLButtonElement;
    fullBtn.click();
    expect(showModal).toHaveBeenCalled();
    (share.querySelector('button[aria-label="Close"]') as HTMLButtonElement).click();
    expect(close).toHaveBeenCalled();

    const admin = document.createElement('kw-account-purge-stepper');
    admin.setAttribute('data-mode', 'admin');
    admin.setAttribute('data-account-id', 'acct-2');
    document.body.appendChild(admin);
    (admin.querySelector('button') as HTMLButtonElement).click();
    const cancelBtn = Array.from(admin.querySelectorAll('button')).find(
      (b) => b.textContent === 'Cancel',
    ) as HTMLButtonElement;
    cancelBtn.click();
    vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValueOnce(new Response(null, { status: 500 }));
    const confirmBtn = Array.from(admin.querySelectorAll('button')).find(
      (b) => b.textContent === 'Delete User' && Boolean(b.closest('dialog')),
    ) as HTMLButtonElement;
    confirmBtn.click();
    await vi.waitFor(() => expect(admin.textContent).toContain('Failed to load profiles'));

    const self = document.createElement('kw-account-purge-stepper');
    document.body.appendChild(self);
    vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValueOnce(new Response(JSON.stringify([]), { status: 200 }));
    (self.querySelector('button') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(self.textContent).toContain('No profiles found'));

    vi.spyOn(bridge, 'authenticatedFetch').mockRejectedValueOnce(new Error('self err'));
    const selfDel = Array.from(self.querySelectorAll('button')).find(
      (b) => b.textContent === 'Delete Account',
    ) as HTMLButtonElement;
    selfDel.disabled = false;
    selfDel.click();
    await vi.waitFor(() => expect(self.textContent).toContain('self err'));

    vi.spyOn(bridge, 'authenticatedFetch').mockRejectedValueOnce(new Error('preview err'));
    (self.querySelector('button') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(self.textContent).toContain('Unable to preview profiles'));

    const cancelSelf = Array.from(self.querySelectorAll('button')).find(
      (b) => b.textContent === 'Cancel',
    ) as HTMLButtonElement;
    cancelSelf.click();

    vi.spyOn(bridge, 'authenticatedFetch')
      .mockResolvedValueOnce(new Response(JSON.stringify({ profiles: [{ profileId: 'p-1' }] }), { status: 200 }))
      .mockResolvedValueOnce(new Response(null, { status: 200 }))
      .mockResolvedValueOnce(new Response(null, { status: 200 }))
      .mockResolvedValueOnce(new Response(null, { status: 200 }))
      .mockResolvedValueOnce(new Response(null, { status: 200 }))
      .mockResolvedValueOnce(new Response(null, { status: 409 }));
    (admin.querySelector('button') as HTMLButtonElement).click();
    confirmBtn.click();
    await vi.waitFor(() => expect(admin.textContent).toContain('Purge failed (409)'));

    vi.spyOn(bridge, 'authenticatedFetch').mockRejectedValueOnce('plain purge error');
    confirmBtn.click();
    await vi.waitFor(() => expect(admin.textContent).toContain('Purge failed'));
    await vi.waitFor(() => expect(confirmBtn.disabled).toBe(false));

    vi.spyOn(bridge, 'authenticatedFetch')
      .mockResolvedValueOnce(new Response(JSON.stringify({}), { status: 200 }))
      .mockResolvedValueOnce(new Response(null, { status: 500 }));
    confirmBtn.click();
    await vi.waitFor(() => expect(admin.textContent).toContain('Delete step failed'));

    vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValueOnce(
      new Response(JSON.stringify([{ profileId: 'p-only' }]), { status: 200 }),
    );
    (self.querySelector('button') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(self.textContent).toContain('p-only'));

    vi.spyOn(bridge, 'authenticatedFetch').mockRejectedValueOnce('plain self error');
    const selfInputEl = self.querySelector('dialog input[type="text"]') as HTMLInputElement;
    selfInputEl.value = 'DELETE';
    selfInputEl.dispatchEvent(new Event('input'));
    selfDel.click();
    await vi.waitFor(() => expect(self.textContent).toContain('Account deletion failed'));

    vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValueOnce(
      new Response(JSON.stringify({ uploadUrl: VALID_PRESIGNED_URL, fields: {}, s3Key: 'k.png' }), {
        status: 200,
      }),
    );
    vi.stubGlobal('fetch', vi.fn().mockRejectedValueOnce('network err'));
    uploadBtn.click();
    await vi.waitFor(() => expect(uploader.textContent).toContain('Upload failed'));

    const anonDialog = document.createElement('dialog');
    const nestedUploader = document.createElement('kw-qr-uploader');
    anonDialog.appendChild(nestedUploader);
    document.body.appendChild(anonDialog);
    const anonCancel = Array.from(nestedUploader.querySelectorAll('button')).find(
      (b) => b.textContent === 'Cancel',
    ) as HTMLButtonElement;
    anonCancel.click();
    expect(close).toHaveBeenCalled();

    const idDialog = document.createElement('dialog');
    idDialog.id = 'qr-with-id';
    const idUploader = document.createElement('kw-qr-uploader');
    idDialog.appendChild(idUploader);
    document.body.appendChild(idDialog);
    const idCancel = Array.from(idUploader.querySelectorAll('button')).find(
      (b) => b.textContent === 'Cancel',
    ) as HTMLButtonElement;
    expect(idCancel.getAttribute('data-dialog-close')).toBe('qr-with-id');
    anonDialog.dispatchEvent(new Event('close'));
  });

  it('wires admin sibling Delete user button to open the purge dialog and detaches on disconnect', () => {
    const row = document.createElement('div');
    const deleteBtn = document.createElement('button');
    deleteBtn.type = 'button';
    deleteBtn.setAttribute('aria-label', 'Delete user alex@example.com');
    const stepper = document.createElement('kw-account-purge-stepper');
    stepper.setAttribute('data-mode', 'admin');
    stepper.setAttribute('data-account-id', 'acct-sibling');
    stepper.setAttribute('data-email', 'alex@example.com');
    row.append(deleteBtn, stepper);
    document.body.appendChild(row);

    const dialog = document.body.querySelector(
      'dialog[aria-labelledby="kw-admin-purge-title-acct-sibling"]',
    ) as HTMLDialogElement;
    const showModal = vi.fn(() => dialog.setAttribute('open', ''));
    dialog.showModal = showModal;
    expect(stepper.querySelectorAll('button').length).toBe(0);
    deleteBtn.click();
    expect(showModal).toHaveBeenCalledTimes(1);
    expect(dialog.hasAttribute('open')).toBe(true);

    stepper.remove();
    dialog.removeAttribute('open');
    showModal.mockClear();
    deleteBtn.click();
    expect(showModal).not.toHaveBeenCalled();
  });

  it('ignores double-clicks while admin or self deletion is in flight', async () => {
    let resolveAdmin!: (r: Response) => void;
    const adminFetch = vi.spyOn(bridge, 'authenticatedFetch').mockImplementationOnce(
      () =>
        new Promise<Response>((r) => {
          resolveAdmin = r;
        }),
    );
    const admin = document.createElement('kw-account-purge-stepper');
    admin.setAttribute('data-mode', 'admin');
    admin.setAttribute('data-account-id', 'acct-busy');
    document.body.appendChild(admin);
    (admin.querySelector('button') as HTMLButtonElement).click();
    const adminConfirm = Array.from(admin.querySelectorAll('dialog button')).find(
      (b) => b.textContent === 'Delete User',
    ) as HTMLButtonElement;
    adminConfirm.click();
    expect(adminConfirm.disabled).toBe(true);
    adminConfirm.click();
    expect(adminFetch).toHaveBeenCalledTimes(1);
    resolveAdmin(new Response(null, { status: 500 }));
    await vi.waitFor(() => expect(adminConfirm.disabled).toBe(false));

    let resolveSelf!: (r: Response) => void;
    const selfFetch = vi
      .spyOn(bridge, 'authenticatedFetch')
      .mockResolvedValueOnce(new Response(JSON.stringify([]), { status: 200 }))
      .mockImplementationOnce(
        () =>
          new Promise<Response>((r) => {
            resolveSelf = r;
          }),
      );
    const self = document.createElement('kw-account-purge-stepper');
    document.body.appendChild(self);
    (self.querySelector('button') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(self.textContent).toContain('No profiles found'));
    const selfConfirm = Array.from(self.querySelectorAll('dialog button')).find(
      (b) => b.textContent === 'Delete Account',
    ) as HTMLButtonElement;
    const selfInput = self.querySelector('dialog input[type="text"]') as HTMLInputElement;
    selfInput.value = 'DELETE';
    selfInput.dispatchEvent(new Event('input'));
    expect(selfConfirm.disabled).toBe(false);
    selfConfirm.click();
    expect(selfConfirm.disabled).toBe(true);
    expect(selfInput.disabled).toBe(true);
    selfConfirm.click();
    expect(selfFetch).toHaveBeenCalledTimes(3);
    resolveSelf(new Response(null, { status: 500 }));
    await vi.waitFor(() => expect(selfInput.disabled).toBe(false));
    expect(selfConfirm.disabled).toBe(false);
    selfInput.value = '';
    selfFetch.mockResolvedValueOnce(new Response(null, { status: 500 }));
    selfConfirm.click();
    await vi.waitFor(() => expect(selfInput.disabled).toBe(false));
    expect(selfConfirm.disabled).toBe(true);
  });

  it('guards in-flight uploader and self-delete close behavior', async () => {
    const createUrl = vi.fn().mockReturnValue('blob:busy');
    const revokeUrl = vi.fn();
    stubBlobUrlMethods(createUrl, revokeUrl);

    let resolvePresign!: (r: Response) => void;
    const authFetch = vi
      .spyOn(bridge, 'authenticatedFetch')
      .mockImplementationOnce(() => new Promise<Response>((r) => (resolvePresign = r)));
    const uploader = document.createElement('kw-qr-uploader');
    document.body.appendChild(uploader);
    const input = uploader.querySelector('input[type="file"]') as HTMLInputElement;
    const clickSpy = vi.spyOn(input, 'click');
    const dropzone = uploader.querySelector('.kw-qr-dropzone') as HTMLElement;
    dropzone.dispatchEvent(new KeyboardEvent('keydown', { key: ' ', bubbles: true }));
    expect(clickSpy).toHaveBeenCalledTimes(1);

    const uploadBtn = Array.from(uploader.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Upload'),
    ) as HTMLButtonElement;
    uploadBtn.disabled = false;
    uploadBtn.click();
    expect(authFetch).not.toHaveBeenCalled();

    const file = new File(['png'], 'busy.png', { type: 'image/png' });
    Object.defineProperty(input, 'files', { value: [file], configurable: true });
    input.dispatchEvent(new Event('change'));
    uploadBtn.click();
    dropzone.click();
    expect(clickSpy).toHaveBeenCalledTimes(1);
    uploadBtn.disabled = false;
    uploadBtn.click();
    await vi.waitFor(() => expect(authFetch).toHaveBeenCalledTimes(1));

    authFetch.mockResolvedValueOnce(new Response(null, { status: 200 }));
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(new Response(null, { status: 204 })));
    resolvePresign(
      new Response(JSON.stringify({ uploadUrl: VALID_PRESIGNED_URL, fields: {}, s3Key: 'k.png' }), {
        status: 200,
      }),
    );
    await vi.waitFor(() => expect(uploader.textContent).toContain('QR code uploaded.'));

    let resolveSelf!: (r: Response) => void;
    const selfFetch = vi.spyOn(bridge, 'authenticatedFetch');
    selfFetch.mockClear();
    selfFetch
      .mockResolvedValueOnce(new Response(JSON.stringify([]), { status: 200 }))
      .mockImplementationOnce(() => new Promise<Response>((r) => (resolveSelf = r)));
    const self = document.createElement('kw-account-purge-stepper');
    document.body.appendChild(self);
    (self.querySelector('button') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(self.textContent).toContain('No profiles found'));
    const selfDialog = self.querySelector('dialog')!;
    const selfInput = selfDialog.querySelector('input[type="text"]') as HTMLInputElement;
    const selfConfirm = Array.from(selfDialog.querySelectorAll('button')).find(
      (b) => b.textContent === 'Delete Account',
    ) as HTMLButtonElement;
    selfInput.value = 'DELETE';
    selfInput.dispatchEvent(new Event('input'));
    selfDialog.dispatchEvent(new Event('close'));
    expect(selfInput.value).toBe('');
    expect(selfConfirm.disabled).toBe(true);

    selfInput.value = 'DELETE';
    selfInput.dispatchEvent(new Event('input'));
    selfConfirm.click();
    selfDialog.dispatchEvent(new Event('close'));
    expect(selfInput.value).toBe('');
    expect(selfConfirm.disabled).toBe(true);
    selfConfirm.disabled = false;
    selfConfirm.click();
    expect(selfFetch).toHaveBeenCalledTimes(2);
    resolveSelf(new Response(null, { status: 500 }));
    await vi.waitFor(() => expect(selfInput.disabled).toBe(false));
    expect(selfConfirm.disabled).toBe(true);
  });

  it('guards in-flight admin purge re-entry even if button is force-enabled', async () => {
    let resolveAdmin!: (r: Response) => void;
    const adminFetch = vi
      .spyOn(bridge, 'authenticatedFetch')
      .mockImplementationOnce(() => new Promise<Response>((r) => (resolveAdmin = r)));
    const admin = document.createElement('kw-account-purge-stepper');
    admin.setAttribute('data-mode', 'admin');
    admin.setAttribute('data-account-id', 'acct-force');
    document.body.appendChild(admin);
    (admin.querySelector('button') as HTMLButtonElement).click();
    const adminConfirm = Array.from(admin.querySelectorAll('dialog button')).find(
      (b) => b.textContent === 'Delete User',
    ) as HTMLButtonElement;
    adminConfirm.click();
    adminConfirm.disabled = false;
    adminConfirm.click();
    expect(adminFetch).toHaveBeenCalledTimes(1);
    resolveAdmin(new Response(null, { status: 500 }));
    await vi.waitFor(() => expect(adminConfirm.disabled).toBe(false));
  });

  it('closes portaled admin dialog on disconnect and blocks uploader cancel while uploading', async () => {
    const drawer = document.createElement('div');
    drawer.className = 'kw-drawer';
    const sibling = document.createElement('button');
    sibling.setAttribute('aria-label', 'Delete user a@example.com');
    const host = document.createElement('div');
    const admin = document.createElement('kw-account-purge-stepper');
    admin.setAttribute('data-mode', 'admin');
    admin.setAttribute('data-account-id', 'acct-portal');
    host.append(sibling, admin);
    document.body.append(drawer, host);
    sibling.click();
    expect(drawer.getAttribute('aria-hidden')).toBe('true');
    admin.remove();
    expect(drawer.hasAttribute('aria-hidden')).toBe(false);

    let resolveUpload!: (r: Response) => void;
    vi.spyOn(bridge, 'authenticatedFetch').mockImplementationOnce(
      () => new Promise<Response>((r) => (resolveUpload = r)),
    );
    const midRevokeUrl = vi.fn();
    stubBlobUrlMethods(vi.fn().mockReturnValue('blob:mid-close'), midRevokeUrl);
    const dlg = document.createElement('dialog');
    const uploader = document.createElement('kw-qr-uploader');
    uploader.setAttribute('data-method-name', 'Venmo');
    dlg.appendChild(uploader);
    document.body.appendChild(dlg);
    const input = uploader.querySelector('input[type="file"]') as HTMLInputElement;
    const previewBox = uploader.querySelector<HTMLElement>('.kw-qr-preview-box')!;
    const dropzone = uploader.querySelector<HTMLElement>('.kw-qr-dropzone')!;
    const uploadBtn = Array.from(uploader.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Upload'),
    ) as HTMLButtonElement;
    Object.defineProperty(input, 'files', {
      value: [new File([new Uint8Array([1, 2, 3])], 'qr.png', { type: 'image/png' })],
      configurable: true,
    });
    input.dispatchEvent(new Event('change'));
    const idleCancel = new Event('cancel', { cancelable: true });
    dlg.dispatchEvent(idleCancel);
    expect(idleCancel.defaultPrevented).toBe(false);
    uploadBtn.click();
    const cancelEvt = new Event('cancel', { cancelable: true });
    dlg.dispatchEvent(cancelEvt);
    expect(cancelEvt.defaultPrevented).toBe(true);
    dlg.dispatchEvent(new Event('close'));
    expect(input.value).toBe('');
    expect(previewBox.hidden).toBe(true);
    expect(dropzone.hidden).toBe(false);
    expect(midRevokeUrl).toHaveBeenCalledWith('blob:mid-close');
    expect(uploadBtn.disabled).toBe(true);
    expect(uploader.textContent).toContain('Uploading QR code...');
    await vi.waitFor(() => expect(typeof resolveUpload).toBe('function'));
    resolveUpload(new Response(null, { status: 500 }));
    await vi.waitFor(() => expect(uploader.textContent).toContain('Request failed (500)'));
    expect(uploadBtn.disabled).toBe(true);
  });

  it('revokes stale preview URLs on uploader reconnect and standalone upload completion', async () => {
    const createUrl = vi.fn().mockReturnValueOnce('blob:first').mockReturnValueOnce('blob:second');
    const revokeUrl = vi.fn();
    stubBlobUrlMethods(createUrl, revokeUrl);

    const uploader = document.createElement('kw-qr-uploader');
    uploader.setAttribute('data-method-name', 'CashApp');
    document.body.appendChild(uploader);
    const input = uploader.querySelector('input[type="file"]') as HTMLInputElement;
    const file = new File(['png'], 'qr.png', { type: 'image/png' });
    Object.defineProperty(input, 'files', { value: [file], configurable: true });
    input.dispatchEvent(new Event('change'));
    (uploader as KwQrUploader).connectedCallback();
    expect(revokeUrl).toHaveBeenCalledWith('blob:first');

    const nextInput = uploader.querySelector('input[type="file"]') as HTMLInputElement;
    Object.defineProperty(nextInput, 'files', { value: [file], configurable: true });
    nextInput.dispatchEvent(new Event('change'));
    vi.spyOn(bridge, 'authenticatedFetch')
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ uploadUrl: VALID_PRESIGNED_URL, fields: {}, s3Key: 'k.png' }), {
          status: 200,
        }),
      )
      .mockResolvedValueOnce(new Response(null, { status: 200 }));
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(new Response(null, { status: 204 })));
    Array.from(uploader.querySelectorAll('button'))
      .find((b) => b.textContent?.includes('Upload'))!
      .click();
    await vi.waitFor(() => expect(revokeUrl).toHaveBeenCalledWith('blob:second'));
    expect(uploader.textContent).toContain('QR code uploaded.');
    expect(uploader.querySelector<HTMLElement>('.kw-qr-preview-box')?.hidden).toBe(true);
    expect(uploader.querySelector('img')?.getAttribute('src')).toBeNull();
    expect(
      Array.from(uploader.querySelectorAll('button')).find((b) => b.textContent?.includes('Upload'))?.disabled,
    ).toBe(true);
  });

  it('ignores kw-qr-payment image load and error callbacks after disconnect', () => {
    const decodeSpy = vi.spyOn(qrDecode, 'decodeQrLink').mockReturnValue('https://pay.example.com/late');
    const qr = document.createElement('kw-qr-payment');
    qr.setAttribute('data-qr-url', 'https://bucket.s3.us-east-1.amazonaws.com/qr.png');
    qr.setAttribute('data-method-name', 'Venmo');
    document.body.appendChild(qr);
    const img = qr.querySelector('img') as HTMLImageElement;
    qr.remove();
    expect(img.getAttribute('src')).toBe('');
    (qr as KwQrPayment).disconnectedCallback();
    img.dispatchEvent(new Event('load'));
    expect(decodeSpy).not.toHaveBeenCalled();
    const initialHtml = qr.innerHTML;
    img.dispatchEvent(new Event('error'));
    expect(qr.innerHTML).toBe(initialHtml);

    const emptyQr = document.createElement('kw-qr-payment') as KwQrPayment;
    document.body.appendChild(emptyQr);
    emptyQr.remove();
  });

  it('supports custom upload/confirm URLs, sha256 payload, and custom refresh event on kw-qr-uploader', async () => {
    const main = document.createElement('div');
    main.id = bridge.MAIN_CONTENT_ID;
    const defaultRefreshSpy = vi.fn();
    const customRefreshSpy = vi.fn();
    main.addEventListener('kw:payment-methods-refresh', defaultRefreshSpy);
    main.addEventListener('kw:unit-detail-refresh', customRefreshSpy);
    document.body.appendChild(main);

    const OrigURL = globalThis.URL;
    vi.stubGlobal(
      'URL',
      class extends OrigURL {
        static createObjectURL = vi.fn().mockReturnValue('blob:unit-qr');
        static revokeObjectURL = vi.fn();
      },
    );
    const fileBytes = new TextEncoder().encode('unit-qr-png-bytes');
    const file = new File([fileBytes], 'unit.png', { type: 'image/png' });
    Object.defineProperty(file, 'arrayBuffer', {
      value: async () => fileBytes.slice().buffer,
      configurable: true,
    });
    const digest = await crypto.subtle.digest('SHA-256', fileBytes);
    const expectedSha256 = Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, '0')).join('');

    const authFetch = vi
      .spyOn(bridge, 'authenticatedFetch')
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ uploadUrl: VALID_PRESIGNED_URL, fields: { key: 'u' }, s3Key: 'unit-qr/u.png' }), {
          status: 200,
        }),
      )
      .mockResolvedValueOnce(new Response(null, { status: 200 }));
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(new Response(null, { status: 204 })));

    const uploader = document.createElement('kw-qr-uploader');
    uploader.setAttribute('data-upload-url', '/api/v1/units/u-1/qr-upload');
    uploader.setAttribute('data-confirm-url', '/api/v1/units/u-1/qr-confirm');
    uploader.setAttribute('data-refresh-event', 'kw:unit-detail-refresh');
    uploader.setAttribute('data-send-sha256', 'true');
    document.body.appendChild(uploader);

    const input = uploader.querySelector('input[type="file"]') as HTMLInputElement;
    Object.defineProperty(input, 'files', { value: [file], configurable: true });
    input.dispatchEvent(new Event('change'));
    Array.from(uploader.querySelectorAll('button'))
      .find((b) => b.textContent?.includes('Upload'))!
      .click();

    await vi.waitFor(() => expect(customRefreshSpy).toHaveBeenCalledTimes(1));
    expect(defaultRefreshSpy).not.toHaveBeenCalled();
    expect(authFetch).toHaveBeenNthCalledWith(1, '/api/v1/units/u-1/qr-upload', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ contentType: 'image/png', sha256: expectedSha256 }),
    });
    expect(authFetch).toHaveBeenNthCalledWith(2, '/api/v1/units/u-1/qr-confirm', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ s3Key: 'unit-qr/u.png', sha256: expectedSha256 }),
    });
  });

  it('rejects invalid explicit upload and confirm URLs without issuing network requests', async () => {
    const OrigURL = globalThis.URL;
    vi.stubGlobal(
      'URL',
      class extends OrigURL {
        static createObjectURL = vi.fn().mockReturnValue('blob:bad-url');
        static revokeObjectURL = vi.fn();
      },
    );
    const authFetch = vi.spyOn(bridge, 'authenticatedFetch');
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    const file = new File(['x'], 'bad.png', { type: 'image/png' });

    for (const [uploadUrl, confirmUrl] of [
      ['https://evil.example/api/v1/units/u-1/qr-upload', '/api/v1/units/u-1/qr-confirm'],
      ['/api/v1/units/u-1/qr-upload', '/home'],
      ['', '/api/v1/units/u-1/qr-confirm'],
    ]) {
      const uploader = document.createElement('kw-qr-uploader');
      uploader.setAttribute('data-upload-url', uploadUrl);
      uploader.setAttribute('data-confirm-url', confirmUrl);
      document.body.appendChild(uploader);

      const input = uploader.querySelector('input[type="file"]') as HTMLInputElement;
      Object.defineProperty(input, 'files', { value: [file], configurable: true });
      input.dispatchEvent(new Event('change'));
      Array.from(uploader.querySelectorAll('button'))
        .find((b) => b.textContent?.includes('Upload'))!
        .click();

      await vi.waitFor(() => expect(uploader.textContent).toContain('Invalid upload endpoint configuration.'));
      expect(authFetch).not.toHaveBeenCalled();
      expect(fetchMock).not.toHaveBeenCalled();
      uploader.remove();
    }
  });

  it('rejects disallowed presigned destinations, allows loopback uploads, allowlists refresh events, and extracts JSON errors', async () => {
    stubBlobUrlMethods(vi.fn().mockReturnValue('blob:sec'), vi.fn());
    const main = document.createElement('div');
    main.id = bridge.MAIN_CONTENT_ID;
    const defaultSpy = vi.fn();
    const evilSpy = vi.fn();
    main.addEventListener('kw:payment-methods-refresh', defaultSpy);
    main.addEventListener('kw:navigate', evilSpy);
    document.body.appendChild(main);

    const fileBytes = new TextEncoder().encode('abc');
    const file = new File(['abc'], 'a.png', { type: 'image/png' });
    Object.defineProperty(file, 'arrayBuffer', {
      value: async () => fileBytes.slice().buffer,
      configurable: true,
    });
    const nistSha256 = 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad';
    const mountUploader = (attrs: Record<string, string> = {}) => {
      const uploader = document.createElement('kw-qr-uploader');
      uploader.setAttribute('data-method-name', 'Venmo');
      for (const [k, v] of Object.entries(attrs)) uploader.setAttribute(k, v);
      document.body.appendChild(uploader);
      const input = uploader.querySelector('input[type="file"]') as HTMLInputElement;
      Object.defineProperty(input, 'files', { value: [file], configurable: true });
      input.dispatchEvent(new Event('change'));
      const btn = Array.from(uploader.querySelectorAll('button')).find((b) =>
        b.textContent?.includes('Upload'),
      ) as HTMLButtonElement;
      return { uploader, btn };
    };

    const badDest = mountUploader({ 'data-refresh-event': 'kw:navigate' });
    const authFetch = vi.spyOn(bridge, 'authenticatedFetch').mockResolvedValueOnce(
      new Response(JSON.stringify({ uploadUrl: 'https://s3.example.com', fields: {}, s3Key: 'k.png' }), {
        status: 200,
      }),
    );
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    badDest.btn.click();
    await vi.waitFor(() => expect(badDest.uploader.textContent).toContain('Invalid upload destination.'));
    expect(fetchMock).not.toHaveBeenCalled();
    expect(authFetch).toHaveBeenCalledTimes(1);
    badDest.uploader.remove();

    const jsonErr = mountUploader();
    authFetch.mockResolvedValueOnce(new Response(JSON.stringify({ message: 'SHA-256 mismatch' }), { status: 422 }));
    jsonErr.btn.click();
    await vi.waitFor(() => expect(jsonErr.uploader.textContent).toContain('SHA-256 mismatch'));
    jsonErr.uploader.remove();

    const textReject = mountUploader();
    authFetch.mockResolvedValueOnce({
      ok: false,
      status: 502,
      text: () => Promise.reject(new Error('stream broken')),
    } as unknown as Response);
    textReject.btn.click();
    await vi.waitFor(() => expect(textReject.uploader.textContent).toContain('Request failed (502)'));
    textReject.uploader.remove();

    const origDigest = crypto.subtle.digest.bind(crypto.subtle);
    const digestSpy = vi
      .spyOn(crypto.subtle, 'digest')
      .mockRejectedValueOnce(new TypeError('cross-realm buffer'))
      .mockImplementation((alg, data) => origDigest(alg, data));
    const loopback = mountUploader({
      'data-refresh-event': 'kw:navigate',
      'data-send-sha256': 'true',
    });
    authFetch
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ uploadUrl: 'http://localhost:4566/bucket', fields: { key: 'k' }, s3Key: 'k.png' }),
          { status: 200 },
        ),
      )
      .mockResolvedValueOnce(new Response(null, { status: 200 }));
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }));
    loopback.btn.click();
    await vi.waitFor(() => expect(defaultSpy).toHaveBeenCalledTimes(1));
    expect(evilSpy).not.toHaveBeenCalled();
    expect(digestSpy).toHaveBeenCalledTimes(2);
    expect(fetchMock).toHaveBeenCalledWith(
      'http://localhost:4566/bucket',
      expect.objectContaining({ method: 'POST', credentials: 'omit', mode: 'cors' }),
    );
    expect(authFetch).toHaveBeenNthCalledWith(4, '/api/v1/payments/methods/Venmo/qr-upload', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ contentType: 'image/png', sha256: nistSha256 }),
    });
    expect(authFetch).toHaveBeenNthCalledWith(5, '/api/v1/payments/methods/Venmo/qr-confirm', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ s3Key: 'k.png', sha256: nistSha256 }),
    });
  });

  it('aborts upload steps across every await when authEpoch changes or uploader disconnects', async () => {
    stubBlobUrlMethods(vi.fn().mockReturnValue('blob:guard'), vi.fn());
    const main = document.createElement('div');
    main.id = bridge.MAIN_CONTENT_ID;
    const refreshSpy = vi.fn();
    main.addEventListener('kw:payment-methods-refresh', refreshSpy);
    document.body.appendChild(main);

    const mount = (sendSha256 = false) => {
      const uploader = document.createElement('kw-qr-uploader');
      uploader.setAttribute('data-method-name', 'Venmo');
      if (sendSha256) uploader.setAttribute('data-send-sha256', 'true');
      document.body.appendChild(uploader);
      const fileBytes = new TextEncoder().encode('abc');
      const file = new File(['abc'], 'a.png', { type: 'image/png' });
      Object.defineProperty(file, 'arrayBuffer', {
        value: async () => fileBytes.slice().buffer,
        configurable: true,
      });
      const input = uploader.querySelector('input[type="file"]') as HTMLInputElement;
      Object.defineProperty(input, 'files', { value: [file], configurable: true });
      input.dispatchEvent(new Event('change'));
      const btn = Array.from(uploader.querySelectorAll('button')).find((b) =>
        b.textContent?.includes('Upload'),
      ) as HTMLButtonElement;
      return { uploader, btn, file };
    };

    const flush = async () => {
      for (let i = 0; i < 6; i += 1) await Promise.resolve();
    };

    const authFetch = vi.spyOn(bridge, 'authenticatedFetch');
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);

    // 1. Disconnect during SHA-256 computation.
    const step1 = mount(true);
    let resolveBuf!: (buf: ArrayBuffer) => void;
    Object.defineProperty(step1.file, 'arrayBuffer', {
      value: () => new Promise<ArrayBuffer>((r) => (resolveBuf = r)),
    });
    step1.btn.click();
    step1.uploader.remove();
    resolveBuf(new TextEncoder().encode('abc').buffer);
    await flush();
    expect(authFetch).not.toHaveBeenCalled();

    // 2. authEpoch changes after presign request.
    const step2 = mount();
    let resolveTicket!: (res: Response) => void;
    authFetch.mockImplementationOnce(() => new Promise<Response>((r) => (resolveTicket = r)));
    step2.btn.click();
    await vi.waitFor(() => expect(typeof resolveTicket).toBe('function'));
    bridge.clearCachedToken();
    resolveTicket(
      new Response(JSON.stringify({ uploadUrl: VALID_PRESIGNED_URL, fields: {}, s3Key: 'k.png' }), { status: 200 }),
    );
    await flush();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(refreshSpy).not.toHaveBeenCalled();
    expect(step2.uploader.textContent).not.toContain('Uploading QR code...');
    step2.uploader.remove();

    // 3. authEpoch changes while parsing ticketRes.json().
    const step3 = mount();
    let resolveJson!: (data: unknown) => void;
    authFetch.mockResolvedValueOnce({
      ok: true,
      status: 200,
      json: () => new Promise((r) => (resolveJson = r)),
    } as unknown as Response);
    step3.btn.click();
    await vi.waitFor(() => expect(typeof resolveJson).toBe('function'));
    bridge.clearCachedToken();
    resolveJson({ uploadUrl: VALID_PRESIGNED_URL, fields: {}, s3Key: 'k.png' });
    await flush();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(step3.uploader.textContent).not.toContain('Uploading QR code...');
    step3.uploader.remove();

    // 4. Disconnect during presigned upload POST.
    const step4 = mount();
    authFetch.mockResolvedValueOnce(
      new Response(JSON.stringify({ uploadUrl: VALID_PRESIGNED_URL, fields: {}, s3Key: 'k.png' }), { status: 200 }),
    );
    let resolvePost!: (res: Response) => void;
    fetchMock.mockImplementationOnce(() => new Promise<Response>((r) => (resolvePost = r)));
    step4.btn.click();
    await vi.waitFor(() => expect(typeof resolvePost).toBe('function'));
    const callsBeforeDisconnect = authFetch.mock.calls.length;
    step4.uploader.remove();
    resolvePost(new Response(null, { status: 204 }));
    await flush();
    expect(authFetch).toHaveBeenCalledTimes(callsBeforeDisconnect);
    expect(step4.uploader.textContent).toContain('Uploading QR code...');

    // 5. authEpoch changes after /qr-confirm resolves (must not call finishUploadSuccess).
    const step5 = mount();
    authFetch.mockResolvedValueOnce(
      new Response(JSON.stringify({ uploadUrl: VALID_PRESIGNED_URL, fields: {}, s3Key: 'k.png' }), { status: 200 }),
    );
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }));
    let resolveConfirm!: (res: Response) => void;
    authFetch.mockImplementationOnce(() => new Promise<Response>((r) => (resolveConfirm = r)));
    step5.btn.click();
    await vi.waitFor(() => expect(typeof resolveConfirm).toBe('function'));
    bridge.clearCachedToken();
    resolveConfirm(new Response(null, { status: 200 }));
    await flush();
    expect(refreshSpy).not.toHaveBeenCalled();
    expect(step5.uploader.textContent).not.toContain('Uploading QR code...');
    step5.uploader.remove();

    // 5b. authEpoch changes while connected and presign rejects: clears uploading status and unlocks controls.
    const step5b = mount();
    let rejectStaleEpoch!: (err: Error) => void;
    authFetch.mockImplementationOnce(() => new Promise<Response>((_r, rej) => (rejectStaleEpoch = rej)));
    step5b.btn.click();
    await vi.waitFor(() => expect(typeof rejectStaleEpoch).toBe('function'));
    bridge.clearCachedToken();
    rejectStaleEpoch(new Error('stale epoch boom'));
    await flush();
    expect(step5b.uploader.textContent).not.toContain('Uploading QR code...');
    expect(step5b.uploader.textContent).not.toContain('stale epoch boom');
    expect((step5b.uploader.querySelector('input[type="file"]') as HTMLInputElement).disabled).toBe(false);
    step5b.uploader.remove();

    // 6. Disconnect before upload error rejects (must not write error into detached DOM).
    const step6 = mount();
    let rejectPresign!: (err: Error) => void;
    authFetch.mockImplementationOnce(() => new Promise<Response>((_r, rej) => (rejectPresign = rej)));
    step6.btn.click();
    await vi.waitFor(() => expect(typeof rejectPresign).toBe('function'));
    step6.uploader.remove();
    rejectPresign(new Error('late boom'));
    await flush();
    expect(step6.uploader.textContent).toContain('Uploading QR code...');

    // 7. Disconnect and immediate reconnect mid-upload permanently invalidates the orphaned upload.
    const step7 = mount();
    let resolveOrphanPost!: (res: Response) => void;
    authFetch.mockResolvedValueOnce(
      new Response(JSON.stringify({ uploadUrl: VALID_PRESIGNED_URL, fields: {}, s3Key: 'k.png' }), { status: 200 }),
    );
    fetchMock.mockImplementationOnce(() => new Promise<Response>((r) => (resolveOrphanPost = r)));
    step7.btn.click();
    await vi.waitFor(() => expect(typeof resolveOrphanPost).toBe('function'));
    const callsBeforeMove = authFetch.mock.calls.length;
    step7.uploader.remove();
    document.body.appendChild(step7.uploader);
    resolveOrphanPost(new Response(null, { status: 204 }));
    await flush();
    expect(authFetch).toHaveBeenCalledTimes(callsBeforeMove);
    expect(refreshSpy).not.toHaveBeenCalled();

    const reboundInput = step7.uploader.querySelector('input[type="file"]') as HTMLInputElement;
    expect(reboundInput.disabled).toBe(false);
    const reboundFile = new File(['abc'], 'rebound.png', { type: 'image/png' });
    Object.defineProperty(reboundInput, 'files', { value: [reboundFile], configurable: true });
    reboundInput.dispatchEvent(new Event('change'));
    authFetch.mockResolvedValueOnce(
      new Response(JSON.stringify({ uploadUrl: VALID_PRESIGNED_URL, fields: {}, s3Key: 'k2.png' }), { status: 200 }),
    );
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }));
    authFetch.mockResolvedValueOnce(new Response(null, { status: 200 }));
    const reboundBtn = Array.from(step7.uploader.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Upload'),
    ) as HTMLButtonElement;
    reboundBtn.click();
    await vi.waitFor(() => expect(refreshSpy).toHaveBeenCalledTimes(1));
    step7.uploader.remove();
  });

  it('rejects unsafe kw-qr-payment URLs and allows loopback http URLs', () => {
    for (const unsafe of ['javascript:alert(1)', 'http://evil.example/qr.png', 'data:image/png;base64,AAA']) {
      const qr = document.createElement('kw-qr-payment');
      qr.setAttribute('data-qr-url', unsafe);
      qr.setAttribute('data-method-name', 'Venmo');
      document.body.appendChild(qr);
      expect(qr.querySelector('[data-testid="payment-no-qr"]')).not.toBeNull();
      expect(qr.querySelector('img')).toBeNull();
      qr.remove();
    }

    const loopbackQr = document.createElement('kw-qr-payment');
    loopbackQr.setAttribute('data-qr-url', 'http://localhost:4566/bucket/qr.png');
    loopbackQr.setAttribute('data-method-name', 'Venmo');
    document.body.appendChild(loopbackQr);
    expect(loopbackQr.querySelector('img')?.getAttribute('src')).toBe('http://localhost:4566/bucket/qr.png');
  });

  it('covers edge guards in dropzone keys, share fullscreen slot, purge buttons, and self profile list', async () => {
    // 1. Non-Enter/Space key on QR uploader dropzone does not open picker.
    const uploader = document.createElement('kw-qr-uploader') as KwQrUploader;
    document.body.appendChild(uploader);
    const dropzone = uploader.querySelector('.kw-qr-dropzone') as HTMLElement;
    const input = uploader.querySelector('input[type="file"]') as HTMLInputElement;
    const clickSpy = vi.spyOn(input, 'click');
    dropzone.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true }));
    expect(clickSpy).not.toHaveBeenCalled();

    // 2. Share QR generateQr tolerates a missing fullscreenImg reference.
    qrToDataUrlSpy().mockResolvedValueOnce('data:image/png;base64,SOLO_SHARE');
    const share = document.createElement('kw-share-qr') as KwShareQr;
    share.setAttribute('data-share-url', 'https://kernelworx.app/o/c1/t1');
    document.body.appendChild(share);
    const internals = share as unknown as { fullscreenImg: HTMLImageElement | null; generateQr: () => Promise<void> };
    internals.fullscreenImg = null;
    await internals.generateQr();

    // 3. Purge syncConfirmInputBusy without matching delete button and loadSelfProfiles without list.
    const stepper = document.createElement('kw-account-purge-stepper') as KwAccountPurgeStepper;
    document.body.appendChild(stepper);
    const stepperInternals = stepper as unknown as {
      syncConfirmInputBusy: (dialog: HTMLDialogElement, busy: boolean) => void;
      loadSelfProfiles: (dialog: HTMLDialogElement) => Promise<void>;
    };
    const bareDialog = document.createElement('dialog');
    bareDialog.innerHTML = '<input type="text" value="DELETE">';
    stepperInternals.syncConfirmInputBusy(bareDialog, false);
    expect(bareDialog.querySelector('input')?.disabled).toBe(false);
    await stepperInternals.loadSelfProfiles(bareDialog);
  });
});
