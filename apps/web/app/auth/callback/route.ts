import { type NextRequest, NextResponse } from "next/server"

import { createClient } from "@/lib/supabase/server"

function safeNext(request: NextRequest) {
  const next = request.nextUrl.searchParams.get("next") ?? "/overview"
  return next.startsWith("/") &&
    !next.startsWith("//") &&
    !next.includes("\\")
    ? next
    : "/overview"
}

export async function GET(request: NextRequest) {
  const code = request.nextUrl.searchParams.get("code")
  if (code) {
    const supabase = await createClient()
    const { error } = await supabase.auth.exchangeCodeForSession(code)
    if (!error) {
      return NextResponse.redirect(new URL(safeNext(request), request.url))
    }
  }

  return NextResponse.redirect(new URL("/login?oauth=failed", request.url))
}
