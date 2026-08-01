"use client"

import Link from "next/link"
import { useRouter } from "next/navigation"
import { useEffect, useRef, useState } from "react"

import { Badge } from "@/components/ui/badge"
import { Button, buttonVariants } from "@/components/ui/button"
import { DatasetPreviewTable } from "@/components/product/dataset-preview-table"
import {
  KusamaConfirmDialog,
  type KusamaConfirmRequest,
} from "@/components/ui/kusama-confirm-dialog"
import { Progress } from "@/components/ui/progress"
import { MatrixGlyph } from "@/components/ui/matrix-glyph"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { apiUrl, DatasetVersion, formatBytes } from "@/lib/datasets"
import { authenticatedFetch } from "@/lib/api-client"
import { createClient } from "@/lib/supabase/client"

type QueryResult = { columns: string[]; rows: unknown[][]; truncated: boolean }
type VersionSummary = {
  id: string
  version_number: number
  status: string
  row_count: number
  column_count: number
  health_status: string
  source_filename: string
  created_at: string
}
type VersionComparison = {
  base_version: number
  target_version: number
  row_count_delta: number
  completeness_delta: number
  duplicate_percentage_delta: number
  added_columns: string[]
  removed_columns: string[]
  changed_columns: { name: string }[]
}
type Distribution = {
  status: string
  columns: {
    name: string
    type: string
    values: { value: string; count: number }[]
  }[]
}
type LineageEdge = {
  upstream_type: string
  upstream_id: string
  downstream_type: string
  downstream_id: string
  relationship: string
}
type RunLifecycle = {
  status: string
  error_message?: string | null
  output_version_id?: string | null
}

function formatValue(value: unknown) {
  if (value === null) return "NULL"
  if (typeof value === "object") return JSON.stringify(value)
  return String(value)
}

async function waitForRunLifecycle(
  projectId: string,
  runId: string,
  onActive: (status: "queued" | "running") => void
) {
  const supabase = createClient()
  await supabase.realtime.setAuth()
  const topic = `project:${projectId}:lifecycle`

  return new Promise<RunLifecycle | null>((resolve, reject) => {
    let settled = false
    let checking = false
    const channel = supabase.channel(topic, { config: { private: true } })
    const timeout = window.setTimeout(() => finish(null), 5 * 60 * 1000)

    function finish(run: RunLifecycle | null) {
      if (settled) return
      settled = true
      window.clearTimeout(timeout)
      void supabase.removeChannel(channel)
      resolve(run)
    }

    function fail(reason: unknown) {
      if (settled) return
      settled = true
      window.clearTimeout(timeout)
      void supabase.removeChannel(channel)
      reject(reason)
    }

    async function check() {
      if (settled || checking) return
      checking = true
      try {
        const response = await authenticatedFetch(`${apiUrl}/runs/${runId}`)
        if (!response.ok) return
        const run = (await response.json()) as RunLifecycle
        if (run.status === "queued" || run.status === "running") {
          onActive(run.status)
          return
        }
        finish(run)
      } catch (reason) {
        if (
          reason instanceof Error &&
          reason.message === "Your session has expired. Sign in again."
        ) {
          fail(reason)
        }
        // Other transient failures can be retried by the next lifecycle event.
      } finally {
        checking = false
      }
    }

    channel
      .on("broadcast", { event: "lifecycle_changed" }, (message) => {
        if (message.payload?.id === runId) void check()
      })
      .subscribe((status) => {
        if (status === "SUBSCRIBED") void check()
      })
  })
}

