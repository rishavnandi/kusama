import { createClient } from "@/lib/supabase/client"

export async function authenticatedFetch(
  input: string,
  init: RequestInit = {}
) {
  const supabase = createClient()
  const {
    data: { session },
  } = await supabase.auth.getSession()
  if (!session) throw new Error("Your session has expired. Sign in again.")

  const headers = new Headers(init.headers)
  headers.set("authorization", `Bearer ${session.access_token}`)
  return fetch(input, { ...init, headers })
}
