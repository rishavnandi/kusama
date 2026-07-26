"use client"

import { useActionState } from "react"

import type { AuthState } from "@/app/auth/actions"
import { Button } from "@/components/ui/button"
import { MatrixGlyph } from "@/components/ui/matrix-glyph"

export function AuthForm({
  action,
  next = "/overview",
}: {
  action: (state: AuthState, data: FormData) => Promise<AuthState>
  next?: string
}) {
  const [state, formAction, pending] = useActionState(action, undefined)

  return (
    <form action={formAction} className="space-y-5">
      <input type="hidden" name="next" value={next} />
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
        disabled={pending}
      >
        {pending ? (
          <MatrixGlyph name="sparkle" size={16} animated />
        ) : (
          <span
            aria-hidden="true"
            className="grid size-4 place-items-center border border-current font-mono text-[10px]"
          >
            G
          </span>
        )}
        {pending ? "Opening Google…" : "Continue with Google"}
      </Button>
      <p className="text-center text-xs leading-5 text-muted-foreground">
        New Google accounts create a Kusama workspace automatically.
      </p>
    </form>
  )
}
