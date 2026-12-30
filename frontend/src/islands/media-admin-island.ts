import QRCode from 'qrcode';
import { handleSignOutAndRedirect } from '../lib/authUtils';
import { decodeQrLink, sanitizeQrLink } from '../lib/qrDecode';
import { isRootRelativePath, isSafePresignedUploadUrl, isSafeQrImageUrl } from '../lib/urlSafety';
import { clearEl, createCallout, createIcon, el } from '../shell/dom';
import {
  authenticatedFetch,
  extractErrorMessage,
  getAuthEpoch,
  MAIN_CONTENT_ID,
  resolveAuthApiUrl,
} from '../shell/htmxBridge';
import { closeModalDialog, openModalDialog } from '../shell/router';

interface PresignedUploadResponse {
  uploadUrl: string;
  fields: Record<string, string>;
  s3Key: string;
}

interface ProfileIdItem {
  profileId: string;
  sellerName?: string;
}

const QR_NO_LINK_HINT = 'Scan this code from another device, or ask the seller how to pay.';
const ALLOWED_QR_MIME_TYPES = new Set(['image/png', 'image/jpeg', 'image/webp']);
const MAX_QR_FILE_BYTES = 5 * 1024 * 1024;

function validateQrFile(file: File): string | null {
  if (!file.type || !ALLOWED_QR_MIME_TYPES.has(file.type.toLowerCase())) {
    return 'Please select a PNG, JPG, or WEBP image.';
  }
  if (file.size > MAX_QR_FILE_BYTES) {
    return 'Image must be 5 MB or smaller.';
  }
  return null;
}

async function uploadToPresignedUrl(presigned: PresignedUploadResponse, file: File): Promise<Response> {
  if (!isSafePresignedUploadUrl(presigned.uploadUrl)) {
    throw new Error('Invalid upload destination.');
  }
  const formData = new FormData();
  for (const [key, value] of Object.entries(presigned.fields)) {
    formData.append(key, value);
  }
  formData.append('file', file);
  return fetch(presigned.uploadUrl, {
    method: 'POST',
    body: formData,
    credentials: 'omit',
    mode: 'cors',
  });
}

function setStatus(slot: HTMLElement, severity: 'error' | 'success' | 'info', message: string | null): void {
  clearEl(slot);
  if (message) slot.appendChild(createCallout(severity, message));
}

interface QrUploadEndpoints {
  uploadUrl: string;
  confirmUrl: string;
}

const DEFAULT_QR_REFRESH_EVENT = 'kw:payment-methods-refresh';
const ALLOWED_QR_REFRESH_EVENTS = new Set([DEFAULT_QR_REFRESH_EVENT, 'kw:unit-detail-refresh']);

function resolveConfiguredQrUrl(explicit: string | null, fallback: string): string | null {
  if (explicit === null) return fallback;
  const resolved = resolveAuthApiUrl(explicit);
  return resolved ? `${resolved.pathname}${resolved.search}` : null;
}

async function digestSha256(bytes: Uint8Array<ArrayBuffer>): Promise<ArrayBuffer> {
  try {
    return await crypto.subtle.digest('SHA-256', bytes);
  } catch {
    return crypto.subtle.digest('SHA-256', Uint8Array.from(bytes));
  }
}

async function computeFileSha256Hex(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  const digest = await digestSha256(bytes);
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, '0')).join('');
}

function withOptionalSha256(base: Record<string, string>, sha256: string | null): Record<string, string> {
  return sha256 ? { ...base, sha256 } : base;
}

async function postQrJson(url: string, body: Record<string, string>): Promise<Response> {
  const res = await authenticatedFetch(url, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const text = await res.text().catch(() => '');
    throw new Error(extractErrorMessage(text, res.status));
  }
  return res;
}

async function computeOptionalSha256(file: File, sendSha256: boolean): Promise<string | null> {
  return sendSha256 ? computeFileSha256Hex(file) : null;
}

async function requestPresignedTicket(
  uploadUrl: string,
  file: File,
  sha256: string | null,
  guard: () => boolean,
): Promise<PresignedUploadResponse | null> {
  const ticketRes = await postQrJson(uploadUrl, withOptionalSha256({ contentType: file.type }, sha256));
  if (!guard()) return null;
  const presigned = (await ticketRes.json()) as PresignedUploadResponse;
  return guard() ? presigned : null;
}

