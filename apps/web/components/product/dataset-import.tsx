"use client"

import { FormEvent, useEffect, useRef, useState } from "react"
import { useRouter } from "next/navigation"
import { Upload } from "tus-js-client"
import posthog from "posthog-js"

import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { MatrixGlyph } from "@/components/ui/matrix-glyph"
import { authenticatedFetch } from "@/lib/api-client"
import { useProjectCatalog } from "@/components/product/project-catalog-context"
import { apiUrl } from "@/lib/datasets"
import { createClient } from "@/lib/supabase/client"

const supabaseUrl = process.env.NEXT_PUBLIC_SUPABASE_URL!
const supabaseStorageUrl = process.env.NEXT_PUBLIC_SUPABASE_STORAGE_URL

type UploadIntent = {
  version_id: string
  bucket: string
  upload_path: string
  status: string
}

const uploadStoragePrefix = "kusama-upload:v1"

function uploadFingerprint(file: File) {
  return `${file.name}:${file.size}:${file.lastModified}:${file.type}`
}

function uploadStorageKey(
  file: File,
  userId: string,
  projectId: string,
  datasetName: string
) {
  return `${uploadStoragePrefix}:${userId}:${projectId}:${encodeURIComponent(datasetName)}:${uploadFingerprint(file)}`
}

function uploadContentType(file: File) {
  return file.name.toLowerCase().endsWith(".csv")
    ? "text/csv"
    : "application/vnd.apache.parquet"
}

function formatBytes(bytes: number) {
  if (bytes >= 1024 * 1024 * 1024) return `${(bytes / 1024 ** 3).toFixed(1)} GB`
  return `${Math.round(bytes / (1024 * 1024))} MB`
}

function resumableUploadEndpoint() {
  const url = new URL(supabaseStorageUrl || supabaseUrl)
  if (
    !supabaseStorageUrl &&
    url.hostname.endsWith(".supabase.co") &&
    !url.hostname.endsWith(".storage.supabase.co")
  ) {
    url.hostname = url.hostname.replace(".supabase.co", ".storage.supabase.co")
  }
  return `${url.origin}/storage/v1/upload/resumable`
}

