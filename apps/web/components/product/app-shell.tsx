"use client"

import { useCallback, useEffect, useState, type ReactNode } from "react"
import Link from "next/link"
import { usePathname } from "next/navigation"
import posthog from "posthog-js"

import { logout } from "@/app/auth/actions"
import { BrandMark } from "@/components/brand-mark"
import { ProjectCatalogProvider } from "@/components/product/project-catalog-context"
import { ProjectSwitcher } from "@/components/product/project-switcher"
import { buttonVariants } from "@/components/ui/button"
import type { MatrixGlyphName } from "@/components/ui/matrix-glyph"
import { MatrixGlyph } from "@/components/ui/matrix-glyph"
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
import type { ProductStudio } from "@/lib/studio"
import { apiUrl } from "@/lib/datasets"
import { createClient } from "@/lib/supabase/client"
import { cn } from "@/lib/utils"

type NavItem = {
  label: string
  href?: string
  icon: MatrixGlyphName
}

const navigation: NavItem[] = [
  { label: "Home", href: "/overview", icon: "home" },
  { label: "Data", href: "/overview#datasets", icon: "database" },
  { label: "Analyses", href: "/overview#analyses", icon: "agent" },
  { label: "Studio", href: "/studio", icon: "experiment" },
  { label: "Connections", href: "/settings#connections", icon: "connections" },
  { label: "Settings", href: "/settings", icon: "settings" },
]

function isActive(pathname: string, hash: string, item: NavItem) {
  if (item.label === "Home") return pathname === "/overview"
  if (item.label === "Data") return pathname.startsWith("/datasets")
  if (item.label === "Analyses") return pathname.startsWith("/analysis")
  if (item.label === "Studio") return pathname.startsWith("/studio")
  if (item.label === "Connections")
    return pathname.startsWith("/settings") && hash === "#connections"
  if (item.label === "Settings")
    return pathname.startsWith("/settings") && hash !== "#connections"
  return false
}

