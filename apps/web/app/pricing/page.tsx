import type { Metadata } from "next"
import Link from "next/link"
import { RiArrowRightLine } from "@remixicon/react"

import { ComputePricingTable } from "@/components/landing/compute-pricing-table"
import { LandingMotion, Reveal } from "@/components/landing/landing-motion"
import {
  MarketingFooter,
  MarketingHeader,
} from "@/components/landing/marketing-shell"
import { buttonVariants } from "@/components/ui/button"
import { MatrixGlyph } from "@/components/ui/matrix-glyph"
import { cn } from "@/lib/utils"

export const metadata: Metadata = {
  title: "Pricing — Kusama",
  description:
    "Simple plans for exploring, building, and governing models with Kusama.",
}

const plans = [
  {
    key: "starter",
    name: "Starter",
    description: "The complete product for a focused project.",
    price: "$0",
    cadence: "/ month",
    cta: "GET STARTED",
    recommended: false,
    features: [
      "1 workspace",
      "1 active project",
      "Full data & model workflow",
      "Agent analysis & training",
      "Model registry & deployment",
      "Community support",
    ],
  },
  {
    key: "pro",
    name: "Pro",
    description: "The same complete product with more room to build.",
    price: "$20",
    cadence: "/ month",
    cta: "START PRO",
    recommended: true,
    features: [
      "5 workspaces",
      "5 active projects",
      "Full data & model workflow",
      "Agent analysis & training",
      "Model registry & deployment",
    ],
  },
  {
    key: "scale",
    name: "Scale",
    description: "For governed production workloads.",
    price: "Custom",
    cadence: "",
    cta: "CONTACT SALES",
    recommended: false,
    features: [
      "Custom workspaces & projects",
      "Full data & model workflow",
      "Agent analysis & training",
      "Model registry & deployment",
      "Dedicated support",
    ],
  },
] as const

const comparison = [
  ["Projects", "1", "5", "Custom"],
  ["Workspaces", "1", "5", "Custom"],
  ["Data analysis", "Full", "Full", "Full"],
  ["Model building", "Full", "Full", "Full"],
  ["Registry & deployment", "Full", "Full", "Full"],
  ["Support", "Community", "Priority", "Dedicated"],
] as const

const questions = [
  [
    "Can I change plans later?",
    "Yes. Plan changes will take effect at the next billing boundary once billing is enabled.",
  ],
  [
    "What changes between Starter and Pro?",
    "Only capacity. Both plans include the complete analysis and model-building workflow; Pro raises workspace and active-project limits from one to five.",
  ],
  [
    "Where is my data hosted?",
    "Kusama keeps data location and execution lineage visible; managed-region controls will be part of Scale.",
  ],
] as const