async function uploadAndConfirmQr(
  confirmUrl: string,
  presigned: PresignedUploadResponse,
  file: File,
  sha256: string | null,
  guard: () => boolean,
): Promise<boolean> {
  const uploadRes = await uploadToPresignedUrl(presigned, file);
  if (!guard()) return false;
  if (!uploadRes.ok) throw new Error(`Upload failed (${uploadRes.status})`);
  await postQrJson(confirmUrl, withOptionalSha256({ s3Key: presigned.s3Key }, sha256));
  return guard();
}

async function performQrUploadSteps(
  endpoints: QrUploadEndpoints,
  file: File,
  sendSha256: boolean,
  guard: () => boolean,
): Promise<boolean> {
  const sha256 = await computeOptionalSha256(file, sendSha256);
  if (!guard()) return false;
  const presigned = await requestPresignedTicket(endpoints.uploadUrl, file, sha256, guard);
  if (!presigned) return false;
  return uploadAndConfirmQr(endpoints.confirmUrl, presigned, file, sha256, guard);
}

function renderProfileListItems(list: Element, profiles: ProfileIdItem[]): void {
  if (profiles.length === 0) {
    list.appendChild(el('li', { text: 'No profiles found.' }));
    return;
  }
  for (const profile of profiles) {
    list.appendChild(el('li', { text: profile.sellerName || profile.profileId }));
  }
}

export class KwQrUploader extends HTMLElement {
  private methodName = '';
  private customUploadUrl: string | null = null;
  private customConfirmUrl: string | null = null;
  private refreshEvent = DEFAULT_QR_REFRESH_EVENT;
  private sendSha256 = false;
  private previewUrl: string | null = null;
  private selectedFile: File | null = null;
  private uploading = false;
  private activeUploadId = 0;
  private statusSlot: HTMLDivElement = el('div');
  private parentDialog: HTMLDialogElement | null = null;
  private input!: HTMLInputElement;
  private dropzone!: HTMLDivElement;
  private previewBox!: HTMLDivElement;
  private previewImg!: HTMLImageElement;
  private replaceBtn!: HTMLButtonElement;
  private clearBtn!: HTMLButtonElement;
  private cancelBtn!: HTMLButtonElement;
  private uploadBtn!: HTMLButtonElement;
  private onDialogClose = (): void => {
    if (this.uploading) {
      this.clearFileSelection();
      return;
    }
    this.resetSelection();
  };
  private onDialogCancel = (evt: Event): void => {
    if (this.uploading) evt.preventDefault();
  };

  private readAttributes(): void {
    this.methodName = this.getAttribute('data-method-name') ?? '';
    this.customUploadUrl = this.getAttribute('data-upload-url');
    this.customConfirmUrl = this.getAttribute('data-confirm-url');
    const requestedRefresh = this.getAttribute('data-refresh-event') ?? '';
    this.refreshEvent = ALLOWED_QR_REFRESH_EVENTS.has(requestedRefresh) ? requestedRefresh : DEFAULT_QR_REFRESH_EVENT;
    this.sendSha256 = this.getAttribute('data-send-sha256') === 'true';
  }

  private resolveEndpoints(): QrUploadEndpoints | null {
    const encoded = encodeURIComponent(this.methodName);
    const uploadUrl = resolveConfiguredQrUrl(this.customUploadUrl, `/api/v1/payments/methods/${encoded}/qr-upload`);
    const confirmUrl = resolveConfiguredQrUrl(this.customConfirmUrl, `/api/v1/payments/methods/${encoded}/qr-confirm`);
    return uploadUrl && confirmUrl ? { uploadUrl, confirmUrl } : null;
  }

  connectedCallback(): void {
    this.activeUploadId += 1;
    this.uploading = false;
    this.readAttributes();
    this.detachDialogClose();
    this.revokePreview();
    clearEl(this);
    const parent = this.closest('dialog');
    this.parentDialog = parent instanceof HTMLDialogElement ? parent : null;
    this.buildControls();
    this.bindEvents();
    this.attachDialogClose();
    this.append(
      el('div', {
        className: 'kw-qr-uploader',
        children: [this.statusSlot, this.input, this.dropzone, this.previewBox],
      }),
      el('div', { className: 'kw-dialog-actions kw-qr-uploader__actions', children: [this.cancelBtn, this.uploadBtn] }),
    );
  }

