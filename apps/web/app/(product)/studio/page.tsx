import { StudioDashboard } from "@/components/product/studio-dashboard"
import { requireUser } from "@/lib/auth"
import { getProjectCatalog } from "@/lib/project-context"
import { getProductStudio } from "@/lib/studio"

export default async function StudioPage() {
  const { accessToken } = await requireUser()
  const catalog = await getProjectCatalog(accessToken)
  const studio = await getProductStudio(accessToken, catalog.active.project_id)

  return <StudioDashboard catalog={catalog} initialStudio={studio} />
}
