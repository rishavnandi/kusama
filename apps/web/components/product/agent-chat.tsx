"use client"

import { FormEvent, useEffect, useState } from "react"
import Link from "next/link"
import {
  RiArrowLeftLine,
  RiLoader4Line,
  RiSendPlane2Line,
  RiSparkling2Line,
} from "@remixicon/react"

import { Badge } from "@/components/ui/badge"
import { Button, buttonVariants } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { authenticatedFetch } from "@/lib/api-client"
import { apiUrl, DatasetVersion } from "@/lib/datasets"

type ChatMessage = {
  id: number | string
  role: "user" | "assistant"
  content: string
  created_at?: string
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
    inspect_dataset: "Inspecting the dataset",
    run_dataset_sql: "Analyzing with SQL",
    compare_dataset_versions: "Comparing dataset versions",
    web_search: "Searching the web",
    search: "Searching the web",
  }
  return (
    labels[tool] ??
    tool.replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase())
  )
}

export function AgentChat({ dataset }: { dataset: DatasetVersion }) {
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [input, setInput] = useState("")
  const [loading, setLoading] = useState(true)
  const [running, setRunning] = useState(false)
  const [error, setError] = useState("")
  const [activities, setActivities] = useState<ToolActivity[]>([])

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

  function applyStreamEvent(event: StreamEvent, assistantId: string) {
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
          message.id === assistantId ? event.message : message
        )
      )
    } else if (event.type === "tool-start") {
      setActivities((current) => [
        ...current,
        { id: event.tool_call_id, tool: event.tool, status: "running" },
      ])
    } else if (event.type === "tool-end") {
      setActivities((current) =>
        current.map((activity) =>
          activity.id === event.tool_call_id
            ? { ...activity, status: event.status }
            : activity
        )
      )
    } else if (event.type === "error") {
      throw new Error(event.message)
    }
  }

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const prompt = input.trim()
    if (!prompt || running) return

    const stamp = Date.now()
    const assistantId = `assistant-${stamp}`
    setMessages((current) => [
      ...current,
      { id: `user-${stamp}`, role: "user", content: prompt },
      { id: assistantId, role: "assistant", content: "" },
    ])
    setInput("")
    setError("")
    setActivities([])
    setRunning(true)

    try {
      const response = await authenticatedFetch(
        `${apiUrl}/datasets/${dataset.id}/chat`,
        {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ message: prompt }),
        }
      )
      if (!response.ok || !response.body) {
        const body = await response.json().catch(() => null)
        throw new Error(body?.detail ?? "The agent could not respond")
      }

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
      setActivities((current) =>
        current.map((activity) =>
          activity.status === "running"
            ? { ...activity, status: "failed" }
            : activity
        )
      )
      setError(
        reason instanceof Error ? reason.message : "The agent could not respond"
      )
    } finally {
      setRunning(false)
    }
  }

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
          <Link
            href={`/datasets/${dataset.id}`}
            className={buttonVariants({ size: "sm", variant: "outline" })}
          >
            <RiArrowLeftLine data-icon="inline-start" /> Dataset
          </Link>
        </div>
      </header>

      <section className="mt-3 flex min-h-0 flex-1 flex-col border bg-background">
        <div className="border-b px-4 py-3 font-mono text-[10px] text-muted-foreground">
          ANALYSIS THREAD · SCHEMA + READ-ONLY SQL
        </div>
        {activities.length > 0 && (
          <div
            className="border-b bg-muted/15 px-4 py-3"
            aria-live="polite"
          >
            <div className="mb-2 flex items-center justify-between">
              <span className="font-mono text-[9px] tracking-[0.18em] text-primary">
                {running ? "WORKING" : "ACTIVITY"}
              </span>
              {running && (
                <span className="font-mono text-[9px] text-muted-foreground">
                  {activities.filter((activity) => activity.status === "running")
                    .length > 0
                    ? "LIVE"
                    : "FINISHING"}
                </span>
              )}
            </div>
            <div className="space-y-1.5">
              {activities.map((activity) => (
                <div
                  key={activity.id}
                  className="flex items-center gap-2 text-xs"
                >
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
                  <span
                    className={
                      activity.status === "running"
                        ? "text-foreground"
                        : "text-muted-foreground"
                    }
                  >
                    {toolLabel(activity.tool)}
                  </span>
                  {activity.status === "running" && (
                    <span className="ml-auto font-mono text-[9px] text-muted-foreground">
                      running
                    </span>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}
        <div className="flex flex-1 flex-col gap-5 overflow-y-auto p-4 sm:p-6">
          {loading ? (
            <p className="flex items-center gap-2 text-sm text-muted-foreground">
              <RiLoader4Line className="animate-spin" /> Loading analysis…
            </p>
          ) : messages.length === 0 ? (
            <div className="max-w-xl border-l border-primary pl-4">
              <p className="flex items-center gap-2 text-sm font-medium">
                <RiSparkling2Line className="text-primary" /> Ask about this
                dataset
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
                <p className="text-sm leading-6 whitespace-pre-wrap">
                  {message.content || "Thinking…"}
                </p>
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
              <RiLoader4Line className="animate-spin" />
            ) : (
              <RiSendPlane2Line />
            )}
          </Button>
        </form>
      </section>
    </div>
  )
}
