import { AnalysisIndex } from "@/components/product/resource-index"
import { requireUser } from "@/lib/auth"
import { getProjectCatalog } from "@/lib/project-context"

export default async function AnalysisPage() {
  const { accessToken } = await requireUser()
  const catalog = await getProjectCatalog(accessToken)
  return <AnalysisIndex catalog={catalog} />
}