export default function PricingPage() {
  return (
    <LandingMotion>
      <main className="min-h-svh overflow-hidden bg-background">
        <MarketingHeader active="pricing" />

        <section className="relative mx-auto max-w-[1440px] border-x px-4 pt-32 pb-16 sm:px-6 lg:px-8 lg:pt-36">
          <div className="landing-dot-field pointer-events-none absolute top-16 right-0 h-[280px] w-[48%] opacity-45" />
          <Reveal className="relative z-10 grid gap-8 lg:grid-cols-[1fr_.75fr] lg:items-end">
            <h1 className="max-w-3xl text-5xl leading-[0.98] font-medium tracking-[-0.055em] sm:text-6xl lg:text-[76px]">
              Plans that scale with the work.
            </h1>
            <div className="max-w-lg lg:justify-self-end">
              <p className="text-base leading-7 text-muted-foreground">
                Every plan includes the complete analysis and model-building
                workflow. Upgrade only when you need more workspaces and
                projects.
              </p>
              <p className="mt-4 font-mono text-[9px] tracking-[0.1em] text-primary">
                PRICING PREVIEW · BILLING IS NOT ENABLED YET
              </p>
            </div>
          </Reveal>

          <div className="relative z-10 mt-12 grid border-t border-l lg:grid-cols-3">
            {plans.map((plan, index) => (
              <Reveal
                key={plan.key}
                delay={index * 0.06}
                className={cn(
                  "relative flex min-h-[430px] flex-col border-r border-b p-5 sm:p-6",
                  plan.recommended &&
                    "z-10 outline outline-1 -outline-offset-1 outline-primary"
                )}
              >
                {plan.recommended ? (
                  <span className="absolute top-4 right-5 font-mono text-[9px] tracking-[0.1em] text-primary">
                    RECOMMENDED
                  </span>
                ) : null}
                <div className="flex items-start gap-4 border-b pb-5">
                  <MatrixGlyph
                    name={
                      plan.key === "starter"
                        ? "inspect"
                        : plan.key === "pro"
                          ? "model"
                          : "deploy"
                    }
                    size={26}
                    dotSize={2}
                    animated
                    className="mt-0.5 text-primary"
                  />
                  <div>
                    <h2 className="font-mono text-lg tracking-[0.05em]">
                      {plan.name.toUpperCase()}
                    </h2>
                    <p className="mt-1 max-w-60 text-sm leading-5 text-muted-foreground">
                      {plan.description}
                    </p>
                  </div>
                </div>
                <div className="flex min-h-24 items-end gap-3 py-5">
                  <span className="text-4xl font-medium tracking-tight capitalize">
                    {plan.price}
                  </span>
                  {plan.cadence ? (
                    <span className="pb-1 font-mono text-[10px] text-muted-foreground">
                      {plan.cadence}
                    </span>
                  ) : null}
                </div>
                <Link
                  href={`/signup?plan=${plan.key}`}
                  className={cn(
                    buttonVariants({
                      variant: plan.recommended ? "default" : "outline",
                    }),
                    "w-full justify-between font-mono text-[10px] tracking-[0.1em]"
                  )}
                >
                  {plan.cta} <RiArrowRightLine data-icon="inline-end" />
                </Link>
                <ul className="mt-5 divide-y font-mono text-[10px] text-muted-foreground">
                  {plan.features.map((feature) => (
                    <li
                      key={feature}
                      className="flex items-center gap-3 py-2.5"
                    >
                      <MatrixGlyph
                        name="check"
                        size={13}
                        dotSize={1}
                        className="text-primary"
                      />
                      {feature}
                    </li>
                  ))}
                </ul>
              </Reveal>
            ))}
          </div>
          <p className="relative z-10 mt-4 max-w-3xl font-mono text-[9px] leading-5 text-muted-foreground">
            COMPUTE USAGE ON EVERY PLAN IS BILLED AT MODAL&apos;S CURRENT
            PUBLISHED RESOURCE COST + 5% SERVICE BUFFER. VIEW{" "}
            <a
              href="https://modal.com/pricing"
              target="_blank"
              rel="noreferrer"
              className="text-primary underline underline-offset-4"
            >
              MODAL RESOURCE PRICING
            </a>
            .
          </p>
        </section>

        <section
          id="compute-pricing"
          className="mx-auto max-w-[1440px] scroll-mt-16 border-x px-4 py-20 sm:px-6 lg:px-8"
        >
          <ComputePricingTable />
        </section>

        <section className="border-y bg-surface-1">
          <div className="mx-auto max-w-[1440px] overflow-x-auto border-x px-4 py-16 sm:px-6 lg:px-8">
            <Reveal>
              <h2 className="text-3xl font-medium tracking-tight">
                Compare plans
              </h2>
              <table className="mt-8 w-full min-w-[720px] border-collapse font-mono text-[10px]">
                <thead>
                  <tr className="border">
                    <th className="p-3 text-left font-normal text-primary">
                      CAPABILITY
                    </th>
                    {plans.map((plan) => (
                      <th
                        key={plan.key}
                        className="border-l p-3 text-center font-normal"
                      >
                        {plan.name.toUpperCase()}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {comparison.map(([capability, ...values]) => (
                    <tr key={capability} className="border-x border-b">
                      <th className="p-3 text-left font-normal text-muted-foreground">
                        {capability.toUpperCase()}
                      </th>
                      {values.map((value, index) => (
                        <td
                          key={`${capability}-${plans[index].key}`}
                          className="border-l p-3 text-center"
                        >
                          {index === 0 ? (
                            value
                          ) : (
                            <span className="text-success">{value}</span>
                          )}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </Reveal>
          </div>
        </section>

        <section className="mx-auto max-w-[1440px] border-x px-4 py-20 sm:px-6 lg:px-8">
          <Reveal>
            <h2 className="text-3xl font-medium tracking-tight">
              Questions before you choose
            </h2>
            <div className="mt-8 grid border-t border-l lg:grid-cols-3">
              {questions.map(([question, answer], index) => (
                <article
                  key={question}
                  className="min-h-48 border-r border-b p-6"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-mono text-[9px] text-muted-foreground">
                      0{index + 1}
                    </span>
                    <MatrixGlyph
                      name="trace"
                      size={18}
                      dotSize={2}
                      animated
                      className="text-primary"
                    />
                  </div>
                  <h3 className="mt-8 font-mono text-[11px] tracking-[0.06em]">
                    {question}
                  </h3>
                  <p className="mt-3 text-sm leading-6 text-muted-foreground">
                    {answer}
                  </p>
                </article>
              ))}
            </div>
          </Reveal>
        </section>

        <section className="border-t">
          <div className="mx-auto max-w-[1440px] border-x p-4 sm:p-6 lg:p-8">
            <Reveal className="closing-matrix relative overflow-hidden border border-primary/60 px-6 py-12 sm:px-10 lg:px-14">
              <div className="relative z-10 flex flex-col justify-between gap-8 md:flex-row md:items-center">
                <div>
                  <p className="font-mono text-[9px] tracking-[0.1em] text-primary">
                    START WITH THE WORK
                  </p>
                  <h2 className="mt-3 text-3xl font-medium tracking-tight">
                    Ready to build with Kusama?
                  </h2>
                </div>
                <Link
                  href="/signup?plan=starter"
                  className={cn(
                    buttonVariants({ size: "lg" }),
                    "min-w-48 justify-between font-mono text-[10px] tracking-[0.1em]"
                  )}
                >
                  GET STARTED <RiArrowRightLine data-icon="inline-end" />
                </Link>
              </div>
            </Reveal>
          </div>
        </section>

        <MarketingFooter />
      </main>
    </LandingMotion>
  )
}
