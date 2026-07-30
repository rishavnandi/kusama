import posthog from "posthog-js"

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
} else {
  try {
    posthog.init(key, {
      api_host: host,
      defaults: "2026-01-30",
      autocapture: false,
      disable_session_recording: true,
      capture_exceptions: true,
      debug: process.env.NODE_ENV === "development",
    })
  } catch (error) {
    console.warn("PostHog initialization failed", error)
  }
}
