import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createFlociServer, injectCspOrigin, mergeCspContent, resolveConfig } from '../../scripts/floci_local_server.mjs';

interface HttpResult {
  status: number;
  headers: http.IncomingHttpHeaders;
  body: string;
}

const ENV_KEYS = [
  'FLOCI_REST_API_ID',
  'FLOCI_HOST',
  'FLOCI_PORT',
  'PORT',
  'FLOCI_STAGE',
  'FLOCI_STATIC_DIR',
  'FLOCI_ENDPOINT_URL',
  'ORIGIN_VERIFY_SECRET',
];

const servers = new Set<http.Server>();
const tempDirs: string[] = [];

function trackServer<T extends http.Server>(server: T): T {
  servers.add(server);
  return server;
}

async function listen(server: http.Server, host = '127.0.0.1'): Promise<number> {
  trackServer(server);
  await new Promise<void>((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, host, () => resolve());
  });
  const address = server.address();
  if (!address || typeof address === 'string') throw new Error('unexpected server address');
  return address.port;
}

async function closeServer(server: http.Server): Promise<void> {
  if (!server.listening) return;
  const closable = server as http.Server & { closeAllConnections?: () => void };
  await new Promise<void>((resolve) => {
    server.close(() => resolve());
    closable.closeAllConnections?.();
  });
}

function rawRequest(
  port: number,
  target: string,
  headers: Record<string, string> = {},
  { method = 'GET', body }: { method?: string; body?: string } = {},
): Promise<HttpResult> {
  return new Promise((resolve, reject) => {
    const req = http.request(
      {
        host: '127.0.0.1',
        port,
        method,
        path: target,
        agent: false,
        headers: { connection: 'close', ...headers },
      },
      (res) => {
        const chunks: Buffer[] = [];
        res.on('data', (chunk: Buffer) => chunks.push(chunk));
        res.on('end', () => {
          resolve({
            status: res.statusCode || 0,
            headers: res.headers,
            body: Buffer.concat(chunks).toString('utf8'),
          });
        });
      },
    );
    req.on('error', reject);
    if (body !== undefined) req.write(body);
    req.end();
  });
}

function makeStaticDir(html?: string): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'floci-local-test-'));
  tempDirs.push(dir);
  const content =
    html ??
    '<!doctype html><html><head><meta http-equiv="Content-Security-Policy" content="default-src \'self\'; connect-src \'self\'"></head><body>shell</body></html>';
  fs.writeFileSync(path.join(dir, 'index.html'), content, 'utf8');
  return dir;
}

beforeEach(() => {
  for (const key of ENV_KEYS) {
    vi.stubEnv(key, '');
  }
});

afterEach(async () => {
  vi.unstubAllEnvs();
  await Promise.all([...servers].map(closeServer));
  servers.clear();
  while (tempDirs.length > 0) {
    const dir = tempDirs.pop();
    if (dir) fs.rmSync(dir, { recursive: true, force: true });
  }
});

