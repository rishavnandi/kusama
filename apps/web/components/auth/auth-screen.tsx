import { BrandMark } from "@/components/brand-mark"
import { AuthForm } from "@/components/auth/auth-form"
import type { AuthState } from "@/app/auth/actions"

export function AuthScreen({
  action,
  intent = "login",
}: {
  action: (state: AuthState, data: FormData) => Promise<AuthState>
  intent?: "login" | "signup"
}) {
  const isLogin = intent === "login"
  return (
    <main className="grid min-h-svh place-items-center bg-background p-4">
      <section className="w-full max-w-md border bg-background">
        <header className="flex items-center gap-3 border-b p-5">
          <BrandMark className="size-6" />
          <div>
            <p className="text-sm font-semibold tracking-[0.24em]">KUSAMA</p>
            <p className="font-mono text-[9px] text-muted-foreground">
              PRIVATE ML WORKSPACE
            </p>
          </div>
        </header>
        <div className="p-6 sm:p-8">
          <p className="font-mono text-[10px] text-primary">
            {isLogin ? "WELCOME BACK" : "START BUILDING"}
          </p>
          <h1 className="mt-2 text-2xl font-medium">
            {isLogin ? "Sign in to your workspace" : "Create your workspace"}
          </h1>
          <p className="mt-2 mb-7 text-sm leading-6 text-muted-foreground">
            {isLogin
              ? "Continue to your private datasets and model workspace."
              : "Create your workspace securely with your Google account."}
          </p>
          <AuthForm action={action} next={isLogin ? "/overview" : "/datasets/new"} />
        </div>
      </section>
    </main>
  )
}
