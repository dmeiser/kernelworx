export function isSafeRedirect(path: string): boolean {
  if (typeof path !== 'string') return false;
  if (!path.startsWith('/')) return false;
  if (path.startsWith('//')) return false;
  if (path.includes('\\')) return false;
  return true;
}

export function getSafeRedirect(path: string | null | undefined, fallback: string): string {
  if (path && isSafeRedirect(path)) {
    return path;
  }
  return fallback;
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

export function resolveRedirectFromState(state: unknown): string | undefined {
  if (!state || typeof state !== 'object') return undefined;
  const fromValue = (state as { from?: unknown }).from;
  if (typeof fromValue === 'string') return fromValue;
  return resolvePathFromObject(fromValue);
}