export function DatasetImport({
  datasetId,
  initialName = "",
}: {
  datasetId?: string
  initialName?: string
}) {
  const router = useRouter()
  const catalog = useProjectCatalog()
  const [file, setFile] = useState<File | null>(null)
  const [sourceMode, setSourceMode] = useState<"file" | "url">("file")
  const [sourceUrl, setSourceUrl] = useState("")
  const [name, setName] = useState(initialName)
  const [error, setError] = useState("")
  const [submitting, setSubmitting] = useState(false)
  const [maxUploadBytes, setMaxUploadBytes] = useState(50_000_000)
  const [progress, setProgress] = useState(0)
  const uploadRef = useRef<Upload | null>(null)
  const rejectUploadRef = useRef<((reason?: unknown) => void) | null>(null)
  const versionRef = useRef<string | null>(null)
  const cancelledRef = useRef(false)
  const attemptRef = useRef(0)

  useEffect(() => {
    let cancelled = false
    void authenticatedFetch(`${apiUrl}/datasets/upload-limits`)
      .then((response) => (response.ok ? response.json() : null))
      .then((body: { max_bytes?: number } | null) => {
        if (!cancelled && body?.max_bytes) setMaxUploadBytes(body.max_bytes)
      })
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [])

  async function cancelVersion(versionId: string) {
    const response = await authenticatedFetch(
      `${apiUrl}/datasets/${versionId}/upload`,
      { method: "DELETE" }
    )
    if (!response.ok) throw new Error("Dataset upload could not be cancelled")
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!file && !sourceUrl.trim()) return
    if (file && file.size > maxUploadBytes) {
      setError(
        `This file exceeds the ${formatBytes(maxUploadBytes)} upload limit.`
      )
      return
    }
    const attempt = ++attemptRef.current
    setSubmitting(true)
    setError("")
    cancelledRef.current = false

    posthog.capture("dataset_import_started", {
      source: file ? "file" : "url",
      file_type: file
        ? file.name.toLowerCase().endsWith(".csv")
          ? "csv"
          : "parquet"
        : undefined,
      file_size_bytes: file?.size,
      is_new_dataset: !datasetId,
    })

    try {
      const {
        data: { session },
      } = await createClient().auth.getSession()
      if (!session) throw new Error("Your session has expired. Sign in again.")
      if (cancelledRef.current || attempt !== attemptRef.current) {
        setSubmitting(false)
        return
      }
      const projectId = catalog?.active.project_id
      if (!projectId) throw new Error("Select a project before importing data.")
      if (!file) {
        const response = await authenticatedFetch(
          `${apiUrl}/datasets/remote-imports`,
          {
            method: "POST",
            headers: { "content-type": "application/json" },
            body: JSON.stringify({
              url: sourceUrl.trim(),
              name: name.trim() || null,
              idempotency_key: crypto.randomUUID(),
              dataset_id: datasetId,
            }),
          }
        )
        const body = await response.json().catch(() => null)
        if (!response.ok)
          throw new Error(body?.detail ?? "Remote dataset import failed")
        router.push(`/datasets/${body.version_id}`)
        router.refresh()
        return
      }
      const datasetName = name.trim() || file.name.replace(/\.[^.]+$/, "")
      const storageKey = uploadStorageKey(
        file,
        session.user.id,
        projectId,
        datasetName
      )
      const idempotencyKey =
        localStorage.getItem(storageKey) ?? crypto.randomUUID()
      localStorage.setItem(storageKey, idempotencyKey)

      const response = await authenticatedFetch(
        `${apiUrl}/datasets/upload-intents`,
        {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            filename: file.name,
            name: datasetName,
            size_bytes: file.size,
            idempotency_key: idempotencyKey,
            dataset_id: datasetId,
          }),
        }
      )
      const body = await response.json()
      if (!response.ok) {
        if (response.status < 500) localStorage.removeItem(storageKey)
        throw new Error(body.detail ?? "Dataset import failed")
      }
      const intent = body as UploadIntent
      versionRef.current = intent.version_id
      if (cancelledRef.current || attempt !== attemptRef.current) {
        try {
          await cancelVersion(intent.version_id)
          setError("Upload cancelled")
        } catch {
          setError("Dataset upload could not be cancelled")
        }
        if (attemptRef.current === attempt + 1) setSubmitting(false)
        return
      }
      if (intent.status !== "processing") {
        if (intent.status === "ready") {
          localStorage.removeItem(storageKey)
          router.push(`/datasets/${intent.version_id}`)
          router.refresh()
          return
        }
        localStorage.removeItem(storageKey)
        throw new Error("This upload is no longer pending")
      }
      if (cancelledRef.current || attempt !== attemptRef.current) return

      await new Promise<void>((resolve, reject) => {
        rejectUploadRef.current = reject
        const upload = new Upload(file, {
          endpoint: resumableUploadEndpoint(),
          headers: {
            authorization: `Bearer ${session.access_token}`,
            "x-upsert": "true",
          },
          metadata: {
            bucketName: intent.bucket,
            objectName: intent.upload_path,
            contentType: uploadContentType(file),
            cacheControl: "3600",
          },
          chunkSize: 6 * 1024 * 1024,
          retryDelays: [0, 3000, 5000, 10000, 20000],
          uploadDataDuringCreation: true,
          removeFingerprintOnSuccess: true,
          onProgress: (uploaded, total) =>
            setProgress(Math.round((uploaded / total) * 100)),
          onError: reject,
          onSuccess: () => resolve(),
        })
        uploadRef.current = upload
        void upload
          .findPreviousUploads()
          .then((previous) => {
            if (cancelledRef.current || attempt !== attemptRef.current) return
            if (previous.length) upload.resumeFromPreviousUpload(previous[0])
            if (!cancelledRef.current && attempt === attemptRef.current)
              upload.start()
          })
          .catch(reject)
      })

      const complete = await authenticatedFetch(
        `${apiUrl}/datasets/${intent.version_id}/complete`,
        { method: "POST" }
      )
      const completed = await complete.json()
      if (!complete.ok) {
        if (complete.status < 500) localStorage.removeItem(storageKey)
        throw new Error(completed.detail ?? "Dataset import failed")
      }
      if (cancelledRef.current || attempt !== attemptRef.current) return
      localStorage.removeItem(storageKey)
      posthog.capture("dataset_import_accepted", {
        version_id: intent.version_id,
        is_new_dataset: !datasetId,
      })
      router.push(`/datasets/${intent.version_id}`)
      router.refresh()
    } catch (reason) {
      if (cancelledRef.current || attempt !== attemptRef.current) {
        if (attemptRef.current === attempt + 1) setSubmitting(false)
        return
      }
      const errorMessage =
        reason instanceof Error ? reason.message : "Dataset import failed"
      posthog.captureException(
        reason instanceof Error ? reason : new Error(errorMessage)
      )
      setError(errorMessage)
      setSubmitting(false)
    } finally {
      uploadRef.current = null
      rejectUploadRef.current = null
    }
  }

  async function cancel() {
    cancelledRef.current = true
    attemptRef.current += 1
    const hasVersion = versionRef.current !== null
    posthog.capture("dataset_import_cancelled", {
      had_upload_version: hasVersion,
    })
    try {
      await uploadRef.current?.abort(true)
    } catch {
      // Server-side cancellation below remains authoritative.
    }
    rejectUploadRef.current?.(new Error("Upload cancelled"))
    rejectUploadRef.current = null
    try {
      if (versionRef.current) await cancelVersion(versionRef.current)
      setError(hasVersion ? "Upload cancelled" : "Cancelling upload…")
    } catch (reason) {
      setError(
        reason instanceof Error
          ? reason.message
          : "Dataset upload could not be cancelled"
      )
    }
    uploadRef.current = null
    versionRef.current = null
    if (hasVersion) setSubmitting(false)
    setProgress(0)
  }

  return (
    <div className="grid min-h-[calc(100svh-52px)] place-items-center p-4">
      <form onSubmit={submit} className="w-full max-w-2xl border bg-background">
        <div className="flex items-center gap-3 border-b p-4">
          <span className="grid size-9 place-items-center border text-primary">
            <MatrixGlyph name="database" size={20} />
          </span>
          <div>
            <p className="font-mono text-[9px] text-primary">DATA FOUNDATION</p>
            <h1 className="text-xl font-medium">
              {datasetId ? "Add a dataset version" : "Import a dataset"}
            </h1>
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
              disabled={submitting || Boolean(datasetId)}
            />
          </label>

          <div className="grid grid-cols-2 border-b">
            <button
              type="button"
              className={`border-b-2 p-3 text-left font-mono text-[10px] ${sourceMode === "file" ? "border-primary text-primary" : "border-transparent text-muted-foreground"}`}
              onClick={() => {
                setSourceMode("file")
                setSourceUrl("")
              }}
              disabled={submitting}
            >
              UPLOAD FILE
            </button>
            <button
              type="button"
              className={`border-b-2 p-3 text-left font-mono text-[10px] ${sourceMode === "url" ? "border-primary text-primary" : "border-transparent text-muted-foreground"}`}
              onClick={() => {
                setSourceMode("url")
                setFile(null)
              }}
              disabled={submitting}
            >
              IMPORT LINK
            </button>
          </div>

          {sourceMode === "file" ? (
            <label className="grid min-h-48 cursor-pointer place-items-center border border-dashed p-8 text-center hover:border-primary/60 hover:bg-primary/3">
              <input
                type="file"
                accept=".csv,.parquet,text/csv,application/vnd.apache.parquet"
                className="sr-only"
                disabled={submitting}
                onChange={(event) => {
                  setSourceMode("file")
                  setFile(event.target.files?.[0] ?? null)
                }}
              />
              <span>
                <MatrixGlyph
                  name="upload"
                  size={28}
                  className="mx-auto text-primary"
                />
                <span className="mt-4 block text-sm font-medium">
                  {file ? file.name : "Choose a CSV or Parquet file"}
                </span>
                <span className="mt-2 block font-mono text-[10px] text-muted-foreground">
                  {file
                    ? `${(file.size / 1024).toFixed(1)} KB · ${submitting ? `${progress}% UPLOADED` : "READY TO UPLOAD"}`
                    : `MAXIMUM ${formatBytes(maxUploadBytes)} · ORIGINAL FILE REMAINS PRIVATE`}
                </span>
              </span>
            </label>
          ) : (
            <label className="block">
              <span className="mb-2 block font-mono text-[10px] text-muted-foreground">
                PUBLIC OR SIGNED DATASET URL
              </span>
              <Input
                value={sourceUrl}
                onValueChange={setSourceUrl}
                placeholder="https://github.com/org/repo/blob/main/data.csv"
                disabled={submitting}
              />
              <span className="mt-2 block text-xs leading-5 text-muted-foreground">
                Supports GitHub CSV/Parquet links and public or pre-signed S3
                URLs. Kusama streams the link server-side.
              </span>
            </label>
          )}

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
            {submitting ? `UPLOADING · ${progress}%` : "READY"}
          </span>
          {submitting ? (
            <Button
              type="button"
              variant="outline"
              onClick={() => void cancel()}
            >
              Cancel upload
            </Button>
          ) : (
            <Button type="submit" disabled={!file && !sourceUrl.trim()}>
              <MatrixGlyph name="arrow" size={15} />
              Import dataset
            </Button>
          )}
        </div>
      </form>
    </div>
  )
}
