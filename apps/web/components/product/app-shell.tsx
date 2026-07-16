"use client"

import type { ComponentType, ReactNode } from "react"
import Link from "next/link"
import { usePathname } from "next/navigation"
import {
  RiBox3Line,
  RiDatabase2Line,
  RiFlaskLine,
  RiHome5Line,
  RiLogoutBoxRLine,
  RiMenuLine,
  RiRobot2Line,
  RiSearchLine,
  RiSettings4Line,
} from "@remixicon/react"

import { logout } from "@/app/auth/actions"
import { BrandMark } from "@/components/brand-mark"
import { ProjectCatalogProvider } from "@/components/product/project-catalog-context"
import { ProjectSwitcher } from "@/components/product/project-switcher"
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
import type { ProjectCatalog } from "@/lib/project-context"
import { cn } from "@/lib/utils"

type NavItem = {
  label: string
  href?: string
  icon: ComponentType<{ className?: string }>
}

const navigation: NavItem[] = [
  { label: "Overview", href: "/overview", icon: RiHome5Line },
  { label: "Datasets", href: "/overview#datasets", icon: RiDatabase2Line },
  { label: "Analysis", href: "/overview#analyses", icon: RiRobot2Line },
  { label: "Experiments", icon: RiFlaskLine },
  { label: "Models", icon: RiBox3Line },
]

function isActive(pathname: string, item: NavItem) {
  if (item.label === "Overview") return pathname === "/overview"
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
        const className = cn(
          "flex h-9 items-center gap-3 border-l border-transparent px-3 font-mono text-[11px] text-muted-foreground transition-colors",
          compact && "size-10 justify-center border-l-0 px-0",
          item.href ? "hover:bg-muted/50 hover:text-foreground" : "opacity-40",
          active && "border-primary bg-primary/8 text-primary"
        )
        const content = (
          <>
            <Icon />
            {!compact && <span>{item.label}</span>}
          </>
        )
        const control = item.href ? (
          <Link key={item.label} href={item.href} className={className}>
            {content}
          </Link>
        ) : (
          <span key={item.label} className={className} aria-disabled="true">
            {content}
          </span>
        )

        return compact ? (
          <Tooltip key={item.label}>
            <TooltipTrigger render={control} />
            <TooltipContent side="right">
              {item.href ? item.label : `${item.label} · coming later`}
            </TooltipContent>
          </Tooltip>
        ) : (
          control
        )
      })}
    </nav>
  )
}

function ResourceTree({ catalog }: { catalog: ProjectCatalog | null }) {
  if (!catalog) {
    return (
      <p role="status" className="text-xs leading-5 text-muted-foreground">
        Project resources are unavailable. Check that the API is running and try
        again.
      </p>
    )
  }

  return (
    <div className="font-mono text-[11px]">
      <p className="mb-3 truncate text-muted-foreground">
        ⌄ {catalog.active.project_name}
      </p>
      <div className="flex flex-col gap-1">
        <p className="pl-3 text-muted-foreground">⌄ Datasets</p>
        {catalog.datasets.length === 0 ? (
          <p className="py-1 pl-6 text-muted-foreground/70">No datasets yet</p>
        ) : (
          catalog.datasets.map((dataset) =>
            dataset.version_id ? (
              <Link
                key={dataset.id}
                href={`/datasets/${dataset.version_id}`}
                className="truncate border-l border-transparent py-1.5 pl-6 text-muted-foreground hover:border-primary hover:text-foreground"
              >
                {dataset.name}
              </Link>
            ) : null
          )
        )}
        <p className="mt-2 pl-3 text-muted-foreground">⌄ Analyses</p>
        {catalog.analyses.length === 0 ? (
          <p className="py-1 pl-6 text-muted-foreground/70">No analyses yet</p>
        ) : (
          catalog.analyses.map((analysis) => (
            <Link
              key={analysis.id}
              href={`/analysis/${analysis.version_id}`}
              className="truncate py-1.5 pl-6 text-muted-foreground hover:text-foreground"
            >
              {analysis.title}
            </Link>
          ))
        )}
        <p className="mt-2 pl-3 text-muted-foreground/50">› Experiments</p>
        <p className="pl-3 text-muted-foreground/50">› Models</p>
        <p className="pl-3 text-muted-foreground/50">› Deployments</p>
      </div>
    </div>
  )
}

export function AppShell({
  children,
  email,
  catalog,
}: {
  children: ReactNode
  email: string
  catalog: ProjectCatalog | null
}) {
  const initials = email.slice(0, 2).toUpperCase()

  return (
    <ProjectCatalogProvider catalog={catalog}>
      <div className="min-h-svh bg-background text-foreground">
        <header className="fixed inset-x-0 top-0 z-40 flex h-[52px] items-center border-b bg-background">
          <Link
            href="/overview"
            className="flex h-full w-[240px] shrink-0 items-center gap-3 border-r px-4"
            aria-label="Kusama home"
          >
            <BrandMark className="size-5" />
            <span className="text-sm font-semibold tracking-[0.24em]">
              KUSAMA
            </span>
          </Link>
          <div className="flex min-w-0 flex-1 items-center gap-3 px-3 sm:px-4">
            {catalog ? (
              <ProjectSwitcher
                key={catalog.active.project_id}
                catalog={catalog}
              />
            ) : (
              <span className="font-mono text-[10px] text-destructive">
                PROJECT CONTEXT UNAVAILABLE
              </span>
            )}
            <button className="ml-auto hidden h-8 w-56 items-center gap-2 border bg-surface-1 px-3 text-left font-mono text-[10px] text-muted-foreground lg:flex">
              <RiSearchLine /> QUICK COMMAND <kbd className="ml-auto">⌘K</kbd>
            </button>
            <div className="ml-auto flex items-center gap-2 lg:ml-0">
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
                  <div className="flex flex-col gap-6 px-4">
                    <Navigation />
                    <ResourceTree catalog={catalog} />
                  </div>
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

        <aside className="fixed top-[52px] bottom-0 left-14 z-20 hidden w-[186px] overflow-y-auto border-r bg-background px-3 py-4 xl:block">
          <div className="mb-5 flex items-center justify-between font-mono text-[10px] text-muted-foreground">
            RESOURCES
            <Link href="/datasets/new" aria-label="Import dataset">
              +
            </Link>
          </div>
          <ResourceTree catalog={catalog} />
        </aside>

        <main className="pt-[52px] lg:pl-14 xl:pl-[240px]">{children}</main>
      </div>
    </ProjectCatalogProvider>
  )
}
