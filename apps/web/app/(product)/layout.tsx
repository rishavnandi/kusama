import { AppShell } from "@/components/product/app-shell"
import { requireUser } from "@/lib/auth"

export default async function ProductLayout({
  children,
}: {
  children: React.ReactNode
}) {
  const { user } = await requireUser()
  return <AppShell email={user.email ?? "Signed in"}>{children}</AppShell>
}
