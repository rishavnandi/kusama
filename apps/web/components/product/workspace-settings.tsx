"use client"

import { useCallback, useEffect, useState } from "react"
import posthog from "posthog-js"

import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { MatrixGlyph } from "@/components/ui/matrix-glyph"
import {
  ProviderIcon,
  type ProviderKind,
} from "@/components/product/provider-icon"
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
  connections: Array<{
    id: string
    name: string
    provider: "postgres" | "composio"
    toolkit: string | null
    status: "pending" | "active" | "failed" | "revoked"
  }>
}

type BillingStatus = {
  plan: "free" | "pro" | "admin"
  subscription_status: string
  current_period_end: string | null
  cancel_at_period_end: boolean
  checkout_configured: boolean
  portal_available: boolean
}

function providerKind(
  connection: Operations["connections"][number]
): ProviderKind {
  if (connection.provider === "postgres") return "postgres"
  return connection.toolkit === "gmail" ? "gmail" : "googledrive"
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
  const [connections, setConnections] = useState(operations?.connections ?? [])
  const [billing, setBilling] = useState<BillingStatus | null>(null)

  const request = useCallback(
    async (path: string, method: string, body?: unknown) => {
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
    },
    []
  )

  const refreshConnection = useCallback(
    async (connectionId: string) => {
      const result = (await request(
        `/connections/${connectionId}/refresh`,
        "POST"
      )) as Operations["connections"][number]
      setConnections((current) =>
        current.map((connection) =>
          connection.id === result.id
            ? { ...connection, ...result }
            : connection
        )
      )
      return result
    },
    [request]
  )

  useEffect(() => {
    void request("/billing/status", "GET")
      .then((result: BillingStatus) => setBilling(result))
      .catch((error: Error) => setMessage(error.message))
  }, [request])

  useEffect(() => {
    const client = createClient()
    let active = true
    const channel = client.channel("account-billing")
    void client.auth.getUser().then(({ data }) => {
      if (!active || !data.user) return
      channel
        .on(
          "postgres_changes",
          {
            event: "*",
            schema: "public",
            table: "account_entitlements",
            filter: `user_id=eq.${data.user.id}`,
          },
          () => {
            void request("/billing/status", "GET")
              .then((result: BillingStatus) => setBilling(result))
              .catch((error: Error) => setMessage(error.message))
          }
        )
        .subscribe()
    })
    return () => {
      active = false
      void client.removeChannel(channel)
    }
  }, [request])

  useEffect(() => {
    if (
      new URLSearchParams(window.location.search).get("connection") !==
      "complete"
    )
      return
    const pending = connections.filter(
      (connection) =>
        connection.provider === "composio" && connection.status === "pending"
    )
    void Promise.all(
      pending.map((connection) => refreshConnection(connection.id))
    )
      .then(() => setMessage("Connection status updated"))
      .catch((error: Error) => setMessage(error.message))
      .finally(() => {
        const url = new URL(window.location.href)
        url.searchParams.delete("connection")
        window.history.replaceState(null, "", url)
      })
  }, [connections, refreshConnection])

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
        <section className="min-h-80 border-b p-5 sm:p-8 lg:border-r">
          <div className="flex items-center gap-3">
            <MatrixGlyph name="connections" className="text-primary" />
            <h2 className="text-lg font-medium">Invite a member</h2>
          </div>
          <div className="mt-3 min-h-[3.25rem]">
            <p className="text-sm leading-6 text-muted-foreground">
              Add an editor to this workspace. They will receive a secure
              sign-in link.
            </p>
          </div>
          <div className="mt-4 grid w-full gap-2 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center">
            <Input
              className="h-9 min-w-0"
              placeholder="teammate@example.com"
              value={email}
              onValueChange={setEmail}
            />
            <Button
              size="lg"
              className="w-full sm:w-auto"
              disabled={!email.trim()}
              onClick={() =>
                void request(
                  `/workspaces/${catalog.active.workspace_id}/invitations`,
                  "POST",
                  { email, role: "editor" }
                )
                  .then(() => {
                    posthog.capture("member_invited", { role: "editor" })
                    setEmail("")
                    setMessage("Invitation sent")
                  })
                  .catch((error: Error) => setMessage(error.message))
              }
            >
              <MatrixGlyph name="send" size={15} />
              Invite
            </Button>
          </div>
          {!!operations?.invitations.length && (
            <div className="mt-5 divide-y border">
              {operations.invitations.map((invitation) => (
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
          )}
        </section>
        <section className="min-h-80 border-b p-5 sm:p-8">
          <div className="flex items-center gap-3">
            <MatrixGlyph name="sparkle" className="text-primary" />
            <h2 className="text-lg font-medium">Usage and billing</h2>
          </div>
          <div className="mt-3 min-h-[3.25rem]">
            <p className="font-mono text-[10px] text-muted-foreground">
              {billing
                ? `${billing.plan.toUpperCase()} · ${billing.subscription_status.toUpperCase()}`
                : "LOADING PLAN…"}
            </p>
            {billing?.current_period_end && (
              <p className="mt-1 text-xs text-muted-foreground">
                {billing.cancel_at_period_end ? "Access ends" : "Renews"}{" "}
                {new Intl.DateTimeFormat(undefined, {
                  dateStyle: "medium",
                  timeZone: "UTC",
                }).format(new Date(billing.current_period_end))}
              </p>
            )}
            <p className="mt-2 text-sm text-muted-foreground">
              ${used.toFixed(2)} used this month
            </p>
          </div>
          <div className="mt-4 grid w-full gap-2 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center">
            <Input
              className="h-9 min-w-0"
              type="number"
              min={0}
              value={limit}
              onValueChange={setLimit}
            />
            <Button
              size="lg"
              className="w-full sm:w-auto"
              disabled={!limit || Number(limit) < 0}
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
              <MatrixGlyph name="save" size={15} />
              Save hard limit
            </Button>
          </div>
          <Button
            variant={billing?.portal_available ? "outline" : "default"}
            className="mt-4"
            disabled={
              !billing ||
              billing.plan === "admin" ||
              (!billing.portal_available && !billing.checkout_configured)
            }
            onClick={() => {
              const action = billing?.portal_available
                ? "manage_subscription"
                : "upgrade_to_pro"
              posthog.capture("billing_upgrade_started", {
                action,
                current_plan: billing?.plan,
              })
              void request(
                billing?.portal_available
                  ? "/billing/portal"
                  : "/billing/checkout",
                "POST"
              )
                .then((result: { url: string }) => {
                  window.location.href = result.url
                })
                .catch((error: Error) => setMessage(error.message))
            }}
          >
            {billing?.plan === "admin"
              ? "Unlimited admin account"
              : billing?.portal_available
                ? "Manage subscription"
                : "Upgrade to Pro · $20/month"}
            {billing?.plan !== "admin" && (
              <MatrixGlyph name="arrow" size={15} />
            )}
          </Button>
        </section>
        <section id="connections" className="p-5 sm:p-8 lg:col-span-2">
          <p className="font-mono text-[10px] text-primary">CONNECTIONS</p>
          <h2 className="mt-2 text-lg font-medium">
            Bring data in. Send results out.
          </h2>
          <p className="mt-2 text-sm text-muted-foreground">
            Connect Google Drive for dataset imports, Gmail for approved
            delivery, or a Postgres source. OAuth credentials remain in
            Composio.
          </p>
          <div className="mt-4 flex flex-wrap gap-2">
            {(["googledrive", "gmail"] as const).map((toolkit) => (
              <Button
                key={toolkit}
                size="lg"
                variant="outline"
                onClick={() =>
                  void request(
                    `/projects/${catalog.active.project_id}/connections/composio`,
                    "POST",
                    { toolkit }
                  )
                    .then((result: { redirect_url: string }) => {
                      window.location.href = result.redirect_url
                    })
                    .catch((error: Error) => setMessage(error.message))
                }
              >
                <ProviderIcon provider={toolkit} size={17} />
                Connect {toolkit === "gmail" ? "Gmail" : "Google Drive"}
              </Button>
            ))}
          </div>
          {!!connections.length && (
            <div className="mt-4 divide-y border">
              {connections.map((connection) => (
                <div
                  key={connection.id}
                  className="flex flex-wrap items-center justify-between gap-3 p-3 text-xs"
                >
                  <span className="flex items-center gap-2">
                    <ProviderIcon
                      provider={providerKind(connection)}
                      size={17}
                    />
                    {connection.name}
                  </span>
                  <div className="flex items-center gap-2 font-mono text-[9px] text-muted-foreground">
                    <span className="border px-2 py-1">
                      {connection.status.toUpperCase()}
                    </span>
                    {connection.provider === "composio" && (
                      <Button
                        size="xs"
                        variant="outline"
                        onClick={() =>
                          void refreshConnection(connection.id)
                            .then((result: { status: string }) =>
                              setMessage(`${connection.name}: ${result.status}`)
                            )
                            .catch((error: Error) => setMessage(error.message))
                        }
                      >
                        <MatrixGlyph name="history" size={13} />
                        Refresh
                      </Button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
          <h3 className="mt-7 flex items-center gap-2 text-sm font-medium">
            <ProviderIcon provider="postgres" size={17} />
            Postgres source
          </h3>
          <div className="mt-4 flex flex-col gap-2 sm:flex-row sm:items-center">
            <Input
              className="h-9"
              type="password"
              placeholder="postgresql://…"
              value={dsn}
              onValueChange={setDsn}
            />
            <Button
              size="lg"
              disabled={!dsn.trim()}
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
              <ProviderIcon provider="postgres" size={17} />
              Save connection
            </Button>
          </div>
        </section>
      </div>
    </div>
  )
}