  disconnectedCallback(): void {
    this.activeUploadId += 1;
    this.uploading = false;
    this.detachDialogClose();
    this.revokePreview();
  }

  private buildControls(): void {
    this.input = el('input', {
      className: 'kw-qr-upload-input',
      attrs: { type: 'file', accept: '.png,.jpg,.jpeg,.webp', 'aria-label': 'Select QR code image' },
    });
    this.previewImg = el('img', { attrs: { alt: 'QR code preview' } });
    this.replaceBtn = el('button', {
      className: 'kw-btn kw-btn--outlined kw-btn--sm',
      text: 'Replace',
      attrs: { type: 'button', 'data-qr-replace': '' },
    });
    this.clearBtn = el('button', {
      className: 'kw-btn kw-btn--text kw-btn--sm',
      text: 'Clear',
      attrs: { type: 'button', 'data-qr-clear': '' },
    });
    this.previewBox = el('div', {
      className: 'kw-qr-preview-box',
      attrs: { hidden: true },
      children: [
        this.previewImg,
        el('div', { className: 'kw-row kw-row--sm', children: [this.replaceBtn, this.clearBtn] }),
      ],
    });
    this.dropzone = el('div', {
      className: 'kw-qr-dropzone',
      attrs: { tabindex: '0' },
      children: [
        el('div', { className: 'kw-qr-dropzone__icon', children: [createIcon('CloudUpload', 'kw-icon--xl')] }),
        el('p', { className: 'kw-body1', text: 'Click to select an image' }),
        el('p', { className: 'kw-body2', text: 'PNG, JPG, or WEBP (max 5MB)' }),
      ],
    });
    this.cancelBtn = el('button', {
      className: 'kw-btn kw-btn--text',
      text: 'Cancel',
      attrs: { type: 'button', 'data-dialog-close': this.parentDialog?.id || undefined },
    });
    this.uploadBtn = el('button', {
      className: 'kw-btn kw-btn--primary',
      attrs: { type: 'button', disabled: true },
      children: [createIcon('CloudUpload', 'kw-icon--sm'), 'Upload'],
    });
  }

  private bindEvents(): void {
    const openPicker = () => {
      if (!this.uploading) this.input.click();
    };
    this.dropzone.addEventListener('click', openPicker);
    this.dropzone.addEventListener('keydown', (evt) => {
      if (evt.key === 'Enter' || evt.key === ' ') {
        evt.preventDefault();
        openPicker();
      }
    });
    this.replaceBtn.addEventListener('click', openPicker);
    this.clearBtn.addEventListener('click', () => this.resetSelection());
    this.cancelBtn.addEventListener('click', () => {
      if (this.parentDialog && !this.parentDialog.id) closeModalDialog(this.parentDialog);
    });
    this.input.addEventListener('change', () => this.handleFileSelection());
    this.uploadBtn.addEventListener('click', () => {
      if (this.selectedFile) void this.uploadFile(this.selectedFile);
    });
  }

  private attachDialogClose(): void {
    this.parentDialog?.addEventListener('close', this.onDialogClose);
    this.parentDialog?.addEventListener('cancel', this.onDialogCancel);
  }

  private detachDialogClose(): void {
    this.parentDialog?.removeEventListener('close', this.onDialogClose);
    this.parentDialog?.removeEventListener('cancel', this.onDialogCancel);
    this.parentDialog = null;
  }

  private handleFileSelection(): void {
    const file = this.input.files?.[0];
    if (!file) return;
    const error = validateQrFile(file);
    if (error) {
      this.resetSelection();
      setStatus(this.statusSlot, 'error', error);
      return;
    }
    setStatus(this.statusSlot, 'error', null);
    this.revokePreview();
    this.selectedFile = file;
    this.previewUrl = URL.createObjectURL(file);
    this.previewImg.src = this.previewUrl;
    this.previewBox.removeAttribute('hidden');
    this.dropzone.setAttribute('hidden', '');
    this.uploadBtn.disabled = false;
  }

