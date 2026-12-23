import { readFileSync } from 'node:fs';

/** @type {import('next').NextConfig} */
const BACKEND = process.env.API_PROXY_TARGET || 'http://localhost:8001';

// Same route map the production Caddyfile uses; see backend-routes.json.
const routes = JSON.parse(readFileSync(new URL('./backend-routes.json', import.meta.url), 'utf8'));

const isDev = process.env.NODE_ENV === 'development';

// 'unsafe-inline' scripts: the theme script in app/layout.tsx and the inline data Next puts in
// every page. Nonces would need a proxy.ts and make every page render per request. The policy still
// blocks scripts from other origins, and requests or images that would carry data to one.
// 'self' in connect-src covers the chat WebSocket on the same host. blob: is for image previews
// and for PDFs, which open in a tab that inherits this policy.
const csp = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${isDev ? " 'unsafe-eval'" : ''}`,
  "style-src 'self' 'unsafe-inline'", // KaTeX and React style attributes
  "img-src 'self' data: blob:",
  "font-src 'self' data:",
  `connect-src 'self'${isDev ? ' ws:' : ''}`,
  "object-src 'self' blob:",
  "frame-src 'self' blob:",
  "worker-src 'self' blob:",
  "base-uri 'self'",
  "form-action 'self'",
  "frame-ancestors 'self'",
].join('; ');

const EVERY_PATH = '/:path*';

const nextConfig = {
  output: 'standalone',
  poweredByHeader: false,
  headers: async () => [
    { source: EVERY_PATH, headers: [{ key: 'Content-Security-Policy', value: csp }] },
  ],
  typescript: {
    ignoreBuildErrors: false,
  },
  experimental: {
    // Rewrites proxy to the backend with a 30s default timeout, which cuts off
    // paper/quiz/flashcard generation in `next dev`. Match the longest client timeout.
    proxyTimeout: 300_000,
  },
  // Rewrites run after pages, so /admin/dashboard renders the page and only
  // the listed /admin API paths reach the backend.
  rewrites: async () => [
    ...routes.prefixes.map((p) => ({ source: `${p}/:path*`, destination: `${BACKEND}${p}/:path*` })),
    ...routes.exact.map((p) => ({ source: p, destination: `${BACKEND}${p}` })),
  ],
};

export default nextConfig;
