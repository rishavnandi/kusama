import { apiUrl } from "@/lib/datasets"

export type StudioRun = {
  id: string
  command_type: string
  status:
    | "queued"
    | "waiting_approval"
    | "running"
    | "succeeded"
    | "failed"
    | "cancelled"
  error_message: string | null
  created_at: string
  runtime_ms: number | null
  compute_profile?: {
    cpu?: number
    memory_mb?: number
    gpu?: string
    gpu_count?: number
    timeout_seconds?: number
  }
}

export type ExecutionPolicy = {
  plan: "free" | "pro" | "admin"
  unlimited: boolean
  daily_runs: number | null
  concurrent_runs: number | null
  daily_connector_actions: number | null
  connector_actions_used_today: number
  max_runtime_seconds: number
  max_cpu: number
  max_memory_mb: number
  max_gpus: number
  allowed_gpus: string[]
  runs_used_today: number
  active_runs: number
  daily_chat_turns: number | null
  chat_turns_used_today: number
}

export type StudioExperiment = {
  id: string
  dataset_version_id: string
  name: string
  task: string
  target_column: string
  primary_metric: string
  status: string
  config: Record<string, unknown>
  created_at: string
}

export type StudioModel = {
  id: string
  name: string
  version: number
  task: string
  created_at: string
  input_schema?: Record<string, unknown> | null
  output_schema?: Record<string, unknown> | null
}

export type StudioCandidate = {
  id: string
  experiment_id: string
  rank: number
  algorithm: string
  metrics: Record<string, number | string | null>
  runtime_ms: number | null
}

export type StudioDeployment = {
  id: string
  name: string
  status: string
  active_model_version_id: string | null
  updated_at: string
}

export type StudioConnection = {
  id: string
  name: string
  provider: "postgres" | "composio"
  toolkit: string | null
  status: string
}

export type ProductStudio = {
  runs: StudioRun[]
  plans: Array<Record<string, unknown>>
  experiments: StudioExperiment[]
  candidates: StudioCandidate[]
  models: StudioModel[]
  deployments: StudioDeployment[]
  connections: StudioConnection[]
}

export async function getProductStudio(
  accessToken: string,
  projectId: string
): Promise<ProductStudio> {
  const response = await fetch(`${apiUrl}/projects/${projectId}/studio`, {
    cache: "no-store",
    signal: AbortSignal.timeout(5_000),
    headers: { authorization: `Bearer ${accessToken}` },
  })
  if (!response.ok) throw new Error("Product studio is unavailable")
  return response.json() as Promise<ProductStudio>
}