  private clearFileSelection(): void {
    this.selectedFile = null;
    this.input.value = '';
    this.revokePreview();
    this.previewImg.removeAttribute('src');
    this.previewBox.setAttribute('hidden', '');
    this.dropzone.removeAttribute('hidden');
    this.uploadBtn.disabled = true;
  }

  private resetSelection(): void {
    this.clearFileSelection();
    setStatus(this.statusSlot, 'info', null);
  }

  private setBusy(busy: boolean): void {
    this.uploading = busy;
    this.input.disabled = busy;
    this.replaceBtn.disabled = busy;
    this.clearBtn.disabled = busy;
    this.cancelBtn.disabled = busy;
    this.uploadBtn.disabled = busy || !this.selectedFile;
  }

  private revokePreview(): void {
    if (this.previewUrl) {
      URL.revokeObjectURL(this.previewUrl);
      this.previewUrl = null;
    }
  }

  private finishUploadSuccess(): void {
    this.resetSelection();
    setStatus(this.statusSlot, 'success', 'QR code uploaded.');
    document.getElementById(MAIN_CONTENT_ID)?.dispatchEvent(new CustomEvent(this.refreshEvent, { bubbles: true }));
    if (this.parentDialog) {
      closeModalDialog(this.parentDialog);
    }
  }

  private reportUploadError(err: unknown, active: boolean): void {
    if (!active) return;
    setStatus(this.statusSlot, 'error', err instanceof Error ? err.message : 'Upload failed');
  }

  private clearBusyAfterUpload(uploadId: number, guardActive: boolean): void {
    if (!this.isConnected || this.activeUploadId !== uploadId) return;
    if (!guardActive) setStatus(this.statusSlot, 'info', null);
    this.setBusy(false);
  }

  private async runUpload(endpoints: QrUploadEndpoints, file: File): Promise<void> {
    const startEpoch = getAuthEpoch();
    const uploadId = ++this.activeUploadId;
    const guard = () => this.isConnected && this.activeUploadId === uploadId && getAuthEpoch() === startEpoch;
    this.setBusy(true);
    setStatus(this.statusSlot, 'info', 'Uploading QR code...');
    try {
      if (await performQrUploadSteps(endpoints, file, this.sendSha256, guard)) {
        this.finishUploadSuccess();
      }
    } catch (err: unknown) {
      this.reportUploadError(err, guard());
    } finally {
      this.clearBusyAfterUpload(uploadId, guard());
    }
  }

  private async uploadFile(file: File): Promise<void> {
    if (this.uploading) return;
    const endpoints = this.resolveEndpoints();
    if (!endpoints) {
      setStatus(this.statusSlot, 'error', 'Invalid upload endpoint configuration.');
      return;
    }
    await this.runUpload(endpoints, file);
  }
}

export class KwQrPayment extends HTMLElement {
  private img: HTMLImageElement | null = null;

  private clearImage(): void {
    if (this.img) {
      this.img.src = '';
      this.img = null;
    }
  }

  disconnectedCallback(): void {
    this.clearImage();
  }

  connectedCallback(): void {
    this.clearImage();
    clearEl(this);
    const qrUrl = this.getAttribute('data-qr-url') ?? '';
    const methodName = this.getAttribute('data-method-name') ?? 'payment method';
    if (!isSafeQrImageUrl(qrUrl)) {
      this.appendChild(
        createCallout(
          'info',
          'No QR code was uploaded for this method. The seller will tell you how to pay.',
          'payment-no-qr',
        ),
      );
      return;
    }
    const resultSlot = el('div');
    const img = el('img', {
      className: 'kw-qr-img kw-qr-img--payment',
      attrs: { alt: `Payment QR code for ${methodName}` },
    });
    this.img = img;
    img.crossOrigin = 'anonymous';
    img.referrerPolicy = 'no-referrer';
    const renderHint = () => {
      if (!this.isConnected) return;
      clearEl(resultSlot);
      resultSlot.appendChild(
        el('p', { className: 'kw-body2', text: QR_NO_LINK_HINT, attrs: { 'data-testid': 'qr-no-link-hint' } }),
      );
    };
    img.addEventListener('load', () => {
      if (!this.isConnected) return;
      const decoded = sanitizeQrLink(decodeQrLink(img));
      clearEl(resultSlot);
      if (decoded) {
        resultSlot.appendChild(
          el('a', {
            text: decoded,
            attrs: {
              href: decoded,
              target: '_blank',
              rel: 'noopener noreferrer',
              'data-testid': 'decoded-payment-link',
            },
          }),
        );
        return;
      }
      renderHint();
    });
    img.addEventListener('error', renderHint);
    renderHint();
    img.src = qrUrl;
    this.append(el('div', { className: 'kw-stack kw-stack--sm', children: [img, resultSlot] }));
  }
}

