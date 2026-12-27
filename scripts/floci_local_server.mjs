import fs from 'node:fs';
import http from 'node:http';
import https from 'node:https';
import path from 'node:path';

const contentTypes = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.txt': 'text/plain; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.ico': 'image/x-icon',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.map': 'application/json; charset=utf-8',
  '.webmanifest': 'application/manifest+json',
};

const baseHopByHopHeaders = [
  'connection',
  'keep-alive',
  'proxy-authenticate',
  'proxy-authorization',
  'te',
  'trailer',
  'transfer-encoding',
  'upgrade',
];

function sendJson(res, statusCode, payload, extraHeaders = {}) {
  if (res.headersSent || res.writableEnded || res.destroyed) {
    res.destroy();
    return;
  }
  res.writeHead(statusCode, { 'Content-Type': 'application/json', ...extraHeaders });
  res.end(JSON.stringify(payload));
}

const loopbackHosts = new Set(['localhost', '127.0.0.1', '::1', '[::1]']);

function nonEmpty(value) {
  return typeof value === 'string' && value.length > 0 ? value : undefined;
}

function stripIpv6Brackets(hostname) {
  return hostname.startsWith('[') && hostname.endsWith(']') ? hostname.slice(1, -1) : hostname;
}

function formatUrlHost(hostname) {
  return hostname.includes(':') ? `[${hostname}]` : hostname;
}

export function resolveConfig(options = {}) {
  const apiId = options.apiId ?? nonEmpty(process.env.FLOCI_REST_API_ID);
  const stage = options.stage ?? nonEmpty(process.env.FLOCI_STAGE) ?? 'v1';
  const rawHost = options.host ?? nonEmpty(process.env.FLOCI_HOST) ?? 'localhost';
  const port = Number(options.port ?? nonEmpty(process.env.FLOCI_PORT) ?? nonEmpty(process.env.PORT) ?? '4173');
  const staticDir = path.resolve(options.staticDir ?? nonEmpty(process.env.FLOCI_STATIC_DIR) ?? 'frontend/dist');
  const upstreamOrigin = new URL(
    options.endpointUrl ?? nonEmpty(process.env.FLOCI_ENDPOINT_URL) ?? 'http://localhost:4566',
  );
  const originVerifySecret = options.originVerifySecret ?? nonEmpty(process.env.ORIGIN_VERIFY_SECRET) ?? '';

  if (!apiId || !/^[A-Za-z0-9_-]+$/.test(apiId)) {
    throw new Error('FLOCI_REST_API_ID must be set and match /^[A-Za-z0-9_-]+$/');
  }
  if (!/^[A-Za-z0-9_-]+$/.test(stage)) {
    throw new Error('FLOCI_STAGE must match /^[A-Za-z0-9_-]+$/');
  }
  if (!loopbackHosts.has(rawHost)) {
    throw new Error('FLOCI_HOST must be a loopback address (localhost, 127.0.0.1, ::1)');
  }
  if (!loopbackHosts.has(upstreamOrigin.hostname)) {
    throw new Error('FLOCI_ENDPOINT_URL hostname must be a loopback address (localhost, 127.0.0.1, ::1)');
  }
  if (upstreamOrigin.protocol !== 'http:' && upstreamOrigin.protocol !== 'https:') {
    throw new Error('FLOCI_ENDPOINT_URL protocol must be http: or https:');
  }
  if (!Number.isInteger(port) || port < 0 || port > 65535) {
    throw new Error('FLOCI_PORT must be an integer between 0 and 65535');
  }

  const host = stripIpv6Brackets(rawHost);
  const upstreamHostname = stripIpv6Brackets(upstreamOrigin.hostname);
  return { apiId, stage, host, port, staticDir, upstreamOrigin, upstreamHostname, originVerifySecret };
}

