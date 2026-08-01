import type { NextConfig } from "next"

const isDevelopment = process.env.NODE_ENV === "development"
const configuredOrigins = [
  process.env.NEXT_PUBLIC_API_URL,
  process.env.NEXT_PUBLIC_SUPABASE_URL,
  process.env.NEXT_PUBLIC_SUPABASE_STORAGE_URL,
  process.env.NEXT_PUBLIC_POSTHOG_HOST,
]
  .flatMap((value) => {
    if (!value) return []
    try {
      const url = new URL(value)
      return [url.origin, url.protocol === "https:" ? `wss://${url.host}` : `ws://${url.host}`]
    } catch {
      return []
    }
  })
  .concat(
    (() => {
      try {
        const url = new URL(process.env.NEXT_PUBLIC_SUPABASE_URL ?? "")
        if (!url.hostname.endsWith(".supabase.co")) return []
        url.hostname = url.hostname.replace(".supabase.co", ".storage.supabase.co")
        return [url.origin]
      } catch {
        return []
      }
    })(),
  )
  .join(" ")

const contentSecurityPolicy = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${isDevelopment ? " 'unsafe-eval'" : ""}`,
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' blob: data: https:",
  "font-src 'self' data:",
  `connect-src 'self'${configuredOrigins ? ` ${configuredOrigins}` : ""}`,
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "frame-ancestors 'none'",
  ...(isDevelopment ? [] : ["upgrade-insecure-requests"]),
].join("; ")

const nextConfig: NextConfig = {
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "Content-Security-Policy", value: contentSecurityPolicy },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "DENY" },
          {
            key: "Permissions-Policy",
            value: "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
          },
          ...(isDevelopment
            ? []
            : [
                {
                  key: "Strict-Transport-Security",
                  value: "max-age=63072000; includeSubDomains",
                },
              ]),
        ],
      },
    ]
  },
}

export default nextConfig
