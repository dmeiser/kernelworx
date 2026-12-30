const LOOPBACK_HOSTNAMES = new Set(['localhost', '127.0.0.1', '[::1]', '::1']);
const AWS_DOMAIN_SUFFIX = '.amazonaws.com';

export function hasAsciiControlChar(value: string): boolean {
  for (let i = 0; i < value.length; i += 1) {
    const code = value.charCodeAt(i);
    if (code <= 0x1f || code === 0x7f) return true;
  }
  return false;
}

export function isRootRelativePath(value: string): boolean {
  return value.startsWith('/') && !value.startsWith('//') && !value.includes('\\') && !hasAsciiControlChar(value);
}

export function hasUrlCredentials(url: URL): boolean {
  return Boolean(url.username || url.password);
}

function isCleanNonBlankString(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0 && !hasAsciiControlChar(value);
}

function parseCredentialFreeUrl(rawUrl: unknown): URL | null {
  if (!isCleanNonBlankString(rawUrl)) return null;
  try {
    const url = new URL(rawUrl);
    return hasUrlCredentials(url) ? null : url;
  } catch {
    return null;
  }
}

function isAwsSubdomain(hostname: string): boolean {
  const host = hostname.toLowerCase();
  if (!host.endsWith(AWS_DOMAIN_SUFFIX)) return false;
  const prefix = host.slice(0, -AWS_DOMAIN_SUFFIX.length);
  return prefix.split('.').every((label) => label.length > 0);
}

export function isLoopbackHostname(hostname: string): boolean {
  return LOOPBACK_HOSTNAMES.has(hostname.toLowerCase());
}

function isLoopbackPageOrigin(): boolean {
  return typeof window !== 'undefined' && isLoopbackHostname(window.location.hostname);
}

function isAllowedHttpLoopbackUrl(url: URL): boolean {
  return url.protocol === 'http:' && isLoopbackPageOrigin() && isLoopbackHostname(url.hostname);
}

export function isSafePresignedUploadUrl(rawUrl: unknown): boolean {
  const url = parseCredentialFreeUrl(rawUrl);
  if (!url) return false;
  if (url.protocol === 'https:') return isAwsSubdomain(url.hostname);
  return isAllowedHttpLoopbackUrl(url);
}

export function isSafeQrImageUrl(rawUrl: unknown): boolean {
  const url = parseCredentialFreeUrl(rawUrl);
  if (!url) return false;
  if (url.protocol === 'https:') return isAwsSubdomain(url.hostname);
  return isAllowedHttpLoopbackUrl(url);
}

function tryParseUrl(rawPath: string, base?: string): URL | null {
  try {
    return base ? new URL(rawPath, base) : new URL(rawPath);
  } catch {
    return null;
  }
}

function parseSameOriginCandidate(rawPath: string): URL | null {
  if (rawPath.startsWith('/')) {
    return isRootRelativePath(rawPath) ? tryParseUrl(rawPath, window.location.origin) : null;
  }
  return rawPath.includes('\\') ? null : tryParseUrl(rawPath);
}

function isSameOriginCredentialFree(url: URL): boolean {
  return url.origin === window.location.origin && !hasUrlCredentials(url);
}

export function resolveSameOriginPathname(rawPath: unknown): string | null {
  if (!isCleanNonBlankString(rawPath)) return null;
  const url = parseSameOriginCandidate(rawPath);
  if (!url || !isSameOriginCredentialFree(url)) return null;
  return url.pathname;
}
