"use client"

import { useEffect, useMemo, useState } from "react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { MatrixGlyph } from "@/components/ui/matrix-glyph"
import { authenticatedFetch } from "@/lib/api-client"
import { apiUrl } from "@/lib/datasets"

type SchemaProperty = {
  type?: string | string[]
  title?: string
  description?: string
  default?: unknown
  enum?: unknown[]
}

type PredictionConfig = {
  deployment_id: string
  name: string
  status: string
  endpoint_path: string
  endpoint_url: string | null
  active_model_version_id: string | null
  model: {
    id: string
    name: string
    version: number
    task: string
    input_schema: {
      properties?: Record<string, SchemaProperty>
      required?: string[]
    } | null
    output_schema: Record<string, unknown> | null
  } | null
  api_keys: PredictionKey[]
}

type PredictionKey = {
  id: string
  name: string
  key_prefix: string
  rate_limit_per_minute: number
  expires_at: string | null
  revoked_at: string | null
  created_at: string
}

type PredictionResponse = {
  predictions: unknown[]
  probabilities?: unknown[] | null
  model_version_id?: string
  latency_ms?: number
}

function schemaType(property: SchemaProperty) {
  const types = Array.isArray(property.type)
    ? property.type
    : property.type
      ? [property.type]
      : []
  return types.find((type) => type !== "null")
}

function initialValue(property: SchemaProperty) {
  const type = schemaType(property)
  if (property.default !== undefined) return String(property.default)
  if (type === "boolean") return "false"
  if (type === "number" || type === "integer") return "0"
  return ""
}

function parseValue(value: string, property: SchemaProperty) {
  const type = schemaType(property)
  if (type === "boolean") return value === "true"
  if (type === "number") return Number(value)
  if (type === "integer") return Number.parseInt(value, 10)
  return value
}

function predictionKeyStorageKey(deploymentId: string) {
  return `kusama:prediction-key:${deploymentId}`
}

function readStoredPredictionKey(deploymentId: string) {
  if (typeof window === "undefined") return ""
  try {
    return (
      window.sessionStorage.getItem(predictionKeyStorageKey(deploymentId)) ?? ""
    )
  } catch {
    return ""
  }
}

function storePredictionKey(deploymentId: string, key: string) {
  try {
    window.sessionStorage.setItem(predictionKeyStorageKey(deploymentId), key)
  } catch {
    // Private browsing or storage restrictions should not block predictions.
  }
}

function clearStoredPredictionKey(deploymentId: string) {
  try {
    window.sessionStorage.removeItem(predictionKeyStorageKey(deploymentId))
  } catch {
    // Private browsing or storage restrictions should not block predictions.
  }
}

function keyDate(value: string) {
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeZone: "UTC",
  }).format(new Date(value))
}

