import Link from "next/link"
import {
  RiArrowRightLine,
  RiCheckboxCircleLine,
  RiDatabase2Line,
  RiGitBranchLine,
  RiRobot2Line,
} from "@remixicon/react"

import { BrandMark } from "@/components/brand-mark"
import { LandingMotion, Reveal } from "@/components/landing/landing-motion"
import { ProductPreview } from "@/components/landing/product-preview"
import { TextShimmer } from "@/components/motion/text-shimmer"
import { DotmSquare3 } from "@/components/ui/dotm-square-3"
import { buttonVariants } from "@/components/ui/button"
import { cn } from "@/lib/utils"

const workflow = [
  {
    name: "Connect",
    description: "Bring in files and databases.",
    icon: RiDatabase2Line,
  },
  {
    name: "Inspect",
    description: "Profile, validate, and explore.",
    icon: RiCheckboxCircleLine,
  },
  {
    name: "Model",
    description: "Analyze and train with an agent.",
    icon: RiRobot2Line,
  },
  {
    name: "Deploy",
    description: "Ship predictions with provenance.",
    icon: RiGitBranchLine,
  },
]

const principles = [
  {
    title: "Inspect every input",
    body: "Know exactly what you are working with—schema, quality, distributions, freshness, and source stay visible.",
    details: ["Schema & types", "Nulls & uniques", "Lineage to source"],
  },
  {
    title: "Ask, then verify",
    body: "The agent builds a plan, then deterministic tools execute SQL, Python, validation, and training.",
    details: ["Execution plan", "Tool inputs", "Human approval"],
  },
  {
    title: "Trace every result",
    body: "Every run writes an immutable record connecting outputs to the exact data, code, configuration, and decisions.",
    details: ["Full provenance", "Versioned artifacts", "Audit-ready runs"],
  },
]

