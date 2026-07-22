import { WorkspaceSettings } from "@/components/product/workspace-settings"
import { requireUser } from "@/lib/auth"
import { apiUrl } from "@/lib/datasets"
import { getProjectCatalog } from "@/lib/project-context"

export default async function SettingsPage() {
  const { accessToken } = await requireUser()
  const catalog = await getProjectCatalog(accessToken)
  let operations = null
  if (catalog.active.role === "owner") {
    const response = await fetch(
      `${apiUrl}/workspaces/${catalog.active.workspace_id}/operations`,
      { cache: "no-store", headers: { authorization: `Bearer ${accessToken}` } }
    )
    if (response.ok) operations = await response.json()
  }
  return <WorkspaceSettings catalog={catalog} operations={operations} />
}