export function DatasetVersionExplorer({
  dataset,
}: {
  dataset: DatasetVersion
}) {
  const [currentDataset, setCurrentDataset] = useState(dataset)
  const [refreshError, setRefreshError] = useState("")

  useEffect(() => {
    if (currentDataset.status !== "processing") return

    const supabase = createClient()
    const topic = `project:${currentDataset.datasets.project_id}:dataset-status`
    let channel: ReturnType<typeof supabase.channel> | undefined
    let cancelled = false

    async function refresh() {
      try {
        const response = await authenticatedFetch(
          `${apiUrl}/datasets/${currentDataset.id}`
        )
        if (response.ok && !cancelled) {
          const next = (await response.json()) as DatasetVersion
          next.dataset_columns.sort((a, b) => a.position - b.position)
          setCurrentDataset(next)
          setRefreshError("")
        } else if (!response.ok && response.status < 500 && !cancelled) {
          let message = "Could not refresh this dataset."
          try {
            const body = (await response.json()) as { detail?: string }
            message = body.detail ?? message
          } catch {
            // Use the generic message when the error response is not JSON.
          }
          setRefreshError(message)
        }
      } catch (reason) {
        if (
          reason instanceof Error &&
          reason.message === "Your session has expired. Sign in again."
        ) {
          if (!cancelled) setRefreshError(reason.message)
        }
      }
    }

    async function connect() {
      await supabase.realtime.setAuth()
      if (cancelled) return
      channel = supabase
        .channel(topic, { config: { private: true } })
        .on("broadcast", { event: "dataset_status_changed" }, (message) => {
          if (message.payload?.version_id === currentDataset.id) void refresh()
        })
        .subscribe((status) => {
          if (status === "SUBSCRIBED") void refresh()
        })
    }

    const refreshWhenVisible = () => {
      if (document.visibilityState === "visible") void refresh()
    }

    void connect().catch(() => undefined)
    document.addEventListener("visibilitychange", refreshWhenVisible)
    window.addEventListener("online", refreshWhenVisible)

    return () => {
      cancelled = true
      document.removeEventListener("visibilitychange", refreshWhenVisible)
      window.removeEventListener("online", refreshWhenVisible)
      if (channel) void supabase.removeChannel(channel)
    }
  }, [
    currentDataset.datasets.project_id,
    currentDataset.id,
    currentDataset.status,
  ])

  if (refreshError) {
    return (
      <DatasetRefreshError dataset={currentDataset} message={refreshError} />
    )
  }

  if (currentDataset.status !== "ready") {
    return <DatasetProcessing dataset={currentDataset} />
  }

  return <ReadyDatasetVersionExplorer dataset={currentDataset} />
}

function DatasetRefreshError({
  dataset,
  message,
}: {
  dataset: DatasetVersion
  message: string
}) {
  return (
    <div className="grid min-h-[calc(100svh-52px)] place-items-center p-4">
      <section className="w-full max-w-2xl border bg-background">
        <div className="border-b p-4">
          <p className="font-mono text-[9px] text-destructive">
            DATASET REFRESH FAILED
          </p>
          <h1 className="mt-1 text-xl font-medium">{dataset.datasets.name}</h1>
        </div>
        <p className="p-6 text-sm text-destructive">{message}</p>
      </section>
    </div>
  )
}

function DatasetProcessing({ dataset }: { dataset: DatasetVersion }) {
  const failed = dataset.status === "failed"

  return (
    <div className="grid min-h-[calc(100svh-52px)] place-items-center p-4">
      <section className="w-full max-w-2xl border bg-background">
        <div className="flex items-center gap-3 border-b p-4">
          <span className="grid size-9 place-items-center border text-primary">
            <MatrixGlyph
              name="database"
              animated={!failed}
              className={failed ? "text-destructive" : undefined}
            />
          </span>
          <div>
            <p className="font-mono text-[9px] text-primary">
              DATASET INGESTION
            </p>
            <h1 className="text-xl font-medium">{dataset.datasets.name}</h1>
          </div>
        </div>
        <div className="space-y-4 p-6">
          <Badge
            variant="outline"
            className={failed ? "text-destructive" : "text-primary"}
          >
            {dataset.status.toUpperCase()}
          </Badge>
          <p className="text-sm text-muted-foreground">
            {failed
              ? dataset.error_message || "Dataset processing failed."
              : "Kusama is normalizing the source file, profiling its schema, and preparing the immutable Parquet version."}
          </p>
        </div>
      </section>
    </div>
  )
}