export class KwShareQr extends HTMLElement {
  private shareUrl = '';
  private copySlot: HTMLDivElement = el('div');
  private qrSlot: HTMLDivElement = el('div');
  private fullscreenImg: HTMLImageElement | null = null;

  connectedCallback(): void {
    this.shareUrl = this.getAttribute('data-share-url') ?? '';
    clearEl(this);
    if (!this.shareUrl) {
      this.appendChild(
        el('p', {
          className: 'kw-body2 kw-text-error',
          text: 'Share link not available. Enable public orders to generate a share link.',
        }),
      );
      return;
    }
    const dialog = this.buildFullscreenDialog();
    const copyBtn = el('button', {
      className: 'kw-btn kw-btn--outlined kw-btn--sm',
      text: 'Copy Link',
      attrs: { type: 'button' },
    });
    const fullBtn = el('button', {
      className: 'kw-btn kw-btn--outlined kw-btn--sm',
      text: 'Fullscreen QR',
      attrs: { type: 'button' },
    });
    copyBtn.addEventListener('click', () => {
      void this.copyLink();
    });
    fullBtn.addEventListener('click', () => openModalDialog(dialog));
    this.qrSlot.className = 'kw-share-qr-box';
    this.append(
      el('div', {
        children: [
          el('p', {
            className: 'kw-body2 kw-mono kw-gutter-bottom',
            text: this.shareUrl,
            attrs: { 'data-testid': 'share-url' },
          }),
          this.qrSlot,
          el('div', { className: 'kw-row kw-share-qr-actions', children: [copyBtn, fullBtn] }),
          this.copySlot,
          dialog,
        ],
      }),
    );
    void this.generateQr();
  }

  private buildFullscreenDialog(): HTMLDialogElement {
    const closeBtn = el('button', {
      className: 'kw-btn kw-btn--icon',
      attrs: { type: 'button', 'aria-label': 'Close' },
      children: [createIcon('Close', 'kw-icon--sm')],
    });
    this.fullscreenImg = el('img', {
      className: 'kw-qr-img kw-qr-img--fullscreen',
      attrs: { alt: 'Fullscreen share QR code', 'data-testid': 'fullscreen-share-qr' },
    });
    const dialog = el('dialog', {
      className: 'kw-dialog',
      children: [
        el('div', { className: 'kw-dialog-title', children: ['Public Order Link', closeBtn] }),
        el('div', {
          className: 'kw-dialog-content kw-text-center kw-stack',
          children: [
            this.fullscreenImg,
            el('p', { className: 'kw-body2 kw-mono', text: this.shareUrl }),
            el('p', { className: 'kw-body2', text: 'Hold this up for the buyer to scan.' }),
          ],
        }),
      ],
    });
    closeBtn.addEventListener('click', () => closeModalDialog(dialog));
    return dialog;
  }

  private async generateQr(): Promise<void> {
    try {
      const dataUrl = await QRCode.toDataURL(this.shareUrl, { width: 400, margin: 2 });
      clearEl(this.qrSlot);
      this.qrSlot.appendChild(
        el('img', {
          className: 'kw-qr-img',
          attrs: { src: dataUrl, alt: 'Share QR code', 'data-testid': 'share-qr' },
        }),
      );
      if (this.fullscreenImg) this.fullscreenImg.src = dataUrl;
    } catch {
      clearEl(this.qrSlot);
    }
  }

