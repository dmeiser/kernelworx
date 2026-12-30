import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import fs from 'node:fs';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { createPreviewServer, resolveConfig } from '../../scripts/ephemeral_preview_server.mjs';

interface HttpResult {
  status: number;
  headers: http.IncomingHttpHeaders;
  body: string;
}

interface CapturedRequest {
  method?: string;
  url?: string;
  headers: http.IncomingHttpHeaders;
  body: string;
}

const servers = new Set<http.Server>();
const tempDirs: string[] = [];

function track<T extends http.Server>(server: T): T {
  servers.add(server);
  return server;
}

async function listen(server: http.Server, host = '127.0.0.1'): Promise<number> {
  track(server);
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
  await new Promise<void>((resolve) => {
    server.close(() => resolve());
    server.closeAllConnections?.();
  });
}

function rawRequest(
  port: number,
  target: string,
  { method = 'GET', headers = {}, body }: { method?: string; headers?: Record<string, string>; body?: string } = {},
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

function makeStaticDir(): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'kw-preview-test-'));
  tempDirs.push(dir);
  fs.mkdirSync(path.join(dir, 'assets'), { recursive: true });
  fs.writeFileSync(
    path.join(dir, 'index.html'),
    '<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src \'self\'; img-src \'self\' data: blob:; connect-src \'self\' https://*.amazonaws.com"></head><body>preview-shell</body></html>',
  );
  fs.writeFileSync(path.join(dir, 'assets', 'app.js'), 'console.log("asset");');
  return dir;
}

