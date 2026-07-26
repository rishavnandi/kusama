import { redirect } from "next/navigation"

import { signInWithGoogle } from "@/app/auth/actions"
import { AuthScreen } from "@/components/auth/auth-screen"
import { createClient } from "@/lib/supabase/server"

export default async function SignupPage() {
  const supabase = await createClient()
  const { data } = await supabase.auth.getUser()
  if (data.user?.app_metadata.provider === "google") {
    redirect(
      data.user.app_metadata.email_otp_verified
        ? "/datasets/new"
        : "/verify-email?next=/datasets/new"
    )
  }
  if (data.user) await supabase.auth.signOut()
  return <AuthScreen action={signInWithGoogle} intent="signup" />
}
