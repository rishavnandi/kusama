import { notFound } from "next/navigation"

import { DatasetVersionExplorer } from "@/components/product/dataset-version-explorer"
import { getDataset } from "@/lib/datasets"

export default async function DatasetVersionPage({
  params,
}: {
  params: Promise<{ versionId: string }>
}) {
  const { versionId } = await params
  let dataset
  try {
    dataset = await getDataset(versionId)
  } catch {
    notFound()
  }
  return <DatasetVersionExplorer dataset={dataset} />
}
