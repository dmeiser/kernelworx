import { getMuiIcon, type MuiIconName } from '../lib/muiIcons';

export type ElementProps = {
  className?: string;
  text?: string;
  attrs?: Record<string, string | boolean | undefined>;
  children?: (Node | string | null | undefined)[];
};

function applySingleAttr(node: HTMLElement, key: string, value: string | boolean | undefined): void {
  if (value === undefined || value === false) return;
  node.setAttribute(key, value === true ? '' : value);
}

function applyAttrs(node: HTMLElement, attrs?: Record<string, string | boolean | undefined>): void {
  if (!attrs) return;
  for (const [key, value] of Object.entries(attrs)) {
    applySingleAttr(node, key, value);
  }
}

function appendChildItem(node: HTMLElement, child: Node | string | null | undefined): void {
  if (child == null) return;
  node.append(typeof child === 'string' ? document.createTextNode(child) : child);
}

function appendChildren(node: HTMLElement, children?: (Node | string | null | undefined)[]): void {
  if (!children) return;
  for (const child of children) {
    appendChildItem(node, child);
  }
}

export function el<K extends keyof HTMLElementTagNameMap>(tag: K, props: ElementProps = {}): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (props.className) node.className = props.className;
  if (props.text !== undefined) node.textContent = props.text;
  applyAttrs(node, props.attrs);
  appendChildren(node, props.children);
  return node;
}

export function clearEl(node: Element): void {
  while (node.firstChild) {
    node.removeChild(node.firstChild);
  }
}

export function createIcon(name: MuiIconName, sizeClass?: string): SVGSVGElement {
  const icon = getMuiIcon(name);
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', icon.viewBox);
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  svg.setAttribute('class', sizeClass ? `kw-icon ${sizeClass}` : 'kw-icon');
  // Static SVG path data strictly from the trusted MUI_ICONS constant map.
  svg.innerHTML = icon.body;
  return svg;
}

export type WordmarkMode = 'button' | 'anchor' | 'heading';

export function createWordmark(href = '/', mode: WordmarkMode = 'button'): HTMLElement {
  const text = el('span', {
    className: 'kw-wordmark',
    children: [
      el('span', { className: 'kw-wordmark-kernel', text: 'Kernel' }),
      el('span', { className: 'kw-wordmark-worx', text: 'Worx' }),
    ],
  });
  if (mode === 'heading') {
    return el('h5', {
      className: 'kw-wordmark',
      children: [
        el('span', { className: 'kw-wordmark-kernel', text: 'Kernel' }),
        el('span', { className: 'kw-wordmark-worx', text: 'Worx' }),
      ],
    });
  }
  const logo = el('img', {
    className: 'kw-brand-logo',
    attrs: { src: '/kernelworx-logo.svg', alt: 'KernelWorx mark' },
  });
  if (mode === 'anchor') {
    return el('a', {
      className: 'kw-brand-btn',
      attrs: { href, 'data-nav': href },
      children: [logo, text],
    });
  }
  return el('button', {
    className: 'kw-brand-btn',
    attrs: { type: 'button', 'data-nav': href },
    children: [logo, text],
  });
}

function buildSpinnerElement(small: boolean): HTMLSpanElement {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('class', 'kw-spinner__svg');
  svg.setAttribute('viewBox', '22 22 44 44');
  const circle = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
  circle.setAttribute('class', 'kw-spinner__circle');
  circle.setAttribute('cx', '44');
  circle.setAttribute('cy', '44');
  circle.setAttribute('r', '20.2');
  circle.setAttribute('fill', 'none');
  circle.setAttribute('stroke-width', '3.6');
  svg.appendChild(circle);
  return el('span', {
    className: small ? 'kw-spinner kw-spinner--sm' : 'kw-spinner',
    attrs: { role: 'progressbar' },
    children: [svg],
  });
}

export function createSpinner(label = 'Loading', small = false): HTMLDivElement {
  void label;
  const spinner = buildSpinnerElement(small);
  return small
    ? el('div', { children: [spinner] })
    : el('div', { className: 'kw-loading-center', children: [spinner] });
}

export type CalloutSeverity = 'error' | 'success' | 'info' | 'warning';

export const CALLOUT_ICONS: Record<CalloutSeverity, MuiIconName> = {
  error: 'ErrorOutline',
  success: 'SuccessOutlined',
  info: 'InfoOutlined',
  warning: 'ReportProblemOutlined',
};

export function createCallout(severity: CalloutSeverity, message: string | Node[], testId?: string): HTMLDivElement {
  const body = el('div', {
    className: 'kw-callout-body',
    ...(typeof message === 'string' ? { text: message } : { children: message }),
  });
  const iconWrap = el('span', {
    className: 'kw-callout-icon',
    children: [createIcon(CALLOUT_ICONS[severity], 'kw-icon--sm')],
  });
  return el('div', {
    className: `kw-callout kw-callout--${severity}`,
    attrs: { role: 'alert', 'data-testid': testId },
    children: [iconWrap, body],
  });
}

export function setRobotsNoIndex(enabled: boolean): void {
  const existing = document.head.querySelector('meta[name="robots"]');
  if (enabled) {
    if (existing) {
      existing.setAttribute('content', 'noindex, nofollow');
      return;
    }
    const meta = document.createElement('meta');
    meta.name = 'robots';
    meta.content = 'noindex, nofollow';
    document.head.appendChild(meta);
    return;
  }
  if (existing) {
    existing.remove();
  }
}
