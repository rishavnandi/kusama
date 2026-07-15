"use server"

import { redirect } from "next/navigation"

import { createClient } from "@/lib/supabase/server"

export type AuthState = { error?: string } | undefined

function credentials(formData: FormData) {
  const email = String(formData.get("email") ?? "")
    .trim()
    .toLowerCase()
  const password = String(formData.get("password") ?? "")
  if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
    return { error: "Enter a valid email." }
  }
  if (password.length < 6) {
    return { error: "Password must be at least 6 characters." }
  }
  return { email, password }
}

export async function login(
  _state: AuthState,
  formData: FormData
): Promise<AuthState> {
  const values = credentials(formData)
  if ("error" in values) return values

  const supabase = await createClient()
  const { error } = await supabase.auth.signInWithPassword(values)
  if (error) return { error: "Email or password is incorrect." }
  redirect("/datasets/new")
}

export async function signup(
  _state: AuthState,
  formData: FormData
): Promise<AuthState> {
  const values = credentials(formData)
  if ("error" in values) return values

  const supabase = await createClient()
  const { data, error } = await supabase.auth.signUp(values)
  if (error) return { error: "Unable to create account. Please try again." }
  if (!data.session) {
    return { error: "Email confirmations must be disabled for this auth flow." }
  }
  redirect("/datasets/new")
}

export async function logout() {
  const supabase = await createClient()
  await supabase.auth.signOut()
  redirect("/login")
}