describe('resolveConfig loopback and env normalization', () => {
  it('defaults empty-string env vars cleanly', () => {
    vi.stubEnv('FLOCI_REST_API_ID', 'api123');
    const config = resolveConfig();
    expect(config.host).toBe('localhost');
    expect(config.port).toBe(4173);
    expect(config.stage).toBe('v1');
    expect(config.staticDir.endsWith(path.join('frontend', 'dist'))).toBe(true);
    expect(config.upstreamOrigin.origin).toBe('http://localhost:4566');
  });

  it('uses PORT when FLOCI_PORT is empty and ignores empty overrides', () => {
    vi.stubEnv('FLOCI_REST_API_ID', 'api123');
    vi.stubEnv('FLOCI_PORT', '');
    vi.stubEnv('PORT', '4188');
    expect(resolveConfig().port).toBe(4188);

    vi.stubEnv('FLOCI_HOST', '');
    vi.stubEnv('FLOCI_STAGE', '');
    vi.stubEnv('FLOCI_STATIC_DIR', '');
    vi.stubEnv('FLOCI_ENDPOINT_URL', '');
    const config = resolveConfig();
    expect(config.host).toBe('localhost');
    expect(config.stage).toBe('v1');
    expect(config.upstreamOrigin.origin).toBe('http://localhost:4566');
  });

  it('accepts loopback FLOCI_HOST and FLOCI_ENDPOINT_URL values and normalizes IPv6 brackets', () => {
    vi.stubEnv('FLOCI_REST_API_ID', 'api123');
    for (const host of ['localhost', '127.0.0.1', '::1', '[::1]']) {
      vi.stubEnv('FLOCI_HOST', host);
      expect(resolveConfig().host).toBe(host === '[::1]' ? '::1' : host);
    }
    for (const url of ['http://localhost:4566', 'http://127.0.0.1:4566', 'http://[::1]:4566']) {
      vi.stubEnv('FLOCI_ENDPOINT_URL', url);
      const cfg = resolveConfig();
      expect(cfg.upstreamOrigin.protocol).toBe('http:');
      if (url.includes('[::1]')) expect(cfg.upstreamHostname).toBe('::1');
    }
  });

  it('rejects non-loopback FLOCI_HOST values', () => {
    vi.stubEnv('FLOCI_REST_API_ID', 'api123');
    for (const badHost of ['0.0.0.0', '192.168.1.20', '10.0.0.5', 'evil.example.com', 'example.com']) {
      vi.stubEnv('FLOCI_HOST', badHost);
      expect(() => resolveConfig()).toThrow(/loopback/i);
    }
    expect(() => resolveConfig({ host: '0.0.0.0' })).toThrow(/loopback/i);
  });

  it('rejects non-loopback FLOCI_ENDPOINT_URL hostnames and non-http protocols', () => {
    vi.stubEnv('FLOCI_REST_API_ID', 'api123');
    for (const badUrl of [
      'http://0.0.0.0:4566',
      'http://192.168.1.20:4566',
      'https://evil.example.com',
      'https://api.github.com',
    ]) {
      vi.stubEnv('FLOCI_ENDPOINT_URL', badUrl);
      expect(() => resolveConfig()).toThrow(/loopback/i);
    }
    expect(() => resolveConfig({ endpointUrl: 'ftp://127.0.0.1:21' })).toThrow(/protocol/);
  });
});

describe('CSP injection idempotency', () => {
  const origin = 'http://localhost:4566';

  it('mergeCspContent is idempotent and preserves existing tokens', () => {
    const initial = "default-src 'self'; connect-src 'self' https://api.example.com; img-src 'self' data:";
    const once = mergeCspContent(initial, origin);
    const twice = mergeCspContent(once, origin);
    expect(twice).toBe(once);
    expect(once).not.toMatch(/;\s*;/);
    const connect = once
      .split(';')
      .map((part) => part.trim())
      .find((part) => part.startsWith('connect-src'));
    expect(connect?.split(' ').filter((token) => token === origin)).toHaveLength(1);
  });

  it('injectCspOrigin does not duplicate meta tags or origins when re-applied', () => {
    const html =
      '<!doctype html><html><head><meta http-equiv="Content-Security-Policy" content="connect-src \'self\'; img-src \'self\' data:"></head><body>x</body></html>';
    const once = injectCspOrigin(html, origin);
    const twice = injectCspOrigin(once, origin);
    expect(twice).toBe(once);
    expect(twice.match(/http-equiv="Content-Security-Policy"/g)).toHaveLength(1);
    expect(twice).not.toMatch(/;\s*;/);
  });

  it('injectCspOrigin handles missing content attribute and missing meta tag idempotently', () => {
    const noContent = '<html><head><meta http-equiv="Content-Security-Policy"></head><body>x</body></html>';
    const once = injectCspOrigin(noContent, origin);
    expect(injectCspOrigin(once, origin)).toBe(once);
    expect(once).toContain(origin);

    const noMeta = '<html><head></head><body>x</body></html>';
    const metaOnce = injectCspOrigin(noMeta, origin);
    expect(injectCspOrigin(metaOnce, origin)).toBe(metaOnce);
    expect(metaOnce.match(/<meta\b/g)).toHaveLength(1);

    const noHead = '<p>fragment</p>';
    const fragOnce = injectCspOrigin(noHead, origin);
    expect(injectCspOrigin(fragOnce, origin)).toBe(fragOnce);

    const singleQuoted =
      '<html><head><meta http-equiv="Content-Security-Policy" content=\'default-src "self"; connect-src "self"\'></head><body>x</body></html>';
    const doubleQuoted = injectCspOrigin(singleQuoted, origin);
    expect(doubleQuoted).toContain('content="default-src');
    expect(doubleQuoted).not.toContain("content='");

    const headerOnly = '<header>nav</header><main>body</main>';
    const headerInjected = injectCspOrigin(headerOnly, origin);
    expect(headerInjected.startsWith('<meta ')).toBe(true);
    expect(headerInjected).toContain('<header>nav</header>');
  });
});

