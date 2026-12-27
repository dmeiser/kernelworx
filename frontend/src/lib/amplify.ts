/**
 * AWS Amplify configuration for Cognito authentication
 */

import { Amplify } from 'aws-amplify';
import { getCognitoDomain } from './cognitoDomain';

function cleanUrl(url?: string): string {
  if (!url) {
    return '';
  }
  return url.replace(/\/+$/, '');
}

/* v8 ignore start -- SSR guard */
function getBrowserOrigin(): string {
  if (typeof window === 'undefined') {
    return '';
  }
  return cleanUrl(window.location?.origin);
}
/* v8 ignore stop */

/**
 * Resolves redirect URLs for Amplify OAuth configuration.
 * Trims trailing slashes to align with standard Cognito callback URL format,
 * and falls back to window.location.origin if unset.
 */
export function getOAuthRedirectUrls(envUrl?: string): string[] {
  const origin = getBrowserOrigin();
  const primary = cleanUrl(envUrl) || origin || 'http://localhost:5173';
  const urls = [primary];
  if (origin && origin !== primary) {
    urls.push(origin);
  }
  return urls;
}

const LOOPBACK_HOSTS = new Set(['localhost', '127.0.0.1', '[::1]', '::1']);
const SENTINEL_ORIGIN = 'https://kernelworx.invalid';

function isAllowedEndpointProtocol(url: URL): boolean {
  if (url.protocol === 'https:') return true;
  return url.protocol === 'http:' && LOOPBACK_HOSTS.has(url.hostname.toLowerCase());
}

function hasDisallowedEndpointParts(url: URL): boolean {
  return Boolean(url.username || url.password || url.search || url.hash);
}

function parseValidatedEndpoint(candidate: string): URL | null {
  try {
    const parsed = new URL(candidate);
    if (!isAllowedEndpointProtocol(parsed) || hasDisallowedEndpointParts(parsed)) {
      return null;
    }
    return parsed;
  } catch {
    return null;
  }
}

function isSafeRelativeEndpointPath(path: string): boolean {
  if (path.startsWith('//') || path.includes('\\')) return false;
  const parsed = parseValidatedEndpoint(`${SENTINEL_ORIGIN}${path}`);
  return parsed !== null && parsed.origin === SENTINEL_ORIGIN;
}

function resolveRelativeCognitoEndpoint(trimmed: string): string | undefined {
  if (!isSafeRelativeEndpointPath(trimmed)) {
    return undefined;
  }
  const origin = getBrowserOrigin();
  if (!origin) {
    return trimmed;
  }
  const combined = `${origin}${trimmed}`;
  return parseValidatedEndpoint(combined) ? combined : undefined;
}

export function resolveCognitoEndpoint(raw?: string): string | undefined {
  const trimmed = raw?.trim();
  if (!trimmed) {
    return undefined;
  }
  if (trimmed.startsWith('/')) {
    return resolveRelativeCognitoEndpoint(trimmed);
  }
  return parseValidatedEndpoint(trimmed) ? trimmed : undefined;
}

const userPoolEndpoint = resolveCognitoEndpoint(import.meta.env.VITE_COGNITO_ENDPOINT);

Amplify.configure({
  Auth: {
    Cognito: {
      userPoolId: import.meta.env.VITE_COGNITO_USER_POOL_ID,
      userPoolClientId: import.meta.env.VITE_COGNITO_USER_POOL_CLIENT_ID,
      ...(userPoolEndpoint ? { userPoolEndpoint } : {}),
      loginWith: {
        oauth: {
          domain: getCognitoDomain(),
          scopes: ['openid', 'email', 'profile'],
          redirectSignIn: getOAuthRedirectUrls(import.meta.env.VITE_OAUTH_REDIRECT_SIGNIN),
          redirectSignOut: getOAuthRedirectUrls(import.meta.env.VITE_OAUTH_REDIRECT_SIGNOUT),
          responseType: 'code',
        },
      },
    },
  },
});

export default Amplify;
