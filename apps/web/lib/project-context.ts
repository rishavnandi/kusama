import { apiUrl } from "@/lib/datasets"

export type ProjectSummary = { id: string; name: string }

export type WorkspaceSummary = {
  id: string
  name: string
  role: "owner" | "editor" | "viewer"
  projects: ProjectSummary[]
}

export type DatasetResource = {
  id: string
  name: string
  slug: string
  version_id: string | null
  version_number: number | null
  status: "processing" | "ready" | "failed" | null
  row_count: number | null
  column_count: number | null
  created_at: string
}

export type AnalysisResource = {
  id: string
  title: string
  dataset_name: string
  version_id: string
  updated_at: string
}

export type ActivityResource = {
  id: string
  action: string
  label: string
  created_at: string
}

export type ProjectCatalog = {
  active: {
    workspace_id: string
    workspace_name: string
    project_id: string
    project_name: string
    role: "owner" | "editor" | "viewer"
  }
  workspaces: WorkspaceSummary[]
  datasets: DatasetResource[]
  analyses: AnalysisResource[]
  activity: ActivityResource[]
  entitlement: {
    plan: "free" | "pro" | "admin"
    workspace_limit: number | null
    project_limit: number | null
    workspaces_used: number
    projects_used: number
  }
}

export async function getProjectCatalog(
  accessToken: string
): Promise<ProjectCatalog> {
  const response = await fetch(`${apiUrl}/project-context`, {
    cache: "no-store",
    signal: AbortSignal.timeout(5_000),
    headers: { authorization: `Bearer ${accessToken}` },
  })
  if (!response.ok) throw new Error("Project context is unavailable")
  return response.json() as Promise<ProjectCatalog>
}
