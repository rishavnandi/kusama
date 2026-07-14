import { redirect } from "next/navigation"

import { login } from "@/app/auth/actions"
import { AuthScreen } from "@/components/auth/auth-screen"
import { createClient } from "@/lib/supabase/server"

export default async function LoginPage() {
  const supabase = await createClient()
  const { data } = await supabase.auth.getUser()
  if (data.user) redirect("/datasets/new")
  return <AuthScreen action={login} mode="login" />
}
