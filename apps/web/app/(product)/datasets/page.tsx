import { DatasetIndex } from "@/components/product/resource-index"
import { requireUser } from "@/lib/auth"
import { getProjectCatalog } from "@/lib/project-context"

export default async function DatasetsPage() {
  const { accessToken } = await requireUser()
  const catalog = await getProjectCatalog(accessToken)
  return <DatasetIndex catalog={catalog} />
}
