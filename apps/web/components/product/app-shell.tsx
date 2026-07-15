"use client"

import type { ComponentType, ReactNode } from "react"
import Link from "next/link"
import { usePathname } from "next/navigation"
import {
  RiBarChartBoxLine,
  RiBox3Line,
  RiDatabase2Line,
  RiFlaskLine,
  RiHome5Line,
  RiMenuLine,
  RiLogoutBoxRLine,
  RiRobot2Line,
  RiSearchLine,
  RiSettings4Line,
} from "@remixicon/react"

import { BrandMark } from "@/components/brand-mark"
import { logout } from "@/app/auth/actions"
import { buttonVariants } from "@/components/ui/button"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet"
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"

type NavItem = {
  label: string
  href: string
  icon: ComponentType<{ className?: string }>
}

const navigation: NavItem[] = [
  { label: "Overview", href: "/datasets/customer-churn", icon: RiHome5Line },
  {
    label: "Datasets",
    href: "/datasets/customer-churn",
    icon: RiDatabase2Line,
  },
  { label: "Analysis", href: "/analysis/churn-drivers", icon: RiRobot2Line },
  { label: "Experiments", href: "/analysis/churn-drivers", icon: RiFlaskLine },
  { label: "Models", href: "/analysis/churn-drivers", icon: RiBox3Line },
  {
    label: "Monitor",
    href: "/analysis/churn-drivers",
    icon: RiBarChartBoxLine,
  },
]

function isActive(pathname: string, item: NavItem) {
  if (item.label === "Datasets") return pathname.startsWith("/datasets")
  if (item.label === "Analysis") return pathname.startsWith("/analysis")
  return false
}

function Navigation({ compact = false }: { compact?: boolean }) {
  const pathname = usePathname()

  return (
    <nav
      className={cn("flex flex-col gap-1", compact && "items-center")}
      aria-label="Studio navigation"
    >
      {navigation.map((item) => {
        const Icon = item.icon
        const active = isActive(pathname, item)
        const link = (
          <Link
            key={item.label}
            href={item.href}
            aria-label={item.label}
            className={cn(
              "flex h-9 items-center gap-3 border-l border-transparent px-3 font-mono text-[11px] text-muted-foreground transition-colors hover:bg-muted/50 hover:text-foreground",
              compact && "size-10 justify-center border-l-0 px-0",
              active && "border-primary bg-primary/8 text-primary"
            )}
          >
            <Icon />
            {!compact && <span>{item.label}</span>}
          </Link>
        )

        return compact ? (
          <Tooltip key={item.label}>
            <TooltipTrigger render={link} />
            <TooltipContent side="right">{item.label}</TooltipContent>
          </Tooltip>
        ) : (
          link
        )
      })}
    </nav>
  )
}