describe('ephemeral_preview_server', () => {
  beforeEach(() => {
    delete process.env.TEST_API_ENDPOINT;
    delete process.env.VITE_API_ENDPOINT;
    delete process.env.EXPORTS_BUCKET;
    delete process.env.PORT;
  });

  afterEach(async () => {
    await Promise.all([...servers].map((s) => closeServer(s)));
    servers.clear();
    for (const dir of tempDirs.splice(0)) {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  });

  it('defaults to localhost:4173 with frontend/dist and strips a trailing /api from upstream', () => {
    const cfg = resolveConfig({ apiEndpoint: 'https://example.execute-api.us-east-1.amazonaws.com/api/' });
    expect(cfg.host).toBe('localhost');
    expect(cfg.port).toBe(4173);
    expect(cfg.staticDir.endsWith('frontend/dist')).toBe(true);
    expect(cfg.basePath).toBe('');
    expect(cfg.upstreamUrl?.host).toBe('example.execute-api.us-east-1.amazonaws.com');

    const v1Cfg = resolveConfig({ apiEndpoint: 'https://example.execute-api.us-east-1.amazonaws.com/v1' });
    expect(v1Cfg.basePath).toBe('/v1');
  });

  it('serves index.html for root and SPA document paths and static files with extensions', async () => {
    const staticDir = makeStaticDir();
    const server = createPreviewServer({ staticDir, port: 0, apiEndpoint: 'http://127.0.0.1:9' });
    const port = await listen(server);

    for (const target of ['/', '/index.html', '/dashboard', '/dashboard/campaigns', '/dashboard/']) {
      const res = await rawRequest(port, target);
      expect(res.status).toBe(200);
      expect(res.headers['content-type']).toContain('text/html');
      expect(res.body).toContain('preview-shell');
    }

    const asset = await rawRequest(port, '/assets/app.js');
    expect(asset.status).toBe(200);
    expect(asset.headers['content-type']).toContain('text/javascript');

    const missing = await rawRequest(port, '/assets/missing.png');
    expect(missing.status).toBe(404);
  });

  it('injects both S3 virtual-hosted origins into img-src only when EXPORTS_BUCKET is set', async () => {
    const staticDir = makeStaticDir();
    const withBucket = await listen(
      createPreviewServer({ staticDir, port: 0, exportsBucket: 'kernelworx-exports-ue1-pr-42', apiEndpoint: 'http://127.0.0.1:9' }),
    );
    const html = (await rawRequest(withBucket, '/dashboard')).body;
    expect(html).toContain("https://kernelworx-exports-ue1-pr-42.s3.us-east-1.amazonaws.com");
    expect(html).toContain("https://kernelworx-exports-ue1-pr-42.s3.amazonaws.com");
    expect(html).toContain('data: blob:');
    expect(html).toContain("connect-src 'self' https://*.amazonaws.com");

    const withoutBucket = await listen(
      createPreviewServer({ staticDir, port: 0, exportsBucket: '', apiEndpoint: 'http://127.0.0.1:9' }),
    );
    const plainHtml = (await rawRequest(withoutBucket, '/')).body;
    expect(plainHtml).not.toContain('kernelworx-exports-ue1-pr-42');
  });

  it('proxies /api/* to an upstream base without /api and with a trailing /api', async () => {
    const captured: CapturedRequest[] = [];
    const upstream = http.createServer((req, res) => {
      const chunks: Buffer[] = [];
      req.on('data', (chunk: Buffer) => chunks.push(chunk));
      req.on('end', () => {
        captured.push({ method: req.method, url: req.url, headers: req.headers, body: Buffer.concat(chunks).toString('utf8') });
        res.writeHead(201, { 'Content-Type': 'application/json', 'X-Upstream-Flag': 'yes' });
        res.end(JSON.stringify({ ok: true, path: req.url }));
      });
    });
    const upstreamPort = await listen(upstream);
    const upstreamHost = `127.0.0.1:${upstreamPort}`;

    const originServer = await listen(
      createPreviewServer({
        staticDir: makeStaticDir(),
        port: 0,
        apiEndpoint: `http://${upstreamHost}/api`,
      }),
    );
    const v1Server = await listen(
      createPreviewServer({
        staticDir: makeStaticDir(),
        port: 0,
        apiEndpoint: `http://${upstreamHost}/v1`,
      }),
    );

    const body = JSON.stringify({ sellerName: 'Scout' });
    const r1 = await rawRequest(originServer, '/api/v1/profiles?x=1', {
      method: 'POST',
      headers: {
        Authorization: 'Bearer tok-123',
        'Content-Type': 'application/json',
        'X-Origin-Verify': 'spoofed-secret',
        'X-Forwarded-Host': 'evil.example',
        'X-Forwarded-Proto': 'https',
      },
      body,
    });
    expect(r1.status).toBe(201);
    expect(r1.headers['x-upstream-flag']).toBe('yes');
    expect(JSON.parse(r1.body).ok).toBe(true);

    const r2 = await rawRequest(v1Server, '/api/public/offers/c1/tok', { method: 'GET' });
    expect(r2.status).toBe(201);

    expect(captured[0].url).toBe('/api/v1/profiles?x=1');
    expect(captured[0].method).toBe('POST');
    expect(captured[0].body).toBe(body);
    expect(captured[0].headers.authorization).toBe('Bearer tok-123');
    expect(captured[0].headers.host).toBe(upstreamHost);
    expect(captured[0].headers['x-origin-verify']).toBeUndefined();
    expect(captured[0].headers['x-forwarded-host']).toBeUndefined();
    expect(captured[0].headers['x-forwarded-proto']).toBeUndefined();
    expect(captured[1].url).toBe('/v1/api/public/offers/c1/tok');
  });

  it('rejects path traversal on /api and static paths with 400 and never reaches upstream', async () => {
    const captured: string[] = [];
    const upstream = http.createServer((req, res) => {
      captured.push(req.url || '');
      res.writeHead(200);
      res.end('ok');
    });
    const upstreamPort = await listen(upstream);
    const port = await listen(
      createPreviewServer({
        staticDir: makeStaticDir(),
        port: 0,
        apiEndpoint: `http://127.0.0.1:${upstreamPort}`,
      }),
    );

    for (const target of ['/api/../secret', '/api/%2e%2e/secret', '/api%2f..%2f' + 'secret', '/api/a/./b', '/api/a\\b']) {
      const res = await rawRequest(port, target);
      expect(res.status).toBe(400);
    }
    expect(captured).toEqual([]);

    for (const target of ['/../index.html', '/%2e%2e/index.html', '/a/./b']) {
      const res = await rawRequest(port, target);
      expect(res.status).toBe(400);
    }
  });
});
