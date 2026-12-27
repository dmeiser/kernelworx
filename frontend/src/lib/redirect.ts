/**
 * Redirect validation utilities
 */

const SENTINEL_ORIGIN = 'https://kernelworx.invalid';

function hasControlChar(value: string): boolean {
  for (let i = 0; i < value.length; i += 1) {
    const code = value.charCodeAt(i);
    if (code <= 0x1f || code === 0x7f) return true;
  }
  return false;
}

function hasSameSentinelOrigin(path: string): boolean {
  try {
    return new URL(path, SENTINEL_ORIGIN).origin === SENTINEL_ORIGIN;
  } catch {
    return false;
  }
}

function isRelativePathSyntax(path: string): boolean {
  return path.startsWith('/') && !path.startsWith('//') && !path.includes('\\');
}

/**
 * Validates that a redirect target is a same-origin relative path.
 * Only accepts strings that start with a single '/', contain no backslashes or
 * control characters, and resolve to the same sentinel origin.
 */
export function isSafeRedirect(path: string): boolean {
  if (typeof path !== 'string' || !hasSameSentinelOrigin(path)) return false;
  if (!isRelativePathSyntax(path)) return false;
  return !hasControlChar(path);
}

/**
 * Returns a safe redirect path, or the fallback if the input is not valid.
 */
export function getSafeRedirect(path: string | null | undefined, fallback: string): string {
  if (path && isSafeRedirect(path)) {
    return path;
  }
  return fallback;
}

/**
 * Sanitizes a redirect path against same-origin relative path rules.
 */
export function sanitizeRedirect(path: string | null | undefined, fallback = '/home'): string {
  return getSafeRedirect(path, fallback);
}

function formatQuery(search: unknown): string {
  if (typeof search !== 'string' || search.length === 0) return '';
  return search.startsWith('?') ? search : `?${search}`;
}

function resolvePathFromObject(fromValue: unknown): string | undefined {
  if (!fromValue || typeof fromValue !== 'object') return undefined;
  const { pathname, search } = fromValue as { pathname?: unknown; search?: unknown };
  if (typeof pathname !== 'string') return undefined;
  if (pathname.includes('?')) return pathname;
  return `${pathname}${formatQuery(search)}`;
}

/**
 * Resolves a redirect path from router location state, preserving query parameters.
 */
export function resolveRedirectFromState(state: unknown): string | undefined {
  if (!state || typeof state !== 'object') return undefined;
  const fromValue = (state as { from?: unknown }).from;
  if (typeof fromValue === 'string') return fromValue;
  return resolvePathFromObject(fromValue);
}
