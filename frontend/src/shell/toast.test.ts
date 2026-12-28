import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { clearToasts, ensureToastRegion, installToastListeners, showToast } from './toast';

describe('shell/toast', () => {
  let disposeToast: (() => void) | null = null;

  const mountToast = () => {
    disposeToast?.();
    disposeToast = installToastListeners();
    return disposeToast;
  };

  beforeEach(() => {
    vi.useFakeTimers();
    document.body.innerHTML = '';
  });

  afterEach(() => {
    disposeToast?.();
    disposeToast = null;
    clearToasts();
    vi.useRealTimers();
  });

  it('creates and reuses the toast region', () => {
    const first = ensureToastRegion();
    const second = ensureToastRegion();
    expect(first).toBe(second);
    expect(first.id).toBe('kw-toast-region');
  });

  it('renders an escaped alert toast that closes on click and cancels its timer', () => {
    const toast = showToast('<script>alert(1)</script>', 'error', 5000);
    expect(toast.getAttribute('role')).toBe('alert');
    expect(toast.querySelector('.kw-toast-message')?.textContent).toBe('<script>alert(1)</script>');
    expect(toast.querySelector('script')).toBeNull();
    expect(vi.getTimerCount()).toBe(1);

    const closeBtn = toast.querySelector('button[aria-label="Close"]') as HTMLButtonElement;
    expect(closeBtn.classList.contains('kw-icon-btn--xs')).toBe(true);
    expect(closeBtn.hasAttribute('data-toast-close')).toBe(true);
    closeBtn.click();
    expect(document.body.contains(toast)).toBe(false);
    expect(vi.getTimerCount()).toBe(0);
  });

  it('auto-hides after the timeout', () => {
    const toast = showToast('Saved', 'success', 100);
    expect(document.body.contains(toast)).toBe(true);
    vi.advanceTimersByTime(100);
    expect(document.body.contains(toast)).toBe(false);
    expect(vi.getTimerCount()).toBe(0);
  });

  it('handles delegated close clicks, cancels OOB timers on manual close, and auto-dismisses OOB swapped toasts', () => {
    mountToast();
    const region = document.getElementById('kw-toast-region') as HTMLElement;
    expect(region).not.toBeNull();
    expect(ensureToastRegion()).toBe(region);
    region.innerHTML =
      '<div role="alert" class="kw-toast kw-callout--success"><span class="kw-toast-message">OOB</span><button type="button" class="kw-icon-btn kw-icon-btn--xs" data-toast-close aria-label="Close">x</button></div>';

    (region.querySelector('[data-toast-close]') as HTMLButtonElement).click();
    expect(region.querySelector('.kw-toast')).toBeNull();

    const orphanClose = document.createElement('button');
    orphanClose.setAttribute('data-toast-close', '');
    document.body.appendChild(orphanClose);
    orphanClose.click();
    const unrelated = document.createElement('span');
    document.body.appendChild(unrelated);
    unrelated.click();
    document.dispatchEvent(new MouseEvent('click', { bubbles: true }));

    region.innerHTML =
      '<div role="alert" class="kw-toast kw-callout--info">Auto<button type="button" data-toast-close>x</button></div>';
    document.body.dispatchEvent(new CustomEvent('htmx:oobAfterSwap', { detail: { target: region } }));
    document.body.dispatchEvent(
      new CustomEvent('htmx:oobAfterSwap', { detail: { target: document.createElement('div') } }),
    );
    expect(vi.getTimerCount()).toBe(1);
    (region.querySelector('[data-toast-close]') as HTMLButtonElement).click();
    expect(region.querySelector('.kw-toast')).toBeNull();
    expect(vi.getTimerCount()).toBe(0);

    region.innerHTML = '<div role="alert" class="kw-toast kw-callout--info">Auto</div>';
    document.body.dispatchEvent(new CustomEvent('htmx:oobAfterSwap', { detail: { target: region } }));
    expect(region.querySelector('.kw-toast')).not.toBeNull();
    vi.advanceTimersByTime(6000);
    expect(region.querySelector('.kw-toast')).toBeNull();
  });

  it('clears active toasts and cancels pending timers without removing the body-owned region', () => {
    clearToasts();
    mountToast();
    const region = document.getElementById('kw-toast-region') as HTMLElement;
    showToast('First', 'info', 5000);
    showToast('Second', 'error', 5000);
    expect(region.querySelectorAll('.kw-toast')).toHaveLength(2);
    expect(vi.getTimerCount()).toBe(2);
    clearToasts();
    expect(document.getElementById('kw-toast-region')).toBe(region);
    expect(region.children).toHaveLength(0);
    expect(vi.getTimerCount()).toBe(0);
  });

  it('prunes timers for externally disconnected toasts on showToast and OOB swaps', () => {
    mountToast();
    const region = document.getElementById('kw-toast-region') as HTMLElement;
    const detachedFirst = showToast('Gone 1', 'info', 5000);
    detachedFirst.remove();
    expect(vi.getTimerCount()).toBe(1);

    const detachedSecond = showToast('Gone 2', 'warning', 5000);
    expect(vi.getTimerCount()).toBe(1);
    detachedSecond.remove();

    document.body.dispatchEvent(new CustomEvent('htmx:oobAfterSwap', { detail: { target: region } }));
    expect(vi.getTimerCount()).toBe(0);
  });
});
