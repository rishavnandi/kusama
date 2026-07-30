"use client"

import { FormEvent, useCallback, useEffect, useRef, useState } from "react"
import { useRouter } from "next/navigation"
import posthog from "posthog-js"

import { BrandMark } from "@/components/brand-mark"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { authenticatedFetch } from "@/lib/api-client"
import { createClient } from "@/lib/supabase/client"
import { apiUrl } from "@/lib/datasets"

export function EmailOtpForm({ email, next }: { email: string; next: string }) {
  const router = useRouter()
  const requested = useRef(false)
  const [code, setCode] = useState("")
  const [sending, setSending] = useState(true)
  const [verifying, setVerifying] = useState(false)
  const [message, setMessage] = useState("Sending your verification code…")
  const [error, setError] = useState("")

  const sendCode = useCallback(async () => {
    setSending(true)
    setError("")
    try {
      const response = await authenticatedFetch(
        `${apiUrl}/auth/email-verification/send`,
        { method: "POST" }
      )
      const payload = await response.json()
      if (!response.ok) {
        throw new Error(payload.detail ?? "Unable to send verification code.")
      }
      if (payload.status === "verified") {
        await createClient().auth.refreshSession()
        router.replace(next)
        router.refresh()
        return
      }
      setMessage(`We sent a six-digit code to ${email}.`)
    } catch (reason) {
      setError(
        reason instanceof Error
          ? reason.message
          : "Unable to send verification code."
      )
    } finally {
      setSending(false)
    }
  }, [email, next, router])

  useEffect(() => {
    if (requested.current) return
    requested.current = true
    void sendCode()
  }, [sendCode])

  async function verify(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setVerifying(true)
    setError("")
    try {
      const response = await authenticatedFetch(
        `${apiUrl}/auth/email-verification/verify`,
        {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ code }),
        }
      )
      const payload = await response.json()
      if (!response.ok) {
        throw new Error(payload.detail ?? "The code could not be verified.")
      }
      const { data: sessionData } = await createClient().auth.refreshSession()
      if (sessionData.user) {
        posthog.identify(sessionData.user.id, { email })
        posthog.capture("email_otp_verified")
        posthog.capture("user_signed_in")
      }
      router.replace(next)
      router.refresh()
    } catch (reason) {
      setError(
        reason instanceof Error
          ? reason.message
          : "The code could not be verified."
      )
    } finally {
      setVerifying(false)
    }
  }

  return (
    <main className="grid min-h-svh place-items-center bg-background p-4">
      <section className="w-full max-w-md border bg-background">
        <header className="flex items-center gap-3 border-b p-5">
          <BrandMark className="size-6" />
          <p className="text-sm font-semibold tracking-[0.24em]">KUSAMA</p>
        </header>
        <div className="p-6 sm:p-8">
          <p className="font-mono text-[10px] text-primary">VERIFY EMAIL</p>
          <h1 className="mt-2 text-2xl font-medium">
            Enter your one-time code
          </h1>
          <p className="mt-2 text-sm leading-6 text-muted-foreground">
            {message}
          </p>
          <form className="mt-7 space-y-4" onSubmit={verify}>
            <Input
              aria-label="Six-digit verification code"
              autoComplete="one-time-code"
              inputMode="numeric"
              maxLength={6}
              pattern="[0-9]{6}"
              placeholder="000000"
              required
              value={code}
              onChange={(event) =>
                setCode(event.target.value.replace(/\D/g, "").slice(0, 6))
              }
              className="h-12 rounded-none font-mono text-lg tracking-[0.4em]"
            />
            {error && (
              <p role="alert" className="text-sm text-destructive">
                {error}
              </p>
            )}
            <Button
              className="w-full rounded-none"
              disabled={verifying || code.length !== 6}
              type="submit"
            >
              {verifying ? "Verifying…" : "Verify and continue"}
            </Button>
          </form>
          <Button
            className="mt-3 w-full rounded-none"
            disabled={sending}
            onClick={() => void sendCode()}
            type="button"
            variant="ghost"
          >
            {sending ? "Sending…" : "Send another code"}
          </Button>
        </div>
      </section>
    </main>
  )
}
