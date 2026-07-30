import { after, type NextRequest, NextResponse } from "next/server"

import { createClient } from "@/lib/supabase/server"
import { safeRedirectPath } from "@/lib/redirect-path"
import { getPostHogClient } from "@/lib/posthog-server"

export async function GET(request: NextRequest) {
  const code = request.nextUrl.searchParams.get("code")
  if (code) {
    const supabase = await createClient()
    const { error } = await supabase.auth.exchangeCodeForSession(code)
    if (!error) {
      const { data } = await supabase.auth.getUser()
      const next = safeRedirectPath(request.nextUrl.searchParams.get("next"))
      if (!data.user || data.user.app_metadata.provider !== "google") {
        await supabase.auth.signOut()
        return NextResponse.redirect(
          new URL("/login?oauth=failed", request.url)
        )
      }
      const posthog = getPostHogClient()
      if (posthog) {
        posthog.identify({
          distinctId: data.user.id,
          properties: { email: data.user.email },
        })
        posthog.capture({
          distinctId: data.user.id,
          event: "google_oauth_completed",
          properties: {
            provider: "google",
            email_otp_verified: Boolean(
              data.user.app_metadata.email_otp_verified
            ),
          },
        })
        if (data.user.app_metadata.email_otp_verified) {
          posthog.capture({
            distinctId: data.user.id,
            event: "user_signed_in",
          })
        }
        after(async () => {
          await posthog.shutdown().catch(() => undefined)
        })
      }
      if (!data.user.app_metadata.email_otp_verified) {
        const verification = new URL("/verify-email", request.url)
        verification.searchParams.set("next", next)
        return NextResponse.redirect(verification)
      }
      return NextResponse.redirect(new URL(next, request.url))
    }
  }

  return NextResponse.redirect(new URL("/login?oauth=failed", request.url))
}
