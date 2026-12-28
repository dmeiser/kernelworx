import { describe, expect, it } from 'vitest';
import { hasAsciiControlChar, hasUrlCredentials, isRootRelativePath } from './urlSafety';

describe('urlSafety', () => {
  describe('hasAsciiControlChar', () => {
    it('returns false for empty, printable ASCII, and UTF-8 strings', () => {
      expect(hasAsciiControlChar('')).toBe(false);
      expect(hasAsciiControlChar(' ')).toBe(false);
      expect(hasAsciiControlChar('~')).toBe(false);
      expect(hasAsciiControlChar('/units/123?tab=orders#top')).toBe(false);
      expect(hasAsciiControlChar('café-🚀')).toBe(false);
    });

    it('returns true for C0 control characters and DEL', () => {
      expect(hasAsciiControlChar('\x00')).toBe(true);
      expect(hasAsciiControlChar('a\tb')).toBe(true);
      expect(hasAsciiControlChar('a\nb')).toBe(true);
      expect(hasAsciiControlChar('a\rb')).toBe(true);
      expect(hasAsciiControlChar('\x1f')).toBe(true);
      expect(hasAsciiControlChar('a\x7fb')).toBe(true);
    });
  });

  describe('isRootRelativePath', () => {
    it('accepts safe root-relative paths', () => {
      expect(isRootRelativePath('/')).toBe(true);
      expect(isRootRelativePath('/a/b?c=1#d')).toBe(true);
    });

    it('rejects empty, relative, absolute, protocol-relative, backslash, and control-char paths', () => {
      expect(isRootRelativePath('')).toBe(false);
      expect(isRootRelativePath('a/b')).toBe(false);
      expect(isRootRelativePath('https://example.com')).toBe(false);
      expect(isRootRelativePath('//evil.com')).toBe(false);
      expect(isRootRelativePath('/a\\b')).toBe(false);
      expect(isRootRelativePath('/a\nb')).toBe(false);
      expect(isRootRelativePath('/a\x00b')).toBe(false);
      expect(isRootRelativePath('/a\x7fb')).toBe(false);
    });
  });

  describe('hasUrlCredentials', () => {
    it('detects username, password, or both on URL objects', () => {
      expect(hasUrlCredentials(new URL('https://example.com/path'))).toBe(false);
      expect(hasUrlCredentials(new URL('https://user@example.com/path'))).toBe(true);
      expect(hasUrlCredentials(new URL('https://:pass@example.com/path'))).toBe(true);
      expect(hasUrlCredentials(new URL('https://user:pass@example.com/path'))).toBe(true);
    });
  });
});
