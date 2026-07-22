import type { CSSProperties } from "react"

import { cn } from "@/lib/utils"

const glyphs = {
  home: ["00100", "01110", "11111", "10101", "11111"],
  overview: ["10101", "01110", "11111", "01110", "10101"],
  database: ["01110", "10001", "11111", "10001", "01110"],
  inspect: ["01100", "10010", "10010", "01110", "00011"],
  agent: ["01010", "11111", "10101", "11111", "01010"],
  experiment: ["00100", "00100", "01110", "11011", "11111"],
  model: ["01110", "11011", "10101", "11011", "01110"],
  deploy: ["00100", "01110", "10101", "00100", "01110"],
  branch: ["10010", "10010", "11110", "00100", "00100"],
  settings: ["10101", "01110", "11011", "01110", "10101"],
  history: ["01110", "10001", "10111", "10000", "01110"],
  check: ["00001", "00010", "10100", "01000", "00000"],
  trace: ["10001", "01010", "00100", "01010", "10001"],
  runs: ["11110", "10001", "10101", "10001", "01110"],
  connections: ["11000", "10110", "01101", "00101", "00011"],
} as const

export type MatrixGlyphName = keyof typeof glyphs

export function MatrixGlyph({
  name,
  size = 20,
  dotSize = 2,
  animated = false,
  label,
  className,
}: {
  name: MatrixGlyphName
  size?: number
  dotSize?: number
  animated?: boolean
  label?: string
  className?: string
}) {
  const cells = glyphs[name].join("")

  return (
    <span
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      className={cn(
        "matrix-glyph",
        animated && "matrix-glyph-active",
        className
      )}
      style={
        {
          width: size,
          height: size,
          "--matrix-glyph-dot": `${dotSize}px`,
        } as CSSProperties
      }
    >
      {Array.from({ length: 25 }, (_, index) => (
        <span
          key={index}
          className={cn(
            "matrix-glyph-dot",
            cells[index] === "1" && "matrix-glyph-dot-visible"
          )}
          style={{ "--matrix-glyph-order": index } as CSSProperties}
        />
      ))}
    </span>
  )
}
