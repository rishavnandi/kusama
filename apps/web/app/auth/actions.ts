"use server"

import { redirect } from "next/navigation"

import { createClient } from "@/lib/supabase/server"
import { safeRedirectPath } from "@/lib/redirect-path"

export type AuthState = { error?: string } | undefined

export async function signInWithGoogle(
  _state: AuthState,
  formData: FormData
): Promise<AuthState> {
  const appUrl = process.env.NEXT_PUBLIC_APP_URL ?? "http://localhost:3000"
  const next = safeRedirectPath(String(formData.get("next") ?? "/overview"))
  const supabase = await createClient()
  const { data, error } = await supabase.auth.signInWithOAuth({
    provider: "google",
    options: {
      redirectTo: `${appUrl}/auth/callback?next=${encodeURIComponent(next)}`,
    },
  })
  if (error || !data.url) {
    return { error: "Google sign-in could not be started. Please try again." }
  }
  redirect(data.url)
}

export async function logout() {
  const supabase = await createClient()
  await supabase.auth.signOut()
  redirect("/login")
}
