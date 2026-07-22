"use client"

import Link from "next/link"
import { useActionState } from "react"
import { RiArrowRightLine, RiLoader4Line } from "@remixicon/react"

import type { AuthState } from "@/app/auth/actions"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"

export function AuthForm({
  action,
  mode,
}: {
  action: (state: AuthState, data: FormData) => Promise<AuthState>
  mode: "login" | "signup"
}) {
  const [state, formAction, pending] = useActionState(action, undefined)
  const isLogin = mode === "login"

  return (
    <form action={formAction} className="space-y-5">
      <label className="block">
        <span className="mb-2 block font-mono text-[10px] text-muted-foreground">
          EMAIL
        </span>
        <Input
          name="email"
          type="email"
          autoComplete="email"
          required
          disabled={pending || Boolean(state?.message)}
          placeholder="you@example.com"
        />
      </label>
      <label className="block">
        <span className="mb-2 block font-mono text-[10px] text-muted-foreground">
          PASSWORD
        </span>
        <Input
          name="password"
          type="password"
          autoComplete={isLogin ? "current-password" : "new-password"}
          minLength={6}
          required
          disabled={pending || Boolean(state?.message)}
        />
      </label>
      {state?.error && (
        <p
          role="alert"
          className="border border-destructive/40 p-3 text-xs text-destructive"
        >
          {state.error}
        </p>
      )}
      {state?.message && (
        <p
          role="status"
          aria-live="polite"
          className="border border-primary/40 p-3 text-xs text-primary"
        >
          {state.message}
        </p>
      )}
      <Button
        type="submit"
        className="w-full"
        disabled={pending || Boolean(state?.message)}
      >
        {pending ? (
          <RiLoader4Line className="animate-spin" data-icon="inline-start" />
        ) : (
          <RiArrowRightLine data-icon="inline-start" />
        )}
        {pending
          ? "Working…"
          : state?.message
            ? "Confirmation sent"
            : isLogin
              ? "Sign in"
              : "Create account"}
      </Button>
      <p className="text-center text-xs text-muted-foreground">
        {isLogin ? "New to Kusama?" : "Already have an account?"}{" "}
        <Link
          href={isLogin ? "/signup" : "/login"}
          className="text-primary hover:underline"
        >
          {isLogin ? "Create an account" : "Sign in"}
        </Link>
      </p>
    </form>
  )
}
