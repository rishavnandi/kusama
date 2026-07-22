"use client"

import type { CSSProperties } from "react"

import "@/components/dotmatrix-loader.css"
import { cn } from "@/lib/utils"

type MatrixPattern = "full" | "cross" | "outline"

export function DotmSquare3({
  size = 36,
  dotSize = 5,
  color = "currentColor",
  animated = true,
  pattern = "full",
  dotShape = "square",
  ariaLabel,
  className,
}: {
  size?: number
  dotSize?: number
  color?: string
  animated?: boolean
  pattern?: MatrixPattern
  dotShape?: "square" | "circle"
  ariaLabel?: string
  className?: string
}) {
  return (
    <span
      role={ariaLabel ? "status" : undefined}
      aria-label={ariaLabel}
      aria-hidden={ariaLabel ? undefined : true}
      className={cn("dmx-square", animated && "dmx-square-active", className)}
      style={
        {
          width: size,
          height: size,
          color,
          "--dmx-dot-size": `${dotSize}px`,
        } as CSSProperties
      }
    >
      {Array.from({ length: 25 }, (_, index) => {
        const row = Math.floor(index / 5)
        const column = index % 5
        const visible =
          pattern === "full" ||
          (pattern === "cross" && (row === 2 || column === 2)) ||
          (pattern === "outline" &&
            (row === 0 || row === 4 || column === 0 || column === 4))

        return (
          <span
            key={index}
            className={cn(
              "dmx-square-dot",
              dotShape === "circle" && "dmx-square-dot-round",
              !visible && "dmx-square-dot-hidden"
            )}
            style={{ "--dmx-order": index } as CSSProperties}
          />
        )
      })}
    </span>
  )
}
