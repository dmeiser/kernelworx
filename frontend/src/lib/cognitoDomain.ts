function getRedirectHost(): string {
  const redirectSignIn = import.meta.env.VITE_OAUTH_REDIRECT_SIGNIN;
  if (!redirectSignIn) {
    return '';
  }
  try {
    return new URL(redirectSignIn).host;
  } catch {
    return redirectSignIn;
  }
}

/* v8 ignore start -- SSR guard */
function getBrowserHost(): string {
  if (typeof window === 'undefined') {
    return '';
  }
  return window.location?.host || '';
}
/* v8 ignore stop */

function isLocalOrPrefixed(host: string): boolean {
  if (host.startsWith('login.')) {
    return true;
  }
  return host.includes('localhost') || host.includes('127.0.0.1') || host.includes(':');
}

export function getCognitoDomain(): string {
  if (import.meta.env.VITE_COGNITO_DOMAIN) {
    return import.meta.env.VITE_COGNITO_DOMAIN;
  }

  const host = getRedirectHost() || getBrowserHost();
  if (!host || isLocalOrPrefixed(host)) {
    return host;
  }

  return `login.${host}`;
}
