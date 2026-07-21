"use client"

import { useState } from "react"

import { Button } from "@/components/ui/button"
import { apiUrl } from "@/lib/datasets"
import type { ProjectCatalog } from "@/lib/project-context"
import { createClient } from "@/lib/supabase/client"

type Operations = {
  budget: { monthly_limit_usd: number; hard_limit: boolean } | null
  usage: Array<{ category: string; cost_usd: number }>
  invitations: Array<{
    id: string
    email: string
    role: string
    accepted_at: string | null
    expires_at: string
  }>
}

export function WorkspaceSettings({
  catalog,
  operations,
}: {
  catalog: ProjectCatalog
  operations: Operations | null
}) {
  const [email, setEmail] = useState("")
  const [dsn, setDsn] = useState("")
  const [limit, setLimit] = useState(
    String(operations?.budget?.monthly_limit_usd ?? 25)
  )
  const [message, setMessage] = useState<string | null>(null)

  async function request(path: string, method: string, body?: unknown) {
    const { data } = await createClient().auth.getSession()
    const token = data.session?.access_token
    if (!token) throw new Error("Your session expired")
    const response = await fetch(`${apiUrl}${path}`, {
      method,
      headers: {
        authorization: `Bearer ${token}`,
        "content-type": "application/json",
      },
      body: body ? JSON.stringify(body) : undefined,
    })
    if (!response.ok)
      throw new Error((await response.json()).detail ?? "Request failed")
    return response.json()
  }

  if (catalog.active.role !== "owner") {
    return (
      <div className="p-8">
        <h1 className="text-2xl font-medium">Workspace settings</h1>
        <p className="mt-3 text-sm text-muted-foreground">
          Only workspace owners can manage invitations, budgets, billing, and
          connectors.
        </p>
      </div>
    )
  }

  const used =
    operations?.usage.reduce(
      (total, item) => total + Number(item.cost_usd),
      0
    ) ?? 0
  return (
    <div className="min-h-[calc(100svh-52px)]">
      <header className="border-b p-5 sm:p-8">
        <p className="font-mono text-[10px] text-primary">
          WORKSPACE OPERATIONS
        </p>
        <h1 className="mt-2 text-3xl font-medium">Settings and usage</h1>
      </header>
      {message && (
        <p className="border-b px-5 py-3 text-xs text-primary sm:px-8">
          {message}
        </p>
      )}
      <div className="grid lg:grid-cols-2">
        <section className="border-b p-5 sm:p-8 lg:border-r">
          <h2 className="text-lg font-medium">Invite a member</h2>
          <div className="mt-4 flex gap-2">
            <input
              className="h-10 min-w-0 flex-1 border bg-background px-3 text-sm"
              placeholder="teammate@example.com"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
            />
            <Button
              onClick={() =>
                void request(
                  `/workspaces/${catalog.active.workspace_id}/invitations`,
                  "POST",
                  { email, role: "editor" }
                )
                  .then(() => {
                    setEmail("")
                    setMessage("Invitation sent")
                  })
                  .catch((error: Error) => setMessage(error.message))
              }
            >
              Invite
            </Button>
          </div>
          <div className="mt-5 divide-y border">
            {operations?.invitations.map((invitation) => (
              <div
                key={invitation.id}
                className="flex justify-between gap-3 p-3 text-xs"
              >
                <span>
                  {invitation.email} · {invitation.role}
                </span>
                <span className="text-muted-foreground">
                  {invitation.accepted_at ? "accepted" : "pending"}
                </span>
              </div>
            ))}
          </div>
        </section>
        <section className="border-b p-5 sm:p-8">
          <h2 className="text-lg font-medium">Usage budget</h2>
          <p className="mt-2 text-sm text-muted-foreground">
            ${used.toFixed(2)} used this month
          </p>
          <div className="mt-4 flex gap-2">
            <input
              type="number"
              min="0"
              className="h-10 min-w-0 flex-1 border bg-background px-3 text-sm"
              value={limit}
              onChange={(event) => setLimit(event.target.value)}
            />
            <Button
              onClick={() =>
                void request(
                  `/workspaces/${catalog.active.workspace_id}/budget`,
                  "PATCH",
                  { monthly_limit_usd: Number(limit), hard_limit: true }
                )
                  .then(() => setMessage("Budget updated"))
                  .catch((error: Error) => setMessage(error.message))
              }
            >
              Save hard limit
            </Button>
          </div>
          <Button
            variant="outline"
            className="mt-3"
            onClick={() =>
              void request("/billing/checkout", "POST")
                .then((result: { url: string }) => {
                  window.location.href = result.url
                })
                .catch((error: Error) => setMessage(error.message))
            }
          >
            Manage subscription
          </Button>
        </section>
        <section className="p-5 sm:p-8 lg:col-span-2">
          <h2 className="text-lg font-medium">Postgres connector</h2>
          <p className="mt-2 text-sm text-muted-foreground">
            Credentials are encrypted before storage and are never returned by
            the API.
          </p>
          <div className="mt-4 flex gap-2">
            <input
              type="password"
              className="h-10 min-w-0 flex-1 border bg-background px-3 text-sm"
              placeholder="postgresql://…"
              value={dsn}
              onChange={(event) => setDsn(event.target.value)}
            />
            <Button
              onClick={() =>
                void request(
                  `/projects/${catalog.active.project_id}/connections`,
                  "POST",
                  { name: "Postgres source", provider: "postgres", dsn }
                )
                  .then(() => {
                    setDsn("")
                    setMessage("Connection saved")
                  })
                  .catch((error: Error) => setMessage(error.message))
              }
            >
              Save connection
            </Button>
          </div>
        </section>
      </div>
    </div>
  )
}
