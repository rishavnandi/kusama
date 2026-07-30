import { Suspense } from "react"

import { AppShell } from "@/components/product/app-shell"
import { ProductLoading } from "@/components/product/product-loading"
import { requireUser } from "@/lib/auth"
import { getProjectCatalog } from "@/lib/project-context"

async function ProductContent({
  accessToken,
  email,
  userId,
  children,
}: {
  accessToken: string
  email: string
  userId: string
  children: React.ReactNode
}) {
  let catalog = null
  try {
    catalog = await getProjectCatalog(accessToken)
  } catch {
    // The shell renders a recoverable failure state while the API is unavailable.
  }

  return (
    <AppShell email={email} userId={userId} catalog={catalog}>
      {children}
    </AppShell>
  )
}

export default async function ProductLayout({
  children,
}: {
  children: React.ReactNode
}) {
  const { user, accessToken } = await requireUser()
  return (
    <Suspense fallback={<ProductLoading />}>
      <ProductContent
        accessToken={accessToken}
        email={user.email ?? "Signed in"}
        userId={user.id}
      >
        {children}
      </ProductContent>
    </Suspense>
  )
}
