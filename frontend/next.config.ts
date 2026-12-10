import type { NextConfig } from "next";
import createNextIntlPlugin from "next-intl/plugin";

const withNextIntl = createNextIntlPlugin("./i18n/request.ts");

const isDev = process.env.NODE_ENV === "development";

// Presigned playback is virtual-hosted S3 in eu-north-1:
//   https://<bucket>.s3.eu-north-1.amazonaws.com/<key>
// A CSP host wildcard covers one label only, so `*.amazonaws.com` matches
// `s3.amazonaws.com` and misses `bucket.s3.eu-north-1.amazonaws.com`. The
// browser then blocks <video>/<audio> and reports no supported sources.
const s3Origins = [
  "https://*.amazonaws.com",
  "https://*.s3.amazonaws.com",
  "https://s3.amazonaws.com",
  "https://*.s3.eu-north-1.amazonaws.com",
  "https://s3.eu-north-1.amazonaws.com",
].join(" ");

// Pages are prerendered (static shell + streamed content), which rules out
// per-request nonces: scripts are restricted to this origin instead. Payment
// pages are hosted by Stripe, reached by top-level navigation only.
const contentSecurityPolicy = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${isDev ? " 'unsafe-eval'" : ""}`,
  "style-src 'self' 'unsafe-inline'",
  `img-src 'self' blob: data: ${s3Origins}`,
  // data: is the silent MP3 Remotion mounts on its shared <audio> tags.
  // Without it those tags are blocked, playback retries, and the clip never starts.
  `media-src 'self' blob: data: ${s3Origins}`,
  "font-src 'self'",
  // hls.js demuxes MPEG-TS in a blob worker. Without this it falls back to the
  // main thread and a live preview stalls the tab.
  "worker-src 'self' blob:",
  `connect-src 'self' ${s3Origins}${isDev ? " ws:" : ""}`,
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self' https://checkout.stripe.com https://billing.stripe.com",
  "frame-ancestors 'none'",
  ...(isDev ? [] : ["upgrade-insecure-requests"]),
].join("; ");

const securityHeaders = [
  { key: "Content-Security-Policy", value: contentSecurityPolicy },
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=(), payment=()" },
  { key: "Strict-Transport-Security", value: "max-age=63072000; includeSubDomains" },
];

const nextConfig: NextConfig = {
  cacheComponents: true,
  partialPrefetching: true,
  poweredByHeader: false,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  async headers() {
    return [
      { source: "/(.*)", headers: securityHeaders },
      // These pages carry a single-use token in their URL: never sent as a referrer.
      {
        source: "/(reset-password|verify-email)",
        headers: [{ key: "Referrer-Policy", value: "no-referrer" }],
      },
    ];
  },
  async rewrites() {
    // Local: memorable /rtmp resolve is served by the API process.
    const api = process.env.API_INTERNAL_URL;
    if (!api) {
      return [];
    }
    return [{ source: "/rtmp", destination: `${api.replace(/\/$/, "")}/rtmp` }];
  },
};

export default withNextIntl(nextConfig);
