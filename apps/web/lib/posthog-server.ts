import { PostHog } from "posthog-node"

export function getPostHogClient() {
  const key = process.env.NEXT_PUBLIC_POSTHOG_PROJECT_TOKEN
  const host = process.env.NEXT_PUBLIC_POSTHOG_HOST
  if (!key || !host) return null
  return new PostHog(key, {
    host,
    flushAt: 1,
    flushInterval: 0,
  })
}
