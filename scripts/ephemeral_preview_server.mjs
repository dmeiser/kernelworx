import fs from 'node:fs';
import http from 'node:http';
import https from 'node:https';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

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

const hopByHopHeaders = [
  'connection',
  'keep-alive',
  'proxy-authenticate',
  'proxy-authorization',
  'te',
  'trailer',
  'transfer-encoding',
  'upgrade',
];

function nonEmpty(value) {
  return typeof value === 'string' && value.trim().length > 0 ? value.trim() : undefined;
}

function stripBrackets(hostname) {
  return hostname.startsWith('[') && hostname.endsWith(']') ? hostname.slice(1, -1) : hostname;
}

function sendJson(res, statusCode, payload) {
  if (res.headersSent || res.writableEnded || res.destroyed) {
    res.destroy();
    return;
  }
  res.writeHead(statusCode, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
  res.end(JSON.stringify(payload));
}

export function mergeImgSrcCsp(content, origins) {
  let hasImgSrc = false;
  const directives = content
    .split(';')
    .map((part) => part.trim())
    .filter(Boolean)
    .map((directive) => {
      const tokens = directive.split(/\s+/);
      if (tokens[0].toLowerCase() !== 'img-src') return directive;
      hasImgSrc = true;
      for (const origin of origins) {
        if (!tokens.includes(origin)) tokens.push(origin);
      }
      return tokens.join(' ');
    });
  if (!hasImgSrc) {
    directives.push(`img-src 'self' ${origins.join(' ')}`);
  }
  return `${directives.join('; ')};`;
}

export function injectImgSrcCsp(html, origins) {
  const metaPattern = /<meta\b[^>]*>/gi;
  let match;
  while ((match = metaPattern.exec(html)) !== null) {
    const tag = match[0];
    if (!/http-equiv\s*=\s*["']?content-security-policy["']?/i.test(tag)) continue;
    const contentPattern = /content\s*=\s*("([^"]*)"|'([^']*)')/i;
    if (!contentPattern.test(tag)) continue;
    const updatedTag = tag.replace(contentPattern, (_full, _quoted, doubleValue, singleValue) => {
      const value = doubleValue !== undefined ? doubleValue : singleValue;
      return `content="${mergeImgSrcCsp(value || '', origins)}"`;
    });
    return html.slice(0, match.index) + updatedTag + html.slice(match.index + tag.length);
  }
  const meta = `<meta http-equiv="Content-Security-Policy" content="img-src 'self' ${origins.join(' ')};">`;
  if (/<head\b[^>]*>/i.test(html)) {
    return html.replace(/<head\b[^>]*>/i, (headTag) => `${headTag}${meta}`);
  }
  return `${meta}${html}`;
}

export function resolveConfig(options = {}) {
  const rawHost = options.host ?? nonEmpty(process.env.EPHEMERAL_PREVIEW_HOST) ?? 'localhost';
  const port = Number(options.port ?? nonEmpty(process.env.EPHEMERAL_PREVIEW_PORT) ?? nonEmpty(process.env.PORT) ?? 4173);
  const staticDir = path.resolve(options.staticDir ?? nonEmpty(process.env.EPHEMERAL_PREVIEW_STATIC_DIR) ?? path.join(repoRoot, 'frontend/dist'));
  const rawApiEndpoint =
    options.apiEndpoint ?? nonEmpty(process.env.TEST_API_ENDPOINT) ?? nonEmpty(process.env.VITE_API_ENDPOINT);
  const exportsBucket = nonEmpty(options.exportsBucket ?? process.env.EXPORTS_BUCKET);

  if (typeof rawHost !== 'string' || !rawHost) {
    throw new Error('host must be a non-empty string');
  }
  if (!Number.isInteger(port) || port < 0 || port > 65535) {
    throw new Error('port must be an integer between 0 and 65535');
  }

  let upstreamUrl = null;
  let basePath = '';
  if (nonEmpty(rawApiEndpoint)) {
    const cleaned = rawApiEndpoint.replace(/\/+$/, '');
    const stripped = cleaned.endsWith('/api') ? cleaned.slice(0, -4) : cleaned;
    upstreamUrl = new URL(stripped);
    if (upstreamUrl.protocol !== 'http:' && upstreamUrl.protocol !== 'https:') {
      throw new Error('apiEndpoint protocol must be http: or https:');
    }
    basePath = upstreamUrl.pathname.replace(/\/+$/, '');
  }

  if (exportsBucket !== undefined && !/^[a-z0-9][a-z0-9.-]{1,62}$/.test(exportsBucket)) {
    throw new Error('exportsBucket is not a valid S3 bucket name');
  }

  const cspOrigins = exportsBucket
    ? [
        `https://${exportsBucket}.s3.us-east-1.amazonaws.com`,
        `https://${exportsBucket}.s3.amazonaws.com`,
      ]
    : [];

  return {
    host: rawHost,
    port,
    staticDir,
    apiEndpoint: rawApiEndpoint,
    upstreamUrl,
    basePath,
    exportsBucket,
    cspOrigins,
  };
}

function stripHopByHop(rawHeaders, connectionHeader) {
  const blocked = new Set(hopByHopHeaders);
  const values = Array.isArray(connectionHeader) ? connectionHeader : [connectionHeader];
  for (const value of values) {
    if (typeof value !== 'string') continue;
    for (const token of value.split(',')) {
      const name = token.trim().toLowerCase();
      if (name) blocked.add(name);
    }
  }
  const headers = {};
  for (const [key, value] of Object.entries(rawHeaders)) {
    const lower = key.toLowerCase();
    if (!blocked.has(lower) && value !== undefined) headers[lower] = value;
  }
  return headers;
}

function invalidDecodedPath(decoded) {
  return (
    decoded.includes('\0') ||
    decoded.includes('\\') ||
    /[\x00-\x1f\x7f]/.test(decoded) ||
    decoded.includes('//') ||
    decoded.split('/').some((segment) => segment === '.' || segment === '..')
  );
}

function isApiPath(rawPathname) {
  return (
    rawPathname === '/api' ||
    rawPathname.startsWith('/api/') ||
    /^\/api(?:%2f|%5c|\\)/i.test(rawPathname)
  );
}

function forwardToUpstream(config, req, res, rawPathname, rawSearch) {
  if (!config.upstreamUrl) {
    sendJson(res, 502, { ok: false, error: 'UPSTREAM_NOT_CONFIGURED' });
    return;
  }
  const upstreamUrl = config.upstreamUrl;
  const transport = upstreamUrl.protocol === 'https:' ? https : http;
  const headers = stripHopByHop(req.headers, req.headers.connection);
  headers.host = upstreamUrl.host;
  delete headers['x-origin-verify'];
  delete headers['x-forwarded-host'];
  delete headers['x-forwarded-proto'];

  const targetPath = `${config.basePath}${rawPathname}${rawSearch}`;
  const proxyReq = transport.request(
    {
      protocol: upstreamUrl.protocol,
      hostname: stripBrackets(upstreamUrl.hostname),
      port: upstreamUrl.port || (transport === https ? 443 : 80),
      path: targetPath,
      method: req.method,
      headers,
      timeout: 60000,
    },
    (proxyRes) => {
      const responseHeaders = stripHopByHop(proxyRes.headers, proxyRes.headers.connection);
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

function proxyApi(config, req, res, rawPathname, rawSearch) {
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
  if (invalidDecodedPath(pathname) || (pathname !== '/api' && !pathname.startsWith('/api/'))) {
    sendJson(res, 400, { ok: false, error: 'BAD_REQUEST' });
    return;
  }
  forwardToUpstream(config, req, res, rawPathname, rawSearch);
}

async function serveIndex(config, req, res, rootReal) {
  const indexPath = path.join(rootReal, 'index.html');
  let html;
  try {
    html = await fs.promises.readFile(indexPath, 'utf8');
  } catch {
    sendJson(res, 404, { ok: false, error: 'NOT_FOUND' });
    return;
  }
  if (config.cspOrigins.length > 0) {
    html = injectImgSrcCsp(html, config.cspOrigins);
  }
  const body = Buffer.from(html, 'utf8');
  res.writeHead(200, {
    'Content-Type': contentTypes['.html'],
    'Cache-Control': 'no-cache, no-store, must-revalidate',
    'Content-Length': body.length,
  });
  res.end(req.method === 'HEAD' ? undefined : body);
}

async function serveStatic(config, req, res, rawPathname) {
  if (req.method !== 'GET' && req.method !== 'HEAD') {
    sendJson(res, 405, { ok: false, error: 'METHOD_NOT_ALLOWED' });
    return;
  }
  let decoded;
  try {
    decoded = decodeURIComponent(rawPathname);
  } catch {
    sendJson(res, 400, { ok: false, error: 'BAD_REQUEST' });
    return;
  }
  if (invalidDecodedPath(decoded)) {
    sendJson(res, 400, { ok: false, error: 'BAD_REQUEST' });
    return;
  }

  let rootReal;
  try {
    rootReal = await fs.promises.realpath(config.staticDir);
  } catch {
    sendJson(res, 404, { ok: false, error: 'NOT_FOUND' });
    return;
  }
  const candidate = path.resolve(rootReal, `.${decoded}`);
  if (candidate !== rootReal && !candidate.startsWith(rootReal + path.sep)) {
    sendJson(res, 403, { ok: false, error: 'FORBIDDEN' });
    return;
  }

  let filePath = candidate;
  let isFile = false;
  try {
    const stat = await fs.promises.stat(candidate);
    isFile = stat.isFile();
  } catch {
    isFile = false;
  }

  if (isFile) {
    try {
      const realFile = await fs.promises.realpath(filePath);
      if (realFile !== rootReal && !realFile.startsWith(rootReal + path.sep)) {
        sendJson(res, 403, { ok: false, error: 'FORBIDDEN' });
        return;
      }
      filePath = realFile;
    } catch {
      sendJson(res, 404, { ok: false, error: 'NOT_FOUND' });
      return;
    }
  } else {
    const segments = decoded.split('/');
    const lastSegment = segments[segments.length - 1];
    if (decoded === '/' || decoded.endsWith('/') || lastSegment.indexOf('.') === -1) {
      await serveIndex(config, req, res, rootReal);
      return;
    }
    sendJson(res, 404, { ok: false, error: 'NOT_FOUND' });
    return;
  }

  if (path.basename(filePath) === 'index.html') {
    await serveIndex(config, req, res, rootReal);
    return;
  }

  const ext = path.extname(filePath).toLowerCase();
  const stat = await fs.promises.stat(filePath);
  res.writeHead(200, {
    'Content-Type': contentTypes[ext] || 'application/octet-stream',
    'Cache-Control': 'public, max-age=3600',
    'Content-Length': stat.size,
  });
  if (req.method === 'HEAD') {
    res.end();
    return;
  }
  const stream = fs.createReadStream(filePath);
  stream.on('error', () => {
    if (!res.headersSent) sendJson(res, 404, { ok: false, error: 'NOT_FOUND' });
    else res.destroy();
  });
  res.on('close', () => stream.destroy());
  stream.pipe(res);
}

export function createPreviewServer(options = {}) {
  const config = resolveConfig(options);
  const server = http.createServer((req, res) => {
    const rawUrl = req.url || '/';
    const queryIndex = rawUrl.indexOf('?');
    const rawPathname = queryIndex === -1 ? rawUrl : rawUrl.slice(0, queryIndex);
    const rawSearch = queryIndex === -1 ? '' : rawUrl.slice(queryIndex);

    if (isApiPath(rawPathname)) {
      proxyApi(config, req, res, rawPathname, rawSearch);
      return;
    }
    serveStatic(config, req, res, rawPathname).catch(() => {
      sendJson(res, 500, { ok: false, error: 'INTERNAL_ERROR' });
    });
  });
  server.previewConfig = config;
  return server;
}

const isMain = Boolean(process.argv[1]) && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);

if (isMain) {
  try {
    const server = createPreviewServer();
    const { host, port } = server.previewConfig;
    server.on('error', (err) => {
      console.error(err instanceof Error ? err.message : String(err));
      process.exit(1);
    });
    server.listen(port, host, () => {
      const address = server.address();
      const boundPort = typeof address === 'object' && address !== null ? address.port : port;
      const formattedHost = host.includes(':') ? `[${host}]` : host;
      console.log(`listening on http://${formattedHost}:${boundPort}`);
    });
  } catch (err) {
    console.error(err instanceof Error ? err.message : String(err));
    process.exit(1);
  }
}
