const resources = [
  ["Nvidia B300", 0.0020706, "GPU"],
  ["Nvidia B200", 0.0018228, "GPU"],
  ["Nvidia H200", 0.00132405, "GPU"],
  ["Nvidia H100", 0.00115185, "GPU"],
  ["Nvidia RTX PRO 6000", 0.0008841, "GPU"],
  ["Nvidia A100, 80 GB", 0.0007287, "GPU"],
  ["Nvidia A100, 40 GB", 0.00061215, "GPU"],
  ["Nvidia L40S", 0.0005691, "GPU"],
  ["Nvidia A10", 0.0003213, "GPU"],
  ["Nvidia L4", 0.0002331, "GPU"],
  ["Nvidia T4", 0.0001722, "GPU"],
  ["CPU · physical core", 0.000013755, "CORE"],
  ["Memory", 0.000002331, "GIB"],
] as const

const formatter = new Intl.NumberFormat("en-US", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 9,
})

function formatRate(rate: number) {
  return `$${formatter.format(rate)}`
}

export function ComputePricingTable() {
  return (
    <div className="border">
      <div className="border-b p-5 sm:p-6">
        <p className="font-mono text-[9px] tracking-[0.12em] text-primary">
          KUSAMA COMPUTE RATES
        </p>
        <h2 className="mt-3 text-3xl font-medium tracking-tight">
          See exactly what compute costs.
        </h2>
        <p className="mt-2 max-w-2xl text-sm leading-6 text-muted-foreground">
          Usage is metered by the second. Hourly rates are shown alongside it
          for easier estimates.
        </p>
      </div>

      <div className="divide-y font-mono sm:hidden">
        {resources.map(([name, secondRate, unit]) => (
          <div key={name} className="p-4">
            <p className="text-[10px]">
              {name}
              <span className="ml-2 text-[8px] text-muted-foreground">
                / {unit}
              </span>
            </p>
            <div className="mt-3 grid grid-cols-2 gap-4 text-right tabular-nums">
              <div>
                <p className="text-[7px] text-muted-foreground">PER HOUR</p>
                <p className="mt-1 text-[10px] text-muted-foreground">
                  {formatRate(secondRate * 3_600)}
                </p>
              </div>
              <div>
                <p className="text-[7px] text-primary">PER SECOND</p>
                <p className="mt-1 text-[10px] text-primary">
                  {formatRate(secondRate)}
                </p>
              </div>
            </div>
          </div>
        ))}
      </div>

      <table className="hidden w-full border-collapse font-mono text-[10px] sm:table">
        <thead>
          <tr className="border-b text-muted-foreground">
            <th className="p-3 text-left font-normal">RESOURCE</th>
            <th className="border-l p-3 text-right font-normal">PER HOUR</th>
            <th className="border-l p-3 text-right font-normal text-primary">
              PER SECOND
            </th>
          </tr>
        </thead>
        <tbody>
          {resources.map(([name, secondRate, unit], index) => (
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
                {formatRate(secondRate * 3_600)}
              </td>
              <td className="border-l p-3 text-right text-primary tabular-nums">
                {formatRate(secondRate)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      <p className="border-t p-4 font-mono text-[8px] leading-4 text-muted-foreground">
        RATES VERIFIED JUL 22, 2026 · USD · BEFORE TAXES
      </p>
    </div>
  )
}
