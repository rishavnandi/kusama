"use client"

import Link from "next/link"
import { FormEvent, useEffect, useState } from "react"
import { useRouter } from "next/navigation"
import posthog from "posthog-js"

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
  const readyDatasets =
    catalog?.datasets.filter(
      (dataset) => dataset.status === "ready" && dataset.version_id
    ) ?? []
  const [selectedVersionId, setSelectedVersionId] = useState("")
  const [prompt, setPrompt] = useState("")
  const effectiveVersionId = readyDatasets.some(
    (dataset) => dataset.version_id === selectedVersionId
  )
    ? selectedVersionId
    : (readyDatasets[0]?.version_id ?? "")

  function askAgent(event: FormEvent) {
    event.preventDefault()
    if (!effectiveVersionId || !prompt.trim()) return
    posthog.capture("analysis_started", {
      dataset_version_id: effectiveVersionId,
      prompt_length: prompt.trim().length,
    })
    router.push(
      `/analysis/${effectiveVersionId}?prompt=${encodeURIComponent(prompt.trim())}`
    )
  }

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
      <header className="relative overflow-hidden border-b px-5 py-9 sm:px-8 lg:py-12">
        <div className="pointer-events-none absolute inset-0 [background-image:radial-gradient(var(--color-primary)_1px,transparent_1px)] [background-size:18px_18px] opacity-20" />
        <div className="relative mx-auto max-w-4xl">
          <p className="font-mono text-[10px] text-primary">
            {catalog.active.workspace_name.toUpperCase()} ·{" "}
            {catalog.active.project_name.toUpperCase()}
          </p>
          <div className="mt-4 flex items-center gap-3">
            <MatrixGlyph
              name="agent"
              size={32}
              animated
              className="text-primary"
            />
            <h1 className="text-3xl font-medium tracking-tight sm:text-4xl">
              What should Kusama investigate?
            </h1>
          </div>
          <p className="mt-3 max-w-2xl text-sm leading-6 text-muted-foreground">
            Start with a dataset question, build an analysis, or move directly
            into a model run. Every action remains reviewable and traceable.
          </p>
          <form onSubmit={askAgent} className="mt-7 border bg-background/95">
            <textarea
              value={prompt}
              onChange={(event) => setPrompt(event.target.value)}
              className="min-h-28 w-full resize-none bg-transparent p-4 text-sm outline-none placeholder:text-muted-foreground"
              placeholder={
                readyDatasets.length
                  ? "Find the strongest drivers, validate them with SQL, and explain the caveats…"
                  : "Import a dataset to begin an analysis…"
              }
              disabled={!readyDatasets.length}
            />
            <div className="flex flex-wrap items-center gap-2 border-t p-2">
              <select
                aria-label="Dataset context"
                className="h-9 min-w-0 flex-1 bg-background px-2 font-mono text-[10px] text-muted-foreground outline-none sm:max-w-64"
                value={effectiveVersionId}
                onChange={(event) => setSelectedVersionId(event.target.value)}
              >
                {readyDatasets.length ? (
                  readyDatasets.map((dataset) => (
                    <option
                      key={dataset.version_id}
                      value={dataset.version_id ?? ""}
                    >
                      {dataset.name} · v{dataset.version_number}
                    </option>
                  ))
                ) : (
                  <option value="">No ready datasets</option>
                )}
              </select>
              <Link
                href="/datasets/new"
                className={buttonVariants({ variant: "outline", size: "sm" })}
              >
                Import data
              </Link>
              <button
                type="submit"
                disabled={!effectiveVersionId || !prompt.trim()}
                className={buttonVariants({ size: "sm" })}
              >
                Ask Kusama <MatrixGlyph name="arrow" size={15} />
              </button>
            </div>
          </form>
          <div className="mt-3 flex flex-wrap gap-2">
            {[
              "Profile data quality",
              "Find the strongest drivers",
              "Compare dataset versions",
            ].map((suggestion) => (
              <button
                key={suggestion}
                type="button"
                onClick={() => setPrompt(suggestion)}
                className="border px-3 py-2 font-mono text-[10px] text-muted-foreground hover:border-primary hover:text-primary"
              >
                {suggestion}
              </button>
            ))}
            <Link
              href="/studio"
              className="border px-3 py-2 font-mono text-[10px] text-muted-foreground hover:border-primary hover:text-primary"
            >
              Train a model →
            </Link>
          </div>
        </div>
      </header>

      <div className="grid xl:grid-cols-[minmax(0,1fr)_340px]">
        <div className="min-w-0">
          <section id="datasets" className="border-b p-5 sm:p-8">
            <div className="mb-5 flex items-center gap-3">
              <MatrixGlyph name="database" size={22} className="text-primary" />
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
                    <MatrixGlyph
                      name="arrow"
                      size={15}
                      className="shrink-0 text-muted-foreground"
                    />
                  </Link>
                ))}
              </div>
            )}
          </section>
        </div>

        <aside className="border-t p-5 sm:p-8 xl:border-t-0 xl:border-l">
          <div className="mb-5 flex items-center gap-3">
            <MatrixGlyph name="history" size={22} className="text-primary" />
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
