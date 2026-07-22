"use client"

import Link from "next/link"
import { useEffect } from "react"
import { useRouter } from "next/navigation"
import { RiArrowRightLine } from "@remixicon/react"

import { useProjectCatalog } from "@/components/product/project-catalog-context"
import { Badge } from "@/components/ui/badge"
import { buttonVariants } from "@/components/ui/button"
import { MatrixGlyph } from "@/components/ui/matrix-glyph"
import { createClient } from "@/lib/supabase/client"

function formatTimestamp(value: string) {
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(new Date(value))
}

export function ProjectOverview() {
  const catalog = useProjectCatalog()
  const router = useRouter()
  const hasProcessingDatasets =
    catalog?.datasets.some((dataset) => dataset.status === "processing") ??
    false
  const projectId = catalog?.active.project_id

  useEffect(() => {
    if (!hasProcessingDatasets || !projectId) return

    const supabase = createClient()
    const topic = `project:${projectId}:dataset-status`
    let channel: ReturnType<typeof supabase.channel> | undefined
    let cancelled = false

    const connect = async () => {
      await supabase.realtime.setAuth()
      if (cancelled) return

      channel = supabase
        .channel(topic, { config: { private: true } })
        .on("broadcast", { event: "dataset_status_changed" }, () => {
          router.refresh()
        })
        .subscribe((status) => {
          if (status === "SUBSCRIBED") router.refresh()
        })
    }

    const refreshWhenVisible = () => {
      if (document.visibilityState === "visible") router.refresh()
    }

    void connect().catch(() => undefined)
    document.addEventListener("visibilitychange", refreshWhenVisible)

    return () => {
      cancelled = true
      document.removeEventListener("visibilitychange", refreshWhenVisible)
      if (channel) void supabase.removeChannel(channel)
    }
  }, [hasProcessingDatasets, projectId, router])

  if (!catalog) {
    return (
      <div className="grid min-h-[calc(100svh-52px)] place-items-center p-6">
        <section className="max-w-lg border p-6" role="alert">
          <p className="font-mono text-[10px] text-destructive">
            CONTEXT ERROR
          </p>
          <h1 className="mt-2 text-xl font-medium">
            This project could not be loaded
          </h1>
          <p className="mt-3 text-sm leading-6 text-muted-foreground">
            Confirm the Kusama API and local Supabase services are running, then
            refresh this page.
          </p>
        </section>
      </div>
    )
  }

  return (
    <div className="min-h-[calc(100svh-52px)]">
      <header className="border-b px-5 py-7 sm:px-8">
        <p className="font-mono text-[10px] text-primary">
          {catalog.active.workspace_name.toUpperCase()} · {catalog.active.role}
        </p>
        <div className="mt-2 flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="text-3xl font-medium tracking-tight">
              {catalog.active.project_name}
            </h1>
            <p className="mt-2 text-sm text-muted-foreground">
              Authorized datasets, analyses, and project activity.
            </p>
          </div>
          <Link href="/datasets/new" className={buttonVariants()}>
            Import dataset <RiArrowRightLine data-icon="inline-end" />
          </Link>
        </div>
      </header>

      <div className="grid xl:grid-cols-[minmax(0,1fr)_340px]">
        <div className="min-w-0">
          <section id="datasets" className="border-b p-5 sm:p-8">
            <div className="mb-5 flex items-center gap-3">
              <MatrixGlyph
                name="database"
                size={22}
                dotSize={2}
                className="text-primary"
              />
              <div>
                <h2 className="text-lg font-medium">Datasets</h2>
                <p className="font-mono text-[9px] text-muted-foreground">
                  {catalog.datasets.length} RESOURCES
                </p>
              </div>
            </div>
            {catalog.datasets.length === 0 ? (
              <div className="border border-dashed p-7">
                <h3 className="text-sm font-medium">No datasets yet</h3>
                <p className="mt-2 max-w-lg text-sm leading-6 text-muted-foreground">
                  Import a CSV or Parquet file to create this project&apos;s
                  first immutable dataset version.
                </p>
                <Link
                  href="/datasets/new"
                  className={buttonVariants({
                    variant: "outline",
                    size: "sm",
                    className: "mt-4",
                  })}
                >
                  Import dataset
                </Link>
              </div>
            ) : (
              <div className="divide-y border">
                {catalog.datasets.map((dataset) => (
                  <Link
                    key={dataset.id}
                    href={
                      dataset.version_id
                        ? `/datasets/${dataset.version_id}`
                        : "/overview"
                    }
                    className="grid gap-3 p-4 transition-colors hover:bg-muted/40 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center"
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <h3 className="truncate text-sm font-medium">
                          {dataset.name}
                        </h3>
                        {dataset.status && (
                          <Badge variant="outline">{dataset.status}</Badge>
                        )}
                      </div>
                      <p className="mt-1 font-mono text-[9px] text-muted-foreground">
                        VERSION {dataset.version_number ?? "—"} · CREATED{" "}
                        {formatTimestamp(dataset.created_at)}
                      </p>
                    </div>
                    <p className="font-mono text-[9px] text-muted-foreground">
                      {(dataset.row_count ?? 0).toLocaleString()} ROWS ·{" "}
                      {dataset.column_count ?? 0} COLUMNS
                    </p>
                  </Link>
                ))}
              </div>
            )}
          </section>

          <section id="analyses" className="p-5 sm:p-8">
            <div className="mb-5 flex items-center gap-3">
              <MatrixGlyph
                name="agent"
                size={22}
                dotSize={2}
                animated
                className="text-primary"
              />
              <div>
                <h2 className="text-lg font-medium">Analyses</h2>
                <p className="font-mono text-[9px] text-muted-foreground">
                  {catalog.analyses.length} CONVERSATIONS
                </p>
              </div>
            </div>
            {catalog.analyses.length === 0 ? (
              <div className="border border-dashed p-7 text-sm text-muted-foreground">
                Ask the agent from a ready dataset to create the first analysis.
              </div>
            ) : (
              <div className="divide-y border">
                {catalog.analyses.map((analysis) => (
                  <Link
                    key={analysis.id}
                    href={`/analysis/${analysis.version_id}`}
                    className="flex items-center justify-between gap-4 p-4 hover:bg-muted/40"
                  >
                    <div className="min-w-0">
                      <h3 className="truncate text-sm font-medium">
                        {analysis.title}
                      </h3>
                      <p className="mt-1 font-mono text-[9px] text-muted-foreground">
                        {analysis.dataset_name} · UPDATED{" "}
                        {formatTimestamp(analysis.updated_at)}
                      </p>
                    </div>
                    <RiArrowRightLine className="shrink-0 text-muted-foreground" />
                  </Link>
                ))}
              </div>
            )}
          </section>
        </div>

        <aside className="border-t p-5 sm:p-8 xl:border-t-0 xl:border-l">
          <div className="mb-5 flex items-center gap-3">
            <MatrixGlyph
              name="history"
              size={22}
              dotSize={2}
              className="text-primary"
            />
            <div>
              <h2 className="text-lg font-medium">Recent activity</h2>
              <p className="font-mono text-[9px] text-muted-foreground">
                LATEST PROJECT EVENTS
              </p>
            </div>
          </div>
          {catalog.activity.length === 0 ? (
            <p className="border border-dashed p-5 text-sm leading-6 text-muted-foreground">
              Project changes, imported datasets, and analyses will appear here.
            </p>
          ) : (
            <ol className="flex flex-col gap-5 border-l pl-4">
              {catalog.activity.map((event) => (
                <li key={event.id}>
                  <p className="text-sm font-medium">{event.label}</p>
                  <p className="mt-1 font-mono text-[9px] text-muted-foreground">
                    {event.action.replace(".", " ").toUpperCase()} ·{" "}
                    {formatTimestamp(event.created_at)}
                  </p>
                </li>
              ))}
            </ol>
          )}
          <div className="mt-8 border-t pt-5">
            <p className="font-mono text-[9px] text-muted-foreground">SCALE</p>
            <p className="mt-2 text-sm">
              {catalog.datasets
                .reduce((total, dataset) => total + (dataset.row_count ?? 0), 0)
                .toLocaleString()}{" "}
              rows across this project
            </p>
          </div>
        </aside>
      </div>
    </div>
  )
}
