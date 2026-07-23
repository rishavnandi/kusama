import { notFound } from "next/navigation"

import { AgentChat } from "@/components/product/agent-chat"
import { requireUser } from "@/lib/auth"
import { getDataset } from "@/lib/datasets"

export default async function DatasetAnalysisPage({
  params,
  searchParams,
}: {
  params: Promise<{ versionId: string }>
  searchParams: Promise<{ prompt?: string }>
}) {
  const { versionId } = await params
  const { prompt = "" } = await searchParams
  const { accessToken } = await requireUser()
  let dataset
  try {
    dataset = await getDataset(versionId, accessToken)
  } catch {
    notFound()
  }
  if (dataset.status !== "ready") notFound()
  return <AgentChat dataset={dataset} initialPrompt={prompt.slice(0, 4000)} />
}
