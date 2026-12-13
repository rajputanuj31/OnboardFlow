import type { NextConfig } from 'next';

// Where the OnboardFlow API runs. The browser only talks to this app: /api/* is proxied there,
// so the owner cookie stays first-party and answers stream over the same origin.
const API_URL = (process.env.API_URL ?? 'http://localhost:8000').replace(/\/$/, '');

const nextConfig: NextConfig = {
  poweredByHeader: false,
  // Gzip would buffer the answer stream; the hosting CDN compresses static assets anyway.
  compress: false,
  async rewrites() {
    return [{ source: '/api/:path*', destination: `${API_URL}/:path*` }];
  },
  async headers() {
    return [
      {
        source: '/:path*',
        headers: [
          { key: 'X-Content-Type-Options', value: 'nosniff' },
          { key: 'X-Frame-Options', value: 'DENY' },
          { key: 'Referrer-Policy', value: 'strict-origin-when-cross-origin' },
        ],
      },
    ];
  },
};

export default nextConfig;
