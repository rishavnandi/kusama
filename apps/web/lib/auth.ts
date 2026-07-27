import { redirect } from "next/navigation"

import { createClient } from "@/lib/supabase/server"

export async function requireUser() {
  const supabase = await createClient()
  const {
    data: { user },
  } = await supabase.auth.getUser()

  if (!user) redirect("/login")
  if (user.app_metadata.provider !== "google") {
    await supabase.auth.signOut()
    redirect("/login")
  }
  if (!user.app_metadata.email_otp_verified) {
    redirect("/verify-email")
  }

  const {
    data: { session },
  } = await supabase.auth.getSession()
  // A missing session after getUser() means the auth cookies changed mid-request.
  if (!session) redirect("/login")

  return { user, accessToken: session.access_token }
}
