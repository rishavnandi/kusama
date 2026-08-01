"use client"

import { useCallback, useEffect, useState } from "react"
import Link from "next/link"
import posthog from "posthog-js"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import {
  KusamaConfirmDialog,
  type KusamaConfirmRequest,
} from "@/components/ui/kusama-confirm-dialog"
import { MatrixGlyph } from "@/components/ui/matrix-glyph"
import { PredictionConsole } from "@/components/product/prediction-console"
import { ProviderIcon } from "@/components/product/provider-icon"
import { apiUrl, type DatasetColumn } from "@/lib/datasets"
import type { ProjectCatalog } from "@/lib/project-context"
import type { ExecutionPolicy, ProductStudio, StudioRun } from "@/lib/studio"
import { createClient } from "@/lib/supabase/client"
import { useProjectLifecycle } from "@/lib/use-project-lifecycle"

function timestamp(value: string) {
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: "UTC",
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
  const [datasetColumns, setDatasetColumns] = useState<DatasetColumn[]>([])
  const [schemaLoading, setSchemaLoading] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [policy, setPolicy] = useState<ExecutionPolicy | null>(null)
  const [cpu, setCpu] = useState(1)
  const [memoryMb, setMemoryMb] = useState(2048)
  const [gpu, setGpu] = useState("none")
  const [gpuCount, setGpuCount] = useState(1)
  const [timeoutSeconds, setTimeoutSeconds] = useState(120)
  const [recipientEmail, setRecipientEmail] = useState("")
  const [emailRunId, setEmailRunId] = useState<string | null>(null)
  const [confirmRequest, setConfirmRequest] =
    useState<KusamaConfirmRequest | null>(null)
  const gmailConnection = studio.connections.find(
    (connection) =>
      connection.toolkit === "gmail" && connection.status === "active"
  )
  const hasCompletedModelMetrics = studio.experiments.some((experiment) =>
    studio.candidates.some(
      (candidate) =>
        candidate.experiment_id === experiment.id &&
        experiment.status === "succeeded" &&
        Object.keys(candidate.metrics).length > 0
    )
  )
  const emailRun = emailRunId
    ? studio.runs.find((run) => run.id === emailRunId)
    : undefined
  const refresh = useCallback(async () => {
    try {
      const { data } = await createClient().auth.getSession()
      const token = data.session?.access_token
      if (!token) return
      const response = await fetch(
        `${apiUrl}/projects/${catalog.active.project_id}/studio`,
        { headers: { authorization: `Bearer ${token}` } }
      )
      if (response.ok) setStudio((await response.json()) as ProductStudio)
    } catch {
      // Keep the last known state when a background refresh is interrupted.
    }
  }, [catalog.active.project_id])

  useProjectLifecycle(catalog.active.project_id, refresh)

  useEffect(() => {
    let cancelled = false
    if (!datasetVersionId) {
      return
    }

    async function loadDatasetSchema() {
      setSchemaLoading(true)
      try {
        const { data } = await createClient().auth.getSession()
        const token = data.session?.access_token
        if (!token) return
        const response = await fetch(`${apiUrl}/datasets/${datasetVersionId}`, {
          headers: { authorization: `Bearer ${token}` },
        })
        if (!response.ok) throw new Error("Dataset schema unavailable")
        const body = (await response.json()) as {
          dataset_columns?: DatasetColumn[]
        }
        if (!cancelled) {
          setDatasetColumns(
            [...(body.dataset_columns ?? [])].sort(
              (left, right) => left.position - right.position
            )
          )
        }
      } catch {
        if (!cancelled) setDatasetColumns([])
      } finally {
        if (!cancelled) setSchemaLoading(false)
      }
    }

    void loadDatasetSchema()
    return () => {
      cancelled = true
    }
  }, [datasetVersionId])

  useEffect(() => {
    let cancelled = false
    async function loadPolicy() {
      try {
        const { data } = await createClient().auth.getSession()
        const token = data.session?.access_token
        if (!token) return
        const response = await fetch(`${apiUrl}/execution-policy`, {
          headers: { authorization: `Bearer ${token}` },
        })
        if (!cancelled && response.ok) {
          const next = (await response.json()) as ExecutionPolicy
          setPolicy(next)
          setTimeoutSeconds((current) =>
            Math.min(current, next.max_runtime_seconds)
          )
          setCpu((current) => Math.min(current, next.max_cpu))
          setMemoryMb((current) => Math.min(current, next.max_memory_mb))
          setGpu((current) =>
            next.allowed_gpus.includes(current)
              ? current
              : (next.allowed_gpus[0] ?? "none")
          )
        }
      } catch {
        // Server-provided defaults remain usable during transient API outages.
      }
    }
    void loadPolicy()
    return () => {
      cancelled = true
    }
  }, [])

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
            config: {
              target: target.trim(),
              search: { timeout_seconds: timeoutSeconds },
              compute: {
                cpu,
                memory_mb: memoryMb,
                gpu,
                gpu_count: gpuCount,
                timeout_seconds: timeoutSeconds,
              },
            },
          },
        }),
      })
      const body = await response.json().catch(() => null)
      if (!response.ok) {
        throw new Error(body?.detail ?? "Training could not be submitted")
      }
      posthog.capture("training_submitted", {
        dataset_version_id: datasetVersionId,
        target_column: target.trim(),
        cpu,
        memory_mb: memoryMb,
        gpu,
        timeout_seconds: timeoutSeconds,
      })
      setStudio((current) => ({
        ...current,
        runs: [
          body as StudioRun,
          ...current.runs.filter((run) => run.id !== body.id),
        ],
      }))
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
      const body = await response.json().catch(() => null)
      if (!response.ok)
        throw new Error(body?.detail ?? "Command could not be submitted")
      if (command.kind === "model.register") {
        posthog.capture("model_registration_submitted")
      } else if (command.kind === "deployment.promote") {
        posthog.capture("deployment_change_submitted")
      }
      setStudio((current) => ({
        ...current,
        runs: [
          body as StudioRun,
          ...current.runs.filter((run) => run.id !== body.id),
        ],
      }))
      if (command.kind === "connector.action") {
        setEmailRunId((body as StudioRun).id)
      }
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
    if (response.ok) {
      const run = (await response.json()) as StudioRun
      setStudio((current) => ({
        ...current,
        runs: current.runs.map((item) => (item.id === run.id ? run : item)),
      }))
    }
  }

  async function deleteResource(
    resourceType: "experiments" | "models" | "deployments",
    resourceId: string
  ) {
    setSubmitting(true)
    setError(null)
    try {
      const { data } = await createClient().auth.getSession()
      const token = data.session?.access_token
      if (!token) throw new Error("Your session expired")
      const response = await fetch(
        `${apiUrl}/projects/${catalog.active.project_id}/resources/${resourceType}/${resourceId}`,
        { method: "DELETE", headers: { authorization: `Bearer ${token}` } }
      )
      if (!response.ok) {
        const body = await response.json().catch(() => null)
        throw new Error(body?.detail ?? "Resource could not be deleted")
      }
      setStudio((current) => ({
        ...current,
        experiments:
          resourceType === "experiments"
            ? current.experiments.filter((item) => item.id !== resourceId)
            : current.experiments,
        candidates:
          resourceType === "experiments"
            ? current.candidates.filter(
                (item) => item.experiment_id !== resourceId
              )
            : current.candidates,
        models:
          resourceType === "models"
            ? current.models.filter((item) => item.id !== resourceId)
            : current.models,
        deployments:
          resourceType === "deployments"
            ? current.deployments.filter((item) => item.id !== resourceId)
            : current.deployments,
      }))
    } catch (deletionError) {
      setError(
        deletionError instanceof Error
          ? deletionError.message
          : "Resource could not be deleted"
      )
    } finally {
      setSubmitting(false)
    }
  }

  function requestDeleteResource(
    resourceType: "experiments" | "models" | "deployments",
    resourceId: string,
    label: string
  ) {
    const description =
      resourceType === "models"
        ? "Deleting this model also removes its deployment and prediction history."
        : resourceType === "deployments"
          ? "Deleting this deployment also removes its prediction events and batch prediction results."
          : "Deleting this experiment also removes its registered models, deployments, and prediction history."
    setConfirmRequest({
      title: `Delete ${label}?`,
      description: `This cannot be undone. ${description}`,
      confirmLabel: "Delete resource",
      destructive: true,
      onConfirm: () => deleteResource(resourceType, resourceId),
    })
  }

  const visibleRuns = studio.runs.slice(0, 25)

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
      {error && (
        <p
          role="alert"
          className="border-b bg-destructive/5 px-5 py-3 text-xs text-destructive sm:px-8"
        >
          {error}
        </p>
      )}

      <section className="border-b">
        <div className="p-5 sm:p-8">
          <div className="mb-5 flex items-center gap-3">
            <MatrixGlyph name="experiment" className="text-primary" />
            <h2 className="text-lg font-medium">New experiment</h2>
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <label className="grid gap-2 text-xs">
              Ready dataset
              <select
                className="h-10 w-full border bg-background px-3 text-sm"
                value={datasetVersionId}
                onChange={(event) => {
                  setDatasetVersionId(event.target.value)
                  setTarget("")
                  setDatasetColumns([])
                  setSchemaLoading(Boolean(event.target.value))
                }}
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
              <select
                className="h-10 w-full border bg-background px-3 text-sm"
                value={target}
                disabled={schemaLoading || !datasetColumns.length}
                onChange={(event) => setTarget(event.target.value)}
              >
                <option value="">
                  {schemaLoading
                    ? "Loading columns…"
                    : datasetColumns.length
                      ? "Select a target column"
                      : "No columns available"}
                </option>
                {datasetColumns.map((column) => (
                  <option key={column.name} value={column.name}>
                    {column.name} · {column.data_type}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <div className="mt-4 grid gap-4 border p-4 sm:grid-cols-2 xl:grid-cols-5">
            <label className="grid gap-2 font-mono text-[10px] text-muted-foreground">
              CPU CORES
              <select
                className="h-10 border bg-background px-3 text-sm text-foreground"
                value={cpu}
                onChange={(event) => setCpu(Number(event.target.value))}
              >
                {[0.5, 1, 2, 4, 8, 16]
                  .filter((value) => value <= (policy?.max_cpu ?? 1))
                  .map((value) => (
                    <option key={value}>{value}</option>
                  ))}
              </select>
            </label>
            <label className="grid gap-2 font-mono text-[10px] text-muted-foreground">
              MEMORY
              <select
                className="h-10 border bg-background px-3 text-sm text-foreground"
                value={memoryMb}
                onChange={(event) => setMemoryMb(Number(event.target.value))}
              >
                {[1024, 2048, 4096, 8192, 16384, 32768, 65536]
                  .filter((value) => value <= (policy?.max_memory_mb ?? 2048))
                  .map((value) => (
                    <option key={value} value={value}>
                      {value / 1024} GiB
                    </option>
                  ))}
              </select>
            </label>
            <label className="grid gap-2 font-mono text-[10px] text-muted-foreground">
              ACCELERATOR
              <select
                className="h-10 border bg-background px-3 text-sm text-foreground"
                value={gpu}
                onChange={(event) => {
                  setGpu(event.target.value)
                  setGpuCount(1)
                }}
              >
                {(policy?.allowed_gpus ?? ["none"]).map((value) => (
                  <option key={value} value={value}>
                    {value === "none" ? "CPU only" : value}
                  </option>
                ))}
              </select>
            </label>
            <label className="grid gap-2 font-mono text-[10px] text-muted-foreground">
              GPU COUNT
              <select
                className="h-10 border bg-background px-3 text-sm text-foreground"
                value={gpuCount}
                disabled={gpu === "none"}
                onChange={(event) => setGpuCount(Number(event.target.value))}
              >
                {[1, 2, 4, 8]
                  .filter((value) => {
                    const hardwareLimit =
                      gpu === "A10" ? 4 : gpu === "RTX-PRO-6000" ? 1 : 8
                    return (
                      value <= Math.min(policy?.max_gpus ?? 1, hardwareLimit)
                    )
                  })
                  .map((value) => (
                    <option key={value}>{value}</option>
                  ))}
              </select>
            </label>
            <label className="grid gap-2 font-mono text-[10px] text-muted-foreground">
              MAX RUNTIME
              <select
                className="h-10 border bg-background px-3 text-sm text-foreground"
                value={timeoutSeconds}
                onChange={(event) =>
                  setTimeoutSeconds(Number(event.target.value))
                }
              >
                {[60, 120, 300, 600, 1800, 3600]
                  .filter(
                    (value) => value <= (policy?.max_runtime_seconds ?? 120)
                  )
                  .map((value) => (
                    <option key={value} value={value}>
                      {value < 60 ? `${value}s` : `${value / 60} min`}
                    </option>
                  ))}
              </select>
            </label>
          </div>
          <div className="mt-5 flex items-center gap-3">
            <Button
              onClick={startTraining}
              disabled={submitting || !target.trim()}
            >
              <MatrixGlyph name="play" size={16} />
              {submitting ? "Submitting…" : "Approve and train"}
            </Button>
          </div>
          {policy && (
            <p className="mt-3 font-mono text-[9px] text-muted-foreground">
              {policy.plan.toUpperCase()} · {policy.runs_used_today}/
              {policy.daily_runs ?? "∞"} RUNS TODAY · {policy.active_runs}/
              {policy.concurrent_runs ?? "∞"} ACTIVE
            </p>
          )}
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
                        if (candidate) {
                          void submitCommand({
                            kind: "model.register",
                            experiment_id: experiment.id,
                            candidate_id: candidate.id,
                            name: experiment.name,
                            approved: true,
                          })
                        }
                      }}
                    >
                      Register best
                    </Button>
                  )}
                  <Button
                    size="sm"
                    variant="ghost"
                    className="text-destructive hover:text-destructive"
                    disabled={submitting}
                    aria-label={`Delete ${experiment.name}`}
                    onClick={() =>
                      requestDeleteResource(
                        "experiments",
                        experiment.id,
                        `experiment ${experiment.name}`
                      )
                    }
                  >
                    <MatrixGlyph name="delete" size={15} />
                  </Button>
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
                  <div className="flex items-center gap-2">
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={submitting}
                      onClick={() => {
                        const action = studio.deployments.length
                          ? "rolled_back"
                          : "promoted"
                        void submitCommand({
                          kind: "deployment.promote",
                          model_version_id: model.id,
                          deployment_id: studio.deployments[0]?.id,
                          name: "production",
                          action,
                          approved: true,
                        })
                      }}
                    >
                      {studio.deployments.length
                        ? "Promote / rollback"
                        : "Deploy"}
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="text-destructive hover:text-destructive"
                      disabled={submitting}
                      aria-label={`Delete ${model.name}`}
                      onClick={() =>
                        requestDeleteResource(
                          "models",
                          model.id,
                          `model ${model.name}`
                        )
                      }
                    >
                      <MatrixGlyph name="delete" size={15} />
                    </Button>
                  </div>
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
                  <div className="flex items-center gap-2">
                    <Badge variant="outline">{deployment.status}</Badge>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="text-destructive hover:text-destructive"
                      disabled={submitting}
                      aria-label={`Delete ${deployment.name}`}
                      onClick={() =>
                        requestDeleteResource(
                          "deployments",
                          deployment.id,
                          `deployment ${deployment.name}`
                        )
                      }
                    >
                      <MatrixGlyph name="delete" size={15} />
                    </Button>
                  </div>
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

      {studio.deployments[0] && (
        <section className="border-b p-5 sm:p-8">
          <PredictionConsole
            key={studio.deployments[0].id}
            deploymentId={studio.deployments[0].id}
          />
        </section>
      )}

      <section className="border-b p-5 sm:p-8">
        <p className="font-mono text-[10px] text-primary">APPROVED DELIVERY</p>
        <h2 className="mt-2 text-lg font-medium">Email best model metrics</h2>
        <p className="mt-2 max-w-2xl text-sm text-muted-foreground">
          Kusama builds the message from the strongest completed model in this
          project. Enter a recipient to send the current metrics through your
          connected Gmail account.
        </p>
        <div className="mt-4 flex max-w-xl flex-col gap-2 sm:flex-row sm:items-center">
          <Input
            type="email"
            className="h-10"
            placeholder="you@example.com"
            value={recipientEmail}
            onValueChange={setRecipientEmail}
          />
          <Button
            variant="outline"
            disabled={
              !gmailConnection ||
              !recipientEmail.trim() ||
              !hasCompletedModelMetrics ||
              submitting
            }
            onClick={() =>
              gmailConnection &&
              void submitCommand({
                kind: "connector.action",
                connection_id: gmailConnection.id,
                action: "email_model_metrics",
                recipient_email: recipientEmail.trim(),
                approved: true,
              })
            }
          >
            <ProviderIcon provider="gmail" size={17} />
            Email metrics
          </Button>
        </div>
        {!gmailConnection && (
          <Link
            href="/settings#connections"
            className="mt-3 inline-flex items-center gap-2 text-xs text-primary"
          >
            <ProviderIcon provider="gmail" size={15} />
            Connect Gmail →
          </Link>
        )}
        {!hasCompletedModelMetrics && (
          <p className="mt-3 text-xs text-muted-foreground">
            Complete a successful training run before sending model metrics.
          </p>
        )}
        {emailRun &&
          ["queued", "waiting_approval", "running"].includes(
            emailRun.status
          ) && (
            <p role="status" className="mt-3 text-xs text-primary">
              Metrics email queued; waiting for Gmail confirmation…
            </p>
          )}
        {emailRun?.status === "succeeded" && (
          <p role="status" className="mt-3 text-xs text-primary">
            Metrics email sent to {recipientEmail.trim()}.
          </p>
        )}
        {emailRun && ["failed", "cancelled"].includes(emailRun.status) && (
          <p role="alert" className="mt-3 text-xs text-destructive">
            {emailRun.error_message ?? "Metrics email could not be sent."}
          </p>
        )}
      </section>

      <section id="runs" className="p-5 sm:p-8">
        <div className="flex items-center justify-between gap-4">
          <div>
            <h2 className="text-lg font-medium">Run history</h2>
            <p className="mt-1 text-sm text-muted-foreground">
              Recent attempts are shown here. Older runs stay out of the working
              surface so this page remains usable.
            </p>
          </div>
          <Link href="/overview" className="text-xs text-primary">
            Project overview
          </Link>
        </div>
        <div className="mt-5 divide-y border">
          {visibleRuns.map((run) => (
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
      <KusamaConfirmDialog
        open={Boolean(confirmRequest)}
        onOpenChange={(open) => {
          if (!open) setConfirmRequest(null)
        }}
        title={confirmRequest?.title ?? "Confirm action"}
        description={confirmRequest?.description ?? ""}
        confirmLabel={confirmRequest?.confirmLabel}
        destructive={confirmRequest?.destructive}
        pending={submitting}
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
