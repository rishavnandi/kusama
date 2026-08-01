"use client"

import { FormEvent, useState } from "react"
import { useRouter } from "next/navigation"

import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import {
  KusamaConfirmDialog,
  type KusamaConfirmRequest,
} from "@/components/ui/kusama-confirm-dialog"
import { MatrixGlyph } from "@/components/ui/matrix-glyph"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet"
import { authenticatedFetch } from "@/lib/api-client"
import { apiUrl } from "@/lib/datasets"
import type { ProjectCatalog } from "@/lib/project-context"

async function projectMutation(path: string, init: RequestInit = {}) {
  const response = await authenticatedFetch(`${apiUrl}${path}`, init)
  if (response.ok) return
  const body = (await response.json().catch(() => null)) as {
    detail?: string
  } | null
  throw new Error(body?.detail ?? "Project update failed")
}

export function ProjectSwitcher({ catalog }: { catalog: ProjectCatalog }) {
  const router = useRouter()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState("")
  const [projectName, setProjectName] = useState("")
  const writableWorkspaces = catalog.workspaces.filter(
    (workspace) => workspace.role !== "viewer"
  )
  const [projectWorkspaceId, setProjectWorkspaceId] = useState(
    writableWorkspaces.some(
      (workspace) => workspace.id === catalog.active.workspace_id
    )
      ? catalog.active.workspace_id
      : (writableWorkspaces[0]?.id ?? "")
  )
  const [workspaceName, setWorkspaceName] = useState("")
  const [workspaceProjectName, setWorkspaceProjectName] = useState("")
  const [confirmRequest, setConfirmRequest] =
    useState<KusamaConfirmRequest | null>(null)
  const [renamedProject, setRenamedProject] = useState(
    catalog.active.project_name
  )
  const canEdit = catalog.active.role !== "viewer"
  const selectedWorkspace = writableWorkspaces.find(
    (workspace) => workspace.id === projectWorkspaceId
  )
  const projectLimitReached =
    selectedWorkspace?.role === "owner" &&
    catalog.entitlement.project_limit !== null &&
    catalog.entitlement.projects_used >= catalog.entitlement.project_limit
  const workspaceLimitReached =
    catalog.entitlement.workspace_limit !== null &&
    catalog.entitlement.workspaces_used >= catalog.entitlement.workspace_limit

  async function run(
    action: () => Promise<void>,
    { redirect = true }: { redirect?: boolean } = {}
  ) {
    setPending(true)
    setError("")
    try {
      await action()
      if (redirect) router.push("/overview")
      router.refresh()
      return true
    } catch (reason) {
      setError(
        reason instanceof Error ? reason.message : "Project update failed"
      )
      return false
    } finally {
      setPending(false)
    }
  }

  async function createProject(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const succeeded = await run(() =>
      projectMutation("/projects", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          workspace_id: projectWorkspaceId,
          name: projectName,
        }),
      })
    )
    if (succeeded) setProjectName("")
  }

  async function createWorkspace(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const succeeded = await run(() =>
      projectMutation("/workspaces", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          workspace_name: workspaceName,
          project_name: workspaceProjectName,
        }),
      })
    )
    if (succeeded) {
      setWorkspaceName("")
      setWorkspaceProjectName("")
    }
  }

  function requestDeleteWorkspace() {
    if (pending) return
    setConfirmRequest({
      title: `Delete ${catalog.active.workspace_name}?`,
      description:
        "This permanently deletes the workspace, all projects, datasets, analyses, experiments, deployments, connections, runs, artifacts, and stored files. This cannot be undone.",
      confirmLabel: "Delete workspace",
      destructive: true,
      onConfirm: async () => {
        await run(() =>
          projectMutation(`/workspaces/${catalog.active.workspace_id}`, {
            method: "DELETE",
          })
        )
      },
    })
  }

  return (
    <div className="flex min-w-0 items-center gap-2">
      <label className="min-w-0">
        <span className="sr-only">Active project</span>
        <select
          aria-label="Active project"
          value={catalog.active.project_id}
          disabled={pending}
          onChange={(event) => {
            const projectId = event.target.value
            void run(() =>
              projectMutation(`/projects/${projectId}/activate`, {
                method: "POST",
              })
            )
          }}
          className="h-8 w-28 border bg-background px-2 font-mono text-[10px] outline-none focus:border-primary sm:w-auto sm:max-w-56"
        >
          {catalog.workspaces.map((workspace) => (
            <optgroup key={workspace.id} label={workspace.name}>
              {workspace.projects.map((project) => (
                <option key={project.id} value={project.id}>
                  {project.name}
                </option>
              ))}
            </optgroup>
          ))}
        </select>
      </label>

      <Sheet>
        <SheetTrigger
          className="grid size-8 place-items-center border text-muted-foreground hover:text-foreground"
          aria-label="Manage projects"
        >
          <MatrixGlyph name="project" size={17} />
        </SheetTrigger>
        <SheetContent className="w-full overflow-y-auto bg-background sm:max-w-md">
          <SheetHeader>
            <SheetTitle>Workspace &amp; projects</SheetTitle>
            <SheetDescription>
              Switch context or manage the resources you can edit.
            </SheetDescription>
          </SheetHeader>

          <div className="flex flex-col gap-7 px-4 pb-6">
            <section className="flex flex-col gap-3 border-t pt-5">
              <div>
                <p className="font-mono text-[9px] text-primary">
                  ACTIVE PROJECT
                </p>
                <p className="mt-1 text-sm font-medium">
                  {catalog.active.workspace_name} /{" "}
                  {catalog.active.project_name}
                </p>
                <p className="mt-1 font-mono text-[9px] text-muted-foreground">
                  ROLE · {catalog.active.role.toUpperCase()}
                </p>
                <p className="mt-1 font-mono text-[9px] text-muted-foreground">
                  {catalog.entitlement.plan.toUpperCase()} · PROJECTS{" "}
                  {catalog.entitlement.projects_used}/
                  {catalog.entitlement.project_limit ?? "∞"} · WORKSPACES{" "}
                  {catalog.entitlement.workspaces_used}/
                  {catalog.entitlement.workspace_limit ?? "∞"}
                </p>
              </div>
              {canEdit && (
                <form
                  className="flex gap-2"
                  onSubmit={(event) => {
                    event.preventDefault()
                    void run(
                      () =>
                        projectMutation(
                          `/projects/${catalog.active.project_id}`,
                          {
                            method: "PATCH",
                            headers: { "content-type": "application/json" },
                            body: JSON.stringify({ name: renamedProject }),
                          }
                        ),
                      { redirect: false }
                    )
                  }}
                >
                  <Input
                    aria-label="Rename active project"
                    value={renamedProject}
                    onValueChange={setRenamedProject}
                    disabled={pending}
                  />
                  <Button type="submit" variant="outline" disabled={pending}>
                    Rename
                  </Button>
                </form>
              )}
            </section>

            {writableWorkspaces.length > 0 && (
              <section className="flex flex-col gap-3 border-t pt-5">
                <div>
                  <h3 className="text-sm font-medium">Create project</h3>
                  <p className="mt-1 text-xs text-muted-foreground">
                    Add it to a writable workspace and switch to it.
                  </p>
                  {projectLimitReached ? (
                    <p className="mt-1 text-xs text-primary">
                      Your account has reached its active-project limit.
                    </p>
                  ) : null}
                </div>
                <form className="flex flex-col gap-2" onSubmit={createProject}>
                  <select
                    aria-label="Project workspace"
                    value={projectWorkspaceId}
                    onChange={(event) =>
                      setProjectWorkspaceId(event.target.value)
                    }
                    disabled={pending}
                    className="h-9 border bg-background px-3 text-sm outline-none focus:border-primary"
                  >
                    {writableWorkspaces.map((workspace) => (
                      <option key={workspace.id} value={workspace.id}>
                        {workspace.name}
                      </option>
                    ))}
                  </select>
                  <div className="flex gap-2">
                    <Input
                      aria-label="New project name"
                      placeholder="Project name"
                      value={projectName}
                      onValueChange={setProjectName}
                      disabled={pending || projectLimitReached}
                      required
                      maxLength={100}
                    />
                    <Button
                      type="submit"
                      disabled={
                        pending || projectLimitReached || !projectName.trim()
                      }
                    >
                      <MatrixGlyph name="add" size={15} /> Create
                    </Button>
                  </div>
                </form>
              </section>
            )}

            <section className="flex flex-col gap-3 border-t pt-5">
              <div>
                <h3 className="text-sm font-medium">Create workspace</h3>
                <p className="mt-1 text-xs text-muted-foreground">
                  Start a separate workspace with its first project.
                </p>
                {workspaceLimitReached ? (
                  <p className="mt-1 text-xs text-primary">
                    Your account has reached its workspace limit.
                  </p>
                ) : null}
              </div>
              <form className="flex flex-col gap-2" onSubmit={createWorkspace}>
                <Input
                  aria-label="New workspace name"
                  placeholder="Workspace name"
                  value={workspaceName}
                  onValueChange={setWorkspaceName}
                  disabled={pending || workspaceLimitReached}
                  required
                  maxLength={100}
                />
                <Input
                  aria-label="First project name"
                  placeholder="First project name"
                  value={workspaceProjectName}
                  onValueChange={setWorkspaceProjectName}
                  disabled={pending || workspaceLimitReached}
                  required
                  maxLength={100}
                />
                <Button
                  type="submit"
                  disabled={
                    pending ||
                    workspaceLimitReached ||
                    !workspaceName.trim() ||
                    !workspaceProjectName.trim()
                  }
                >
                  {pending ? (
                    <MatrixGlyph name="settings" size={15} animated />
                  ) : (
                    <MatrixGlyph name="add" size={15} />
                  )}
                  Create workspace
                </Button>
              </form>
            </section>

            {catalog.active.role === "owner" && (
              <section className="flex flex-col gap-3 border-t pt-5">
                <h3 className="text-sm font-medium">Delete workspace</h3>
                <p className="text-xs text-muted-foreground">
                  Permanently remove the active workspace and everything it
                  contains.
                </p>
                <Button
                  variant="outline"
                  disabled={pending}
                  onClick={requestDeleteWorkspace}
                >
                  Delete workspace
                </Button>
              </section>
            )}

            {error && (
              <p role="alert" className="text-xs text-destructive">
                {error}
              </p>
            )}
          </div>
        </SheetContent>
      </Sheet>
      <KusamaConfirmDialog
        open={Boolean(confirmRequest)}
        onOpenChange={(open) => {
          if (!open) setConfirmRequest(null)
        }}
        title={confirmRequest?.title ?? "Confirm action"}
        description={confirmRequest?.description ?? ""}
        confirmLabel={confirmRequest?.confirmLabel}
        destructive={confirmRequest?.destructive}
        pending={pending}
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
