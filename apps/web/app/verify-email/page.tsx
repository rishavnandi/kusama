import { redirect } from "next/navigation"

import { EmailOtpForm } from "@/components/auth/email-otp-form"
import { safeRedirectPath } from "@/lib/redirect-path"
import { createClient } from "@/lib/supabase/server"

export default async function VerifyEmailPage({
  searchParams,
}: {
  searchParams: Promise<{ next?: string | string[] }>
}) {
  const next = safeRedirectPath((await searchParams).next)
  const supabase = await createClient()
  const {
    data: { user },
  } = await supabase.auth.getUser()

  if (!user || user.app_metadata.provider !== "google") redirect("/login")
  if (user.app_metadata.email_otp_verified) redirect(next)

  return <EmailOtpForm email={user.email ?? ""} next={next} />
}
