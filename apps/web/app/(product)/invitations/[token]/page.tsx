import Link from "next/link"

import { buttonVariants } from "@/components/ui/button"
import { requireUser } from "@/lib/auth"
import { apiUrl } from "@/lib/datasets"

export default async function InvitationPage({
  params,
}: {
  params: Promise<{ token: string }>
}) {
  const { token } = await params
  const { accessToken } = await requireUser()
  const response = await fetch(
    `${apiUrl}/invitations/${encodeURIComponent(token)}/accept`,
    {
      method: "POST",
      cache: "no-store",
      headers: { authorization: `Bearer ${accessToken}` },
    }
  )

  return (
    <div className="grid min-h-[calc(100svh-52px)] place-items-center p-6">
      <section className="w-full max-w-lg border p-7">
        <p className="font-mono text-[10px] text-primary">
          WORKSPACE INVITATION
        </p>
        <h1 className="mt-2 text-2xl font-medium">
          {response.ok ? "Invitation accepted" : "Invitation unavailable"}
        </h1>
        <p className="mt-3 text-sm leading-6 text-muted-foreground">
          {response.ok
            ? "You can now switch to the shared workspace from the project menu."
            : "This invitation is invalid, expired, already used, or belongs to another email address."}
        </p>
        <Link
          href="/overview"
          className={buttonVariants({ className: "mt-5" })}
        >
          Continue to Kusama
        </Link>
      </section>
    </div>
  )
}