export default function Page() {
  return (
    <LandingMotion>
      <main className="min-h-svh overflow-hidden bg-background">
        <header className="fixed inset-x-0 top-0 z-40 border-b bg-background/92 backdrop-blur-md">
          <div className="mx-auto flex h-16 max-w-[1440px] items-center justify-between border-x px-4 sm:px-6 lg:px-8">
            <Link
              href="/"
              className="flex items-center gap-3"
              aria-label="Kusama home"
            >
              <BrandMark className="size-5" />
              <span className="text-sm font-semibold tracking-[0.34em]">
                KUSAMA
              </span>
            </Link>
            <nav
              className="hidden items-center gap-10 font-mono text-[10px] tracking-[0.14em] text-muted-foreground md:flex"
              aria-label="Main navigation"
            >
              <a href="#product" className="hover:text-foreground">
                PRODUCT
              </a>
              <a href="#workflow" className="hover:text-foreground">
                WORKFLOW
              </a>
              <a href="#principles" className="hover:text-foreground">
                PRINCIPLES
              </a>
            </nav>
            <Link
              href="/overview"
              className={cn(
                buttonVariants({ size: "sm", variant: "outline" }),
                "border-primary px-4 font-mono text-[10px] tracking-[0.12em] text-primary hover:bg-primary hover:text-primary-foreground"
              )}
            >
              OPEN STUDIO
            </Link>
          </div>
        </header>

        <section className="relative mx-auto max-w-[1440px] border-x px-4 pt-32 pb-14 sm:px-6 lg:px-8 lg:pt-40">
          <div className="landing-dot-field pointer-events-none absolute top-16 right-0 h-[360px] w-[58%] opacity-70" />
          <Reveal className="relative z-10 max-w-4xl">
            <h1 className="max-w-4xl text-5xl leading-[0.98] font-medium tracking-[-0.055em] text-balance sm:text-6xl lg:text-[82px]">
              Build models with an agent you can audit.
            </h1>
            <p className="mt-7 max-w-2xl text-base leading-7 text-muted-foreground sm:text-lg">
              Inspect datasets, run reproducible analysis, train models, and
              ship predictions from one traceable workspace.
            </p>
            <div className="mt-9 flex flex-wrap gap-3">
              <Link
                href="/overview"
                className={cn(
                  buttonVariants({ size: "lg" }),
                  "min-w-44 justify-between px-5 font-mono text-[11px] tracking-[0.08em]"
                )}
              >
                OPEN STUDIO <RiArrowRightLine data-icon="inline-end" />
              </Link>
              <a
                href="#workflow"
                className={cn(
                  buttonVariants({ size: "lg", variant: "outline" }),
                  "min-w-44 justify-between px-5 font-mono text-[11px] tracking-[0.08em]"
                )}
              >
                SEE HOW IT WORKS <RiArrowRightLine data-icon="inline-end" />
              </a>
            </div>
          </Reveal>

          <Reveal
            id="product"
            className="relative z-10 mt-14 scroll-mt-20"
            delay={0.08}
          >
            <ProductPreview />
          </Reveal>
        </section>

        <section id="workflow" className="scroll-mt-16 border-y bg-surface-1">
          <div className="mx-auto max-w-[1440px] border-x">
            <div className="flex items-center justify-between border-b px-4 py-3 font-mono text-[9px] tracking-[0.12em] text-muted-foreground sm:px-6 lg:px-8">
              <span>OPEN WORKFLOW / DATA TO DEPLOYMENT</span>
              <span className="flex items-center gap-2 text-success">
                PIPELINE ACTIVE <span className="size-1.5 bg-success" />
              </span>
            </div>
            <div className="workflow-track grid md:grid-cols-4">
              {workflow.map(({ name, description, icon: Icon }, index) => (
                <Reveal
                  key={name}
                  delay={index * 0.06}
                  className="group relative border-b p-6 last:border-b-0 md:border-r md:border-b-0 md:last:border-r-0 lg:p-8"
                >
                  <div className="flex items-start justify-between">
                    <span className="font-mono text-3xl font-light text-muted-foreground">
                      0{index + 1}
                    </span>
                    <Icon className="size-5 text-primary transition-transform duration-200 group-hover:translate-x-1" />
                  </div>
                  <h2 className="mt-10 font-mono text-xs tracking-[0.12em]">
                    {name.toUpperCase()}
                  </h2>
                  <p className="mt-3 max-w-48 text-sm leading-6 text-muted-foreground">
                    {description}
                  </p>
                </Reveal>
              ))}
            </div>
          </div>
        </section>

        <section
          id="principles"
          className="mx-auto max-w-[1440px] scroll-mt-16 border-x px-4 py-24 sm:px-6 lg:px-8 lg:py-32"
        >
          <div className="grid items-center gap-16 lg:grid-cols-[0.72fr_1.28fr]">
            <Reveal>
              <h2 className="max-w-lg text-4xl leading-[1.05] font-medium tracking-[-0.04em] sm:text-5xl lg:text-6xl">
                Power without the black box.
              </h2>
              <p className="mt-6 max-w-md text-base leading-7 text-muted-foreground">
                Every input, decision, run, and artifact stays inspectable.
              </p>
              <div className="mt-10 flex items-center gap-3 font-mono text-[10px] tracking-[0.08em] text-primary">
                <DotmSquare3
                  size={24}
                  dotSize={3}
                  dotShape="square"
                  color="var(--primary)"
                  ariaLabel="Live trace"
                />
                <TextShimmer className="from-primary via-foreground to-primary">
                  TRANSPARENCY BY DESIGN
                </TextShimmer>
              </div>
            </Reveal>
            <Reveal className="lineage-matrix" delay={0.08}>
              <div className="lineage-node lineage-node-source">DATA</div>
              <div className="lineage-node lineage-node-agent">AGENT</div>
              <div className="lineage-node lineage-node-run">RUN</div>
              <div className="lineage-node lineage-node-model">MODEL</div>
              <span className="lineage-line lineage-line-a" />
              <span className="lineage-line lineage-line-b" />
              <span className="lineage-line lineage-line-c" />
            </Reveal>
          </div>

          <div className="mt-20 grid border-t border-l md:grid-cols-3">
            {principles.map((principle, index) => (
              <Reveal
                key={principle.title}
                delay={index * 0.06}
                className="min-h-[360px] border-r border-b p-6 lg:p-8"
              >
                <div className="flex items-center justify-between">
                  <span className="font-mono text-xs text-muted-foreground">
                    0{index + 1}
                  </span>
                  <DotmSquare3
                    size={28}
                    dotSize={3}
                    pattern={
                      index === 0 ? "full" : index === 1 ? "cross" : "outline"
                    }
                    dotShape="square"
                    color="var(--primary)"
                    animated={index === 1}
                    ariaLabel={`${principle.title} activity`}
                  />
                </div>
                <h3 className="mt-12 font-mono text-xs tracking-[0.12em]">
                  {principle.title.toUpperCase()}
                </h3>
                <p className="mt-5 text-sm leading-6 text-muted-foreground">
                  {principle.body}
                </p>
                <ul className="mt-12 space-y-3 font-mono text-[10px] text-muted-foreground">
                  {principle.details.map((detail) => (
                    <li key={detail} className="flex items-center gap-3">
                      <span className="size-1.5 bg-primary" /> {detail}
                    </li>
                  ))}
                </ul>
              </Reveal>
            ))}
          </div>
        </section>

        <section className="border-t">
          <div className="mx-auto max-w-[1440px] border-x p-4 sm:p-6 lg:p-8">
            <Reveal className="closing-matrix relative overflow-hidden border border-primary/60 px-6 py-14 sm:px-10 lg:px-14 lg:py-16">
              <div className="relative z-10 max-w-3xl">
                <h2 className="text-3xl leading-tight font-medium tracking-[-0.035em] sm:text-4xl lg:text-5xl">
                  Your data. Your models.
                  <br />
                  Every step accounted for.
                </h2>
                <div className="mt-8 flex flex-wrap gap-3">
                  <Link
                    href="/overview"
                    className={cn(
                      buttonVariants({ size: "lg" }),
                      "min-w-40 justify-between px-5 font-mono text-[10px] tracking-[0.1em]"
                    )}
                  >
                    OPEN STUDIO <RiArrowRightLine data-icon="inline-end" />
                  </Link>
                  <a
                    href="#workflow"
                    className={cn(
                      buttonVariants({ size: "lg", variant: "outline" }),
                      "min-w-40 justify-between px-5 font-mono text-[10px] tracking-[0.1em]"
                    )}
                  >
                    VIEW WORKFLOW <RiArrowRightLine data-icon="inline-end" />
                  </a>
                </div>
              </div>
            </Reveal>
          </div>
        </section>

        <footer className="border-t">
          <div className="mx-auto flex max-w-[1440px] flex-col justify-between gap-4 border-x px-4 py-8 text-xs text-muted-foreground sm:flex-row sm:items-center sm:px-6 lg:px-8">
            <span className="flex items-center gap-3 tracking-[0.28em] text-foreground">
              <BrandMark className="size-4" /> KUSAMA
            </span>
            <span className="font-mono text-[9px] tracking-[0.12em]">
              AGENT-NATIVE DATA &amp; ML STUDIO
            </span>
          </div>
        </footer>
      </main>
    </LandingMotion>
  )
}
