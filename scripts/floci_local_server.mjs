import fs from "node:fs";
import http from "node:http";
import path from "node:path";

const apiId = process.env.FLOCI_REST_API_ID;
if (!apiId) {
  console.error("FLOCI_REST_API_ID environment variable must be set to proxy /api/*");
  process.exit(1);
}

const stage = process.env.STAGE || "v1";
const host = process.env.HOST || "127.0.0.1";
const port = Number(process.env.PORT || "4173");
const staticDir = path.resolve(process.env.STATIC_DIR || "frontend/dist");
const upstreamOrigin = new URL(process.env.FLOCI_ENDPOINT_URL || "http://127.0.0.1:4566");

const contentTypes = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
  ".ico": "image/x-icon",
  ".woff": "font/woff",
  ".woff2": "font/woff2",
  ".map": "application/json; charset=utf-8",
  ".webmanifest": "application/manifest+json",
};

function sendJson(res, statusCode, payload) {
  res.writeHead(statusCode, { "Content-Type": "application/json" });
  res.end(JSON.stringify(payload));
}

function isFile(filePath) {
  try {
    return fs.statSync(filePath).isFile();
  } catch {
    return false;
  }
}

function serveStatic(req, res, pathname) {
  let decoded;
  try {
    decoded = decodeURIComponent(pathname);
  } catch {
    sendJson(res, 400, { ok: false, error: "BAD_REQUEST" });
    return;
  }
  const candidate = path.resolve(staticDir, `.${decoded}`);
  if (!candidate.startsWith(staticDir + path.sep) && candidate !== staticDir) {
    sendJson(res, 403, { ok: false, error: "FORBIDDEN" });
    return;
  }
  const indexFile = path.join(staticDir, "index.html");
  let filePath = candidate;
  if (!isFile(filePath)) {
    const requestedExt = path.extname(decoded).toLowerCase();
    // Returning index.html for missing hashed assets breaks module scripts silently.
    if (requestedExt && requestedExt !== ".html") {
      sendJson(res, 404, { ok: false, error: "NOT_FOUND" });
      return;
    }
    if (!isFile(indexFile)) {
      sendJson(res, 404, { ok: false, error: "NOT_FOUND" });
      return;
    }
    filePath = indexFile;
  }
  const ext = path.extname(filePath).toLowerCase();
  const stream = fs.createReadStream(filePath);
  stream.on("open", () => {
    if (!res.headersSent) {
      res.writeHead(200, { "Content-Type": contentTypes[ext] || "application/octet-stream" });
    }
    stream.pipe(res);
  });
  stream.on("error", () => {
    if (!res.headersSent) {
      sendJson(res, 404, { ok: false, error: "NOT_FOUND" });
    } else {
      res.destroy();
    }
  });
  res.on("close", () => {
    stream.destroy();
  });
}

function proxyApi(req, res, reqUrl) {
  const targetPath = `/restapis/${apiId}/${stage}/_user_request_${reqUrl}`;
  const headers = { ...req.headers, host: upstreamOrigin.host };
  delete headers.connection;
  const proxyReq = http.request(
    {
      hostname: upstreamOrigin.hostname,
      port: upstreamOrigin.port || 80,
      path: targetPath,
      method: req.method,
      headers,
      timeout: 60000,
    },
    (proxyRes) => {
      const responseHeaders = { ...proxyRes.headers };
      delete responseHeaders.connection;
      res.writeHead(proxyRes.statusCode || 502, responseHeaders);
      proxyRes.on("error", () => {
        res.destroy();
      });
      proxyRes.pipe(res);
    },
  );
  proxyReq.on("timeout", () => {
    proxyReq.destroy(new Error("upstream timeout"));
  });
  proxyReq.on("error", () => {
    if (!res.headersSent) {
      sendJson(res, 502, { ok: false, error: "BAD_GATEWAY" });
    } else {
      res.destroy();
    }
  });
  req.on("error", () => {
    proxyReq.destroy();
  });
  req.pipe(proxyReq);
}

const server = http.createServer((req, res) => {
  const rawUrl = req.url || "/";
  const pathname = rawUrl.split("?", 1)[0];
  if (pathname === "/api" || pathname.startsWith("/api/")) {
    proxyApi(req, res, rawUrl.startsWith("/") ? rawUrl : `/${rawUrl}`);
    return;
  }
  serveStatic(req, res, pathname);
});

server.listen(port, host, () => {
  const address = server.address();
  const boundPort = typeof address === "object" && address !== null ? address.port : port;
  console.log(`listening on http://127.0.0.1:${boundPort}`);
});
