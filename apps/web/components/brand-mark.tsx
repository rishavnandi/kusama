import { cn } from "@/lib/utils"

export function BrandMark({ className }: { className?: string }) {
  return (
    <span
      aria-hidden="true"
      className={cn("grid size-6 grid-cols-3 gap-0.5", className)}
    >
      {[0, 2, 4, 6, 8].map((index) => (
        <span
          key={index}
          className="bg-primary"
          style={{
            gridArea: `${Math.floor(index / 3) + 1} / ${(index % 3) + 1}`,
          }}
        />
      ))}
    </span>
  )
}