function ReadyDatasetVersionExplorer({ dataset }: { dataset: DatasetVersion }) {
  const router = useRouter()
  const [sql, setSql] = useState("SELECT * FROM dataset LIMIT 20")
  const [queryResult, setQueryResult] = useState<QueryResult | null>(null)
  const [queryError, setQueryError] = useState("")
  const [querying, setQuerying] = useState(false)
  const [versions, setVersions] = useState<VersionSummary[]>([])
  const [comparison, setComparison] = useState<VersionComparison | null>(null)
  const [distributions, setDistributions] = useState<Distribution | null>(null)
  const [lineage, setLineage] = useState<LineageEdge[]>([])
  const [runMessage, setRunMessage] = useState("")
  const [metadataError, setMetadataError] = useState("")
  const [runName, setRunName] = useState("Saved SQL analysis")
  const [submitting, setSubmitting] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [confirmRequest, setConfirmRequest] =
    useState<KusamaConfirmRequest | null>(null)
  const submissionKey = useRef<string | null>(null)
  const submissionKind = useRef<string | null>(null)
  const columns = dataset.dataset_columns

  useEffect(() => {
    const controller = new AbortController()
    const load = async <T,>(path: string): Promise<T> => {
      const response = await authenticatedFetch(`${apiUrl}${path}`, {
        signal: controller.signal,
      })
      if (!response.ok) throw new Error("Dataset details could not be loaded")
      return response.json() as Promise<T>
    }
    void Promise.allSettled([
      load<VersionSummary[]>(`/datasets/${dataset.id}/versions`),
      load<Distribution>(`/datasets/${dataset.id}/distributions`),
      load<LineageEdge[]>(`/datasets/${dataset.id}/lineage`),
    ]).then(([versionResult, distributionResult, lineageResult]) => {
      if (versionResult.status === "fulfilled") {
        setVersions(versionResult.value)
        const previous = versionResult.value
          .filter((version) => version.version_number < dataset.version_number)
          .at(-1)
        if (previous) {
          void load<VersionComparison>(
            `/datasets/${dataset.id}/compare/${previous.id}`
          )
            .then(setComparison)
            .catch(() => setComparison(null))
        }
      }
      if (distributionResult.status === "fulfilled") {
        setDistributions(distributionResult.value)
      }
      if (lineageResult.status === "fulfilled") {
        setLineage(lineageResult.value)
      }
      if (
        versionResult.status === "rejected" ||
        distributionResult.status === "rejected" ||
        lineageResult.status === "rejected"
      ) {
        setMetadataError("Some metadata is temporarily unavailable.")
      }
    })
    return () => {
      controller.abort()
    }
  }, [dataset.id, dataset.version_number])

  async function runQuery() {
    setQuerying(true)
    setQueryError("")
    try {
      const response = await authenticatedFetch(
        `${apiUrl}/datasets/${dataset.id}/query`,
        {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ sql }),
        }
      )
      const body = await response.json()
      if (!response.ok) throw new Error(body.detail ?? "Query failed")
      setQueryResult(body)
    } catch (reason) {
      setQueryError(reason instanceof Error ? reason.message : "Query failed")
    } finally {
      setQuerying(false)
    }
  }

  async function submitSqlRun(
    kind: "analysis.sql" | "dataset.transform",
    confirmed = false
  ) {
    if (kind === "dataset.transform" && !confirmed) {
      setConfirmRequest({
        title: "Create a new dataset version?",
        description:
          "This will create a new immutable dataset version from the current SQL result.",
        confirmLabel: "Create version",
        onConfirm: () => submitSqlRun(kind, true),
      })
      return
    }
    setSubmitting(true)
    setRunMessage("")
    if (!submissionKey.current || submissionKind.current !== kind) {
      submissionKey.current = crypto.randomUUID()
      submissionKind.current = kind
    }
    try {
      const response = await authenticatedFetch(`${apiUrl}/runs`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          project_id: dataset.datasets.project_id,
          idempotency_key: submissionKey.current,
          command: {
            kind,
            dataset_version_id: dataset.id,
            name: runName.trim(),
            sql,
            ...(kind === "dataset.transform" ? { confirmed: true } : {}),
          },
        }),
      })
      const body = await response.json()
      if (!response.ok) {
        throw new Error(body.detail ?? "Run could not be submitted")
      }
      setRunMessage("Run queued…")
      const run = await waitForRunLifecycle(
        dataset.datasets.project_id,
        body.id,
        (status) =>
          setRunMessage(status === "queued" ? "Run queued…" : "Run running…")
      )
      if (run) {
        submissionKey.current = null
        submissionKind.current = null
        if (run.status === "succeeded") {
          if (kind === "dataset.transform" && run.output_version_id) {
            window.location.assign(`/datasets/${run.output_version_id}`)
          } else {
            setRunMessage(
              "Analysis completed and saved to the project catalog."
            )
            router.refresh()
          }
        } else {
          setRunMessage(run.error_message ?? "Run execution failed.")
        }
        return
      }
      setRunMessage(
        "Run is still processing. Its status is saved in the project ledger."
      )
    } catch (reason) {
      setRunMessage(
        reason instanceof Error ? reason.message : "Run could not be submitted"
      )
    } finally {
      setSubmitting(false)
    }
  }

  async function deleteDataset() {
    if (submitting || deleting) return
    setDeleting(true)
    setMetadataError("")
    try {
      const response = await authenticatedFetch(
        `${apiUrl}/datasets/${dataset.id}`,
        {
          method: "DELETE",
        }
      )
      if (!response.ok) {
        const body = await response.json().catch(() => null)
        throw new Error(body?.detail ?? "Dataset could not be deleted")
      }
      router.push("/datasets")
      router.refresh()
    } catch (reason) {
      setMetadataError(
        reason instanceof Error
          ? reason.message
          : "Dataset could not be deleted"
      )
      setDeleting(false)
    }
  }

  function requestDeleteDataset() {
    if (submitting || deleting) return
    setConfirmRequest({
      title: `Delete ${dataset.datasets.name}?`,
      description:
        "The dataset, all versions, analyses, experiments, models, deployments, prediction history, and lineage will be permanently removed. This cannot be undone.",
      confirmLabel: "Delete dataset",
      destructive: true,
      onConfirm: deleteDataset,
    })
  }

  return (
    <div className="min-h-[calc(100svh-52px)] p-3 sm:p-4">
      <div className="mb-4 flex flex-col justify-between gap-4 border-b pb-4 md:flex-row md:items-end">
        <div>
          <p className="font-mono text-[10px] text-muted-foreground">
            DATASETS / {dataset.datasets.slug.toUpperCase()} / V
            {dataset.version_number}
          </p>
          <div className="mt-2 flex items-center gap-3">
            <h1 className="text-2xl font-medium tracking-tight sm:text-3xl">
              {dataset.datasets.name}
            </h1>
            <Badge variant="outline" className="border-success/40 text-success">
              {dataset.status.toUpperCase()}
            </Badge>
          </div>
          <p className="mt-2 font-mono text-[10px] text-muted-foreground">
            {dataset.row_count.toLocaleString()} ROWS · {dataset.column_count}{" "}
            COLUMNS · PARQUET · {formatBytes(dataset.size_bytes)}
          </p>
        </div>
        <div className="flex gap-2">
          <Link
            href={`/analysis/${dataset.id}`}
            className={buttonVariants({ size: "sm" })}
          >
            <MatrixGlyph name="agent" size={15} animated /> Ask agent
          </Link>
          <Link
            href={`/datasets/new?datasetId=${dataset.dataset_id}&name=${encodeURIComponent(dataset.datasets.name)}`}
            className={buttonVariants({ size: "sm" })}
          >
            <MatrixGlyph name="add" size={15} /> Add version
          </Link>
          <Button
            size="sm"
            variant="ghost"
            className="text-destructive hover:text-destructive"
            onClick={requestDeleteDataset}
            disabled={submitting || deleting}
          >
            <MatrixGlyph name="delete" size={15} />
            Delete
          </Button>
        </div>
      </div>

      <details className="mb-3 border bg-background">
        <summary className="cursor-pointer px-3 py-2 font-mono text-[10px] text-muted-foreground">
          VERSION METADATA
        </summary>
        <dl className="grid gap-3 border-t p-3 font-mono text-[9px] sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <dt className="text-muted-foreground">OWNER</dt>
            <dd className="mt-1 truncate">{dataset.created_by ?? "SYSTEM"}</dd>
          </div>
          <div>
            <dt className="text-muted-foreground">SOURCE</dt>
            <dd className="mt-1 truncate">{dataset.source_filename}</dd>
          </div>
          <div>
            <dt className="text-muted-foreground">STORAGE LOCATION</dt>
            <dd className="mt-1 truncate" title={dataset.normalized_path}>
              {dataset.normalized_path}
            </dd>
          </div>
          <div>
            <dt className="text-muted-foreground">CREATED</dt>
            <dd className="mt-1">
              {new Date(dataset.created_at).toLocaleString()}
            </dd>
          </div>
        </dl>
      </details>
      {metadataError && (
        <p className="mb-3 text-xs text-amber" role="status">
          {metadataError}
        </p>
      )}

      <Tabs defaultValue="preview" className="gap-3">
        <TabsList variant="line">
          {["Preview", "Schema", "Health", "History", "Lineage"].map((tab) => (
            <TabsTrigger key={tab} value={tab.toLowerCase()}>
              {tab}
            </TabsTrigger>
          ))}
        </TabsList>

        <TabsContent value="preview" className="border bg-background">
          <DatasetPreviewTable versionId={dataset.id} schema={columns} />
        </TabsContent>

        <TabsContent value="schema" className="border bg-background">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>#</TableHead>
                <TableHead>Column</TableHead>
                <TableHead>Type</TableHead>
                <TableHead>Null %</TableHead>
                <TableHead>Unique</TableHead>
                <TableHead>Range / mean</TableHead>
                <TableHead>Outliers</TableHead>
                <TableHead>Sample</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {columns.map((column) => (
                <TableRow key={column.name}>
                  <TableCell className="font-mono text-[10px] text-muted-foreground">
                    {column.position + 1}
                  </TableCell>
                  <TableCell className="font-mono text-[11px]">
                    {column.name}
                  </TableCell>
                  <TableCell className="font-mono text-[11px] text-cyan">
                    {column.data_type}
                  </TableCell>
                  <TableCell className="font-mono text-[11px]">
                    {column.null_percentage}%
                  </TableCell>
                  <TableCell className="font-mono text-[11px]">
                    {column.unique_count.toLocaleString()}
                  </TableCell>
                  <TableCell className="font-mono text-[10px] text-muted-foreground">
                    {column.minimum !== null && column.maximum !== null
                      ? `${column.minimum}–${column.maximum}`
                      : "—"}
                    {column.mean !== null ? ` · μ ${column.mean}` : ""}
                  </TableCell>
                  <TableCell className="font-mono text-[11px]">
                    {column.outlier_percentage === null
                      ? "—"
                      : `${column.outlier_percentage}%`}
                  </TableCell>
                  <TableCell className="max-w-64 truncate font-mono text-[11px] text-muted-foreground">
                    {formatValue(column.sample)}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TabsContent>

        <TabsContent value="health" className="grid gap-3 md:grid-cols-2">
          <section className="border bg-background p-5">
            <div className="mb-4 flex justify-between font-mono text-[10px]">
              <span>COMPLETENESS</span>
              <span className="text-amber">{dataset.completeness}%</span>
            </div>
            <Progress value={dataset.completeness} className="h-1" />
          </section>
          <section className="border bg-background p-5">
            <div className="mb-4 flex justify-between font-mono text-[10px]">
              <span>DUPLICATE ROWS</span>
              <span>{dataset.duplicate_percentage}%</span>
            </div>
            <Progress value={dataset.duplicate_percentage} className="h-1" />
          </section>
          <section className="border bg-background p-5 md:col-span-2">
            <div className="mb-4 flex items-center justify-between">
              <span className="font-mono text-[10px]">DISTRIBUTIONS</span>
              <Badge variant="outline">
                {(distributions?.status ?? dataset.health_status).toUpperCase()}
              </Badge>
            </div>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {(distributions?.columns ?? []).slice(0, 12).map((column) => (
                <div key={column.name} className="border p-3">
                  <p className="truncate font-mono text-[10px]">
                    {column.name}
                  </p>
                  <p className="mb-2 font-mono text-[8px] text-muted-foreground">
                    {column.type}
                  </p>
                  {column.values.slice(0, 5).map((value) => (
                    <div
                      key={value.value}
                      className="flex justify-between gap-2 font-mono text-[9px] text-muted-foreground"
                    >
                      <span className="truncate">{value.value}</span>
                      <span>{value.count.toLocaleString()}</span>
                    </div>
                  ))}
                </div>
              ))}
            </div>
          </section>
        </TabsContent>

        <TabsContent value="history" className="border bg-background p-4">
          <div className="space-y-3">
            {versions.map((version) => (
              <Link
                key={version.id}
                href={`/datasets/${version.id}`}
                className="flex items-center justify-between border-l border-primary py-2 pl-4 hover:bg-muted/30"
              >
                <div>
                  <p className="text-sm font-medium">
                    Version {version.version_number}
                  </p>
                  <p className="mt-1 font-mono text-[10px] text-muted-foreground">
                    {version.source_filename} ·{" "}
                    {version.row_count.toLocaleString()} rows ·{" "}
                    {new Date(version.created_at).toLocaleString()}
                  </p>
                </div>
                <Badge variant="outline">
                  {version.id === dataset.id ? "CURRENT" : "IMMUTABLE"}
                </Badge>
              </Link>
            ))}
            {comparison && (
              <div className="grid gap-2 border-t pt-4 font-mono text-[10px] sm:grid-cols-3">
                <span>
                  ROWS {comparison.row_count_delta >= 0 ? "+" : ""}
                  {comparison.row_count_delta}
                </span>
                <span>ADDED COLUMNS {comparison.added_columns.length}</span>
                <span>REMOVED COLUMNS {comparison.removed_columns.length}</span>
              </div>
            )}
          </div>
        </TabsContent>

        <TabsContent value="lineage" className="border bg-background p-4">
          {lineage.length ? (
            lineage.map((edge, index) => (
              <div
                key={`${edge.relationship}-${index}`}
                className="flex items-center gap-3 border-b py-3 font-mono text-[10px] last:border-0"
              >
                <MatrixGlyph name="branch" size={16} className="text-primary" />
                <span>{edge.upstream_type}</span>
                <span className="text-muted-foreground">
                  — {edge.relationship} →
                </span>
                <span>{edge.downstream_type}</span>
              </div>
            ))
          ) : (
            <p className="font-mono text-[10px] text-muted-foreground">
              NO RECORDED DOWNSTREAM RESOURCES YET
            </p>
          )}
        </TabsContent>
      </Tabs>

      <section className="mt-3 border bg-background">
        <div className="flex h-10 items-center justify-between border-b px-3">
          <input
            aria-label="Analysis or transformation name"
            value={runName}
            onChange={(event) => {
              setRunName(event.target.value)
              submissionKey.current = null
            }}
            className="h-8 min-w-0 flex-1 bg-transparent font-mono text-[10px] outline-none placeholder:text-muted-foreground"
            placeholder="Analysis name"
            maxLength={100}
          />
          <div className="flex flex-wrap gap-2">
            <Button
              size="xs"
              variant="outline"
              onClick={() => submitSqlRun("analysis.sql")}
              disabled={submitting || !sql.trim() || !runName.trim()}
            >
              <MatrixGlyph name="save" size={15} /> Save analysis
            </Button>
            <Button
              size="xs"
              variant="outline"
              onClick={() => submitSqlRun("dataset.transform")}
              disabled={submitting || !sql.trim() || !runName.trim()}
            >
              <MatrixGlyph name="branch" size={15} /> Create version
            </Button>
            <Button
              size="xs"
              variant="outline"
              onClick={runQuery}
              disabled={querying || !sql.trim()}
            >
              <MatrixGlyph name="play" size={15} />{" "}
              {querying ? "Running…" : "Run query"}
            </Button>
          </div>
        </div>
        <div className="grid md:grid-cols-2">
          <textarea
            aria-label="SQL query"
            value={sql}
            onChange={(event) => {
              setSql(event.target.value)
              submissionKey.current = null
            }}
            className="min-h-48 resize-y border-b bg-background p-4 font-mono text-xs leading-5 outline-none focus:ring-1 focus:ring-ring md:border-r md:border-b-0"
            spellCheck={false}
          />
          <div className="min-h-48 overflow-auto">
            {queryError ? (
              <p role="alert" className="p-4 text-xs text-destructive">
                {queryError}
              </p>
            ) : queryResult ? (
              <>
                {queryResult.truncated && (
                  <p className="border-b px-3 py-2 font-mono text-[9px] text-amber">
                    RESULT TRUNCATED TO THE SAFE RESPONSE LIMIT
                  </p>
                )}
                <Table>
                  <TableHeader>
                    <TableRow>
                      {queryResult.columns.map((column) => (
                        <TableHead key={column}>{column}</TableHead>
                      ))}
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {queryResult.rows.map((row, index) => (
                      <TableRow key={index}>
                        {row.map((cell, cellIndex) => (
                          <TableCell
                            key={cellIndex}
                            className="font-mono text-[10px]"
                          >
                            {formatValue(cell)}
                          </TableCell>
                        ))}
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </>
            ) : (
              <p className="p-4 font-mono text-[10px] text-muted-foreground">
                RUN A QUERY TO INSPECT THIS VERSION
              </p>
            )}
          </div>
        </div>
        {runMessage && (
          <p
            role="status"
            className="border-t px-4 py-2 text-xs text-muted-foreground"
          >
            {runMessage}
          </p>
        )}
      </section>
      <KusamaConfirmDialog
        open={Boolean(confirmRequest)}
        onOpenChange={(open) => {
          if (!open) setConfirmRequest(null)
        }}
        title={confirmRequest?.title ?? "Confirm action"}
        description={confirmRequest?.description ?? ""}
        confirmLabel={confirmRequest?.confirmLabel}
        destructive={confirmRequest?.destructive}
        pending={submitting || deleting}
        onConfirm={async () => {
          const request = confirmRequest
          if (!request) return
          await request.onConfirm()
          setConfirmRequest(null)
        }}
      />
    </div>
  )
}
