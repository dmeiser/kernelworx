import { CALLOUT_ICONS, createIcon, el, type CalloutSeverity } from './dom';

const TOAST_REGION_ID = 'kw-toast-region';
const DEFAULT_TOAST_MS = 6000;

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

export function showToast(
  message: string,
  severity: CalloutSeverity = 'error',
  autoHideMs = DEFAULT_TOAST_MS,
): HTMLDivElement {
  const region = ensureToastRegion();
  const iconWrap = el('span', {
    className: 'kw-callout-icon',
    children: [createIcon(CALLOUT_ICONS[severity], 'kw-icon--sm')],
  });
  const closeBtn = el('button', {
    className: 'kw-icon-btn kw-icon-btn--sm',
    attrs: { type: 'button', 'aria-label': 'Close' },
    children: [createIcon('Close', 'kw-icon--sm')],
  });
  const toast = el('div', {
    className: `kw-toast kw-callout--${severity}`,
    attrs: { role: 'alert' },
    children: [iconWrap, el('span', { className: 'kw-toast-message', text: message }), closeBtn],
  });
  const dismiss = () => {
    toast.remove();
  };
  closeBtn.addEventListener('click', dismiss);
  region.appendChild(toast);
  if (autoHideMs > 0) {
    window.setTimeout(dismiss, autoHideMs);
  }
  return toast;
}
