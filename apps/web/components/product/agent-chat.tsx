"use client"

import { FormEvent, useCallback, useEffect, useRef, useState } from "react"
import Link from "next/link"
import { useRouter } from "next/navigation"
import ReactMarkdown from "react-markdown"
import remarkGfm from "remark-gfm"
import posthog from "posthog-js"

import { Badge } from "@/components/ui/badge"
import { Button, buttonVariants } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import {
  KusamaConfirmDialog,
  type KusamaConfirmRequest,
} from "@/components/ui/kusama-confirm-dialog"
import { MatrixGlyph } from "@/components/ui/matrix-glyph"
import { authenticatedFetch } from "@/lib/api-client"
import { apiUrl, DatasetVersion } from "@/lib/datasets"

type ChatMessage = {
  id: number | string
  role: "user" | "assistant"
  content: string
  created_at?: string
  activities?: ToolActivity[]
  startedAt?: number
  durationMs?: number
  working?: boolean
}

type StreamEvent =
  | { type: "thread"; thread_id: string }
  | {
      type: "tool-start"
      tool_call_id: string
      tool: string
    }
  | {
      type: "tool-end"
      tool_call_id: string
      tool: string
      status: "success" | "failed" | "denied" | "interrupted"
    }
  | { type: "delta"; content: string }
  | { type: "done"; message: ChatMessage }
  | { type: "error"; message: string }

type ToolActivity = {
  id: string
  tool: string
  status: "running" | "success" | "failed" | "denied" | "interrupted"
}

function toolLabel(tool: string) {
  const labels: Record<string, string> = {
    check_dataset_scope: "Checking request scope",
    inspect_dataset: "Inspecting the dataset",
    run_dataset_sql: "Analyzing with SQL",
    get_project_run_context: "Checking project run status",
    compare_dataset_versions: "Comparing dataset versions",
    web_search: "Searching the web",
    search: "Searching the web",
  }
  return (
    labels[tool] ??
    tool.replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase())
  )
}

function formatDuration(durationMs: number) {
  return `${Math.max(1, Math.round(durationMs / 1000))}s`
}

