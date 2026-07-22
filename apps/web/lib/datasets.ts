export type DatasetColumn = {
  position: number
  name: string
  data_type: string
  null_percentage: number
  unique_count: number
  sample: unknown
  minimum: number | null
  maximum: number | null
  mean: number | null
  standard_deviation: number | null
  outlier_percentage: number | null
}

export type DatasetVersion = {
  id: string
  version_number: number
  status: "processing" | "ready" | "failed"
  error_message: string | null
  source_filename: string
  source_format: "csv" | "parquet"
  source_path: string
  normalized_path: string
  row_count: number
  column_count: number
  size_bytes: number
  completeness: number
  duplicate_percentage: number
  health_status: "healthy" | "warning" | "unavailable" | "partial"
  distribution_status: "complete" | "partial" | null
  preview: Record<string, unknown>[]
  created_at: string
  updated_at: string
  created_by: string | null
  parent_version_id: string | null
  dataset_id: string
  datasets: { name: string; slug: string; project_id: string }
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
