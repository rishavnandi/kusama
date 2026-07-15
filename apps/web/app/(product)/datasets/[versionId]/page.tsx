import { notFound } from "next/navigation"

import { DatasetVersionExplorer } from "@/components/product/dataset-version-explorer"
import { getDataset } from "@/lib/datasets"
import { requireUser } from "@/lib/auth"

export default async function DatasetVersionPage({
  params,
}: {
  params: Promise<{ versionId: string }>
}) {
  const { versionId } = await params
  const { accessToken } = await requireUser()
  let dataset
  try {
    dataset = await getDataset(versionId, accessToken)
  } catch {
    notFound()
  }
  return <DatasetVersionExplorer dataset={dataset} />
}