export function AppShell({
  children,
  email,
}: {
  children: ReactNode
  email: string
}) {
  const initials = email.slice(0, 2).toUpperCase()
  return (
    <div className="min-h-svh bg-background text-foreground">
      <header className="fixed inset-x-0 top-0 z-40 flex h-[52px] items-center border-b bg-background">
        <Link
          href="/"
          className="flex h-full w-[240px] shrink-0 items-center gap-3 border-r px-4"
          aria-label="Kusama home"
        >
          <BrandMark className="size-5" />
          <span className="text-sm font-semibold tracking-[0.24em]">
            KUSAMA
          </span>
        </Link>
        <div className="flex min-w-0 flex-1 items-center justify-between px-3 sm:px-4">
          <div className="hidden items-center gap-2 font-mono text-[10px] text-muted-foreground sm:flex">
            <span className="size-1.5 bg-success" />
            ONLINE
            <span className="text-border">/</span>
            ENV: LOCAL
          </div>
          <button className="hidden h-8 w-64 items-center gap-2 border bg-surface-1 px-3 text-left font-mono text-[10px] text-muted-foreground lg:flex">
            <RiSearchLine /> QUICK COMMAND <kbd className="ml-auto">⌘K</kbd>
          </button>
          <div className="ml-auto flex items-center gap-2">
            <span className="hidden font-mono text-[10px] text-muted-foreground md:inline">
              {email}
            </span>
            <span className="grid size-8 place-items-center border font-mono text-[10px]">
              {initials}
            </span>
            <form action={logout}>
              <button
                type="submit"
                aria-label="Sign out"
                className="grid size-8 place-items-center border text-muted-foreground hover:text-foreground"
              >
                <RiLogoutBoxRLine />
              </button>
            </form>
            <Sheet>
              <SheetTrigger
                className={buttonVariants({
                  variant: "outline",
                  size: "icon",
                  className: "lg:hidden",
                })}
              >
                <RiMenuLine />
                <span className="sr-only">Open navigation</span>
              </SheetTrigger>
              <SheetContent side="left" className="w-[280px] bg-background">
                <SheetHeader>
                  <SheetTitle className="tracking-[0.2em]">KUSAMA</SheetTitle>
                  <SheetDescription>
                    Agent-native data &amp; ML studio
                  </SheetDescription>
                </SheetHeader>
                <Navigation />
              </SheetContent>
            </Sheet>
          </div>
        </div>
      </header>

      <aside className="fixed top-[52px] bottom-0 left-0 z-30 hidden w-14 border-r bg-background lg:flex lg:flex-col lg:justify-between lg:py-3">
        <Navigation compact />
        <div className="flex flex-col items-center gap-1">
          <Tooltip>
            <TooltipTrigger
              render={
                <button
                  aria-label="Settings"
                  className="grid size-10 place-items-center text-muted-foreground hover:text-foreground"
                />
              }
            >
              <RiSettings4Line />
            </TooltipTrigger>
            <TooltipContent side="right">Settings</TooltipContent>
          </Tooltip>
          <span className="font-mono text-[9px] text-muted-foreground">
            v0.1
          </span>
        </div>
      </aside>

      <aside className="fixed top-[52px] bottom-0 left-14 z-20 hidden w-[186px] border-r bg-background px-3 py-4 xl:block">
        <div className="mb-5 flex items-center justify-between font-mono text-[10px] text-muted-foreground">
          PROJECTS{" "}
          <Link href="/datasets/new" aria-label="Import dataset">
            +
          </Link>
        </div>
        <div className="font-mono text-[11px]">
          <p className="mb-2 text-muted-foreground">⌄ platform</p>
          <p className="mb-1 pl-3 text-muted-foreground">⌄ Datasets</p>
          <Link
            href="/datasets/customer-churn"
            className="block border-l border-primary bg-primary/8 py-2 pl-6 text-primary"
          >
            customer_churn_v3
          </Link>
          <p className="mt-1 py-1 pl-6 text-muted-foreground">events_2026_06</p>
          <p className="py-1 pl-6 text-muted-foreground">product_usage</p>
          <p className="mt-3 py-1 pl-3 text-muted-foreground">› Analyses</p>
          <Link
            href="/analysis/churn-drivers"
            className="block py-1 pl-6 text-muted-foreground hover:text-foreground"
          >
            churn_drivers
          </Link>
          <p className="py-1 pl-3 text-muted-foreground">› Models</p>
          <p className="py-1 pl-3 text-muted-foreground">› Deployments</p>
        </div>
        <div className="absolute inset-x-3 bottom-4 border-t pt-4 font-mono text-[9px] text-muted-foreground">
          <div className="mb-2 flex justify-between">
            <span>CPU</span>
            <span>23%</span>
          </div>
          <div className="mb-2 flex justify-between">
            <span>MEM</span>
            <span>41%</span>
          </div>
          <div className="flex justify-between">
            <span>NET</span>
            <span>12%</span>
          </div>
        </div>
      </aside>

      <main className="pt-[52px] lg:pl-14 xl:pl-[240px]">{children}</main>
    </div>
  )
}
