import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ensureToastRegion, showToast } from './toast';

describe('shell/toast', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    document.body.innerHTML = '';
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('creates and reuses the toast region', () => {
    const first = ensureToastRegion();
    const second = ensureToastRegion();
    expect(first).toBe(second);
    expect(first.id).toBe('kw-toast-region');
  });

  it('renders an escaped alert toast that closes on click', () => {
    const toast = showToast('<script>alert(1)</script>', 'error', 0);
    expect(toast.getAttribute('role')).toBe('alert');
    expect(toast.querySelector('.kw-toast-message')?.textContent).toBe('<script>alert(1)</script>');
    expect(toast.querySelector('script')).toBeNull();

    const closeBtn = toast.querySelector('button[aria-label="Close"]') as HTMLButtonElement;
    expect(closeBtn.classList.contains('kw-icon-btn--xs')).toBe(true);
    closeBtn.click();
    expect(document.body.contains(toast)).toBe(false);
  });

  it('auto-hides after the timeout', () => {
    const toast = showToast('Saved', 'success', 100);
    expect(document.body.contains(toast)).toBe(true);
    vi.advanceTimersByTime(100);
    expect(document.body.contains(toast)).toBe(false);
  });
});