function stripHopByHopHeaders(rawHeaders, connectionHeader) {
  const blocked = new Set(baseHopByHopHeaders);
  const connectionValues = Array.isArray(connectionHeader) ? connectionHeader : [connectionHeader];
  for (const value of connectionValues) {
    if (typeof value !== 'string') continue;
    for (const token of value.split(',')) {
      const name = token.trim().toLowerCase();
      if (name) blocked.add(name);
    }
  }

  const headers = {};
  for (const [key, value] of Object.entries(rawHeaders)) {
    const lower = key.toLowerCase();
    if (!blocked.has(lower) && value !== undefined) {
      headers[lower] = value;
    }
  }
  return headers;
}

function isInvalidDecodedPath(pathname) {
  return pathname.includes('\0') || pathname.includes('\\') || /[\x00-\x1f\x7f]/.test(pathname);
}

function hasDotOrEmptySegments(pathname) {
  if (pathname.includes('//')) return true;
  return pathname.split('/').some((segment) => segment === '.' || segment === '..');
}

export function mergeCspContent(content, origin) {
  const targets = new Set(['connect-src', 'img-src', 'form-action']);
  const seen = new Set();
  const directives = content
    .split(';')
    .map((part) => part.trim())
    .filter(Boolean)
    .map((directive) => {
      const tokens = directive.split(/\s+/);
      const name = tokens[0].toLowerCase();
      if (!targets.has(name)) return directive;
      seen.add(name);
      if (!tokens.includes(origin)) tokens.push(origin);
      return tokens.join(' ');
    });
  for (const name of targets) {
    if (!seen.has(name)) directives.push(`${name} 'self' ${origin}`);
  }
  return `${directives.join('; ')};`;
}

