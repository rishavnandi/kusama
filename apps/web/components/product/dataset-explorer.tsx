"use client"

import { useMemo, useState } from "react"
import Link from "next/link"
import {
  RiAddLine,
  RiMore2Line,
  RiRefreshLine,
  RiSearchLine,
  RiSparkling2Line,
} from "@remixicon/react"

import { Badge } from "@/components/ui/badge"
import { Button, buttonVariants } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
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
import { datasetColumns, healthColumns } from "@/lib/mock-data"

const typeColor: Record<string, string> = {
  string: "text-amber",
  int8: "text-cyan",
  int16: "text-cyan",
  float32: "text-primary",
  boolean: "text-success",
}

export function DatasetExplorer() {
  const [query, setQuery] = useState("")
  const filteredColumns = useMemo(
    () =>
      datasetColumns.filter((column) =>
        column.name.includes(query.toLowerCase())
      ),
    [query]
  )

  return (
    <div className="min-h-[calc(100svh-52px)] p-3 sm:p-4">
      <div className="mb-4 flex flex-col justify-between gap-4 border-b pb-4 md:flex-row md:items-end">
        <div>
          <p className="font-mono text-[10px] text-muted-foreground">
            DATASETS / CUSTOMER_CHURN_V3
          </p>
          <div className="mt-2 flex items-center gap-3">
            <h1 className="text-2xl font-medium tracking-tight sm:text-3xl">
              customer_churn_v3
            </h1>
            <Badge variant="outline" className="border-amber/40 text-amber">
              MANAGED
            </Badge>
          </div>
          <p className="mt-2 font-mono text-[10px] text-muted-foreground">
            2.4M ROWS · 38 COLUMNS · PARQUET · 12.6 GB · UPDATED 2H AGO
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="ghost" size="sm">
            <RiRefreshLine data-icon="inline-start" />
            Refresh
          </Button>
          <Link href="/datasets/new" className={buttonVariants({ size: "sm" })}>
            <RiAddLine data-icon="inline-start" />
            Import dataset
          </Link>
          <Button variant="outline" size="icon-sm" aria-label="More actions">
            <RiMore2Line />
          </Button>
        </div>
      </div>

      <Tabs defaultValue="preview" className="gap-3">
        <TabsList variant="line" className="max-w-full overflow-x-auto">
          {[
            "Preview",
            "Schema",
            "Health",
            "History",
            "Compare",
            "Analysis",
            "Lineage",
          ].map((tab) => (
            <TabsTrigger key={tab} value={tab.toLowerCase()}>
              {tab}
            </TabsTrigger>
          ))}
        </TabsList>
        <TabsContent
          value="preview"
          className="grid min-w-0 gap-3 xl:grid-cols-[minmax(0,1fr)_280px]"
        >
          <section className="min-w-0 border bg-background">
            <div className="flex h-10 items-center border-b px-3">
              <RiSearchLine className="mr-2 text-muted-foreground" />
              <Input
                value={query}
                onValueChange={setQuery}
                placeholder="Filter columns..."
                aria-label="Filter dataset columns"
                className="h-8 border-0 bg-transparent px-0 shadow-none focus-visible:ring-0"
              />
              <span className="font-mono text-[9px] text-muted-foreground">
                {filteredColumns.length} / 38
              </span>
            </div>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="w-10">#</TableHead>
                  <TableHead>Column</TableHead>
                  <TableHead>Type</TableHead>
                  <TableHead>Null %</TableHead>
                  <TableHead>Unique</TableHead>
                  <TableHead>Sample</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {filteredColumns.map((column, index) => (
                  <TableRow key={column.name}>
                    <TableCell className="font-mono text-[10px] text-muted-foreground">
                      {String(index + 1).padStart(2, "0")}
                    </TableCell>
                    <TableCell className="font-mono text-[11px]">
                      {column.name}
                    </TableCell>
                    <TableCell
                      className={`font-mono text-[11px] ${typeColor[column.type]}`}
                    >
                      {column.type}
                    </TableCell>
                    <TableCell className="font-mono text-[11px]">
                      {column.nulls}
                    </TableCell>
                    <TableCell className="font-mono text-[11px]">
                      {column.unique}
                    </TableCell>
                    <TableCell className="max-w-[220px] truncate font-mono text-[11px] text-muted-foreground">
                      {column.sample}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </section>

          <aside className="border bg-background">
            <div className="border-b p-3 font-mono text-[10px] text-muted-foreground">
              DATA HEALTH
            </div>
            <div className="border-b p-4">
              <div className="mb-5 flex items-end justify-between">
                <span className="font-mono text-[10px] text-muted-foreground">
                  COMPLETENESS
                </span>
                <span className="font-mono text-lg text-amber">91.3%</span>
              </div>
              <Progress value={91.3} className="h-1" />
              <div className="mt-5 flex flex-col gap-3 font-mono text-[10px]">
                <span className="flex justify-between">
                  <span className="text-muted-foreground">VALIDITY</span>
                  <span className="text-cyan">99.7%</span>
                </span>
                <span className="flex justify-between">
                  <span className="text-muted-foreground">DUPLICATES</span>
                  <span>0.02%</span>
                </span>
              </div>
            </div>
            <div className="p-4">
              <p className="mb-4 font-mono text-[10px] text-muted-foreground">
                NULLS BY COLUMN
              </p>
              <div className="flex flex-col gap-4">
                {healthColumns.map(([name, value]) => (
                  <div key={name}>
                    <div className="mb-1.5 flex justify-between font-mono text-[9px]">
                      <span>{name}</span>
                      <span className="text-muted-foreground">
                        {value === 72
                          ? "12.4"
                          : value === 51
                            ? "8.7"
                            : value === 18
                              ? "0.3"
                              : "0.1"}
                        %
                      </span>
                    </div>
                    <div className="h-1 bg-muted">
                      <div
                        className="h-full bg-muted-foreground"
                        style={{ width: `${value}%` }}
                      />
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </aside>

          <section className="border bg-background xl:col-span-2">
            <div className="flex h-10 items-center justify-between border-b px-3">
              <span className="font-mono text-[10px] text-muted-foreground">
                SQL CONSOLE <span className="ml-2 text-success">●</span>
              </span>
              <Button size="xs" variant="outline">
                <RiSparkling2Line data-icon="inline-start" />
                Run query
              </Button>
            </div>
            <div className="grid md:grid-cols-2">
              <pre className="min-h-40 overflow-x-auto border-b p-4 font-mono text-[10px] leading-5 text-muted-foreground md:border-r md:border-b-0">
                <code>
                  <span className="text-primary">SELECT</span>
                  {` contract_type, payment_method,\n       COUNT(*) AS customers,\n       AVG(churn_score) AS avg_churn_score\n`}
                  <span className="text-primary">FROM</span>
                  {` customer_churn_v3\n`}
                  <span className="text-primary">GROUP BY</span>
                  {` 1, 2\n`}
                  <span className="text-primary">ORDER BY</span>
                  {` customers DESC;`}
                </code>
              </pre>
              <div className="p-4 font-mono text-[10px]">
                <div className="grid grid-cols-3 border-b pb-2 text-muted-foreground">
                  <span>contract</span>
                  <span>payment</span>
                  <span>customers</span>
                </div>
                {[
                  ["Month-to-month", "Electronic", "382,521"],
                  ["Month-to-month", "Mailed check", "124,010"],
                  ["One year", "Credit card", "89,745"],
                  ["Two year", "Electronic", "54,301"],
                ].map((row) => (
                  <div
                    key={row.join()}
                    className="grid grid-cols-3 border-b py-2"
                  >
                    {row.map((cell) => (
                      <span key={cell}>{cell}</span>
                    ))}
                  </div>
                ))}
              </div>
            </div>
          </section>
        </TabsContent>
        {["schema", "health", "history", "compare", "analysis", "lineage"].map(
          (tab) => (
            <TabsContent
              key={tab}
              value={tab}
              className="grid min-h-[420px] place-items-center border font-mono text-xs text-muted-foreground"
            >
              {tab.toUpperCase()} VIEW · MOCK SCREEN READY FOR NEXT ITERATION
            </TabsContent>
          )
        )}
      </Tabs>
    </div>
  )
}
