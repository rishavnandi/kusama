"use client"

import { useEffect } from "react"

import { Button } from "@/components/ui/button"
import { MatrixGlyph } from "@/components/ui/matrix-glyph"

export type KusamaConfirmRequest = {
  title: string
  description: string
  confirmLabel?: string
  destructive?: boolean
  onConfirm: () => void | Promise<void>
}

export function KusamaConfirmDialog({
  open,
  onOpenChange,
  title,
  description,
  confirmLabel = "Confirm",
  destructive = false,
  pending = false,
  onConfirm,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: string
  description: string
  confirmLabel?: string
  destructive?: boolean
  pending?: boolean
  onConfirm: () => void | Promise<void>
}) {
  useEffect(() => {
    if (!open) return

    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape" && !pending) onOpenChange(false)
    }

    document.addEventListener("keydown", handleKeyDown)
    return () => document.removeEventListener("keydown", handleKeyDown)
  }, [onOpenChange, open, pending])

  if (!open) return null

  return (
    <div
      className="fixed inset-0 z-[100] flex items-center justify-center bg-black/75 p-4"
      role="presentation"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !pending) {
          onOpenChange(false)
        }
      }}
    >
      <section
        aria-describedby="kusama-confirm-description"
        aria-labelledby="kusama-confirm-title"
        aria-modal="true"
        className="w-full max-w-md border border-primary/45 bg-background shadow-[0_0_0_1px_rgb(242_169_59_/_8%),0_24px_80px_rgb(0_0_0_/_70%)]"
        role="dialog"
      >
        <div className="flex items-start gap-3 border-b border-primary/25 px-5 py-4">
          <span className="mt-0.5 grid size-7 shrink-0 place-items-center border border-primary/45 text-primary">
            <MatrixGlyph name={destructive ? "delete" : "settings"} size={15} />
          </span>
          <div className="min-w-0">
            <p className="font-mono text-[10px] tracking-[0.16em] text-primary">
              CONFIRM ACTION
            </p>
            <h2
              id="kusama-confirm-title"
              className="mt-1 text-base font-medium"
            >
              {title}
            </h2>
          </div>
        </div>
        <div className="px-5 py-5">
          <p
            id="kusama-confirm-description"
            className="text-sm leading-6 text-muted-foreground"
          >
            {description}
          </p>
        </div>
        <div className="flex justify-end gap-2 border-t px-5 py-3">
          <Button
            type="button"
            variant="outline"
            disabled={pending}
            onClick={() => onOpenChange(false)}
          >
            Cancel
          </Button>
          <Button
            type="button"
            variant={destructive ? "destructive" : "default"}
            disabled={pending}
            onClick={() => void onConfirm()}
          >
            {pending ? (
              <MatrixGlyph name="settings" size={15} animated />
            ) : null}
            {pending ? "Working…" : confirmLabel}
          </Button>
        </div>
      </section>
    </div>
  )
}
