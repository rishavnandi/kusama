"use client"

import { useState } from "react"
import {
  RiCheckboxCircleFill,
  RiPauseFill,
  RiPlayFill,
  RiSendPlane2Line,
  RiSparkling2Line,
  RiTimeLine,
} from "@remixicon/react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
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
import { cohortRows, executionSteps } from "@/lib/mock-data"

const trend = [
  28, 30, 29, 31, 33, 35, 34, 38, 41, 44, 42, 47, 45, 49, 51, 53, 57, 55, 59,
  63,
]
const drivers = [
  ["weekly_active_users", 88],
  ["feature_breadth", 72],
  ["support_tickets_30d", 53],
  ["login_frequency", 42],
  ["seat_utilization", 34],
] as const

function TrendChart() {
  return (
    <div className="relative h-44 border-b border-l px-3 pt-3 pb-5">
      <div className="absolute inset-x-0 top-1/3 border-t border-dashed" />
      <div className="absolute inset-x-0 top-2/3 border-t border-dashed" />
      <div className="flex h-full items-end gap-1">
        {trend.map((value, index) => (
          <span
            key={index}
            className="min-w-1 flex-1 bg-primary/80"
            style={{ height: `${value}%` }}
          />
        ))}
      </div>
      <svg
        viewBox="0 0 400 100"
        preserveAspectRatio="none"
        className="pointer-events-none absolute inset-3 h-[calc(100%-36px)] w-[calc(100%-24px)] text-foreground"
        aria-hidden="true"
      >
        <polyline
          points="0,78 22,73 44,75 66,68 88,66 110,60 132,63 154,52 176,49 198,43 220,45 242,35 264,37 286,29 308,27 330,22 352,17 374,20 400,10"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeDasharray="3 3"
          vectorEffect="non-scaling-stroke"
        />
      </svg>
      <div className="absolute inset-x-3 bottom-1 flex justify-between font-mono text-[8px] text-muted-foreground">
        <span>JAN</span>
        <span>FEB</span>
        <span>MAR</span>
        <span>APR</span>
        <span>MAY</span>
        <span>JUN</span>
      </div>
    </div>
  )
}

