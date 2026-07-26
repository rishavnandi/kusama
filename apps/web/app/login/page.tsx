import { redirect } from "next/navigation"

import { signInWithGoogle } from "@/app/auth/actions"
import { AuthScreen } from "@/components/auth/auth-screen"
import { createClient } from "@/lib/supabase/server"

export default async function LoginPage() {
  const supabase = await createClient()
  const { data } = await supabase.auth.getUser()
  if (data.user?.app_metadata.provider === "google") {
    redirect(
      data.user.app_metadata.email_otp_verified
        ? "/overview"
        : "/verify-email"
    )
  }
  if (data.user) await supabase.auth.signOut()
  return <AuthScreen action={signInWithGoogle} intent="login" />
}
