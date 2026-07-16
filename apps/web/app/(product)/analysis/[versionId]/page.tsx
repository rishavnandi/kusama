import { notFound } from "next/navigation"

import { AgentChat } from "@/components/product/agent-chat"
import { requireUser } from "@/lib/auth"
import { getDataset } from "@/lib/datasets"

export default async function DatasetAnalysisPage({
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
  if (dataset.status !== "ready") notFound()
  return <AgentChat dataset={dataset} />
}
