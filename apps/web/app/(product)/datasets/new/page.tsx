import { DatasetImport } from "@/components/product/dataset-import"

export default async function NewDatasetPage({
  searchParams,
}: {
  searchParams: Promise<{ datasetId?: string; name?: string }>
}) {
  const { datasetId, name } = await searchParams
  return <DatasetImport datasetId={datasetId} initialName={name} />
}
