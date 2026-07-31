"use client"

import { useCallback, useEffect, useState } from "react"
import Link from "next/link"

import { Button } from "@/components/ui/button"
import { MatrixGlyph } from "@/components/ui/matrix-glyph"
import { ProviderIcon } from "@/components/product/provider-icon"
import { apiUrl } from "@/lib/datasets"
import { createClient } from "@/lib/supabase/client"

type DriveFile = {
  id: string
  name: string
  modified_time?: string | null
  size_bytes?: string | number | null
}

export function DriveImportPanel({ projectId }: { projectId: string }) {
  const [connectionId, setConnectionId] = useState<string | null>(null)
  const [files, setFiles] = useState<DriveFile[]>([])
  const [selectedFileId, setSelectedFileId] = useState("")
  const [loading, setLoading] = useState(true)
  const [importing, setImporting] = useState(false)
  const [message, setMessage] = useState<string | null>(null)

  const loadFiles = useCallback(async () => {
    setLoading(true)
    setMessage(null)
    try {
      const { data } = await createClient().auth.getSession()
      const token = data.session?.access_token
      if (!token) throw new Error("Your session expired")
      const headers = { authorization: `Bearer ${token}` }
      const studioResponse = await fetch(
        `${apiUrl}/projects/${projectId}/studio`,
        {
          headers,
        }
      )
      if (!studioResponse.ok) throw new Error("Drive connection is unavailable")
      const studio = (await studioResponse.json()) as {
        connections: Array<{
          id: string
          toolkit: string | null
          status: string
        }>
      }
      const connection = studio.connections.find(
        (item) => item.toolkit === "googledrive" && item.status === "active"
      )
      setConnectionId(connection?.id ?? null)
      if (!connection) {
        setFiles([])
        return
      }
      const filesResponse = await fetch(
        `${apiUrl}/connections/${connection.id}/drive-files`,
        { headers }
      )
      const body = (await filesResponse.json().catch(() => null)) as {
        files?: DriveFile[]
        detail?: string
      } | null
      if (!filesResponse.ok) {
        throw new Error(body?.detail ?? "Drive files are unavailable")
      }
      setFiles(body?.files ?? [])
      setSelectedFileId((current) =>
        body?.files?.some((file) => file.id === current)
          ? current
          : (body?.files?.[0]?.id ?? "")
      )
    } catch (loadError) {
      setMessage(
        loadError instanceof Error
          ? loadError.message
          : "Drive files are unavailable"
      )
    } finally {
      setLoading(false)
    }
  }, [projectId])

  useEffect(() => {
    const timer = window.setTimeout(() => void loadFiles(), 0)
    return () => window.clearTimeout(timer)
  }, [loadFiles])

  async function importSelectedFile() {
    const file = files.find((item) => item.id === selectedFileId)
    if (!file || !connectionId) return
    setImporting(true)
    setMessage(null)
    try {
      const { data } = await createClient().auth.getSession()
      const token = data.session?.access_token
      if (!token) throw new Error("Your session expired")
      const response = await fetch(`${apiUrl}/runs`, {
        method: "POST",
        headers: {
          authorization: `Bearer ${token}`,
          "content-type": "application/json",
        },
        body: JSON.stringify({
          project_id: projectId,
          idempotency_key: crypto.randomUUID(),
          command: {
            kind: "connector.import",
            connection_id: connectionId,
            resource: file.id,
            name: file.name.replace(/\.[^.]+$/, "") || "Drive import",
            approved: true,
          },
        }),
      })
      const body = await response.json().catch(() => null)
      if (!response.ok) {
        throw new Error(body?.detail ?? "Drive import could not be queued")
      }
      setMessage(
        "Drive import queued. Your dataset will appear here when it is ready."
      )
    } catch (importError) {
      setMessage(
        importError instanceof Error
          ? importError.message
          : "Drive import could not be queued"
      )
    } finally {
      setImporting(false)
    }
  }

  return (
    <section className="border-b p-5 sm:p-8">
      <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-start">
        <div>
          <p className="font-mono text-[10px] text-primary">CONNECTED DATA</p>
          <h2 className="mt-2 flex items-center gap-2 text-lg font-medium">
            <ProviderIcon provider="googledrive" size={16} />
            Import from Google Drive
          </h2>
          <p className="mt-2 max-w-2xl text-sm leading-6 text-muted-foreground">
            Choose a CSV, Parquet, or Excel file from your connected Drive. No
            file IDs to copy and paste.
          </p>
        </div>
        {connectionId && (
          <Button
            size="sm"
            variant="outline"
            disabled={loading || importing}
            onClick={() => void loadFiles()}
          >
            Refresh files
          </Button>
        )}
      </div>
      {!connectionId && !loading ? (
        <Link
          href="/settings#connections"
          className="mt-4 inline-flex items-center gap-2 text-xs text-primary"
        >
          <ProviderIcon provider="googledrive" size={15} />
          Connect Google Drive in Settings →
        </Link>
      ) : (
        <div className="mt-5 border">
          {loading ? (
            <p className="p-4 text-sm text-muted-foreground">
              Loading Drive files…
            </p>
          ) : files.length ? (
            <div className="grid gap-3 lg:grid-cols-[minmax(0,1fr)_auto]">
              <div className="h-full divide-y">
                {files.map((file) => (
                  <button
                    key={file.id}
                    type="button"
                    className={`flex min-h-14 w-full items-center justify-between gap-3 p-3 text-left text-sm transition-colors hover:bg-muted/40 ${selectedFileId === file.id ? "bg-primary/10 text-primary" : ""}`}
                    onClick={() => setSelectedFileId(file.id)}
                  >
                    <span className="flex min-w-0 items-center gap-2">
                      <ProviderIcon provider="googledrive" size={15} />
                      <span className="truncate">{file.name}</span>
                    </span>
                    <span className="shrink-0 font-mono text-[9px] text-muted-foreground">
                      {file.modified_time
                        ? new Intl.DateTimeFormat(undefined, {
                            dateStyle: "medium",
                            timeZone: "UTC",
                          }).format(new Date(file.modified_time))
                        : "Drive file"}
                    </span>
                  </button>
                ))}
              </div>
              <div
                className={`flex items-center justify-center border-t p-3 lg:min-w-40 lg:border-t-0 lg:border-l ${selectedFileId ? "bg-primary/10" : ""}`}
              >
                <Button
                  className="w-full lg:max-w-40"
                  disabled={!selectedFileId || importing}
                  onClick={() => void importSelectedFile()}
                >
                  <MatrixGlyph name="upload" size={15} />
                  {importing ? "Queueing…" : "Import selected"}
                </Button>
              </div>
            </div>
          ) : (
            <div className="flex items-center gap-3 border-dashed p-4 sm:p-5">
              <span className="grid size-9 shrink-0 place-items-center border text-primary">
                <MatrixGlyph name="upload" size={17} />
              </span>
              <div>
                <p className="text-sm">No importable files found</p>
                <p className="mt-1 text-xs leading-5 text-muted-foreground">
                  CSV, Parquet, and Excel files in this Drive will appear here
                  after you refresh.
                </p>
              </div>
            </div>
          )}
        </div>
      )}
      {message && (
        <p className="mt-3 text-xs text-muted-foreground" role="status">
          {message}
        </p>
      )}
    </section>
  )
}
