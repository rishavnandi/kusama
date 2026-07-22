"use client"

import { useEffect, useState } from "react"
import Link from "next/link"
import { RiFlaskLine, RiPlayLine } from "@remixicon/react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { apiUrl } from "@/lib/datasets"
import type { ProjectCatalog } from "@/lib/project-context"
import type { ProductStudio } from "@/lib/studio"
import { createClient } from "@/lib/supabase/client"

function timestamp(value: string) {
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(new Date(value))
}

export function StudioDashboard({
  catalog,
  initialStudio,
}: {
  catalog: ProjectCatalog
  initialStudio: ProductStudio
}) {
  const [studio, setStudio] = useState(initialStudio)
  const [target, setTarget] = useState("")
  const [datasetVersionId, setDatasetVersionId] = useState(
    catalog.datasets.find((dataset) => dataset.status === "ready")
      ?.version_id ?? ""
  )
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const hasActiveRuns = studio.runs.some((run) =>
    ["queued", "running"].includes(run.status)
  )

  useEffect(() => {
    if (!hasActiveRuns) return
    let cancelled = false
    let timer: number
    async function poll() {
      try {
        const { data } = await createClient().auth.getSession()
        const token = data.session?.access_token
        if (!token) return
        const response = await fetch(
          `${apiUrl}/projects/${catalog.active.project_id}/studio`,
          { headers: { authorization: `Bearer ${token}` } }
        )
        if (response.ok && !cancelled) {
          setStudio((await response.json()) as ProductStudio)
        }
      } catch {
        // Preserve the last successful snapshot and retry while work is active.
      } finally {
        if (!cancelled) timer = window.setTimeout(poll, 1500)
      }
    }
    timer = window.setTimeout(poll, 1500)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [catalog.active.project_id, hasActiveRuns])

  async function refresh() {
    const { data } = await createClient().auth.getSession()
    const token = data.session?.access_token
    if (!token) return
    const response = await fetch(
      `${apiUrl}/projects/${catalog.active.project_id}/studio`,
      { headers: { authorization: `Bearer ${token}` } }
    )
    if (response.ok) setStudio((await response.json()) as ProductStudio)
  }

  async function startTraining() {
    if (!datasetVersionId || !target.trim()) return
    setSubmitting(true)
    setError(null)
    try {
      const { data } = await createClient().auth.getSession()
      const token = data.session?.access_token
      if (!token) throw new Error("Your session expired")
      const response = await fetch(`${apiUrl}/runs`, {
        method: "POST",
        headers: {
          authorization: `Bearer ${token}`,
          "content-type": "application/json",
        },
        body: JSON.stringify({
          project_id: catalog.active.project_id,
          idempotency_key: crypto.randomUUID(),
          command: {
            kind: "training.start",
            dataset_version_id: datasetVersionId,
            name: `${target.trim()} model`,
            approved: true,
            config: { target: target.trim() },
          },
        }),
      })
      if (!response.ok) throw new Error("Training could not be submitted")
      await refresh()
    } catch (submissionError) {
      setError(
        submissionError instanceof Error
          ? submissionError.message
          : "Training failed"
      )
    } finally {
      setSubmitting(false)
    }
  }

  async function submitCommand(command: Record<string, unknown>) {
    setSubmitting(true)
    setError(null)
    try {
      const { data } = await createClient().auth.getSession()
      const token = data.session?.access_token
      if (!token) throw new Error("Your session expired")
      const response = await fetch(`${apiUrl}/runs`, {
        method: "POST",
        headers: {
          authorization: `Bearer ${token}`,
          "content-type": "application/json",
        },
        body: JSON.stringify({
          project_id: catalog.active.project_id,
          idempotency_key: crypto.randomUUID(),
          command,
        }),
      })
      if (!response.ok) throw new Error("Command could not be submitted")
      await refresh()
    } catch (commandError) {
      setError(
        commandError instanceof Error ? commandError.message : "Command failed"
      )
    } finally {
      setSubmitting(false)
    }
  }

  async function controlRun(
    runId: string,
    action: "approve" | "cancel" | "retry"
  ) {
    const { data } = await createClient().auth.getSession()
    const token = data.session?.access_token
    if (!token) return
    const response = await fetch(`${apiUrl}/runs/${runId}/${action}`, {
      method: "POST",
      headers: {
        authorization: `Bearer ${token}`,
        "content-type": "application/json",
      },
      body: JSON.stringify({ reason: `${action} requested from Model Studio` }),
    })
    if (response.ok) await refresh()
  }

  return (
    <div className="min-h-[calc(100svh-52px)]">
      <header className="border-b px-5 py-8 sm:px-8">
        <p className="font-mono text-[10px] text-primary">MODEL STUDIO</p>
        <h1 className="mt-2 text-3xl font-medium tracking-tight">
          Build, compare, and deploy
        </h1>
        <p className="mt-2 max-w-2xl text-sm leading-6 text-muted-foreground">
          Every analysis, experiment, model, and deployment is an immutable
          resource backed by the same durable run ledger.
        </p>
      </header>

      <section className="grid border-b lg:grid-cols-[minmax(0,1fr)_360px]">
        <div className="p-5 sm:p-8">
          <div className="mb-5 flex items-center gap-3">
            <RiFlaskLine className="text-primary" />
            <h2 className="text-lg font-medium">New experiment</h2>
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <label className="grid gap-2 text-xs">
              Ready dataset
              <select
                className="h-10 border bg-background px-3 text-sm"
                value={datasetVersionId}
                onChange={(event) => setDatasetVersionId(event.target.value)}
              >
                {catalog.datasets
                  .filter((dataset) => dataset.status === "ready")
                  .map((dataset) => (
                    <option
                      key={dataset.version_id}
                      value={dataset.version_id ?? ""}
                    >
                      {dataset.name} · v{dataset.version_number}
                    </option>
                  ))}
              </select>
            </label>
            <label className="grid gap-2 text-xs">
              Target column
              <input
                className="h-10 border bg-background px-3 text-sm"
                value={target}
                onChange={(event) => setTarget(event.target.value)}
                placeholder="churned"
              />
            </label>
          </div>
          <div className="mt-5 flex items-center gap-3">
            <Button
              onClick={startTraining}
              disabled={submitting || !target.trim()}
            >
              <RiPlayLine /> {submitting ? "Submitting…" : "Approve and train"}
            </Button>
            {error && <p className="text-xs text-destructive">{error}</p>}
          </div>
        </div>
        <div className="border-t p-5 sm:p-8 lg:border-t-0 lg:border-l">
          <p className="font-mono text-[10px] text-muted-foreground">
            DURABLE RUNS
          </p>
          <p className="mt-3 text-3xl font-medium">{studio.runs.length}</p>
          <p className="mt-2 text-sm text-muted-foreground">
            Queued, approval-gated, running, completed, failed, and cancelled
            attempts.
          </p>
        </div>
      </section>

      <section id="experiments" className="border-b p-5 sm:p-8">
        <h2 className="text-lg font-medium">Experiments</h2>
        <div className="mt-5 divide-y border">
          {studio.experiments.length ? (
            studio.experiments.map((experiment) => (
              <div
                key={experiment.id}
                className="grid gap-3 p-4 sm:grid-cols-[1fr_auto]"
              >
                <div>
                  <p className="text-sm font-medium">{experiment.name}</p>
                  <p className="mt-1 font-mono text-[9px] text-muted-foreground">
                    {experiment.task.toUpperCase()} · TARGET{" "}
                    {experiment.target_column} ·{" "}
                    {timestamp(experiment.created_at)}
                  </p>
                  <div className="mt-2 flex flex-wrap gap-2 font-mono text-[9px] text-muted-foreground">
                    {studio.candidates
                      .filter(
                        (candidate) => candidate.experiment_id === experiment.id
                      )
                      .slice(0, 3)
                      .map((candidate) => (
                        <span key={candidate.id} className="border px-2 py-1">
                          #{candidate.rank} {candidate.algorithm} ·{" "}
                          {String(candidate.metrics.primary_score ?? "—")}
                        </span>
                      ))}
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <Badge variant="outline">{experiment.status}</Badge>
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={submitting}
                    onClick={() =>
                      void submitCommand({
                        kind: "training.start",
                        dataset_version_id: experiment.dataset_version_id,
                        name: `${experiment.name} clone`,
                        approved: true,
                        config: experiment.config,
                      })
                    }
                  >
                    Clone
                  </Button>
                  {studio.candidates.find(
                    (candidate) =>
                      candidate.experiment_id === experiment.id &&
                      candidate.rank === 1
                  ) && (
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={submitting}
                      onClick={() => {
                        const candidate = studio.candidates.find(
                          (item) =>
                            item.experiment_id === experiment.id &&
                            item.rank === 1
                        )
                        if (candidate)
                          void submitCommand({
                            kind: "model.register",
                            experiment_id: experiment.id,
                            candidate_id: candidate.id,
                            name: experiment.name,
                            approved: true,
                          })
                      }}
                    >
                      Register best
                    </Button>
                  )}
                </div>
              </div>
            ))
          ) : (
            <p className="p-5 text-sm text-muted-foreground">
              No experiments yet.
            </p>
          )}
        </div>
      </section>

      <section id="models" className="grid border-b lg:grid-cols-2">
        <div className="p-5 sm:p-8">
          <h2 className="text-lg font-medium">Registry</h2>
          <div className="mt-5 divide-y border">
            {studio.models.length ? (
              studio.models.map((model) => (
                <div
                  key={model.id}
                  className="flex items-center justify-between gap-3 p-4"
                >
                  <div>
                    <p className="text-sm font-medium">{model.name}</p>
                    <p className="font-mono text-[9px] text-muted-foreground">
                      VERSION {model.version} · {model.task}
                    </p>
                  </div>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={submitting}
                    onClick={() =>
                      void submitCommand({
                        kind: "deployment.promote",
                        model_version_id: model.id,
                        deployment_id: studio.deployments[0]?.id,
                        name: "production",
                        action: studio.deployments.length
                          ? "rolled_back"
                          : "promoted",
                        approved: true,
                      })
                    }
                  >
                    {studio.deployments.length
                      ? "Promote / rollback"
                      : "Deploy"}
                  </Button>
                </div>
              ))
            ) : (
              <p className="p-5 text-sm text-muted-foreground">
                Register a winning candidate after training.
              </p>
            )}
          </div>
        </div>
        <div
          id="deployments"
          className="border-t p-5 sm:p-8 lg:border-t-0 lg:border-l"
        >
          <h2 className="text-lg font-medium">Deployments</h2>
          <div className="mt-5 divide-y border">
            {studio.deployments.length ? (
              studio.deployments.map((deployment) => (
                <div
                  key={deployment.id}
                  className="flex items-center justify-between p-4"
                >
                  <div>
                    <p className="text-sm font-medium">{deployment.name}</p>
                    <p className="font-mono text-[9px] text-muted-foreground">
                      UPDATED {timestamp(deployment.updated_at)}
                    </p>
                  </div>
                  <Badge variant="outline">{deployment.status}</Badge>
                </div>
              ))
            ) : (
              <p className="p-5 text-sm text-muted-foreground">
                No active deployments.
              </p>
            )}
          </div>
        </div>
      </section>

      <section className="p-5 sm:p-8">
        <div className="flex items-center justify-between gap-4">
          <div>
            <h2 className="text-lg font-medium">Run history</h2>
            <p className="mt-1 text-sm text-muted-foreground">
              Auditable attempts survive refreshes and retries.
            </p>
          </div>
          <Link href="/overview" className="text-xs text-primary">
            Project overview
          </Link>
        </div>
        <div className="mt-5 divide-y border">
          {studio.runs.map((run) => (
            <div
              key={run.id}
              className="grid gap-2 p-4 sm:grid-cols-[1fr_auto]"
            >
              <div>
                <p className="font-mono text-[10px]">{run.command_type}</p>
                <p className="mt-1 text-xs text-muted-foreground">
                  {run.error_message ?? timestamp(run.created_at)}
                </p>
              </div>
              <div className="flex items-center gap-2">
                <Badge variant="outline">{run.status}</Badge>
                {run.status === "waiting_approval" && (
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => void controlRun(run.id, "approve")}
                  >
                    Approve
                  </Button>
                )}
                {["queued", "waiting_approval", "running"].includes(
                  run.status
                ) && (
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => void controlRun(run.id, "cancel")}
                  >
                    Cancel
                  </Button>
                )}
                {["failed", "cancelled"].includes(run.status) && (
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => void controlRun(run.id, "retry")}
                  >
                    Retry
                  </Button>
                )}
              </div>
            </div>
          ))}
        </div>
      </section>
    </div>
  )
}