  private async copyLink(): Promise<void> {
    clearEl(this.copySlot);
    try {
      await navigator.clipboard.writeText(this.shareUrl);
      this.copySlot.appendChild(
        el('p', {
          className: 'kw-body2 kw-text-success',
          text: 'Link copied to clipboard.',
          attrs: { 'data-testid': 'copy-copied' },
        }),
      );
    } catch {
      this.copySlot.appendChild(
        el('p', {
          className: 'kw-body2 kw-text-error',
          text: 'Could not copy the link. Copy it manually above.',
          attrs: { 'data-testid': 'copy-failed' },
        }),
      );
    }
  }
}

async function fetchProfilesList(url: string): Promise<ProfileIdItem[]> {
  const res = await authenticatedFetch(url);
  if (!res.ok) throw new Error(`Failed to load profiles (${res.status})`);
  const data = (await res.json()) as { profiles?: ProfileIdItem[] } | ProfileIdItem[];
  return Array.isArray(data) ? data : (data.profiles ?? []);
}

export class KwAccountPurgeStepper extends HTMLElement {
  private mode = 'self';
  private accountId = '';
  private email = '';
  private statusSlot: HTMLDivElement = el('div');
  private siblingTrigger: HTMLButtonElement | null = null;
  private onSiblingClick: (() => void) | null = null;
  private portalDialog: HTMLDialogElement | null = null;
  private inFlight = false;

  connectedCallback(): void {
    this.mode = this.getAttribute('data-mode') ?? 'self';
    this.accountId = this.getAttribute('data-account-id') ?? '';
    this.email = this.getAttribute('data-email') ?? '';
    this.detachSiblingTrigger();
    clearEl(this);
    if (this.mode === 'admin') {
      this.renderAdminTrigger();
      return;
    }
    this.renderSelfTrigger();
  }

  disconnectedCallback(): void {
    this.detachSiblingTrigger();
  }

  private detachSiblingTrigger(): void {
    if (this.siblingTrigger && this.onSiblingClick) {
      this.siblingTrigger.removeEventListener('click', this.onSiblingClick);
    }
    this.siblingTrigger = null;
    this.onSiblingClick = null;
    if (this.portalDialog) {
      closeModalDialog(this.portalDialog);
      this.portalDialog.remove();
      this.portalDialog = null;
    }
  }

  private renderAdminTrigger(): void {
    const dialog = this.buildAdminDialog();
    const sibling = this.parentElement?.querySelector<HTMLButtonElement>('button[aria-label^="Delete user "]') ?? null;
    if (sibling) {
      this.siblingTrigger = sibling;
      this.onSiblingClick = () => openModalDialog(dialog);
      sibling.addEventListener('click', this.onSiblingClick);
      this.portalDialog = dialog;
      document.body.appendChild(dialog);
      this.append(this.statusSlot);
      return;
    }
    const openBtn = el('button', {
      className: 'kw-btn kw-btn--secondary',
      text: 'Delete User',
      attrs: { type: 'button' },
    });
    openBtn.addEventListener('click', () => openModalDialog(dialog));
    this.append(openBtn, this.statusSlot, dialog);
  }