export function injectCspOrigin(html, origin) {
  const metaPattern = /<meta\b[^>]*>/gi;
  let match;
  while ((match = metaPattern.exec(html)) !== null) {
    const tag = match[0];
    if (!/http-equiv\s*=\s*["']?content-security-policy["']?/i.test(tag)) continue;
    const contentPattern = /content\s*=\s*("([^"]*)"|'([^']*)')/i;
    const updatedTag = contentPattern.test(tag)
      ? tag.replace(contentPattern, (_full, _quoted, doubleValue, singleValue) => {
          const value = doubleValue !== undefined ? doubleValue : singleValue;
          return `content="${mergeCspContent(value || '', origin)}"`;
        })
      : tag.replace(/\/?>$/, (end) => ` content="connect-src 'self' ${origin}; img-src 'self' ${origin}; form-action 'self' ${origin};"${end}`);
    return html.slice(0, match.index) + updatedTag + html.slice(match.index + tag.length);
  }
  const meta = `<meta http-equiv="Content-Security-Policy" content="connect-src 'self' ${origin}; img-src 'self' ${origin}; form-action 'self' ${origin};">`;
  if (/<head\b[^>]*>/i.test(html)) {
    return html.replace(/<head\b[^>]*>/i, (headTag) => `${headTag}${meta}`);
  }
  return `${meta}${html}`;
}

async function resolveStaticFile(staticDir, rawPathname) {
  const rootReal = await fs.promises.realpath(staticDir);
  const candidate = path.resolve(rootReal, `.${rawPathname}`);
  if (candidate !== rootReal && !candidate.startsWith(rootReal + path.sep)) {
    return { statusCode: 403 };
  }

  let filePath = candidate;
  try {
    const stat = await fs.promises.stat(candidate);
    if (!stat.isFile()) filePath = path.join(rootReal, 'index.html');
  } catch {
    const ext = path.extname(rawPathname).toLowerCase();
    if (ext && ext !== '.html') return { statusCode: 404 };
    filePath = path.join(rootReal, 'index.html');
  }

  const realFile = await fs.promises.realpath(filePath);
  if (realFile !== rootReal && !realFile.startsWith(rootReal + path.sep)) {
    return { statusCode: 403 };
  }
  const stat = await fs.promises.stat(realFile);
  if (!stat.isFile()) return { statusCode: 404 };
  return { filePath: realFile, stat, isIndex: path.basename(realFile) === 'index.html' };
}

function createStaticHandler(config) {
  return async function serveStatic(req, res, rawPathname) {
    if (req.method !== 'GET' && req.method !== 'HEAD') {
      sendJson(res, 405, { ok: false, error: 'METHOD_NOT_ALLOWED' }, { Allow: 'GET, HEAD' });
      return;
    }

    let decoded;
    try {
      decoded = decodeURIComponent(rawPathname);
    } catch {
      sendJson(res, 400, { ok: false, error: 'BAD_REQUEST' });
      return;
    }
    if (isInvalidDecodedPath(decoded)) {
      sendJson(res, 400, { ok: false, error: 'BAD_REQUEST' });
      return;
    }

    let resolved;
    try {
      resolved = await resolveStaticFile(config.staticDir, decoded);
    } catch {
      sendJson(res, 404, { ok: false, error: 'NOT_FOUND' });
      return;
    }
    if (!resolved.filePath) {
      sendJson(res, resolved.statusCode || 404, { ok: false, error: 'NOT_FOUND' });
      return;
    }

    const ext = path.extname(resolved.filePath).toLowerCase();
    if (resolved.isIndex) {
      let html;
      try {
        html = await fs.promises.readFile(resolved.filePath, 'utf8');
      } catch {
        sendJson(res, 404, { ok: false, error: 'NOT_FOUND' });
        return;
      }
      const body = injectCspOrigin(html, config.upstreamOrigin.origin);
      res.writeHead(200, {
        'Content-Type': contentTypes['.html'],
        'Cache-Control': 'no-store',
        'Content-Length': Buffer.byteLength(body),
      });
      res.end(req.method === 'HEAD' ? undefined : body);
      return;
    }

    res.writeHead(200, {
      'Content-Type': contentTypes[ext] || 'application/octet-stream',
      'Cache-Control': 'public, max-age=3600',
      'Content-Length': resolved.stat.size,
    });
    if (req.method === 'HEAD') {
      res.end();
      return;
    }
    const stream = fs.createReadStream(resolved.filePath);
    stream.on('error', () => {
      if (!res.headersSent) sendJson(res, 404, { ok: false, error: 'NOT_FOUND' });
      else res.destroy();
    });
    res.on('close', () => stream.destroy());
    stream.pipe(res);
  };
}

function forwardToUpstream(config, req, res, targetPath, { injectOriginVerify }) {
  const transport = config.upstreamOrigin.protocol === 'https:' ? https : http;
  const upstreamPort = config.upstreamOrigin.port || (transport === https ? 443 : 80);

  const headers = stripHopByHopHeaders(req.headers, req.headers.connection);
  if (injectOriginVerify) {
    if (req.headers.host && !headers['x-forwarded-host']) {
      headers['x-forwarded-host'] = req.headers.host;
    }
    if (!headers['x-forwarded-proto']) {
      headers['x-forwarded-proto'] = 'http';
    }
  }
  headers.host = config.upstreamOrigin.host;
  delete headers['x-origin-verify'];
  if (injectOriginVerify && config.originVerifySecret) {
    headers['x-origin-verify'] = config.originVerifySecret;
  }

  const proxyReq = transport.request(
    {
      hostname: config.upstreamHostname,
      port: upstreamPort,
      path: targetPath,
      method: req.method,
      headers,
      timeout: 60000,
    },
    (proxyRes) => {
      const responseHeaders = stripHopByHopHeaders(proxyRes.headers, proxyRes.headers.connection);
      res.writeHead(proxyRes.statusCode || 502, responseHeaders);
      proxyRes.on('error', () => res.destroy());
      proxyRes.pipe(res);
    },
  );

  proxyReq.on('timeout', () => proxyReq.destroy(new Error('upstream timeout')));
  proxyReq.on('error', () => {
    if (!res.headersSent) sendJson(res, 502, { ok: false, error: 'BAD_GATEWAY' });
    else res.destroy();
  });
  req.on('error', () => proxyReq.destroy());
  res.on('close', () => {
    proxyReq.destroy();
  });
  req.pipe(proxyReq);
}

function createApiProxyHandler(config) {
  return function proxyApi(req, res, rawUrl) {
    const queryIndex = rawUrl.indexOf('?');
    const rawPathname = queryIndex === -1 ? rawUrl : rawUrl.slice(0, queryIndex);
    const rawSearch = queryIndex === -1 ? '' : rawUrl.slice(queryIndex);

    if (/[\0\\]/.test(rawPathname) || /%2f|%5c/i.test(rawPathname)) {
      sendJson(res, 400, { ok: false, error: 'BAD_REQUEST' });
      return;
    }

    let pathname;
    try {
      pathname = decodeURIComponent(rawPathname);
    } catch {
      sendJson(res, 400, { ok: false, error: 'BAD_REQUEST' });
      return;
    }

    if (isInvalidDecodedPath(pathname) || hasDotOrEmptySegments(pathname)) {
      sendJson(res, 400, { ok: false, error: 'BAD_REQUEST' });
      return;
    }
    if (pathname !== '/api' && !pathname.startsWith('/api/')) {
      sendJson(res, 400, { ok: false, error: 'BAD_REQUEST' });
      return;
    }

    const targetPath = `/restapis/${config.apiId}/${config.stage}/_user_request_${rawPathname}${rawSearch}`;
    forwardToUpstream(config, req, res, targetPath, { injectOriginVerify: true });
  };
}

function createCognitoProxyHandler(config) {
  return function proxyCognito(req, res) {
    if (req.method !== 'POST') {
      sendJson(res, 405, { ok: false, error: 'METHOD_NOT_ALLOWED' }, { Allow: 'POST' });
      return;
    }
    const contentType = typeof req.headers['content-type'] === 'string' ? req.headers['content-type'].trim().toLowerCase() : '';
    if (!contentType.startsWith('application/x-amz-json-1.1')) {
      sendJson(res, 400, { ok: false, error: 'BAD_REQUEST' });
      return;
    }
    const target = typeof req.headers['x-amz-target'] === 'string' ? req.headers['x-amz-target'].trim() : '';
    if (!target.startsWith('AWSCognitoIdentityProviderService.')) {
      sendJson(res, 400, { ok: false, error: 'BAD_REQUEST' });
      return;
    }
    forwardToUpstream(config, req, res, '/', { injectOriginVerify: false });
  };
}

export function createFlociServer(options = {}) {
  const config = resolveConfig(options);
  const serveStatic = createStaticHandler(config);
  const proxyApi = createApiProxyHandler(config);
  const proxyCognito = createCognitoProxyHandler(config);

  const server = http.createServer((req, res) => {
    const rawUrl = req.url || '/';
    const queryIndex = rawUrl.indexOf('?');
    const rawPathname = queryIndex === -1 ? rawUrl : rawUrl.slice(0, queryIndex);

    if (rawPathname === '/__floci/cognito') {
      proxyCognito(req, res);
      return;
    }
    if (
      rawPathname === '/api' ||
      rawPathname.startsWith('/api/') ||
      /^\/api(?:%2f|%5c|\\)/i.test(rawPathname)
    ) {
      proxyApi(req, res, rawUrl);
      return;
    }
    serveStatic(req, res, rawPathname).catch(() => {
      sendJson(res, 500, { ok: false, error: 'INTERNAL_ERROR' });
    });
  });
  server.flociConfig = config;
  return server;
}

const isMain = Boolean(process.argv[1]) && path.resolve(process.argv[1]) === import.meta.filename;

if (isMain) {
  try {
    const server = createFlociServer();
    const { host, port } = server.flociConfig;
    server.on('error', (err) => {
      console.error(err instanceof Error ? err.message : String(err));
      process.exit(1);
    });
    server.listen(port, host, () => {
      const address = server.address();
      const boundPort = typeof address === 'object' && address !== null ? address.port : port;
      console.log(`listening on http://${formatUrlHost(host)}:${boundPort}`);
    });
  } catch (err) {
    console.error(err instanceof Error ? err.message : String(err));
    process.exit(1);
  }
}