export function AnalysisWorkspace() {
  const [running, setRunning] = useState(true)

  return (
    <div className="min-h-[calc(100svh-52px)] p-3">
      <div className="mb-3 flex flex-col justify-between gap-3 border-b pb-3 sm:flex-row sm:items-center">
        <div className="flex items-center gap-3">
          <span className="grid size-8 place-items-center border text-primary">
            <RiSparkling2Line />
          </span>
          <div>
            <p className="font-mono text-[9px] text-primary">
              AGENT ANALYSIS WORKSPACE
            </p>
            <h1 className="text-lg font-medium">Churn driver analysis</h1>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <Badge
            variant="outline"
            className={running ? "text-success" : "text-muted-foreground"}
          >
            {running ? "RUNNING" : "PAUSED"}
          </Badge>
          <Button onClick={() => setRunning((value) => !value)}>
            {running ? (
              <RiPauseFill data-icon="inline-start" />
            ) : (
              <RiPlayFill data-icon="inline-start" />
            )}
            {running ? "Pause plan" : "Run plan"}
          </Button>
        </div>
      </div>

      <div className="grid gap-3 2xl:grid-cols-[330px_minmax(0,1fr)]">
        <aside className="flex min-h-[520px] flex-col border bg-background">
          <div className="border-b px-3 py-2 font-mono text-[10px] text-muted-foreground">
            THREAD / 01_CHURN_DRIVER_ANALYSIS
          </div>
          <div className="flex flex-1 flex-col gap-5 p-4 text-sm">
            <div>
              <p className="mb-2 font-mono text-[10px] text-primary">
                YOU · 10:41 AM
              </p>
              <p>Why is churn rising in enterprise accounts?</p>
            </div>
            <div>
              <p className="mb-2 flex items-center gap-2 font-mono text-[10px]">
                <RiSparkling2Line className="text-primary" />
                KUSAMA AGENT · 10:41 AM
              </p>
              <p className="text-muted-foreground">
                I’ll analyze enterprise churn trends, segment drivers, and
                recent shifts.
              </p>
            </div>
            <div className="border">
              <div className="border-b px-3 py-2 font-mono text-[10px] text-muted-foreground">
                EXECUTION PLAN
              </div>
              {executionSteps.map(([step, status], index) => (
                <div
                  key={step}
                  className="flex items-center gap-2 border-b px-3 py-2 font-mono text-[9px] last:border-0"
                >
                  <span className="text-muted-foreground">0{index + 1}</span>
                  <span className="min-w-0 flex-1">{step}</span>
                  {status === "complete" ? (
                    <RiCheckboxCircleFill className="text-success" />
                  ) : status === "running" ? (
                    <span className="size-2 bg-primary" />
                  ) : (
                    <span className="size-1.5 border" />
                  )}
                </div>
              ))}
            </div>
            <div className="border-l border-primary pl-3 font-mono text-[10px] text-muted-foreground">
              Running step 04 of 06
              <br />
              Identifying top drivers…
            </div>
          </div>
          <div className="flex items-center border-t p-2">
            <Input
              className="border-0 bg-transparent shadow-none"
              placeholder="Ask a follow-up…"
              aria-label="Ask a follow-up"
            />
            <Button size="icon-sm" variant="ghost" aria-label="Send message">
              <RiSendPlane2Line />
            </Button>
          </div>
        </aside>

        <main className="min-w-0 border bg-background">
          <Tabs defaultValue="results" className="gap-0">
            <div className="flex items-center justify-between border-b px-2">
              <TabsList variant="line">
                {["Results", "Code", "Artifacts", "Provenance"].map((tab) => (
                  <TabsTrigger key={tab} value={tab.toLowerCase()}>
                    {tab}
                  </TabsTrigger>
                ))}
              </TabsList>
              <span className="hidden font-mono text-[9px] text-muted-foreground md:inline">
                2026-01-01 → 2026-06-01 · WEEKLY
              </span>
            </div>
            <TabsContent
              value="results"
              className="grid gap-0 2xl:grid-cols-[1fr_300px]"
            >
              <div className="min-w-0 border-b 2xl:border-r 2xl:border-b-0">
                <div className="border-b p-3 font-mono text-[10px] text-muted-foreground">
                  CHURN RATE OVER TIME · ENTERPRISE
                </div>
                <TrendChart />
              </div>
              <aside>
                <div className="border-b p-3 font-mono text-[10px] text-muted-foreground">
                  KEY FINDINGS
                </div>
                <ol className="flex flex-col">
                  {[
                    "Churn increased from 2.1% to 4.7% over five months.",
                    "Manufacturing and retail show the highest lift.",
                    "Accounts with low feature breadth are 2.3× more likely to churn.",
                    "Weekly active users is the strongest leading indicator.",
                  ].map((finding, index) => (
                    <li
                      key={finding}
                      className="flex gap-3 border-b p-3 text-xs leading-5"
                    >
                      <span className="font-mono text-primary">
                        0{index + 1}
                      </span>
                      <span>{finding}</span>
                    </li>
                  ))}
                </ol>
              </aside>

              <div className="grid min-w-0 border-t md:grid-cols-[1.2fr_.8fr] 2xl:col-span-2">
                <section className="min-w-0 border-b md:border-r md:border-b-0">
                  <div className="border-b p-3 font-mono text-[10px] text-muted-foreground">
                    CHURN RATE BY COHORT
                  </div>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Industry</TableHead>
                        <TableHead>ARR band</TableHead>
                        <TableHead>Accounts</TableHead>
                        <TableHead>Churn</TableHead>
                        <TableHead>Δ</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {cohortRows.map((row) => (
                        <TableRow key={row[0]}>
                          {row.map((cell, index) => (
                            <TableCell
                              key={cell}
                              className={
                                index === 4
                                  ? "font-mono text-destructive"
                                  : "font-mono text-[10px]"
                              }
                            >
                              {cell}
                            </TableCell>
                          ))}
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </section>
                <section>
                  <div className="border-b p-3 font-mono text-[10px] text-muted-foreground">
                    TOP DRIVERS · SHAP IMPACT
                  </div>
                  <div className="flex flex-col gap-4 p-4">
                    {drivers.map(([driver, value]) => (
                      <div
                        key={driver}
                        className="grid grid-cols-[130px_1fr] items-center gap-3 font-mono text-[9px]"
                      >
                        <span className="truncate">{driver}</span>
                        <div className="h-2 bg-muted">
                          <div
                            className="h-full bg-primary"
                            style={{ width: `${value}%` }}
                          />
                        </div>
                      </div>
                    ))}
                  </div>
                </section>
              </div>
            </TabsContent>
            {["code", "artifacts", "provenance"].map((tab) => (
              <TabsContent
                key={tab}
                value={tab}
                className="grid min-h-[500px] place-items-center font-mono text-xs text-muted-foreground"
              >
                {tab.toUpperCase()} OUTPUT · MOCK SCREEN
              </TabsContent>
            ))}
          </Tabs>
        </main>
      </div>

      <section className="mt-3 border bg-background">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b px-3 py-2 font-mono text-[9px] text-muted-foreground">
          <span className="flex items-center gap-2">
            <RiTimeLine /> LIVE EXECUTION · MODAL-SANDBOX-7F3A
          </span>
          <span>ELAPSED 00:01:42 · EST. REMAINING 00:02:18</span>
        </div>
        <div className="grid gap-0 lg:grid-cols-[260px_1fr]">
          <div className="border-b p-3 lg:border-r lg:border-b-0">
            <div className="mb-2 flex justify-between font-mono text-[9px]">
              <span>STEP 04 / 06</span>
              <span className="text-primary">67%</span>
            </div>
            <Progress value={67} className="h-1" />
          </div>
          <pre className="overflow-x-auto p-3 font-mono text-[9px] leading-5 text-muted-foreground">
            <code>{`10:41:09  Booting container image kusama/analysis:py313\n10:41:14  Mounting dataset customer_churn_v3\n10:42:01  Executing slice_cohorts.py\n10:42:21  Reading table marts.enterprise_accounts`}</code>
          </pre>
        </div>
      </section>
    </div>
  )
}