function Navigation({ compact = false }: { compact?: boolean }) {
  const pathname = usePathname()
  const [hash, setHash] = useState("")

  useEffect(() => {
    const updateHash = () => setHash(window.location.hash)
    updateHash()
    window.addEventListener("hashchange", updateHash)
    return () => window.removeEventListener("hashchange", updateHash)
  }, [])

  return (
    <nav
      className={cn("flex flex-col gap-1", compact && "items-center")}
      aria-label="Studio navigation"
    >
      {navigation.map((item) => {
        const active = isActive(pathname, hash, item)
        const className = cn(
          "flex h-9 items-center gap-3 border-l border-transparent px-3 font-mono text-[11px] text-muted-foreground transition-colors",
          compact && "size-10 justify-center px-0",
          item.href ? "hover:bg-muted/50 hover:text-foreground" : "opacity-40",
          active && "border-primary bg-primary/8 text-primary"
        )
        const content = (
          <>
            <MatrixGlyph name={item.icon} size={18} />
            {!compact && <span>{item.label}</span>}
          </>
        )
        const control = item.href ? (
          <Link
            key={item.label}
            href={item.href}
            className={className}
            aria-label={compact ? item.label : undefined}
          >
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

function ResourceGroup({
  label,
  children,
  defaultOpen = false,
  className,
  onOpen,
}: {
  label: string
  children: ReactNode
  defaultOpen?: boolean
  className?: string
  onOpen?: () => void
}) {
  const [open, setOpen] = useState(defaultOpen)

  return (
    <div className={className}>
      <button
        type="button"
        aria-expanded={open}
        className="flex w-full items-center gap-2 border-l border-transparent py-1.5 pl-2 text-left text-muted-foreground transition-colors hover:border-primary hover:bg-primary/5 hover:text-foreground"
        onClick={() => {
          const next = !open
          setOpen(next)
          if (next) onOpen?.()
        }}
      >
        <span
          aria-hidden="true"
          className={cn(
            "inline-block text-primary transition-transform",
            open && "rotate-90"
          )}
        >
          ›
        </span>
        <span className="truncate">{label}</span>
      </button>
      {open ? <div className="pl-3">{children}</div> : null}
    </div>
  )
}

function ResourceTree({ catalog }: { catalog: ProjectCatalog | null }) {
  const [studio, setStudio] = useState<ProductStudio | null>(null)
  const [loadingStudio, setLoadingStudio] = useState(false)
  const [studioError, setStudioError] = useState(false)
  const loadStudio = useCallback(async () => {
    if (!catalog || studio || loadingStudio) return
    setLoadingStudio(true)
    setStudioError(false)
    try {
      const { data } = await createClient().auth.getSession()
      const token = data.session?.access_token
      if (!token) {
        setStudioError(true)
        return
      }
      const response = await fetch(
        `${apiUrl}/projects/${catalog.active.project_id}/studio`,
        { headers: { authorization: `Bearer ${token}` } }
      )
      if (response.ok) {
        setStudio((await response.json()) as ProductStudio)
      } else {
        setStudioError(true)
      }
    } catch {
      setStudioError(true)
    } finally {
      setLoadingStudio(false)
    }
  }, [catalog, loadingStudio, studio])

  if (!catalog) {
    return (
      <p role="status" className="text-xs leading-5 text-muted-foreground">
        Project resources are unavailable. Check that the API is running and try
        again.
      </p>
    )
  }

  const datasets = catalog.datasets.filter((dataset) => dataset.version_id)
  const resourceItem =
    "block w-full truncate border-l border-transparent py-1.5 pl-3 text-left text-muted-foreground transition-colors hover:border-primary hover:bg-primary/5 hover:text-foreground"
  const studioGroups = [
    {
      label: "Experiments",
      href: "/studio#experiments",
      resources: studio?.experiments.map((item) => item.name) ?? [],
    },
    {
      label: "Models",
      href: "/studio#models",
      resources:
        studio?.models.map((item) => `${item.name} · v${item.version}`) ?? [],
    },
    {
      label: "Deployments",
      href: "/studio#deployments",
      resources: studio?.deployments.map((item) => item.name) ?? [],
    },
  ]

  return (
    <div className="font-mono text-[11px]">
      <ResourceGroup label={catalog.active.project_name}>
        <div className="flex flex-col gap-1">
          <ResourceGroup label="Datasets">
            {datasets.length === 0 ? (
              <p className={cn(resourceItem, "text-muted-foreground/70")}>
                None yet
              </p>
            ) : (
              datasets.map((dataset) => (
                <Link
                  key={dataset.id}
                  href={`/datasets/${dataset.version_id}`}
                  className={resourceItem}
                >
                  {dataset.name}
                </Link>
              ))
            )}
          </ResourceGroup>
          <ResourceGroup label="Analyses">
            {catalog.analyses.length === 0 ? (
              <p className={cn(resourceItem, "text-muted-foreground/70")}>
                None yet
              </p>
            ) : (
              catalog.analyses.map((analysis) => (
                <Link
                  key={analysis.id}
                  href={`/analysis/${analysis.version_id}`}
                  className={resourceItem}
                >
                  {analysis.title}
                </Link>
              ))
            )}
          </ResourceGroup>
          {studioGroups.map((group) => (
            <ResourceGroup
              key={group.label}
              label={group.label}
              onOpen={() => void loadStudio()}
              defaultOpen={false}
            >
              {studioError && !studio ? (
                <p className={cn(resourceItem, "text-destructive")}>
                  Unavailable
                </p>
              ) : loadingStudio && !studio ? (
                <p className={cn(resourceItem, "text-muted-foreground/70")}>
                  Loading…
                </p>
              ) : group.resources.length ? (
                group.resources.map((resource, resourceIndex) => (
                  <Link
                    key={`${resource}-${resourceIndex}`}
                    href={group.href}
                    className={resourceItem}
                  >
                    {resource}
                  </Link>
                ))
              ) : (
                <p className={cn(resourceItem, "text-muted-foreground/70")}>
                  None yet
                </p>
              )}
            </ResourceGroup>
          ))}
        </div>
      </ResourceGroup>
    </div>
  )
}

export function AppShell({
  children,
  email,
  userId,
  catalog,
}: {
  children: ReactNode
  email: string
  userId: string
  catalog: ProjectCatalog | null
}) {
  useEffect(() => {
    posthog.identify(userId, { email })
  }, [userId, email])

  const initials = email.slice(0, 2).toUpperCase()

  return (
    <ProjectCatalogProvider catalog={catalog}>
      <div className="min-h-svh bg-background text-foreground">
        <header className="fixed inset-x-0 top-0 z-40 flex h-[52px] items-center border-b bg-background">
          <Link
            href="/overview"
            className="flex h-full shrink-0 items-center gap-3 border-r px-3 sm:w-[240px] sm:px-4"
            aria-label="Kusama home"
          >
            <BrandMark className="size-5" />
            <span className="hidden text-sm font-semibold tracking-[0.24em] min-[380px]:inline">
              KUSAMA
            </span>
          </Link>
          <div className="flex min-w-0 flex-1 items-center gap-2 px-2 sm:gap-3 sm:px-4">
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
            <div className="ml-auto flex items-center gap-2">
              <span className="hidden font-mono text-[10px] text-muted-foreground md:inline">
                {email}
              </span>
              <span className="hidden size-8 place-items-center border font-mono text-[10px] sm:grid">
                {initials}
              </span>
              <form
                action={logout}
                className="hidden sm:block"
                onSubmit={() => {
                  posthog.capture("user_signed_out")
                  posthog.reset()
                }}
              >
                <button
                  type="submit"
                  aria-label="Sign out"
                  className="grid size-8 place-items-center border text-muted-foreground hover:text-foreground"
                >
                  <MatrixGlyph name="logout" size={18} />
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
                  <MatrixGlyph name="menu" size={18} />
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
                    <div className="flex items-center gap-3 border-y py-3">
                      <span className="grid size-8 shrink-0 place-items-center border font-mono text-[10px]">
                        {initials}
                      </span>
                      <span className="min-w-0 truncate font-mono text-[10px] text-muted-foreground">
                        {email}
                      </span>
                      <form
                        action={logout}
                        className="ml-auto shrink-0"
                        onSubmit={() => {
                          posthog.capture("user_signed_out")
                          posthog.reset()
                        }}
                      >
                        <button
                          type="submit"
                          aria-label="Sign out"
                          className="grid size-8 place-items-center border text-muted-foreground hover:text-foreground"
                        >
                          <MatrixGlyph name="logout" size={18} />
                        </button>
                      </form>
                    </div>
                    <Navigation />
                    <ResourceTree
                      key={catalog?.active.project_id}
                      catalog={catalog}
                    />
                  </div>
                </SheetContent>
              </Sheet>
            </div>
          </div>
        </header>

        <aside className="fixed top-[52px] bottom-0 left-0 z-30 hidden w-14 border-r bg-background lg:flex lg:flex-col lg:justify-between lg:py-3">
          <Navigation compact />
          <div className="flex flex-col items-center gap-1">
            <span className="font-mono text-[9px] text-muted-foreground">
              v0.1
            </span>
          </div>
        </aside>

        <aside className="fixed top-[52px] bottom-0 left-14 z-20 hidden w-[184px] overflow-y-auto border-r bg-background px-3 py-4 xl:block">
          <div className="mb-5 flex items-center justify-between font-mono text-[10px] text-muted-foreground">
            RESOURCES
            <Link href="/datasets/new" aria-label="Import dataset">
              +
            </Link>
          </div>
          <ResourceTree key={catalog?.active.project_id} catalog={catalog} />
        </aside>

        <main className="pt-[52px] lg:pl-14 xl:pl-[240px]">{children}</main>
      </div>
    </ProjectCatalogProvider>
  )
}
