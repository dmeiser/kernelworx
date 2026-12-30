import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  hasAsciiControlChar,
  hasUrlCredentials,
  isLoopbackHostname,
  isRootRelativePath,
  isSafePresignedUploadUrl,
  isSafeQrImageUrl,
  resolveSameOriginPathname,
} from './urlSafety';

describe('urlSafety', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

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

  describe('isLoopbackHostname', () => {
    it('matches loopback hosts case-insensitively', () => {
      for (const host of ['localhost', 'LOCALHOST', '127.0.0.1', '[::1]', '::1']) {
        expect(isLoopbackHostname(host)).toBe(true);
      }
      for (const host of ['example.com', '127.0.0.2', '']) {
        expect(isLoopbackHostname(host)).toBe(false);
      }
    });
  });

  describe('isSafePresignedUploadUrl', () => {
    it('allows https AWS subdomains and http loopback URLs', () => {
      for (const url of [
        'https://bucket.s3.us-east-1.amazonaws.com/key',
        'https://s3.amazonaws.com/bucket',
        'http://localhost:4566/bucket',
        'http://127.0.0.1:4566/bucket',
        'http://[::1]:4566/bucket',
      ]) {
        expect(isSafePresignedUploadUrl(url)).toBe(true);
      }
    });

    it('rejects bare amazonaws.com, non-AWS hosts, credentials, control chars, and invalid values', () => {
      for (const url of [
        'https://amazonaws.com/bucket',
        'https://.amazonaws.com/bucket',
        'https://..amazonaws.com/bucket',
        'https://.s3.amazonaws.com/bucket',
        'https://a..b.amazonaws.com/bucket',
        'https://a..amazonaws.com/bucket',
        'https://evilamazonaws.com/bucket',
        'https://bucket.amazonaws.com.evil.test/bucket',
        'https://s3.example.com/bucket',
        'http://bucket.s3.us-east-1.amazonaws.com/key',
        'https://user:pass@bucket.s3.amazonaws.com/key',
        'https://bucket.s3.amazonaws.com/a\nb',
        'javascript:alert(1)',
        'data:text/plain,hi',
        'not a url',
        '',
        '   ',
        null,
        42,
      ]) {
        expect(isSafePresignedUploadUrl(url)).toBe(false);
      }
    });

    it('rejects http loopback URLs when page origin is not loopback', () => {
      vi.stubGlobal('location', { ...window.location, hostname: 'app.kernelworx.app' });
      expect(isSafePresignedUploadUrl('http://localhost:4566/bucket')).toBe(false);
      expect(isSafePresignedUploadUrl('http://127.0.0.1:4566/bucket')).toBe(false);
      expect(isSafePresignedUploadUrl('https://bucket.s3.us-east-1.amazonaws.com/key')).toBe(true);
    });
  });

  describe('isSafeQrImageUrl', () => {
    it('allows https AWS subdomains and http loopback URLs on loopback pages', () => {
      for (const url of [
        'https://s3.amazonaws.com/qr.png',
        'https://bucket.s3.us-east-1.amazonaws.com/qr.png',
        'https://BUCKET.S3.US-EAST-1.AMAZONAWS.COM/QR.PNG',
        'http://localhost:4566/bucket/qr.png',
        'http://127.0.0.1:4566/qr.png',
        'http://[::1]:4566/qr.png',
      ]) {
        expect(isSafeQrImageUrl(url)).toBe(true);
      }
    });

    it('rejects non-AWS https hosts, bare amazonaws.com, http AWS, credentials, schemes, and invalid values', () => {
      for (const url of [
        'https://cdn.example.com/qr.png',
        'https://amazonaws.com/qr.png',
        'https://.amazonaws.com/qr.png',
        'https://a..b.amazonaws.com/qr.png',
        'https://evilamazonaws.com/qr.png',
        'https://bucket.amazonaws.com.evil.test/qr.png',
        'http://bucket.s3.us-east-1.amazonaws.com/qr.png',
        'http://evil.example/qr.png',
        'https://user:pass@bucket.s3.amazonaws.com/qr.png',
        'javascript:alert(1)',
        'data:image/png;base64,AAA',
        'blob:https://example.com/1',
        'https://bucket.s3.amazonaws.com/a\x00b',
        '',
        '   ',
        undefined,
        'not-a-url',
      ]) {
        expect(isSafeQrImageUrl(url)).toBe(false);
      }
    });

    it('rejects http loopback URLs when page origin is not loopback', () => {
      vi.stubGlobal('location', { ...window.location, hostname: 'app.kernelworx.app' });
      expect(isSafeQrImageUrl('http://localhost:4566/bucket/qr.png')).toBe(false);
      expect(isSafeQrImageUrl('https://bucket.s3.amazonaws.com/qr.png')).toBe(true);
    });
  });

  describe('resolveSameOriginPathname', () => {
    it('resolves same-origin relative and absolute paths', () => {
      expect(resolveSameOriginPathname('/api/ui/profiles/invites/redeem?x=1')).toBe('/api/ui/profiles/invites/redeem');
      expect(resolveSameOriginPathname('/api/ui/units/../../home')).toBe('/api/home');
      expect(resolveSameOriginPathname(`${window.location.origin}/api/ui/units/1?a=1`)).toBe('/api/ui/units/1');
    });

    it('rejects cross-origin, protocol-relative, backslash, credential, relative, malformed, control-char, blank, and non-string values', () => {
      for (const value of [
        'https://evil.example/api/ui/units/1',
        '//evil.example/api/ui/units/1',
        '/\\evil.example/api',
        '/api/ui/a\\b',
        `${window.location.origin}/api/ui/a\\b`,
        'api/ui/units/1',
        `${window.location.protocol}//user:pass@${window.location.host}/api/ui/units/1`,
        `${window.location.protocol}//user@${window.location.host}/api/ui/units/1`,
        'http://[bad',
        '/api/ui/a\nb',
        '',
        '   ',
        null,
        123,
      ]) {
        expect(resolveSameOriginPathname(value)).toBeNull();
      }
    });
  });
});