export function PredictionConsole({ deploymentId }: { deploymentId: string }) {
  const [config, setConfig] = useState<PredictionConfig | null>(null)
  const [values, setValues] = useState<Record<string, string>>({})
  const [apiKey, setApiKey] = useState(() =>
    readStoredPredictionKey(deploymentId)
  )
  const [showApiKey, setShowApiKey] = useState(false)
  const [result, setResult] = useState<PredictionResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [running, setRunning] = useState(false)
  const [creatingKey, setCreatingKey] = useState(false)
  const [revokingKeyId, setRevokingKeyId] = useState("")
  const [keyName, setKeyName] = useState("Studio prediction console")
  const [error, setError] = useState("")
  const [copied, setCopied] = useState("")

  useEffect(() => {
    let cancelled = false
    async function load() {
      setLoading(true)
      setError("")
      try {
        const response = await authenticatedFetch(
          `${apiUrl}/deployments/${deploymentId}/prediction-config`
        )
        const body = (await response.json().catch(() => null)) as
          PredictionConfig | { detail?: string } | null
        if (!response.ok)
          throw new Error(
            body && "detail" in body
              ? body.detail
              : "Prediction setup is unavailable"
          )
        if (cancelled) return
        const next = body as PredictionConfig
        setConfig(next)
        const properties = next.model?.input_schema?.properties ?? {}
        setValues(
          Object.fromEntries(
            Object.entries(properties).map(([name, property]) => [
              name,
              initialValue(property),
            ])
          )
        )
      } catch (reason) {
        if (!cancelled)
          setError(
            reason instanceof Error
              ? reason.message
              : "Prediction setup is unavailable"
          )
      } finally {
        if (!cancelled) setLoading(false)
      }
    }
    void load()
    return () => {
      cancelled = true
    }
  }, [deploymentId])

  const properties = useMemo(
    () => config?.model?.input_schema?.properties ?? {},
    [config]
  )
  const required = config?.model?.input_schema?.required ?? []

  async function createKey() {
    setCreatingKey(true)
    setError("")
    try {
      const response = await authenticatedFetch(
        `${apiUrl}/deployments/${deploymentId}/keys`,
        {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            name: keyName.trim() || "Studio prediction console",
          }),
        }
      )
      const body = (await response.json().catch(() => null)) as
        (PredictionKey & { key: string }) | { detail?: string } | null
      if (!response.ok || !body || !("key" in body) || !body.key)
        throw new Error(
          body && "detail" in body
            ? (body.detail ?? "Prediction key could not be created")
            : "Prediction key could not be created"
        )
      setApiKey(body.key)
      setShowApiKey(true)
      storePredictionKey(deploymentId, body.key)
      setConfig((current) =>
        current
          ? {
              ...current,
              api_keys: [
                body,
                ...current.api_keys.filter((key) => key.id !== body.id),
              ],
            }
          : current
      )
    } catch (reason) {
      setError(
        reason instanceof Error
          ? reason.message
          : "Prediction key could not be created"
      )
    } finally {
      setCreatingKey(false)
    }
  }

  async function revokeKey(keyId: string) {
    setRevokingKeyId(keyId)
    setError("")
    try {
      const response = await authenticatedFetch(
        `${apiUrl}/deployments/${deploymentId}/keys/${keyId}`,
        { method: "DELETE" }
      )
      const body = (await response.json().catch(() => null)) as {
        detail?: string
      } | null
      if (!response.ok) {
        throw new Error(body?.detail ?? "Prediction key could not be revoked")
      }
      setConfig((current) =>
        current
          ? {
              ...current,
              api_keys: current.api_keys.map((key) =>
                key.id === keyId
                  ? { ...key, revoked_at: new Date().toISOString() }
                  : key
              ),
            }
          : current
      )
      const currentKey = config?.api_keys.find((key) => key.id === keyId)
      if (currentKey?.key_prefix === apiKey.slice(0, 16)) {
        setApiKey("")
        setShowApiKey(false)
        clearStoredPredictionKey(deploymentId)
      }
    } catch (reason) {
      setError(
        reason instanceof Error
          ? reason.message
          : "Prediction key could not be revoked"
      )
    } finally {
      setRevokingKeyId("")
    }
  }

  async function copy(label: string, value: string) {
    await navigator.clipboard.writeText(value)
    setCopied(label)
    window.setTimeout(() => setCopied(""), 1500)
  }

  async function runPrediction() {
    if (!config?.endpoint_url) {
      setError(
        "Inference endpoint is not configured. Set KUSAMA_INFERENCE_BASE_URL on the API."
      )
      return
    }
    if (!apiKey) {
      setError("Create a studio API key before running a prediction.")
      return
    }
    for (const name of required) {
      if (!values[name]) {
        setError(`${name} is required`)
        return
      }
    }
    setRunning(true)
    setError("")
    try {
      const row = Object.fromEntries(
        Object.entries(properties).map(([name, property]) => [
          name,
          parseValue(values[name] ?? "", property),
        ])
      )
      const response = await fetch(config.endpoint_url, {
        method: "POST",
        headers: {
          authorization: `Bearer ${apiKey}`,
          "content-type": "application/json",
        },
        body: JSON.stringify([row]),
      })
      const body = (await response.json().catch(() => null)) as
        PredictionResponse | { detail?: string } | null
      if (!response.ok) {
        if (response.status === 401) {
          setApiKey("")
          setShowApiKey(false)
          clearStoredPredictionKey(deploymentId)
        }
        throw new Error(
          body && "detail" in body ? body.detail : "Prediction request failed"
        )
      }
      setResult(body as PredictionResponse)
    } catch (reason) {
      setError(
        reason instanceof Error ? reason.message : "Prediction request failed"
      )
    } finally {
      setRunning(false)
    }
  }

  return (
    <section className="mt-4 border">
      <div className="flex flex-col gap-3 border-b p-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <p className="font-mono text-[9px] tracking-[0.16em] text-primary">
            LIVE INFERENCE
          </p>
          <h3 className="mt-1 text-sm font-medium">Prediction console</h3>
        </div>
        {config && (
          <Badge variant="outline">{config.status.toUpperCase()}</Badge>
        )}
      </div>

      {loading ? (
        <p className="p-5 text-xs text-muted-foreground">
          Loading model contract…
        </p>
      ) : (
        <div className="grid divide-y lg:grid-cols-2 lg:divide-x lg:divide-y-0">
          <div className="space-y-4 p-4">
            <div className="flex items-start justify-between gap-3">
              <div>
                <p className="font-mono text-[9px] text-muted-foreground">
                  INPUTS
                </p>
                <p className="mt-1 text-xs text-muted-foreground">
                  Edit a row and send it to the deployed model.
                </p>
                <p className="mt-2 max-w-md text-xs leading-5 text-muted-foreground">
                  The inference API key authorizes requests to this deployment.
                  Keep it private; it is shown only once.
                </p>
              </div>
            </div>
            <div className="border p-3">
              <div className="flex flex-col gap-2 sm:flex-row sm:items-end">
                <label className="min-w-0 flex-1 text-[10px]">
                  <span className="mb-1 block font-mono text-muted-foreground">
                    NEW KEY NAME
                  </span>
                  <Input
                    aria-label="New API key name"
                    value={keyName}
                    onValueChange={setKeyName}
                    className="h-8 text-xs"
                  />
                </label>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={creatingKey}
                  onClick={() => void createKey()}
                >
                  {creatingKey ? "Creating…" : "Create new API key"}
                </Button>
              </div>
              <div className="mt-3 space-y-2 border-t pt-3">
                <p className="font-mono text-[9px] text-muted-foreground">
                  API KEYS
                </p>
                {config?.api_keys?.length ? (
                  config.api_keys.map((key) => (
                    <div
                      key={key.id}
                      className="flex flex-col gap-2 border p-2 text-[10px] sm:flex-row sm:items-center sm:justify-between"
                    >
                      <div className="min-w-0">
                        <p className="truncate font-medium">{key.name}</p>
                        <p className="font-mono text-muted-foreground">
                          {key.key_prefix} · CREATED {keyDate(key.created_at)}
                          {key.expires_at
                            ? ` · EXPIRES ${keyDate(key.expires_at)}`
                            : " · NO EXPIRY"}
                        </p>
                      </div>
                      <div className="flex items-center gap-2">
                        <Badge variant="outline">
                          {key.revoked_at ? "REVOKED" : "ACTIVE"}
                        </Badge>
                        {!key.revoked_at && (
                          <Button
                            size="xs"
                            variant="ghost"
                            className="text-destructive hover:text-destructive"
                            disabled={revokingKeyId === key.id}
                            onClick={() => void revokeKey(key.id)}
                          >
                            {revokingKeyId === key.id ? "Revoking…" : "Revoke"}
                          </Button>
                        )}
                      </div>
                    </div>
                  ))
                ) : (
                  <p className="text-xs text-muted-foreground">
                    No API keys created for this deployment.
                  </p>
                )}
              </div>
            </div>
            <div className="border p-3 text-[10px]">
              <p className="font-mono text-muted-foreground">INFERENCE URL</p>
              {config?.endpoint_url ? (
                <div className="mt-2 flex items-center gap-2">
                  <code className="min-w-0 flex-1 break-all">
                    {config.endpoint_url}
                  </code>
                  <Button
                    size="xs"
                    variant="outline"
                    onClick={() =>
                      void copy("endpoint", config.endpoint_url ?? "")
                    }
                  >
                    {copied === "endpoint" ? "Copied" : "Copy"}
                  </Button>
                </div>
              ) : (
                <p className="mt-2 leading-5 text-destructive">
                  The inference service URL is not configured. The API path is{" "}
                  {config?.endpoint_path ?? "unavailable"}; configure the
                  deployment host before running predictions.
                </p>
              )}
            </div>
            {apiKey && (
              <div className="border border-primary/40 bg-primary/[0.04] p-3 text-[10px]">
                <p className="font-mono text-primary">
                  {showApiKey
                    ? "KEY SHOWN ONCE"
                    : "KEY HIDDEN · READY FOR THIS SESSION"}
                </p>
                {showApiKey && (
                  <div className="mt-2 flex items-center gap-2">
                    <code className="min-w-0 flex-1 truncate">{apiKey}</code>
                    <Button
                      size="xs"
                      variant="outline"
                      onClick={() => void copy("key", apiKey)}
                    >
                      {copied === "key" ? "Copied" : "Copy"}
                    </Button>
                  </div>
                )}
                {config?.endpoint_url && (
                  <pre className="mt-3 overflow-x-auto border-t border-primary/20 pt-3 font-mono text-[9px] leading-4 text-muted-foreground">
                    {[
                      "curl -X POST '" + config.endpoint_url + "' \\",
                      "  -H 'Authorization: Bearer <API_KEY>' \\",
                      "  -H 'Content-Type: application/json' \\",
                      '  -d \'[{"feature":"value"}]\'',
                    ].join("\n")}
                  </pre>
                )}
              </div>
            )}
            {Object.entries(properties).length === 0 ? (
              <p className="border border-dashed p-4 text-xs text-muted-foreground">
                This deployment has no input schema.
              </p>
            ) : (
              <div className="space-y-3">
                {Object.entries(properties).map(([name, property]) => {
                  const type = schemaType(property)
                  return (
                    <label key={name} className="block">
                      <span className="mb-1 block font-mono text-[10px] text-muted-foreground">
                        {name.toUpperCase()}
                        {required.includes(name) ? " · REQUIRED" : ""}
                      </span>
                      {type === "boolean" ? (
                        <select
                          value={values[name] ?? "false"}
                          onChange={(event) =>
                            setValues((current) => ({
                              ...current,
                              [name]: event.target.value,
                            }))
                          }
                          className="h-8 w-full border bg-background px-2 text-xs"
                        >
                          <option value="false">false</option>
                          <option value="true">true</option>
                        </select>
                      ) : (
                        <Input
                          value={values[name] ?? ""}
                          type={
                            type === "number" || type === "integer"
                              ? "number"
                              : "text"
                          }
                          onValueChange={(value) =>
                            setValues((current) => ({
                              ...current,
                              [name]: value,
                            }))
                          }
                        />
                      )}
                    </label>
                  )
                })}
              </div>
            )}
            <Button
              className="w-full"
              onClick={() => void runPrediction()}
              disabled={running || !config?.endpoint_url}
            >
              <MatrixGlyph name="arrow" size={15} />
              {running ? "Running prediction…" : "Run prediction"}
            </Button>
          </div>

          <div className="space-y-4 p-4">
            <div>
              <p className="font-mono text-[9px] text-muted-foreground">
                EXTRACTED OUTPUTS
              </p>
              <p className="mt-1 text-xs text-muted-foreground">
                Predictions and probabilities returned by the API.
              </p>
            </div>
            {result ? (
              <pre className="max-h-80 overflow-auto border bg-muted/20 p-4 font-mono text-[10px] leading-5">
                {JSON.stringify(result, null, 2)}
              </pre>
            ) : (
              <div className="grid min-h-48 place-items-center border border-dashed p-5 text-center text-xs text-muted-foreground">
                Run the model to see predictions here.
              </div>
            )}
          </div>
        </div>
      )}
      {error && (
        <p
          role="alert"
          className="border-t border-destructive/40 p-3 text-xs text-destructive"
        >
          {error}
        </p>
      )}
    </section>
  )
}