describe('local server HTTP behavior', () => {
  it('strips client X-Origin-Verify and injects configured secret', async () => {
    let lastSeen: http.IncomingHttpHeaders = {};
    const upstream = http.createServer((req, res) => {
      lastSeen = req.headers;
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ ok: true }));
    });
    const upstreamPort = await listen(upstream);
    const endpointUrl = `http://127.0.0.1:${upstreamPort}`;

    const withSecret = createFlociServer({
      apiId: 'api123',
      endpointUrl,
      port: 0,
      originVerifySecret: 'expected-secret',
    });
    const withSecretPort = await listen(withSecret);
    const first = await rawRequest(withSecretPort, '/api/public/health', {
      'x-origin-verify': 'spoofed',
      host: 'localhost:4173',
    });
    expect(first.status).toBe(200);
    expect(lastSeen['x-origin-verify']).toBe('expected-secret');
    expect(lastSeen['x-forwarded-host']).toBe('localhost:4173');
    expect(lastSeen['x-forwarded-proto']).toBe('http');

    const withoutSecret = createFlociServer({
      apiId: 'api123',
      endpointUrl,
      port: 0,
      originVerifySecret: '',
    });
    const withoutSecretPort = await listen(withoutSecret);
    const second = await rawRequest(withoutSecretPort, '/api/public/health', { 'x-origin-verify': 'spoofed' });
    expect(second.status).toBe(200);
    expect(lastSeen['x-origin-verify']).toBeUndefined();
  });

  it('overwrites spoofed x-forwarded-host and x-forwarded-proto on API requests and strips them on Cognito proxy', async () => {
    let lastSeen: http.IncomingHttpHeaders = {};
    const upstream = http.createServer((req, res) => {
      lastSeen = req.headers;
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ ok: true }));
    });
    const upstreamPort = await listen(upstream);
    const server = createFlociServer({
      apiId: 'api123',
      endpointUrl: `http://127.0.0.1:${upstreamPort}`,
      port: 0,
    });
    const port = await listen(server);

    const apiRes = await rawRequest(port, '/api/public/health', {
      host: 'localhost:4173',
      'x-forwarded-host': 'evil.example.com',
      'x-forwarded-proto': 'https',
    });
    expect(apiRes.status).toBe(200);
    expect(lastSeen['x-forwarded-host']).toBe('localhost:4173');
    expect(lastSeen['x-forwarded-proto']).toBe('http');

    const cognitoRes = await rawRequest(
      port,
      '/__floci/cognito',
      {
        host: 'localhost:4173',
        'content-type': 'application/x-amz-json-1.1',
        'x-amz-target': 'AWSCognitoIdentityProviderService.GetUser',
        'x-forwarded-host': 'evil.example.com',
        'x-forwarded-proto': 'https',
      },
      { method: 'POST', body: '{}' },
    );
    expect(cognitoRes.status).toBe(200);
    expect(lastSeen['x-forwarded-host']).toBeUndefined();
    expect(lastSeen['x-forwarded-proto']).toBeUndefined();
  });

  it('falls back to SPA index.html with injected CSP for /api-status', async () => {
    const staticDir = makeStaticDir();
    fs.writeFileSync(path.join(staticDir, 'robots.txt'), 'User-agent: *\nDisallow: /o/\n', 'utf8');
    const server = createFlociServer({
      apiId: 'api123',
      endpointUrl: 'http://127.0.0.1:4566',
      staticDir,
      port: 0,
      host: '127.0.0.1',
    });
    const port = await listen(server);
    const robots = await rawRequest(port, '/robots.txt');
    expect(robots.status).toBe(200);
    expect(String(robots.headers['content-type'])).toContain('text/plain');
    expect(robots.body).toContain('Disallow: /o/');
    const result = await rawRequest(port, '/api-status');
    expect(result.status).toBe(200);
    expect(String(result.headers['content-type'])).toContain('text/html');
    expect(result.body).toContain('shell');
    expect(result.body).toContain('http://127.0.0.1:4566');
    expect(result.headers['cache-control']).toBe('no-store');
  });

  it('rejects /api/../ and /api%2f traversal targets with 400', async () => {
    const server = createFlociServer({
      apiId: 'api123',
      endpointUrl: 'http://127.0.0.1:4566',
      staticDir: makeStaticDir(),
      port: 0,
    });
    const port = await listen(server);
    for (const target of ['/api/../', '/api/%2e%2e/', '/api%2f', '/api%2f_floci/health']) {
      const result = await rawRequest(port, target);
      expect(result.status).toBe(400);
      expect(JSON.parse(result.body).error).toBe('BAD_REQUEST');
    }
  });

  it('proxies valid POST /__floci/cognito to upstream / without leaking x-origin-verify', async () => {
    let captured: { method?: string; url?: string; headers: http.IncomingHttpHeaders; body: string } | null = null;
    const upstream = http.createServer((req, res) => {
      const chunks: Buffer[] = [];
      req.on('data', (chunk: Buffer) => chunks.push(chunk));
      req.on('end', () => {
        captured = {
          method: req.method,
          url: req.url,
          headers: req.headers,
          body: Buffer.concat(chunks).toString('utf8'),
        };
        res.writeHead(200, { 'Content-Type': 'application/x-amz-json-1.1' });
        res.end(JSON.stringify({ Username: 'alex' }));
      });
    });
    const upstreamPort = await listen(upstream);
    const server = createFlociServer({
      apiId: 'api123',
      endpointUrl: `http://127.0.0.1:${upstreamPort}`,
      port: 0,
      originVerifySecret: 'do-not-leak',
    });
    const port = await listen(server);

    const payload = JSON.stringify({ AccessToken: 'tok-123' });
    const ok = await rawRequest(
      port,
      '/__floci/cognito',
      {
        'content-type': 'application/x-amz-json-1.1',
        'x-amz-target': 'AWSCognitoIdentityProviderService.GetUser',
        'x-origin-verify': 'client-spoof',
      },
      { method: 'POST', body: payload },
    );
    expect(ok.status).toBe(200);
    expect(JSON.parse(ok.body)).toEqual({ Username: 'alex' });
    expect(captured).toMatchObject({
      method: 'POST',
      url: '/',
      body: payload,
    });
    expect(captured?.headers['x-amz-target']).toBe('AWSCognitoIdentityProviderService.GetUser');
    expect(captured?.headers['x-origin-verify']).toBeUndefined();

    const wrongMethod = await rawRequest(port, '/__floci/cognito', {}, { method: 'GET' });
    expect(wrongMethod.status).toBe(405);
    expect(wrongMethod.headers.allow).toBe('POST');

    const badContentType = await rawRequest(
      port,
      '/__floci/cognito',
      {
        'content-type': 'application/json',
        'x-amz-target': 'AWSCognitoIdentityProviderService.GetUser',
      },
      { method: 'POST', body: '{}' },
    );
    expect(badContentType.status).toBe(400);

    const badTarget = await rawRequest(
      port,
      '/__floci/cognito',
      {
        'content-type': 'application/x-amz-json-1.1',
        'x-amz-target': 'DynamoDB_20120810.Scan',
      },
      { method: 'POST', body: '{}' },
    );
    expect(badTarget.status).toBe(400);

    const missingTarget = await rawRequest(
      port,
      '/__floci/cognito',
      { 'content-type': 'application/x-amz-json-1.1' },
      { method: 'POST', body: '{}' },
    );
    expect(missingTarget.status).toBe(400);
  });

  it('returns 502 BAD_GATEWAY when Cognito upstream is unreachable', async () => {
    const server = createFlociServer({
      apiId: 'api123',
      endpointUrl: 'http://127.0.0.1:1',
      port: 0,
    });
    const port = await listen(server);
    const res = await rawRequest(
      port,
      '/__floci/cognito',
      {
        'content-type': 'application/x-amz-json-1.1',
        'x-amz-target': 'AWSCognitoIdentityProviderService.GetUser',
      },
      { method: 'POST', body: '{}' },
    );
    expect(res.status).toBe(502);
    expect(JSON.parse(res.body).error).toBe('BAD_GATEWAY');
  });
});
