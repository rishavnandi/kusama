import Link from "next/link"

import { BrandMark } from "@/components/brand-mark"
import { buttonVariants } from "@/components/ui/button"
import { cn } from "@/lib/utils"

const navigation = [
  ["PRODUCT", "/#product"],
  ["WORKFLOW", "/#workflow"],
  ["PRICING", "/pricing"],
  ["PRINCIPLES", "/#principles"],
] as const

export function MarketingHeader({ active }: { active?: "pricing" }) {
  return (
    <header className="fixed inset-x-0 top-0 z-40 border-b bg-background/92 backdrop-blur-md">
      <div className="mx-auto flex h-16 max-w-[1440px] items-center justify-between border-x px-4 sm:px-6 lg:px-8">
        <Link
          href="/"
          className="flex items-center gap-3"
          aria-label="Kusama home"
        >
          <BrandMark className="size-5" />
          <span className="text-sm font-semibold tracking-[0.34em]">
            KUSAMA
          </span>
        </Link>
        <nav
          className="hidden items-center gap-8 font-mono text-[10px] tracking-[0.14em] text-muted-foreground md:flex"
          aria-label="Main navigation"
        >
          {navigation.map(([label, href]) => (
            <Link
              key={label}
              href={href}
              className={cn(
                "hover:text-foreground",
                active === "pricing" && label === "PRICING" && "text-primary"
              )}
            >
              {label}
            </Link>
          ))}
        </nav>
        <Link
          href="/overview"
          className={cn(
            buttonVariants({ size: "sm", variant: "outline" }),
            "border-primary px-4 font-mono text-[10px] tracking-[0.12em] text-primary hover:bg-primary hover:text-primary-foreground"
          )}
        >
          OPEN STUDIO
        </Link>
      </div>
    </header>
  )
}

export function MarketingFooter() {
  return (
    <footer className="border-t">
      <div className="mx-auto flex max-w-[1440px] flex-col justify-between gap-4 border-x px-4 py-8 text-xs text-muted-foreground sm:flex-row sm:items-center sm:px-6 lg:px-8">
        <Link
          href="/"
          className="flex items-center gap-3 tracking-[0.28em] text-foreground"
        >
          <BrandMark className="size-4" /> KUSAMA
        </Link>
        <span className="font-mono text-[9px] tracking-[0.12em]">
          AGENT-NATIVE DATA &amp; ML STUDIO
        </span>
      </div>
    </footer>
  )
}
