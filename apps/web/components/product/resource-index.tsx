import Link from "next/link"

import { Button } from "@/components/ui/button"
import { MatrixGlyph } from "@/components/ui/matrix-glyph"
import type {
  AnalysisResource,
  DatasetResource,
  ProjectCatalog,
} from "@/lib/project-context"

function timestamp(value: string) {
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(new Date(value))
}

function ResourceHeader({
  eyebrow,
  title,
  description,
  href,
  action,
}: {
  eyebrow: string
  title: string
  description: string
  href: string
  action: string
}) {
  return (
    <div className="flex flex-col gap-5 border-b p-5 sm:flex-row sm:items-end sm:justify-between sm:p-8">
      <div>
        <p className="font-mono text-[10px] tracking-[0.18em] text-primary">
          {eyebrow}
        </p>
        <h1 className="mt-2 text-2xl font-medium tracking-tight">{title}</h1>
        <p className="mt-2 max-w-xl text-sm leading-6 text-muted-foreground">
          {description}
        </p>
      </div>
      <Button render={<Link href={href} />}>
        <MatrixGlyph name="add" size={15} />
        {action}
      </Button>
    </div>
  )
}

function EmptyState({ children }: { children: React.ReactNode }) {
  return (
    <div className="grid min-h-44 place-items-center border border-dashed p-8 text-center text-sm text-muted-foreground">
      {children}
    </div>
  )
}

export function DatasetIndex({ catalog }: { catalog: ProjectCatalog }) {
  return (
    <div className="min-h-[calc(100svh-52px)]">
      <ResourceHeader
        eyebrow="DATA FOUNDATION"
        title="Datasets"
        description="Import, inspect, and version the data that powers your analyses and models."
        href="/datasets/new"
        action="Import dataset"
      />
      <section className="space-y-3 p-5 sm:p-8">
        {catalog.datasets.length === 0 ? (
          <EmptyState>
            <div>
              <MatrixGlyph
                name="database"
                size={28}
                className="mx-auto mb-3 text-primary"
              />
              <p>No datasets yet.</p>
              <Link
                href="/datasets/new"
                className="mt-2 inline-block text-primary hover:underline"
              >
                Import your first dataset
              </Link>
            </div>
          </EmptyState>
        ) : (
          catalog.datasets.map((dataset: DatasetResource) => (
            <Link
              key={dataset.version_id}
              href={`/datasets/${dataset.version_id}`}
              className="group flex flex-col gap-4 border p-4 transition-colors hover:border-primary/60 hover:bg-primary/[0.03] sm:flex-row sm:items-center sm:justify-between"
            >
              <div className="flex min-w-0 items-center gap-3">
                <span className="grid size-9 shrink-0 place-items-center border text-primary">
                  <MatrixGlyph name="database" size={18} />
                </span>
                <div className="min-w-0">
                  <p className="truncate font-medium">{dataset.name}</p>
                  <p className="mt-1 font-mono text-[10px] text-muted-foreground">
                    V{dataset.version_number ?? "—"} ·{" "}
                    {dataset.status?.toUpperCase() ?? "UNKNOWN"} ·{" "}
                    {timestamp(dataset.created_at)}
                  </p>
                </div>
              </div>
              <div className="flex items-center gap-5 font-mono text-[10px] text-muted-foreground sm:text-right">
                <span>{dataset.row_count?.toLocaleString() ?? "—"} ROWS</span>
                <span>{dataset.column_count ?? "—"} COLS</span>
                <MatrixGlyph
                  name="arrow"
                  size={16}
                  className="text-primary transition-transform group-hover:translate-x-1"
                />
              </div>
            </Link>
          ))
        )}
      </section>
    </div>
  )
}

export function AnalysisIndex({ catalog }: { catalog: ProjectCatalog }) {
  return (
    <div className="min-h-[calc(100svh-52px)]">
      <ResourceHeader
        eyebrow="ANALYSIS WORKSPACE"
        title="Analyses"
        description="Open a durable analysis workspace for a dataset. New chats and saved work stay attached to the same version."
        href={
          catalog.datasets[0]
            ? `/analysis/${catalog.datasets[0].version_id}`
            : "/datasets/new"
        }
        action={catalog.datasets[0] ? "Start analysis" : "Import dataset"}
      />
      <section className="space-y-3 p-5 sm:p-8">
        {catalog.analyses.length === 0 ? (
          <EmptyState>
            <div>
              <MatrixGlyph
                name="agent"
                size={28}
                className="mx-auto mb-3 text-primary"
              />
              <p>No saved analyses yet.</p>
              <p className="mt-2 text-xs">
                Choose a dataset to start an analysis workspace.
              </p>
            </div>
          </EmptyState>
        ) : (
          catalog.analyses.map((analysis: AnalysisResource) => (
            <Link
              key={`${analysis.version_id}-${analysis.updated_at}`}
              href={`/analysis/${analysis.version_id}`}
              className="group flex flex-col gap-4 border p-4 transition-colors hover:border-primary/60 hover:bg-primary/[0.03] sm:flex-row sm:items-center sm:justify-between"
            >
              <div className="flex min-w-0 items-center gap-3">
                <span className="grid size-9 shrink-0 place-items-center border text-primary">
                  <MatrixGlyph name="agent" size={18} />
                </span>
                <div className="min-w-0">
                  <p className="truncate font-medium">{analysis.title}</p>
                  <p className="mt-1 font-mono text-[10px] text-muted-foreground">
                    {analysis.dataset_name} · UPDATED{" "}
                    {timestamp(analysis.updated_at)}
                  </p>
                </div>
              </div>
              <MatrixGlyph
                name="arrow"
                size={16}
                className="text-primary transition-transform group-hover:translate-x-1"
              />
            </Link>
          ))
        )}
      </section>
    </div>
  )
}
