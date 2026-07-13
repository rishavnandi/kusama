import Link from "next/link"
import {
  RiArrowRightLine,
  RiCheckboxCircleLine,
  RiDatabase2Line,
  RiGitBranchLine,
  RiRobot2Line,
} from "@remixicon/react"

import { BrandMark } from "@/components/brand-mark"
import { ProductPreview } from "@/components/landing/product-preview"
import { buttonVariants } from "@/components/ui/button"

const principles = [
  {
    icon: RiDatabase2Line,
    title: "Inspect every input",
    body: "Profile, version, and query large tabular datasets without hiding the underlying data.",
  },
  {
    icon: RiRobot2Line,
    title: "Ask, then verify",
    body: "The agent plans and explains. Deterministic tools execute every analysis and training run.",
  },
  {
    icon: RiGitBranchLine,
    title: "Trace every result",
    body: "Code, configuration, metrics, artifacts, and dataset versions remain linked and reproducible.",
  },
]

export default function Page() {
  return (
    <main className="min-h-svh overflow-hidden bg-background">
      <header className="fixed inset-x-0 top-0 z-40 border-b bg-background/90 backdrop-blur-md">
        <div className="mx-auto flex h-14 max-w-7xl items-center justify-between px-4 sm:px-6">
          <Link
            href="/"
            className="flex items-center gap-3"
            aria-label="Kusama home"
          >
            <BrandMark className="size-5" />
            <span className="text-sm font-semibold tracking-[0.28em]">
              KUSAMA
            </span>
          </Link>
          <nav
            className="hidden items-center gap-7 text-xs text-muted-foreground md:flex"
            aria-label="Main navigation"
          >
            <a
              href="#product"
              className="transition-colors hover:text-foreground"
            >
              Product
            </a>
            <a
              href="#workflow"
              className="transition-colors hover:text-foreground"
            >
              Workflow
            </a>
            <a
              href="#principles"
              className="transition-colors hover:text-foreground"
            >
              Principles
            </a>
          </nav>
          <Link
            href="/datasets/customer-churn"
            className={buttonVariants({ size: "sm" })}
          >
            Open studio <RiArrowRightLine data-icon="inline-end" />
          </Link>
        </div>
      </header>

      <section className="relative mx-auto grid min-h-[760px] max-w-7xl items-center gap-14 px-4 pt-32 pb-20 sm:px-6 lg:grid-cols-[.86fr_1.14fr] lg:pt-24">
        <div className="dot-grid pointer-events-none absolute inset-0 opacity-35" />
        <div className="relative z-10 max-w-xl">
          <h1 className="text-5xl leading-[1.02] font-medium tracking-[-0.045em] text-balance sm:text-6xl lg:text-7xl">
            From raw data to a deployed model.
          </h1>
          <p className="mt-6 max-w-lg text-base leading-7 text-muted-foreground sm:text-lg">
            Kusama is an agent-native studio for exploring datasets, running
            reproducible analysis, training models, and shipping predictions.
          </p>
          <div className="mt-8 flex flex-wrap items-center gap-3">
            <Link
              href="/datasets/customer-churn"
              className={buttonVariants({ size: "lg" })}
            >
              Explore the interface <RiArrowRightLine data-icon="inline-end" />
            </Link>
            <Link
              href="/analysis/churn-drivers"
              className={buttonVariants({ size: "lg", variant: "outline" })}
            >
              View agent workspace
            </Link>
          </div>
          <ul className="mt-10 grid gap-3 font-mono text-[11px] text-muted-foreground sm:grid-cols-2">
            {[
              "Immutable dataset versions",
              "Typed execution plans",
              "Observable training runs",
              "Traceable model artifacts",
            ].map((item) => (
              <li key={item} className="flex items-center gap-2">
                <RiCheckboxCircleLine className="text-primary" />
                {item}
              </li>
            ))}
          </ul>
        </div>
        <div id="product" className="relative z-10 lg:translate-x-8">
          <div className="absolute -inset-16 bg-primary/6 blur-3xl" />
          <ProductPreview />
        </div>
      </section>

      <section id="workflow" className="border-y bg-surface-1">
        <div className="mx-auto grid max-w-7xl md:grid-cols-4">
          {["Connect", "Inspect", "Model", "Deploy"].map((step, index) => (
            <div
              key={step}
              className="flex items-center gap-4 border-b p-6 last:border-0 md:border-r md:border-b-0"
            >
              <span className="font-mono text-xs text-primary">
                0{index + 1}
              </span>
              <span className="text-sm font-medium">{step}</span>
            </div>
          ))}
        </div>
      </section>

      <section
        id="principles"
        className="mx-auto max-w-7xl px-4 py-24 sm:px-6 lg:py-32"
      >
        <div className="grid gap-12 lg:grid-cols-[.8fr_1.2fr]">
          <div>
            <h2 className="max-w-md text-3xl font-medium tracking-tight sm:text-4xl">
              Power without the black box.
            </h2>
            <p className="mt-4 max-w-md leading-7 text-muted-foreground">
              One workspace for the complete tabular ML path, with the
              operational details kept visible.
            </p>
          </div>
          <div className="grid border-t md:grid-cols-3 md:border-t-0 md:border-l">
            {principles.map(({ icon: Icon, title, body }) => (
              <article
                key={title}
                className="border-b p-6 md:border-r md:border-b-0"
              >
                <Icon className="text-primary" aria-hidden="true" />
                <h3 className="mt-10 text-sm font-semibold">{title}</h3>
                <p className="mt-3 text-sm leading-6 text-muted-foreground">
                  {body}
                </p>
              </article>
            ))}
          </div>
        </div>
      </section>

      <footer className="border-t">
        <div className="mx-auto flex max-w-7xl flex-col justify-between gap-4 px-4 py-8 text-xs text-muted-foreground sm:flex-row sm:px-6">
          <span className="tracking-[0.24em] text-foreground">KUSAMA</span>
          <span className="font-mono">AGENT-NATIVE DATA &amp; ML STUDIO</span>
        </div>
      </footer>
    </main>
  )
}
