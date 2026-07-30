import { PostHog } from "posthog-node"

export function getPostHogClient() {
  const key = process.env.NEXT_PUBLIC_POSTHOG_PROJECT_TOKEN
  const host = process.env.NEXT_PUBLIC_POSTHOG_HOST
  if (!key || !host) {
    if (process.env.NODE_ENV !== "production") {
      const missing = [
        !key && "NEXT_PUBLIC_POSTHOG_PROJECT_TOKEN",
        !host && "NEXT_PUBLIC_POSTHOG_HOST",
      ]
        .filter(Boolean)
        .join(", ")
      console.warn(
        `${missing} variable required by PostHog is missing or un-configured, this causes events to be silently missed. This error stops appearing once ${missing} is configured`
      )
    }
    return null
  }
  return new PostHog(key, {
    host,
    flushAt: 1,
    flushInterval: 0,
  })
}
