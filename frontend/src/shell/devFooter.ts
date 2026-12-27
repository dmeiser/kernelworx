import { getDetailedBuildInfo, getShortBuildTime, getVersionString, isDevelopment } from '../lib/buildInfo';
import { el } from './dom';

const DEV_FOOTER_ID = 'kw-dev-footer';

export function mountDevFooter(): HTMLElement | null {
  if (!isDevelopment()) {
    return null;
  }
  const existing = document.getElementById(DEV_FOOTER_ID);
  if (existing) {
    return existing;
  }
  const text = el('span', {
    className: 'kw-dev-footer-text',
    children: ['🔧 DEV | ', getVersionString(), ' | Built: ', getShortBuildTime()],
    attrs: { title: getDetailedBuildInfo() },
  });
  const footer = el('footer', {
    className: 'kw-dev-footer',
    attrs: { id: DEV_FOOTER_ID },
    children: [text],
  });
  document.body.appendChild(footer);
  return footer;
}

export function unmountDevFooter(): void {
  document.getElementById(DEV_FOOTER_ID)?.remove();
}
