"use client"

import { FormEvent, useState } from "react"
import { useRouter } from "next/navigation"
import {
  RiArrowRightLine,
  RiDatabase2Line,
  RiFileUploadLine,
  RiLoader4Line,
} from "@remixicon/react"

import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { apiUrl } from "@/lib/datasets"
import { authenticatedFetch } from "@/lib/api-client"

export function DatasetImport() {
  const router = useRouter()
  const [file, setFile] = useState<File | null>(null)
  const [name, setName] = useState("")
  const [error, setError] = useState("")
  const [submitting, setSubmitting] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!file) return
    setSubmitting(true)
    setError("")

    const data = new FormData()
    data.append("file", file)
    if (name.trim()) data.append("name", name.trim())

    try {
      const response = await authenticatedFetch(`${apiUrl}/datasets`, {
        method: "POST",
        body: data,
      })
      const body = await response.json()
      if (!response.ok) throw new Error(body.detail ?? "Dataset import failed")
      router.push(`/datasets/${body.version_id}`)
    } catch (reason) {
      setError(
        reason instanceof Error ? reason.message : "Dataset import failed"
      )
      setSubmitting(false)
    }
  }

  return (
    <div className="grid min-h-[calc(100svh-52px)] place-items-center p-4">
      <form onSubmit={submit} className="w-full max-w-2xl border bg-background">
        <div className="flex items-center gap-3 border-b p-4">
          <span className="grid size-9 place-items-center border text-primary">
            <RiDatabase2Line />
          </span>
          <div>
            <p className="font-mono text-[9px] text-primary">DATA FOUNDATION</p>
            <h1 className="text-xl font-medium">Import a dataset</h1>
          </div>
        </div>

        <div className="space-y-6 p-5 sm:p-8">
          <label className="block">
            <span className="mb-2 block font-mono text-[10px] text-muted-foreground">
              DATASET NAME · OPTIONAL
            </span>
            <Input
              value={name}
              onValueChange={setName}
              placeholder="Defaults to the file name"
              disabled={submitting}
            />
          </label>

          <label className="grid min-h-48 cursor-pointer place-items-center border border-dashed p-8 text-center hover:border-primary/60 hover:bg-primary/3">
            <input
              type="file"
              accept=".csv,.parquet,text/csv,application/vnd.apache.parquet"
              className="sr-only"
              disabled={submitting}
              onChange={(event) => setFile(event.target.files?.[0] ?? null)}
            />
            <span>
              <RiFileUploadLine className="mx-auto size-7 text-primary" />
              <span className="mt-4 block text-sm font-medium">
                {file ? file.name : "Choose a CSV or Parquet file"}
              </span>
              <span className="mt-2 block font-mono text-[10px] text-muted-foreground">
                {file
                  ? `${(file.size / 1024).toFixed(1)} KB · READY TO PROFILE`
                  : "MAXIMUM 50 MIB · ORIGINAL FILE REMAINS PRIVATE"}
              </span>
            </span>
          </label>

          <div className="border-l border-primary pl-3 text-xs leading-5 text-muted-foreground">
            Kusama will infer the schema, normalize the file to Parquet, and
            create an immutable dataset version with a bounded preview.
          </div>

          {error && (
            <p
              role="alert"
              className="border border-destructive/40 p-3 text-xs text-destructive"
            >
              {error}
            </p>
          )}
        </div>

        <div className="flex items-center justify-between border-t p-4">
          <span className="font-mono text-[9px] text-muted-foreground">
            {submitting ? "UPLOADING · NORMALIZING · PROFILING" : "READY"}
          </span>
          <Button type="submit" disabled={!file || submitting}>
            {submitting ? (
              <RiLoader4Line
                className="animate-spin"
                data-icon="inline-start"
              />
            ) : (
              <RiArrowRightLine data-icon="inline-start" />
            )}
            {submitting ? "Importing…" : "Import dataset"}
          </Button>
        </div>
      </form>
    </div>
  )
}
