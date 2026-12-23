const { createServer } = require('http');
const { createProxyServer } = require('http-proxy');
const { spawn } = require('child_process');
const fs = require('fs');
const path = require('path');

const BACKEND = process.env.API_PROXY_TARGET || 'http://localhost:8001';
const NEXT_PORT = parseInt(process.env.NEXT_INTERNAL_PORT || '3001', 10);
const PROXY_PORT = parseInt(process.env.PORT || '3000', 10);
// Set (by docker-compose) only when Caddy is in front. Otherwise the client talks to us directly
// and could claim any address in X-Forwarded-For, which the backend's login throttle relies on.
const TRUST_PROXY = process.env.TRUST_PROXY === 'true';
const FORWARDED_HEADERS = ['forwarded', 'x-real-ip', 'x-forwarded-for', 'x-forwarded-host', 'x-forwarded-port', 'x-forwarded-proto'];
// The only WebSocket route. An upgrade request skips Next and its route map, so nothing else
// (such as /metrics or /docs) may reach the backend this way.
const WS_PATHS = new Set(['/query/ws']);
const SHUTDOWN_GRACE_MS = 8000;

// The Docker image keeps the standalone build next to this file; `npm run build` leaves it in .next.
const nextEntry = ['standalone/server.js', '.next/standalone/server.js']
  .map((p) => path.join(__dirname, p))
  .find((p) => fs.existsSync(p));
if (!nextEntry) {
  console.error('No standalone Next build found. Run `npm run build` first.');
  process.exit(1);
}

// A standalone build leaves out its static files. The Dockerfile copies them in; after a local
// `npm run build` nothing has, and every script and stylesheet would be a 404.
const localBuild = path.join(__dirname, '.next', 'standalone');
if (nextEntry.startsWith(localBuild + path.sep)) {
  for (const [from, to] of [['.next/static', '.next/static'], ['public', 'public']]) {
    const src = path.join(__dirname, from);
    const dest = path.join(localBuild, to);
    if (!fs.existsSync(src)) continue;
    fs.rmSync(dest, { recursive: true, force: true }); // drop files of an earlier build
    fs.cpSync(src, dest, { recursive: true });
  }
}

// As long as the slowest request the app makes (exam paper generation), like proxyTimeout in next.config.mjs.
const proxy = createProxyServer({ proxyTimeout: 300_000, timeout: 300_000 });

const nextServer = spawn(process.execPath, [nextEntry], {
  // Loopback: everything must come through this proxy.
  env: { ...process.env, PORT: String(NEXT_PORT), HOSTNAME: '127.0.0.1' },
  stdio: 'inherit',
});

let stopping = false;

nextServer.on('exit', (code, signal) => {
  if (stopping) process.exit(0);
  // Without Next we could only answer 502. Exit, so that Docker restarts the container.
  console.error(`Next.js server exited (${signal || code})`);
  process.exit(1);
});

process.on('exit', () => nextServer.kill());

proxy.on('error', (err, req, res) => {
  console.error(`Proxy error for ${req.method} ${req.url.split('?')[0]}: ${err.code || err.message}`);
  if (!res.writeHead) {
    res.destroy(); // a WebSocket: res is the raw socket
  } else if (res.headersSent) {
    res.destroy(); // part of the answer is out; cut it off rather than append to it
  } else {
    res.writeHead(502, { 'Content-Type': 'text/plain' });
    res.end('Bad Gateway');
  }
});

function setForwardedHeaders(req) {
  const h = req.headers;
  if (!TRUST_PROXY) for (const name of FORWARDED_HEADERS) delete h[name];
  // http-proxy's own xfwd option would write IPv4 clients as ::ffff:a.b.c.d, which the backend
  // doesn't recognise as one of its trusted proxies.
  const client = (req.socket.remoteAddress || '').replace(/^::ffff:/, '');
  h['x-forwarded-for'] = h['x-forwarded-for'] ? `${h['x-forwarded-for']}, ${client}` : client;
  h['x-forwarded-proto'] ||= 'http';
  h['x-forwarded-host'] ||= h.host || '';
}

const server = createServer((req, res) => {
  setForwardedHeaders(req);
  proxy.web(req, res, { target: `http://127.0.0.1:${NEXT_PORT}` });
});

server.on('upgrade', (req, socket, head) => {
  // A client that disappears mid-handshake emits 'error'; unhandled, that would end the process.
  socket.on('error', () => socket.destroy());
  if (!WS_PATHS.has(req.url.split('?')[0]) || (req.headers.upgrade || '').toLowerCase() !== 'websocket') {
    socket.end('HTTP/1.1 404 Not Found\r\nConnection: close\r\nContent-Length: 0\r\n\r\n');
    return;
  }
  setForwardedHeaders(req);
  proxy.ws(req, socket, head, { target: BACKEND });
});

server.listen(PROXY_PORT, () => {
  console.log(`> Proxy ready on http://localhost:${PROXY_PORT} (Next.js: ${NEXT_PORT}, backend: ${BACKEND})`);
});

function shutdown() {
  if (stopping) return;
  stopping = true;
  // Finish requests in progress, then stop Next, whose exit ends this process.
  server.close(() => nextServer.kill());
  server.closeIdleConnections();
  setTimeout(() => process.exit(0), SHUTDOWN_GRACE_MS).unref();
}
process.on('SIGTERM', shutdown);
process.on('SIGINT', shutdown);
