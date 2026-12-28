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
  return host.endsWith(AWS_DOMAIN_SUFFIX) && host.length > AWS_DOMAIN_SUFFIX.length;
}

export function isLoopbackHostname(hostname: string): boolean {
  return LOOPBACK_HOSTNAMES.has(hostname.toLowerCase());
}

export function isSafePresignedUploadUrl(rawUrl: unknown): boolean {
  const url = parseCredentialFreeUrl(rawUrl);
  if (!url) return false;
  if (url.protocol === 'https:') return isAwsSubdomain(url.hostname);
  return url.protocol === 'http:' && isLoopbackHostname(url.hostname);
}

export function isSafeQrImageUrl(rawUrl: unknown): boolean {
  const url = parseCredentialFreeUrl(rawUrl);
  if (!url) return false;
  if (url.protocol === 'https:') return url.hostname.length > 0;
  return url.protocol === 'http:' && isLoopbackHostname(url.hostname);
}

export function resolveSameOriginPathname(rawPath: unknown): string | null {
  if (!isCleanNonBlankString(rawPath)) return null;
  try {
    const url = new URL(rawPath, window.location.origin);
    return url.origin === window.location.origin ? url.pathname : null;
  } catch {
    return null;
  }
}
