import { CALLOUT_ICONS, clearEl, createIcon, el, type CalloutSeverity } from './dom';

const TOAST_REGION_ID = 'kw-toast-region';
const DEFAULT_TOAST_MS = 6000;
const toastTimers = new Map<Element, number>();

function cancelToastTimer(toast: Element): void {
  const timer = toastTimers.get(toast);
  if (timer !== undefined) {
    window.clearTimeout(timer);
    toastTimers.delete(toast);
  }
}

function dismissToast(toast: Element): void {
  cancelToastTimer(toast);
  toast.remove();
}

function scheduleToastAutoDismiss(toast: Element, delayMs: number): void {
  cancelToastTimer(toast);
  if (delayMs <= 0) return;
  const timer = window.setTimeout(() => {
    toastTimers.delete(toast);
    toast.remove();
  }, delayMs);
  toastTimers.set(toast, timer);
}

export function ensureToastRegion(): HTMLElement {
  const existing = document.getElementById(TOAST_REGION_ID);
  if (existing) return existing;
  const region = el('div', {
    className: 'kw-toast-region',
    attrs: { id: TOAST_REGION_ID, 'aria-live': 'polite' },
  });
  document.body.appendChild(region);
  return region;
}

export function clearToasts(): void {
  for (const timer of toastTimers.values()) {
    window.clearTimeout(timer);
  }
  toastTimers.clear();
  const region = document.getElementById(TOAST_REGION_ID);
  if (region) clearEl(region);
}

function pruneDisconnectedToastTimers(): void {
  for (const [toast, timer] of toastTimers.entries()) {
    if (!toast.isConnected) {
      window.clearTimeout(timer);
      toastTimers.delete(toast);
    }
  }
}

export function showToast(
  message: string,
  severity: CalloutSeverity = 'error',
  autoHideMs = DEFAULT_TOAST_MS,
): HTMLDivElement {
  pruneDisconnectedToastTimers();
  const region = ensureToastRegion();
  const iconWrap = el('span', {
    className: 'kw-callout-icon',
    children: [createIcon(CALLOUT_ICONS[severity], 'kw-icon--sm')],
  });
  const closeBtn = el('button', {
    className: 'kw-icon-btn kw-icon-btn--xs',
    attrs: { type: 'button', 'aria-label': 'Close', 'data-toast-close': '' },
    children: [createIcon('Close', 'kw-icon--sm')],
  });
  const toast = el('div', {
    className: `kw-toast kw-callout--${severity}`,
    attrs: { role: 'alert' },
    children: [iconWrap, el('span', { className: 'kw-toast-message', text: message }), closeBtn],
  });
  closeBtn.addEventListener('click', () => dismissToast(toast));
  region.appendChild(toast);
  scheduleToastAutoDismiss(toast, autoHideMs);
  return toast;
}

function handleToastCloseClick(evt: MouseEvent): void {
  const target = evt.target instanceof Element ? evt.target : null;
  const closeBtn = target?.closest('[data-toast-close]');
  if (!closeBtn) return;
  const toast = closeBtn.closest('.kw-toast');
  if (toast) dismissToast(toast);
}

function scheduleOobToastAutoDismiss(region: Element): void {
  pruneDisconnectedToastTimers();
  for (const toast of region.querySelectorAll('.kw-toast')) {
    scheduleToastAutoDismiss(toast, DEFAULT_TOAST_MS);
  }
}

function handleOobToastSwap(evt: Event): void {
  const detail = (evt as CustomEvent<{ target?: Element | null }>).detail;
  const target = detail?.target;
  if (target?.id === TOAST_REGION_ID) {
    scheduleOobToastAutoDismiss(target);
  }
}

export function installToastListeners(): () => void {
  ensureToastRegion();
  document.addEventListener('click', handleToastCloseClick);
  document.body.addEventListener('htmx:oobAfterSwap', handleOobToastSwap);
  return () => {
    document.removeEventListener('click', handleToastCloseClick);
    document.body.removeEventListener('htmx:oobAfterSwap', handleOobToastSwap);
  };
}
