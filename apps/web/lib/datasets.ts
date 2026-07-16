export type DatasetColumn = {
  position: number
  name: string
  data_type: string
  null_percentage: number
  unique_count: number
  sample: unknown
}

export type DatasetVersion = {
  id: string
  version_number: number
  status: "processing" | "ready" | "failed"
  error_message: string | null
  source_filename: string
  source_format: "csv" | "parquet"
  row_count: number
  column_count: number
  size_bytes: number
  completeness: number
  duplicate_percentage: number
  preview: Record<string, unknown>[]
  created_at: string
  datasets: { name: string; slug: string }
  dataset_columns: DatasetColumn[]
}

export const apiUrl = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000"

export async function getDataset(
  versionId: string,
  accessToken: string
): Promise<DatasetVersion> {
  const response = await fetch(`${apiUrl}/datasets/${versionId}`, {
    cache: "no-store",
    headers: { authorization: `Bearer ${accessToken}` },
  })
  if (!response.ok) throw new Error("Dataset version not found")
  const dataset = (await response.json()) as DatasetVersion
  dataset.dataset_columns.sort((a, b) => a.position - b.position)
  return dataset
}

export function formatBytes(bytes: number) {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 ** 2).toFixed(1)} MB`
}
