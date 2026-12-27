import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as buildInfo from '../lib/buildInfo';
import { mountDevFooter, unmountDevFooter } from './devFooter';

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
    const first = mountDevFooter() as HTMLElement;
    const second = mountDevFooter();
    expect(first).not.toBeNull();
    expect(first).toBe(second);
    expect(first.textContent).toContain('DEV |');
    const textEl = first.querySelector('span') as HTMLSpanElement;
    expect(textEl.getAttribute('title')).toContain('Version:');
    expect(textEl.childNodes.length).toBe(4);
    expect(textEl.childNodes[0].nodeType).toBe(Node.TEXT_NODE);
    expect(textEl.childNodes[0].textContent).toBe('🔧 DEV | ');
    expect(textEl.childNodes[2].textContent).toBe(' | Built: ');
  });

  it('unmounts the dev footer when present and ignores missing footer', () => {
    vi.spyOn(buildInfo, 'isDevelopment').mockReturnValue(true);
    mountDevFooter();
    expect(document.getElementById('kw-dev-footer')).not.toBeNull();
    unmountDevFooter();
    expect(document.getElementById('kw-dev-footer')).toBeNull();
    expect(() => unmountDevFooter()).not.toThrow();
  });
});
