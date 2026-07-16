import { AppShell } from "@/components/product/app-shell"
import { requireUser } from "@/lib/auth"
import { getProjectCatalog } from "@/lib/project-context"

export default async function ProductLayout({
  children,
}: {
  children: React.ReactNode
}) {
  const { user, accessToken } = await requireUser()
  let catalog = null
  try {
    catalog = await getProjectCatalog(accessToken)
  } catch {
    // The shell renders a recoverable failure state while the API is unavailable.
  }
  return (
    <AppShell email={user.email ?? "Signed in"} catalog={catalog}>
      {children}
    </AppShell>
  )
}