  private buildAdminDialog(): HTMLDialogElement {
    const titleId = `kw-admin-purge-title-${this.accountId.replace(/[^A-Za-z0-9_-]/g, '-')}`;
    const cancelBtn = el('button', { className: 'kw-btn kw-btn--text', text: 'Cancel', attrs: { type: 'button' } });
    const confirmBtn = el('button', {
      className: 'kw-btn kw-btn--text',
      text: 'Delete User',
      attrs: { type: 'button' },
    });
    const list = el('ul', {
      className: 'kw-delete-list',
      children: ['Sales/orders', 'Campaigns', 'Shares', 'Profiles (Scouts)', 'User account'].map((label) =>
        el('li', { text: label }),
      ),
    });
    const dialog = el('dialog', {
      className: 'kw-dialog',
      attrs: { role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': titleId },
      children: [
        el('h2', { className: 'kw-dialog-title kw-h6', text: 'Delete User', attrs: { id: titleId } }),
        el('div', {
          className: 'kw-dialog-content',
          children: [
            el('div', {
              className: 'kw-body1 kw-text-muted',
              children: [
                'Are you sure you want to permanently delete the user ',
                el('strong', { text: this.email || this.accountId }),
                '?',
                el('br'),
                el('br'),
                'This will delete all their data including:',
                list,
                'Their custom catalogs are preserved and will not be deleted.',
                el('br'),
                'This action cannot be undone.',
              ],
            }),
          ],
        }),
        el('div', { className: 'kw-dialog-actions', children: [cancelBtn, confirmBtn] }),
      ],
    });
    cancelBtn.addEventListener('click', () => closeModalDialog(dialog));
    confirmBtn.addEventListener('click', () => {
      void this.runAdminPurge(dialog);
    });
    return dialog;
  }

  private syncConfirmInputBusy(dialog: HTMLDialogElement, busy: boolean): void {
    const confirmInput = dialog.querySelector<HTMLInputElement>('input[type="text"]');
    if (!confirmInput) return;
    confirmInput.disabled = busy;
    if (busy) return;
    const deleteBtn = dialog.querySelector<HTMLButtonElement>('.kw-dialog-actions button:last-child');
    if (deleteBtn) deleteBtn.disabled = confirmInput.value.trim() !== 'DELETE';
  }

  private setDialogBusy(dialog: HTMLDialogElement, busy: boolean): void {
    this.inFlight = busy;
    for (const btn of dialog.querySelectorAll<HTMLButtonElement>('.kw-dialog-actions button')) {
      btn.disabled = busy;
    }
    this.syncConfirmInputBusy(dialog, busy);
  }

  private async runAdminPurge(dialog: HTMLDialogElement): Promise<void> {
    if (this.inFlight) return;
    this.setDialogBusy(dialog, true);
    const encoded = encodeURIComponent(this.accountId);
    const base = `/api/v1/admin/users/${encoded}`;
    try {
      const profiles = await fetchProfilesList(`${base}/profiles`);
      const profileIds = profiles.map((p) => p.profileId);
      await this.postStep(`${base}/delete-orders`);
      await this.postStep(`${base}/delete-campaigns`);
      await this.postStep(`${base}/delete-shares`);
      await this.postStep(`${base}/delete-profiles`);
      const purgeRes = await authenticatedFetch(`${base}/purge`, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ profileIds }),
      });
      if (!purgeRes.ok) throw new Error(`Purge failed (${purgeRes.status})`);
      closeModalDialog(dialog);
      setStatus(this.statusSlot, 'success', 'User account deleted. Catalogs were preserved.');
      this.dispatchEvent(new CustomEvent('kw:admin-users-refresh', { bubbles: true }));
    } catch (err: unknown) {
      closeModalDialog(dialog);
      setStatus(this.statusSlot, 'error', err instanceof Error ? err.message : 'Purge failed');
    } finally {
      this.setDialogBusy(dialog, false);
    }
  }

  private async postStep(url: string): Promise<void> {
    const res = await authenticatedFetch(url, { method: 'POST' });
    if (!res.ok) throw new Error(`Delete step failed at ${url} (${res.status})`);
  }

  private async deleteStep(url: string): Promise<void> {
    const res = await authenticatedFetch(url, { method: 'DELETE' });
    if (!res.ok) throw new Error(`Delete step failed at ${url} (${res.status})`);
  }

  private renderSelfTrigger(): void {
    const dialog = this.buildSelfDialog();
    const openBtn = el('button', {
      className: 'kw-btn kw-btn--outlined-danger kw-btn--lg',
      attrs: { type: 'button' },
      children: [createIcon('Delete', 'kw-icon--sm'), 'Delete My Account'],
    });
    openBtn.addEventListener('click', () => {
      openModalDialog(dialog);
      void this.loadSelfProfiles(dialog);
    });
    this.append(openBtn, this.statusSlot, dialog);
  }

  private buildSelfDialog(): HTMLDialogElement {
    const profileList = el('ul', { className: 'kw-list kw-body2', attrs: { 'data-role': 'profile-preview' } });
    const confirmInput = el('input', {
      className: 'kw-input',
      attrs: { type: 'text', placeholder: 'Type DELETE to confirm' },
    });
    const cancelBtn = el('button', { className: 'kw-btn kw-btn--outlined', text: 'Cancel', attrs: { type: 'button' } });
    const deleteBtn = el('button', {
      className: 'kw-btn kw-btn--secondary',
      text: 'Delete Account',
      attrs: { type: 'button', disabled: true },
    });
    confirmInput.addEventListener('input', () => {
      deleteBtn.disabled = confirmInput.value.trim() !== 'DELETE';
    });
    const dialog = el('dialog', {
      className: 'kw-dialog',
      children: [
        el('div', { className: 'kw-dialog-title', text: 'Confirm Account Deletion' }),
        el('div', {
          className: 'kw-dialog-content kw-stack',
          children: [
            el('p', {
              className: 'kw-body2',
              text: 'The following profiles and all associated orders, campaigns, and shares will be permanently removed:',
            }),
            profileList,
            el('div', { className: 'kw-input-box', children: [confirmInput] }),
          ],
        }),
        el('div', { className: 'kw-dialog-actions', children: [cancelBtn, deleteBtn] }),
      ],
    });
    cancelBtn.addEventListener('click', () => closeModalDialog(dialog));
    deleteBtn.addEventListener('click', () => {
      void this.runSelfDelete(dialog);
    });
    dialog.addEventListener('close', () => {
      confirmInput.value = '';
      deleteBtn.disabled = true;
    });
    return dialog;
  }

  private async loadSelfProfiles(dialog: HTMLDialogElement): Promise<void> {
    const list = dialog.querySelector('[data-role="profile-preview"]');
    if (!list) return;
    clearEl(list);
    try {
      renderProfileListItems(list, await fetchProfilesList('/api/v1/profiles'));
    } catch {
      list.appendChild(el('li', { text: 'Unable to preview profiles.' }));
    }
  }

  private async runSelfDelete(dialog: HTMLDialogElement): Promise<void> {
    if (this.inFlight) return;
    this.setDialogBusy(dialog, true);
    try {
      await this.deleteStep('/api/v1/account/delete');
      closeModalDialog(dialog);
      setStatus(this.statusSlot, 'success', 'Account Deleted');
      await handleSignOutAndRedirect();
    } catch (err: unknown) {
      closeModalDialog(dialog);
      setStatus(this.statusSlot, 'error', err instanceof Error ? err.message : 'Account deletion failed');
    } finally {
      this.setDialogBusy(dialog, false);
    }
  }
}

