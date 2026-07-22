"use client"

import { useState } from "react"

const resources = [
  ["Nvidia B300", 0.001972, "GPU"],
  ["Nvidia B200", 0.001736, "GPU"],
  ["Nvidia H200", 0.001261, "GPU"],
  ["Nvidia H100", 0.001097, "GPU"],
  ["Nvidia RTX PRO 6000", 0.000842, "GPU"],
  ["Nvidia A100, 80 GB", 0.000694, "GPU"],
  ["Nvidia A100, 40 GB", 0.000583, "GPU"],
  ["Nvidia L40S", 0.000542, "GPU"],
  ["Nvidia A10", 0.000306, "GPU"],
  ["Nvidia L4", 0.000222, "GPU"],
  ["Nvidia T4", 0.000164, "GPU"],
  ["CPU · physical core", 0.0000131, "CORE"],
  ["Memory", 0.00000222, "GIB"],
] as const

const formatter = new Intl.NumberFormat("en-US", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 7,
})

function formatRate(rate: number, period: "second" | "hour") {
  return `$${formatter.format(period === "hour" ? rate * 3_600 : rate)}`
}

export function ComputePricingTable() {
  const [period, setPeriod] = useState<"second" | "hour">("hour")

  return (
    <div className="border">
      <div className="flex flex-col gap-5 border-b p-5 sm:flex-row sm:items-end sm:justify-between sm:p-6">
        <div>
          <p className="font-mono text-[9px] tracking-[0.12em] text-primary">
            PRO COMPUTE · MODAL BASE + 5%
          </p>
          <h2 className="mt-3 text-3xl font-medium tracking-tight">
            See exactly what compute costs.
          </h2>
          <p className="mt-2 max-w-2xl text-sm leading-6 text-muted-foreground">
            You pay only for resources used. Kusama adds a 5% service buffer to
            Modal&apos;s published base rate.
          </p>
        </div>
        <div
          className="grid grid-cols-2 border font-mono text-[9px] tracking-[0.08em]"
          aria-label="Pricing interval"
        >
          {(["hour", "second"] as const).map((value) => (
            <button
              key={value}
              type="button"
              aria-pressed={period === value}
              onClick={() => setPeriod(value)}
              className={`min-h-10 px-4 transition-colors first:border-r ${
                period === value
                  ? "bg-primary text-primary-foreground"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              PER {value.toUpperCase()}
            </button>
          ))}
        </div>
      </div>

      <div className="divide-y font-mono sm:hidden">
        {resources.map(([name, rate, unit]) => (
          <div key={name} className="p-4">
            <p className="text-[10px]">
              {name}
              <span className="ml-2 text-[8px] text-muted-foreground">
                / {unit}
              </span>
            </p>
            <div className="mt-3 grid grid-cols-2 gap-4 text-right tabular-nums">
              <div>
                <p className="text-[7px] text-muted-foreground">
                  MODAL / {period === "hour" ? "HR" : "SEC"}
                </p>
                <p className="mt-1 text-[10px] text-muted-foreground">
                  {formatRate(rate, period)}
                </p>
              </div>
              <div>
                <p className="text-[7px] text-primary">
                  KUSAMA / {period === "hour" ? "HR" : "SEC"}
                </p>
                <p className="mt-1 text-[10px] text-primary">
                  {formatRate(rate * 1.05, period)}
                </p>
              </div>
            </div>
          </div>
        ))}
        <div className="p-4">
          <p className="text-[10px]">
            Volumes
            <span className="ml-2 text-[8px] text-muted-foreground">
              / GIB / MO
            </span>
          </p>
          <div className="mt-3 grid grid-cols-2 gap-4 text-right tabular-nums">
            <div>
              <p className="text-[7px] text-muted-foreground">MODAL / MO</p>
              <p className="mt-1 text-[10px] text-muted-foreground">$0.09</p>
            </div>
            <div>
              <p className="text-[7px] text-primary">KUSAMA / MO</p>
              <p className="mt-1 text-[10px] text-primary">$0.0945</p>
            </div>
          </div>
        </div>
      </div>

      <div className="hidden overflow-x-auto sm:block">
        <table className="w-full min-w-[680px] border-collapse font-mono text-[10px]">
          <thead>
            <tr className="border-b text-muted-foreground">
              <th className="p-3 text-left font-normal">RESOURCE</th>
              <th className="border-l p-3 text-right font-normal">
                MODAL BASE / {period === "hour" ? "HR" : "SEC"}
              </th>
              <th className="border-l p-3 text-right font-normal text-primary">
                KUSAMA PRO / {period === "hour" ? "HR" : "SEC"}
              </th>
            </tr>
          </thead>
          <tbody>
            {resources.map(([name, rate, unit], index) => (
              <tr
                key={name}
                className={index === 11 ? "border-t border-b" : "border-b"}
              >
                <th className="p-3 text-left font-normal">
                  <span>{name}</span>
                  <span className="ml-2 text-[8px] text-muted-foreground">
                    / {unit}
                  </span>
                </th>
                <td className="border-l p-3 text-right text-muted-foreground tabular-nums">
                  {formatRate(rate, period)}
                </td>
                <td className="border-l p-3 text-right text-primary tabular-nums">
                  {formatRate(rate * 1.05, period)}
                </td>
              </tr>
            ))}
            <tr>
              <th className="p-3 text-left font-normal">
                Volumes
                <span className="ml-2 text-[8px] text-muted-foreground">
                  / GIB / MO
                </span>
              </th>
              <td className="border-l p-3 text-right text-muted-foreground tabular-nums">
                $0.09
              </td>
              <td className="border-l p-3 text-right text-primary tabular-nums">
                $0.0945
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div className="flex flex-col gap-2 border-t p-4 font-mono text-[8px] leading-4 text-muted-foreground sm:flex-row sm:items-center sm:justify-between">
        <span>RATES VERIFIED JUL 22, 2026 · USD · BEFORE TAXES</span>
        <a
          href="https://modal.com/pricing"
          target="_blank"
          rel="noreferrer"
          className="text-primary underline underline-offset-4"
        >
          CHECK CURRENT MODAL PRICING
        </a>
      </div>
    </div>
  )
}