function AgentWorkSummary({ message }: { message: ChatMessage }) {
  const [expanded, setExpanded] = useState(false)
  const [elapsed, setElapsed] = useState(0)
  const activities = message.activities ?? []

  useEffect(() => {
    if (!message.working || !message.startedAt) return

    const timer = window.setInterval(() => {
      setElapsed(Date.now() - message.startedAt!)
    }, 1000)
    return () => window.clearInterval(timer)
  }, [message.startedAt, message.working])

  if (!message.working && !message.durationMs && activities.length === 0) {
    return null
  }

  const duration = message.durationMs ?? elapsed
  const label = message.working
    ? `Thinking for ${formatDuration(duration)}`
    : `Worked for ${formatDuration(duration)}`

  return (
    <div className="mb-3 max-w-xl text-xs text-muted-foreground">
      {activities.length > 0 ? (
        <button
          type="button"
          className="flex items-center gap-2 font-mono text-[11px] hover:text-foreground"
          onClick={() => setExpanded((current) => !current)}
          aria-expanded={expanded}
        >
          <span>{label}</span>
          <span
            aria-hidden="true"
            className={`text-[11px] text-current transition-transform ${expanded ? "rotate-90" : ""}`}
          >
            ›
          </span>
        </button>
      ) : (
        <p className="font-mono text-[11px]">{label}</p>
      )}
      {expanded && (
        <div className="mt-2 space-y-1.5 border-l border-border pl-3">
          {activities.map((activity) => (
            <div key={activity.id} className="flex items-center gap-2">
              <span
                className={`grid size-4 place-items-center rounded-full border font-mono text-[9px] ${
                  activity.status === "running"
                    ? "animate-pulse border-primary text-primary"
                    : activity.status === "success"
                      ? "border-success/50 text-success"
                      : "border-destructive/50 text-destructive"
                }`}
              >
                {activity.status === "running"
                  ? "·"
                  : activity.status === "success"
                    ? "✓"
                    : "!"}
              </span>
              <span>{toolLabel(activity.tool)}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

export function AgentChat({
  dataset,
  initialPrompt = "",
}: {
  dataset: DatasetVersion
  initialPrompt?: string
}) {
  const router = useRouter()
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [input, setInput] = useState("")
  const [loading, setLoading] = useState(true)
  const [running, setRunning] = useState(false)
  const [error, setError] = useState("")
  const [deleting, setDeleting] = useState(false)
  const [confirmRequest, setConfirmRequest] =
    useState<KusamaConfirmRequest | null>(null)
  const streamController = useRef<AbortController | null>(null)
  const initialPromptSent = useRef(false)

  useEffect(
    () => () => {
      streamController.current?.abort()
    },
    []
  )

  useEffect(() => {
    let cancelled = false

    async function load() {
      try {
        const response = await authenticatedFetch(
          `${apiUrl}/datasets/${dataset.id}/chat`
        )
        if (!response.ok) throw new Error("Could not load this analysis")
        const body = (await response.json()) as { messages: ChatMessage[] }
        if (!cancelled) setMessages(body.messages)
      } catch (reason) {
        if (!cancelled) {
          setError(
            reason instanceof Error
              ? reason.message
              : "Could not load this analysis"
          )
        }
      } finally {
        if (!cancelled) setLoading(false)
      }
    }

    void load()
    return () => {
      cancelled = true
    }
  }, [dataset.id])

  async function clearChat() {
    if (running || deleting) return
    setDeleting(true)
    setError("")
    try {
      const response = await authenticatedFetch(
        `${apiUrl}/datasets/${dataset.id}/chat`,
        { method: "DELETE" }
      )
      if (!response.ok) {
        const body = await response.json().catch(() => null)
        throw new Error(body?.detail ?? "Could not start a new chat")
      }
      setMessages([])
      router.refresh()
    } catch (reason) {
      setError(
        reason instanceof Error ? reason.message : "Could not start a new chat"
      )
    } finally {
      setDeleting(false)
    }
  }

  function startNewChat() {
    if (running || deleting) return
    if (messages.length === 0) {
      void clearChat()
      return
    }
    setConfirmRequest({
      title: "Start a new chat?",
      description:
        "This will permanently remove the current chat history from this analysis.",
      confirmLabel: "Start new chat",
      destructive: true,
      onConfirm: clearChat,
    })
  }

  async function deleteAnalysis() {
    if (running || deleting) return
    setDeleting(true)
    setError("")
    try {
      const response = await authenticatedFetch(
        `${apiUrl}/analysis/${dataset.id}`,
        {
          method: "DELETE",
        }
      )
      if (!response.ok) {
        const body = await response.json().catch(() => null)
        throw new Error(body?.detail ?? "Could not delete this analysis")
      }
      router.push("/analysis")
      router.refresh()
    } catch (reason) {
      setError(
        reason instanceof Error
          ? reason.message
          : "Could not delete this analysis"
      )
      setDeleting(false)
    }
  }

  function requestDeleteAnalysis() {
    if (running || deleting) return
    setConfirmRequest({
      title: "Delete this analysis?",
      description:
        "The chat and saved SQL analysis for this dataset will be permanently removed.",
      confirmLabel: "Delete analysis",
      destructive: true,
      onConfirm: deleteAnalysis,
    })
  }

  const applyStreamEvent = useCallback(
    (event: StreamEvent, assistantId: string) => {
      if (event.type === "delta") {
        setMessages((current) =>
          current.map((message) =>
            message.id === assistantId
              ? { ...message, content: message.content + event.content }
              : message
          )
        )
      } else if (event.type === "done") {
        setMessages((current) =>
          current.map((message) =>
            message.id === assistantId
              ? {
                  ...event.message,
                  activities: message.activities,
                  startedAt: message.startedAt,
                  durationMs: message.startedAt
                    ? Date.now() - message.startedAt
                    : undefined,
                  working: false,
                }
              : message
          )
        )
      } else if (event.type === "tool-start") {
        setMessages((current) =>
          current.map((message) =>
            message.id === assistantId
              ? {
                  ...message,
                  activities: [
                    ...(message.activities ?? []),
                    {
                      id: event.tool_call_id,
                      tool: event.tool,
                      status: "running",
                    },
                  ],
                }
              : message
          )
        )
      } else if (event.type === "tool-end") {
        setMessages((current) =>
          current.map((message) =>
            message.id === assistantId
              ? {
                  ...message,
                  activities: (message.activities ?? []).map((activity) =>
                    activity.id === event.tool_call_id
                      ? { ...activity, status: event.status }
                      : activity
                  ),
                }
              : message
          )
        )
      } else if (event.type === "error") {
        throw new Error(event.message)
      }
    },
    []
  )

  const sendPrompt = useCallback(
    async (promptValue: string) => {
      const prompt = promptValue.trim()
      if (!prompt || running) return

      const stamp = Date.now()
      const assistantId = `assistant-${stamp}`
      setMessages((current) => [
        ...current,
        { id: `user-${stamp}`, role: "user", content: prompt },
        {
          id: assistantId,
          role: "assistant",
          content: "",
          activities: [],
          startedAt: Date.now(),
          working: true,
        },
      ])
      setInput("")
      setError("")
      setRunning(true)
      const controller = new AbortController()
      streamController.current = controller

      try {
        const response = await authenticatedFetch(
          `${apiUrl}/datasets/${dataset.id}/chat`,
          {
            method: "POST",
            headers: { "content-type": "application/json" },
            body: JSON.stringify({ message: prompt }),
            signal: controller.signal,
          }
        )
        if (!response.ok || !response.body) {
          const body = await response.json().catch(() => null)
          throw new Error(body?.detail ?? "The agent could not respond")
        }
        posthog.capture("agent_message_sent", {
          dataset_id: dataset.id,
          prompt_length: prompt.length,
        })

        const reader = response.body.getReader()
        const decoder = new TextDecoder()
        let buffer = ""

        while (true) {
          const { done, value } = await reader.read()
          buffer += decoder.decode(value, { stream: !done })
          const lines = buffer.split("\n")
          buffer = lines.pop() ?? ""
          for (const line of lines) {
            if (line) applyStreamEvent(JSON.parse(line), assistantId)
          }
          if (done) break
        }
        if (buffer) applyStreamEvent(JSON.parse(buffer), assistantId)
      } catch (reason) {
        setMessages((current) =>
          current.filter((message) => message.id !== assistantId)
        )
        setError(
          reason instanceof Error
            ? reason.message
            : "The agent could not respond"
        )
      } finally {
        if (streamController.current === controller) {
          streamController.current = null
        }
        setRunning(false)
      }
    },
    [applyStreamEvent, dataset.id, running]
  )

  function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    void sendPrompt(input)
  }

  useEffect(() => {
    if (
      loading ||
      running ||
      !initialPrompt.trim() ||
      initialPromptSent.current
    ) {
      return
    }
    initialPromptSent.current = true
    void sendPrompt(initialPrompt)
  }, [initialPrompt, loading, running, sendPrompt])

  return (
    <div className="mx-auto flex min-h-[calc(100svh-52px)] max-w-5xl flex-col p-3 sm:p-4">
      <header className="flex flex-col justify-between gap-3 border-b pb-4 sm:flex-row sm:items-end">
        <div>
          <p className="font-mono text-[9px] text-primary">
            DATASET-SCOPED AGENT
          </p>
          <h1 className="mt-1 text-2xl font-medium">{dataset.datasets.name}</h1>
          <p className="mt-2 font-mono text-[10px] text-muted-foreground">
            {dataset.row_count.toLocaleString()} ROWS · {dataset.column_count}{" "}
            COLUMNS · READ-ONLY TOOLS
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Badge variant="outline" className="text-success">
            READY
          </Badge>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => void startNewChat()}
            disabled={running || loading || deleting}
          >
            {deleting ? (
              <MatrixGlyph name="history" size={15} animated />
            ) : (
              <MatrixGlyph name="add" size={15} />
            )}
            New chat
          </Button>
          <Button
            type="button"
            size="sm"
            variant="ghost"
            className="text-destructive hover:text-destructive"
            onClick={requestDeleteAnalysis}
            disabled={running || loading || deleting}
          >
            <MatrixGlyph name="delete" size={15} />
            Delete analysis
          </Button>
          <Link
            href={`/datasets/${dataset.id}`}
            className={buttonVariants({ size: "sm", variant: "outline" })}
          >
            <MatrixGlyph name="arrow" size={15} className="rotate-180" />{" "}
            Dataset
          </Link>
        </div>
      </header>

      <section className="mt-3 flex min-h-0 flex-1 flex-col border bg-background">
        <div className="border-b px-4 py-3 font-mono text-[10px] text-muted-foreground">
          ANALYSIS THREAD · SCHEMA + READ-ONLY SQL
        </div>
        <div className="flex flex-1 flex-col gap-5 overflow-y-auto p-4 sm:p-6">
          {loading ? (
            <p className="flex items-center gap-2 text-sm text-muted-foreground">
              <MatrixGlyph name="agent" size={16} animated /> Loading analysis…
            </p>
          ) : messages.length === 0 ? (
            <div className="max-w-xl border-l border-primary pl-4">
              <p className="flex items-center gap-2 text-sm font-medium">
                <MatrixGlyph
                  name="sparkle"
                  size={16}
                  className="text-primary"
                />{" "}
                Ask about this dataset
              </p>
              <p className="mt-2 text-sm leading-6 text-muted-foreground">
                Try “Summarize data quality issues” or “Which segments have the
                highest average value?” The agent can inspect schema and run
                read-only SQL against this exact version.
              </p>
            </div>
          ) : (
            messages.map((message) => (
              <article
                key={message.id}
                className={
                  message.role === "user"
                    ? "ml-auto max-w-2xl border bg-muted/30 p-3"
                    : "max-w-3xl border-l border-primary pl-4"
                }
              >
                <p className="mb-2 font-mono text-[9px] text-muted-foreground">
                  {message.role === "user" ? "YOU" : "KUSAMA AGENT"}
                </p>
                {message.role === "assistant" && (
                  <AgentWorkSummary message={message} />
                )}
                {message.content ? (
                  <div className="agent-markdown text-sm leading-6">
                    <ReactMarkdown
                      remarkPlugins={[remarkGfm]}
                      components={{
                        h1: ({ children }) => (
                          <h1 className="mt-4 mb-2 text-lg font-semibold first:mt-0">
                            {children}
                          </h1>
                        ),
                        h2: ({ children }) => (
                          <h2 className="mt-4 mb-2 text-base font-semibold first:mt-0">
                            {children}
                          </h2>
                        ),
                        h3: ({ children }) => (
                          <h3 className="mt-4 mb-1 text-sm font-semibold first:mt-0">
                            {children}
                          </h3>
                        ),
                        p: ({ children }) => <p className="my-2">{children}</p>,
                        ul: ({ children }) => (
                          <ul className="my-2 list-disc space-y-1 pl-5">
                            {children}
                          </ul>
                        ),
                        ol: ({ children }) => (
                          <ol className="my-2 list-decimal space-y-1 pl-5">
                            {children}
                          </ol>
                        ),
                        blockquote: ({ children }) => (
                          <blockquote className="my-3 border-l-2 border-primary/50 pl-3 text-muted-foreground">
                            {children}
                          </blockquote>
                        ),
                        code: ({ children }) => (
                          <code className="rounded bg-muted px-1 py-0.5 font-mono text-[0.9em]">
                            {children}
                          </code>
                        ),
                        pre: ({ children }) => (
                          <pre className="my-3 overflow-x-auto rounded border bg-muted/50 p-3 font-mono text-xs">
                            {children}
                          </pre>
                        ),
                        table: ({ children }) => (
                          <div className="my-3 overflow-x-auto border">
                            <table className="w-full text-left text-xs">
                              {children}
                            </table>
                          </div>
                        ),
                        th: ({ children }) => (
                          <th className="border-b bg-muted/40 px-3 py-2 font-medium">
                            {children}
                          </th>
                        ),
                        td: ({ children }) => (
                          <td className="border-b px-3 py-2 align-top">
                            {children}
                          </td>
                        ),
                        a: ({ children, href }) => (
                          <a
                            href={href}
                            target="_blank"
                            rel="noreferrer"
                            className="text-primary underline underline-offset-2"
                          >
                            {children}
                          </a>
                        ),
                      }}
                    >
                      {message.content}
                    </ReactMarkdown>
                  </div>
                ) : (
                  <p className="text-sm leading-6 text-muted-foreground">
                    Thinking…
                  </p>
                )}
              </article>
            ))
          )}
        </div>

        {error && (
          <p role="alert" className="border-t p-3 text-xs text-destructive">
            {error}
          </p>
        )}
        <form onSubmit={send} className="flex items-center border-t p-2">
          <Input
            value={input}
            onValueChange={setInput}
            className="border-0 bg-transparent shadow-none"
            placeholder="Ask about this dataset…"
            aria-label="Ask about this dataset"
            disabled={running || loading}
          />
          <Button
            type="submit"
            size="icon-sm"
            variant="ghost"
            aria-label="Send message"
            disabled={!input.trim() || running || loading}
          >
            {running ? (
              <MatrixGlyph name="agent" size={16} animated />
            ) : (
              <MatrixGlyph name="send" size={16} />
            )}
          </Button>
        </form>
      </section>
      <KusamaConfirmDialog
        open={Boolean(confirmRequest)}
        onOpenChange={(open) => {
          if (!open) setConfirmRequest(null)
        }}
        title={confirmRequest?.title ?? "Confirm action"}
        description={confirmRequest?.description ?? ""}
        confirmLabel={confirmRequest?.confirmLabel}
        destructive={confirmRequest?.destructive}
        pending={deleting}
        onConfirm={async () => {
          const request = confirmRequest
          if (!request) return
          await request.onConfirm()
          setConfirmRequest(null)
        }}
      />
    </div>
  )
}
