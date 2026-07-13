import { AppShell } from "@/components/product/app-shell"

export default function ProductLayout({
  children,
}: {
  children: React.ReactNode
}) {
  return <AppShell>{children}</AppShell>
}
