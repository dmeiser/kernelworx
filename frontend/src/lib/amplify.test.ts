import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const configureSpy = vi.fn();

vi.mock('aws-amplify', () => ({
  Amplify: {
    configure: configureSpy,
  },
}));

describe('Cognito endpoint resolution', () => {
  beforeEach(() => {
    vi.resetModules();
    configureSpy.mockClear();
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it('returns undefined when raw endpoint is missing or blank', async () => {
    const { resolveCognitoEndpoint } = await import('./amplify');
    expect(resolveCognitoEndpoint(undefined)).toBeUndefined();
    expect(resolveCognitoEndpoint('')).toBeUndefined();
    expect(resolveCognitoEndpoint('   ')).toBeUndefined();
  });

  it('resolves relative endpoints against window.location.origin', async () => {
    vi.stubGlobal('window', {
      location: { origin: 'https://local.dev.kernelworx.app:5173/' },
    });
    const { resolveCognitoEndpoint } = await import('./amplify');
    expect(resolveCognitoEndpoint('/cognito')).toBe('https://local.dev.kernelworx.app:5173/cognito');
  });

  it('keeps relative endpoint when origin is unavailable', async () => {
    vi.stubGlobal('window', { location: {} });
    const { resolveCognitoEndpoint } = await import('./amplify');
    expect(resolveCognitoEndpoint('/cognito')).toBe('/cognito');
  });

  it('returns valid absolute HTTPS and loopback HTTP endpoints as-is', async () => {
    const { resolveCognitoEndpoint } = await import('./amplify');
    expect(resolveCognitoEndpoint('https://cognito.example.com/idp')).toBe('https://cognito.example.com/idp');
    expect(resolveCognitoEndpoint('http://localhost:4566/cognito')).toBe('http://localhost:4566/cognito');
    expect(resolveCognitoEndpoint('http://127.0.0.1:4566/cognito')).toBe('http://127.0.0.1:4566/cognito');
    expect(resolveCognitoEndpoint('http://[::1]:4566/cognito')).toBe('http://[::1]:4566/cognito');
  });

  it('rejects unsafe, malformed, non-loopback HTTP, credentialed, and query endpoints', async () => {
    vi.stubGlobal('window', { location: { origin: 'https://dev.kernelworx.app' } });
    const { resolveCognitoEndpoint } = await import('./amplify');
    expect(resolveCognitoEndpoint('//evil.com/cognito')).toBeUndefined();
    expect(resolveCognitoEndpoint('/bad\\path')).toBeUndefined();
    expect(resolveCognitoEndpoint('/bad\x00path')).toBeUndefined();
    expect(resolveCognitoEndpoint('/bad\rpath')).toBeUndefined();
    expect(resolveCognitoEndpoint('/bad\npath')).toBeUndefined();
    expect(resolveCognitoEndpoint('/bad\x7fpath')).toBeUndefined();
    expect(resolveCognitoEndpoint('/?x=1')).toBeUndefined();
    expect(resolveCognitoEndpoint('/#frag')).toBeUndefined();
    expect(resolveCognitoEndpoint('https://cognito.example.com/\x00bad')).toBeUndefined();
    expect(resolveCognitoEndpoint('https://cognito.example.com/\rbad')).toBeUndefined();
    expect(resolveCognitoEndpoint('https://cognito.example.com/\nbad')).toBeUndefined();
    expect(resolveCognitoEndpoint('https://cognito.example.com/\x7fbad')).toBeUndefined();
    expect(resolveCognitoEndpoint('https://user:pass@cognito.example.com')).toBeUndefined();
    expect(resolveCognitoEndpoint('https://:pass@cognito.example.com')).toBeUndefined();
    expect(resolveCognitoEndpoint('https://cognito.example.com?foo=1')).toBeUndefined();
    expect(resolveCognitoEndpoint('https://cognito.example.com#frag')).toBeUndefined();
    expect(resolveCognitoEndpoint('http://example.com/cognito')).toBeUndefined();
    expect(resolveCognitoEndpoint('javascript:alert(1)')).toBeUndefined();
    expect(resolveCognitoEndpoint('not-a-url')).toBeUndefined();

    vi.stubGlobal('window', { location: { origin: 'http://example.com' } });
    vi.resetModules();
    const { resolveCognitoEndpoint: resolveOnHttp } = await import('./amplify');
    expect(resolveOnHttp('/cognito')).toBeUndefined();
  });

  it('omits userPoolEndpoint in Amplify config when VITE_COGNITO_ENDPOINT is unset', async () => {
    vi.stubEnv('VITE_COGNITO_ENDPOINT', '');
    await import('./amplify');
    expect(configureSpy).toHaveBeenCalledTimes(1);
    const config = configureSpy.mock.calls[0]?.[0] as { Auth: { Cognito: Record<string, unknown> } };
    expect('userPoolEndpoint' in config.Auth.Cognito).toBe(false);
  });

  it('passes resolved userPoolEndpoint in Amplify config when VITE_COGNITO_ENDPOINT is set', async () => {
    vi.stubEnv('VITE_COGNITO_ENDPOINT', '/local-cognito');
    vi.stubGlobal('window', {
      location: { origin: 'http://127.0.0.1:4173' },
    });
    await import('./amplify');
    expect(configureSpy).toHaveBeenCalledTimes(1);
    const config = configureSpy.mock.calls[0]?.[0] as { Auth: { Cognito: Record<string, unknown> } };
    expect(config.Auth.Cognito.userPoolEndpoint).toBe('http://127.0.0.1:4173/local-cognito');
  });

  it('returns configured endpoint from getCognitoIdpEndpoint for absolute URL', async () => {
    vi.stubEnv('VITE_COGNITO_ENDPOINT', 'http://127.0.0.1:4566/idp');
    vi.stubEnv('VITE_COGNITO_USER_POOL_ID', '');
    const { getCognitoIdpEndpoint } = await import('./passkeyMfa');
    expect(getCognitoIdpEndpoint()).toBe('http://127.0.0.1:4566/idp');
  });

  it('returns resolved relative endpoint from getCognitoIdpEndpoint', async () => {
    vi.stubEnv('VITE_COGNITO_ENDPOINT', '/cognito-idp');
    vi.stubGlobal('window', {
      location: { origin: 'https://dev.kernelworx.app' },
    });
    const { getCognitoIdpEndpoint } = await import('./passkeyMfa');
    expect(getCognitoIdpEndpoint()).toBe('https://dev.kernelworx.app/cognito-idp');
  });

  it('falls back to regional AWS Cognito endpoint when VITE_COGNITO_ENDPOINT is unset', async () => {
    vi.stubEnv('VITE_COGNITO_ENDPOINT', '');
    vi.stubEnv('VITE_COGNITO_USER_POOL_ID', 'us-west-2_POOL123');
    const { getCognitoIdpEndpoint } = await import('./passkeyMfa');
    expect(getCognitoIdpEndpoint()).toBe('https://cognito-idp.us-west-2.amazonaws.com/');
  });
});
