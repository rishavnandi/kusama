"use client"

import Link from "next/link"
import { useEffect, useState } from "react"
import {
  RiAddLine,
  RiLoader4Line,
  RiPlayFill,
  RiRobot2Line,
} from "@remixicon/react"

import { Badge } from "@/components/ui/badge"
import { Button, buttonVariants } from "@/components/ui/button"
import { Progress } from "@/components/ui/progress"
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

type QueryResult = { columns: string[]; rows: unknown[][] }

function formatValue(value: unknown) {
  if (value === null) return "NULL"
  if (typeof value === "object") return JSON.stringify(value)
  return String(value)
}

export function DatasetVersionExplorer({
  dataset,
}: {
  dataset: DatasetVersion
}) {
  const [currentDataset, setCurrentDataset] = useState(dataset)
  const [pollError, setPollError] = useState("")

  useEffect(() => {
    if (currentDataset.status !== "processing") return

    let cancelled = false
    let timer = 0

    async function poll() {
      let continuePolling = true
      try {
        const response = await authenticatedFetch(
          `${apiUrl}/datasets/${currentDataset.id}`
        )
        if (response.ok && !cancelled) {
          const next = (await response.json()) as DatasetVersion
          next.dataset_columns.sort((a, b) => a.position - b.position)
          setCurrentDataset(next)
        } else if (!response.ok && response.status < 500 && !cancelled) {
          continuePolling = false
          let message = "Could not refresh this dataset."
          try {
            const body = (await response.json()) as { detail?: string }
            message = body.detail ?? message
          } catch {
            // Use the generic message when the error response is not JSON.
          }
          setPollError(message)
        }
      } catch (reason) {
        if (
          reason instanceof Error &&
          reason.message === "Your session has expired. Sign in again."
        ) {
          continuePolling = false
          if (!cancelled) setPollError(reason.message)
        }
        // Keep polling through transient network failures.
      } finally {
        if (!cancelled && continuePolling) {
          timer = window.setTimeout(poll, 1500)
        }
      }
    }

    timer = window.setTimeout(poll, 1500)

    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [currentDataset.id, currentDataset.status])

  if (pollError) {
    return <DatasetPollingError dataset={currentDataset} message={pollError} />
  }

  if (currentDataset.status !== "ready") {
    return <DatasetProcessing dataset={currentDataset} />
  }

  return <ReadyDatasetVersionExplorer dataset={currentDataset} />
}

function DatasetPollingError({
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
            <RiLoader4Line className={failed ? "" : "animate-spin"} />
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
  const [sql, setSql] = useState("SELECT * FROM dataset LIMIT 20")
  const [queryResult, setQueryResult] = useState<QueryResult | null>(null)
  const [queryError, setQueryError] = useState("")
  const [querying, setQuerying] = useState(false)
  const columns = dataset.dataset_columns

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
            <RiRobot2Line data-icon="inline-start" /> Ask agent
          </Link>
          <Link href="/datasets/new" className={buttonVariants({ size: "sm" })}>
            <RiAddLine data-icon="inline-start" /> New dataset
          </Link>
        </div>
      </div>

      <Tabs defaultValue="preview" className="gap-3">
        <TabsList variant="line">
          {["Preview", "Schema", "Health", "History"].map((tab) => (
            <TabsTrigger key={tab} value={tab.toLowerCase()}>
              {tab}
            </TabsTrigger>
          ))}
        </TabsList>

        <TabsContent value="preview" className="border bg-background">
          <div className="overflow-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="w-10">#</TableHead>
                  {columns.map((column) => (
                    <TableHead key={column.name}>{column.name}</TableHead>
                  ))}
                </TableRow>
              </TableHeader>
              <TableBody>
                {dataset.preview.map((row, index) => (
                  <TableRow key={index}>
                    <TableCell className="font-mono text-[10px] text-muted-foreground">
                      {index + 1}
                    </TableCell>
                    {columns.map((column) => (
                      <TableCell
                        key={column.name}
                        className="max-w-64 truncate font-mono text-[10px]"
                      >
                        {formatValue(row[column.name])}
                      </TableCell>
                    ))}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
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
        </TabsContent>

        <TabsContent value="history" className="border bg-background p-4">
          <div className="flex items-center justify-between border-l border-primary py-2 pl-4">
            <div>
              <p className="text-sm font-medium">
                Version {dataset.version_number}
              </p>
              <p className="mt-1 font-mono text-[10px] text-muted-foreground">
                {dataset.source_filename} ·{" "}
                {new Date(dataset.created_at).toLocaleString()}
              </p>
            </div>
            <Badge variant="outline">IMMUTABLE</Badge>
          </div>
        </TabsContent>
      </Tabs>

      <section className="mt-3 border bg-background">
        <div className="flex h-10 items-center justify-between border-b px-3">
          <span className="font-mono text-[10px] text-muted-foreground">
            READ-ONLY DUCKDB SQL
          </span>
          <Button
            size="xs"
            variant="outline"
            onClick={runQuery}
            disabled={querying || !sql.trim()}
          >
            <RiPlayFill data-icon="inline-start" />{" "}
            {querying ? "Running…" : "Run query"}
          </Button>
        </div>
        <div className="grid md:grid-cols-2">
          <textarea
            aria-label="SQL query"
            value={sql}
            onChange={(event) => setSql(event.target.value)}
            className="min-h-48 resize-y border-b bg-background p-4 font-mono text-xs leading-5 outline-none focus:ring-1 focus:ring-ring md:border-r md:border-b-0"
            spellCheck={false}
          />
          <div className="min-h-48 overflow-auto">
            {queryError ? (
              <p role="alert" className="p-4 text-xs text-destructive">
                {queryError}
              </p>
            ) : queryResult ? (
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
            ) : (
              <p className="p-4 font-mono text-[10px] text-muted-foreground">
                RUN A QUERY TO INSPECT THIS VERSION
              </p>
            )}
          </div>
        </div>
      </section>
    </div>
  )
}
