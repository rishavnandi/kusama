"use client"

import { FormEvent, useRef, useState } from "react"
import { useRouter } from "next/navigation"
import { Upload } from "tus-js-client"
import {
  RiArrowRightLine,
  RiDatabase2Line,
  RiFileUploadLine,
} from "@remixicon/react"

import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { apiUrl } from "@/lib/datasets"
import { authenticatedFetch } from "@/lib/api-client"
import { createClient } from "@/lib/supabase/client"

const supabaseUrl = process.env.NEXT_PUBLIC_SUPABASE_URL!

type UploadIntent = {
  version_id: string
  bucket: string
  upload_path: string
  status: string
}

const uploadStoragePrefix = "kusama-upload-key:"

function uploadFingerprint(file: File) {
  return `${file.name}:${file.size}:${file.lastModified}:${file.type}`
}

function uploadStorageKey(file: File) {
  return `${uploadStoragePrefix}${uploadFingerprint(file)}`
}

export function DatasetImport() {
  const router = useRouter()
  const [file, setFile] = useState<File | null>(null)
  const [name, setName] = useState("")
  const [error, setError] = useState("")
  const [submitting, setSubmitting] = useState(false)
  const [progress, setProgress] = useState(0)
  const uploadRef = useRef<Upload | null>(null)
  const versionRef = useRef<string | null>(null)
  const cancelledRef = useRef(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!file) return
    setSubmitting(true)
    setError("")
    cancelledRef.current = false
    const storageKey = uploadStorageKey(file)
    const idempotencyKey =
      localStorage.getItem(storageKey) ?? crypto.randomUUID()
    localStorage.setItem(storageKey, idempotencyKey)

    try {
      const response = await authenticatedFetch(
        `${apiUrl}/datasets/upload-intents`,
        {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            filename: file.name,
            name: name.trim() || null,
            size_bytes: file.size,
            idempotency_key: idempotencyKey,
          }),
        }
      )
      const body = await response.json()
      if (!response.ok) throw new Error(body.detail ?? "Dataset import failed")
      const intent = body as UploadIntent
      versionRef.current = intent.version_id
      if (cancelledRef.current) return
      if (intent.status !== "processing") {
        if (intent.status === "ready") {
          localStorage.removeItem(storageKey)
          router.push(`/datasets/${intent.version_id}`)
          return
        }
        throw new Error("This upload is no longer pending")
      }
      const {
        data: { session },
      } = await createClient().auth.getSession()
      if (!session) throw new Error("Your session has expired. Sign in again.")
      if (cancelledRef.current) return

      await new Promise<void>((resolve, reject) => {
        const upload = new Upload(file, {
          endpoint: `${supabaseUrl}/storage/v1/upload/resumable`,
          headers: { authorization: `Bearer ${session.access_token}` },
          metadata: {
            bucketName: intent.bucket,
            objectName: intent.upload_path,
            contentType: file.type || "application/octet-stream",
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
            if (cancelledRef.current) return
            if (previous.length) upload.resumeFromPreviousUpload(previous[0])
            if (!cancelledRef.current) upload.start()
          })
          .catch(reject)
      })

      const complete = await authenticatedFetch(
        `${apiUrl}/datasets/${intent.version_id}/complete`,
        { method: "POST" }
      )
      const completed = await complete.json()
      if (!complete.ok)
        throw new Error(completed.detail ?? "Dataset import failed")
      localStorage.removeItem(storageKey)
      router.push(`/datasets/${intent.version_id}`)
    } catch (reason) {
      if (cancelledRef.current) return
      setError(
        reason instanceof Error ? reason.message : "Dataset import failed"
      )
      setSubmitting(false)
    } finally {
      uploadRef.current = null
    }
  }

  async function cancel() {
    cancelledRef.current = true
    await uploadRef.current?.abort(true)
    if (versionRef.current) {
      await authenticatedFetch(
        `${apiUrl}/datasets/${versionRef.current}/upload`,
        {
          method: "DELETE",
        }
      )
    }
    uploadRef.current = null
    versionRef.current = null
    localStorage.removeItem(uploadStorageKey(file!))
    setSubmitting(false)
    setProgress(0)
    setError("Upload cancelled")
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
                  ? `${(file.size / 1024).toFixed(1)} KB · ${submitting ? `${progress}% UPLOADED` : "READY TO UPLOAD"}`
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
            <Button type="submit" disabled={!file}>
              <RiArrowRightLine data-icon="inline-start" />
              Import dataset
            </Button>
          )}
        </div>
      </form>
    </div>
  )
}
