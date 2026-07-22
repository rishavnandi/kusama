import { DotmSquare3 } from "@/components/ui/dotm-square-3"

export function ProductLoading() {
  return (
    <div
      className="grid min-h-[calc(100svh-52px)] place-items-center p-6 font-mono text-xs text-muted-foreground"
      role="status"
    >
      <div className="flex flex-col items-center gap-4">
        <DotmSquare3
          size={40}
          dotSize={5}
          dotShape="square"
          color="var(--primary)"
          ariaLabel="Loading project context"
        />
        <span>LOADING PROJECT CONTEXT…</span>
      </div>
    </div>
  )
}