export class KwJoinQr extends HTMLElement {
  private renderToken = 0;

  connectedCallback(): void {
    this.renderToken += 1;
    clearEl(this);
    const joinPath = this.getAttribute('data-join-path') ?? '';
    if (!isRootRelativePath(joinPath)) {
      this.renderFallback('Join invite link is not available.');
      return;
    }
    const alt = this.getAttribute('data-alt') || 'Join invite QR code';
    void this.generateJoinQr(`${window.location.origin}${joinPath}`, alt, this.renderToken);
  }

  disconnectedCallback(): void {
    this.renderToken += 1;
  }

  private renderFallback(message: string): void {
    this.appendChild(
      el('p', {
        className: 'kw-body2 kw-text-error',
        text: message,
        attrs: { 'data-testid': 'join-qr-error' },
      }),
    );
  }

  private async generateJoinQr(fullUrl: string, alt: string, token: number): Promise<void> {
    try {
      const dataUrl = await QRCode.toDataURL(fullUrl, { width: 220, margin: 2 });
      if (token !== this.renderToken) return;
      clearEl(this);
      this.appendChild(
        el('img', {
          className: 'kw-qr-img kw-join-qr__img',
          attrs: { src: dataUrl, alt, width: '220', height: '220' },
        }),
      );
    } catch {
      if (token !== this.renderToken) return;
      clearEl(this);
      this.renderFallback('Unable to generate the invite QR code. Use the invite link instead.');
    }
  }
}

const MEDIA_ADMIN_ISLAND_TAGS: ReadonlyArray<readonly [string, CustomElementConstructor]> = [
  ['kw-qr-uploader', KwQrUploader],
  ['kw-qr-payment', KwQrPayment],
  ['kw-share-qr', KwShareQr],
  ['kw-account-purge-stepper', KwAccountPurgeStepper],
  ['kw-join-qr', KwJoinQr],
];

export function registerMediaAdminIslands(): void {
  for (const [tag, ctor] of MEDIA_ADMIN_ISLAND_TAGS) {
    if (!customElements.get(tag)) customElements.define(tag, ctor);
  }
}
