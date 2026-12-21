import { readFileSync } from 'node:fs';

/** @type {import('next').NextConfig} */
const BACKEND = process.env.API_PROXY_TARGET || 'http://localhost:8001';

// Same route map the production Caddyfile uses; see backend-routes.json.
const routes = JSON.parse(readFileSync(new URL('./backend-routes.json', import.meta.url), 'utf8'));

const nextConfig = {
  output: 'standalone',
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
