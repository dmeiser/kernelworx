import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as buildInfo from '../lib/buildInfo';
import { mountDevFooter } from './devFooter';

describe('shell/devFooter', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('returns null outside development environments', () => {
    vi.spyOn(buildInfo, 'isDevelopment').mockReturnValue(false);
    expect(mountDevFooter()).toBeNull();
    expect(document.querySelector('footer')).toBeNull();
  });

  it('mounts once in development environments with build tooltip', () => {
    vi.spyOn(buildInfo, 'isDevelopment').mockReturnValue(true);
    const first = mountDevFooter();
    const second = mountDevFooter();
    expect(first).not.toBeNull();
    expect(first).toBe(second);
    expect(first?.textContent).toContain('DEV |');
    expect(first?.querySelector('span')?.getAttribute('title')).toContain('Version:');
  });
});
