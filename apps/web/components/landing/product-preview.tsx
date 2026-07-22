import { TextShimmer } from "@/components/motion/text-shimmer"
import { DotmSquare3 } from "@/components/ui/dotm-square-3"
import { MatrixGlyph } from "@/components/ui/matrix-glyph"
import { datasetColumns } from "@/lib/mock-data"

const trace = [
  "Load dataset customer_churn_v3",
  "Validate freshness & quality",
  "Slice by segment & cohorts",
  "Identify top drivers (SHAP)",
  "Correlate product usage change",
]

const drivers = [
  ["monthly_charges", "92%"],
  ["tenure_months", "68%"],
  ["contract_type", "54%"],
  ["support_tickets", "41%"],
]

export function ProductPreview() {
  return (
    <div className="product-preview overflow-hidden border bg-background">
      <div className="grid min-h-10 grid-cols-[1fr_auto] items-center border-b px-3 font-mono text-[9px] tracking-[0.08em] text-muted-foreground sm:grid-cols-[180px_1fr_auto]">
        <span className="hidden border-r py-3 sm:block">KUSAMA STUDIO</span>
        <span className="hidden px-4 sm:block">
          ENV: production&nbsp;&nbsp; REGION: us-east-1
        </span>
        <span className="flex items-center gap-2 py-3 text-success">
          <span className="size-1.5 bg-success" /> SYSTEM ONLINE
        </span>
      </div>

      <div className="grid min-h-[500px] lg:grid-cols-[190px_1fr_300px]">
        <aside className="hidden border-r p-3 lg:block">
          <div className="mb-5 flex items-center gap-2 font-mono text-[9px] tracking-[0.1em] text-muted-foreground">
            <MatrixGlyph name="database" size={16} dotSize={1} /> WORKSPACE
          </div>
          {[
            "datasets",
            "customer_churn_v3",
            "models",
            "churn_propensity_v1",
            "agents",
            "churn_driver_analysis",
            "deployments",
          ].map((item, index) => (
            <div
              key={item}
              className={`border-l px-3 py-2 font-mono text-[9px] ${
                index === 5
                  ? "border-primary bg-primary/8 text-primary"
                  : "border-transparent text-muted-foreground"
              }`}
            >
              {item}
            </div>
          ))}
          <div className="mt-8 border-t pt-4 font-mono text-[8px] text-muted-foreground">
            {[
              ["CPU", "21%"],
              ["MEM", "37%"],
              ["IO", "16%"],
            ].map(([label, value]) => (
              <div key={label} className="mt-3 flex justify-between">
                <span>{label}</span>
                <span>{value} ········</span>
              </div>
            ))}
          </div>
        </aside>

        <div className="grid min-w-0 grid-rows-[auto_1fr_auto]">
          <div className="flex items-start justify-between border-b p-4">
            <div>
              <p className="font-mono text-[9px] tracking-[0.08em] text-muted-foreground">
                DATASET / MANAGED / 38 COLUMNS
              </p>
              <p className="mt-1 text-base font-medium tracking-tight">
                customer_churn_v3
              </p>
            </div>
            <div className="flex items-center gap-2 font-mono text-[9px] text-primary">
              <MatrixGlyph name="agent" size={16} dotSize={1} animated />{" "}
              ANALYZE
            </div>
          </div>
          <div className="overflow-hidden">
            <div className="grid grid-cols-[1.2fr_.7fr_.6fr] border-b bg-muted/30 px-3 py-2 font-mono text-[9px] text-muted-foreground">
              <span>COLUMN</span>
              <span>TYPE</span>
              <span>NULL</span>
            </div>
            {datasetColumns.slice(0, 8).map((column) => (
              <div
                key={column.name}
                className="grid grid-cols-[1.2fr_.7fr_.6fr] border-b px-3 py-2 font-mono text-[9px]"
              >
                <span>{column.name}</span>
                <span className="text-cyan">{column.type}</span>
                <span className="text-muted-foreground">{column.nulls}</span>
              </div>
            ))}
          </div>
          <div className="border-t bg-surface-1 p-3">
            <div className="flex items-center justify-between font-mono text-[9px]">
              <span className="flex items-center gap-2 text-primary">
                <DotmSquare3
                  size={18}
                  dotSize={2}
                  dotShape="square"
                  color="var(--primary)"
                  ariaLabel="Analysis running"
                />
                <TextShimmer>AGENT EXECUTION TRACE</TextShimmer>
              </span>
              <span className="text-muted-foreground">04 / 07</span>
            </div>
            <div className="mt-3 grid gap-1.5 font-mono text-[8px]">
              {trace.map((step, index) => (
                <span
                  key={step}
                  className={
                    index === 3 ? "text-primary" : "text-muted-foreground"
                  }
                >
                  {index < 3 ? "✓" : index === 3 ? "→" : "○"} STEP 0{index + 1}{" "}
                  {step}
                </span>
              ))}
            </div>
          </div>
        </div>

        <aside className="hidden border-l lg:grid lg:grid-rows-[1fr_auto]">
          <div className="p-4">
            <div className="flex items-center gap-2 font-mono text-[9px] tracking-[0.08em] text-muted-foreground">
              <MatrixGlyph name="branch" size={16} dotSize={1} /> PROVENANCE
            </div>
            <div className="mt-5 border-l border-dashed pl-4 font-mono text-[8px] text-muted-foreground">
              {[
                "Data registered",
                "Profile computed",
                "Analysis executed",
                "Model trained",
              ].map((item, index) => (
                <div key={item} className="relative mb-6">
                  <span
                    className={`absolute top-1 -left-[21px] size-2 border ${
                      index === 2
                        ? "border-primary bg-primary"
                        : "bg-background"
                    }`}
                  />
                  <span className={index === 2 ? "text-primary" : ""}>
                    {item}
                  </span>
                  <span className="mt-1 block text-[7px]">
                    10:{41 + index}:2{index}
                  </span>
                </div>
              ))}
            </div>
          </div>
          <div className="border-t p-4">
            <p className="font-mono text-[9px] text-muted-foreground">
              MODEL RESULT / SHAP IMPACT
            </p>
            <div className="mt-4 space-y-2">
              {drivers.map(([name, width]) => (
                <div
                  key={name}
                  className="grid grid-cols-[1fr_1.2fr] items-center gap-3 font-mono text-[8px]"
                >
                  <span className="text-muted-foreground">{name}</span>
                  <span className="h-1 bg-muted">
                    <span
                      className="block h-full bg-primary"
                      style={{ width }}
                    />
                  </span>
                </div>
              ))}
            </div>
            <div className="mt-5 flex gap-4 font-mono text-[8px] text-muted-foreground">
              <span>AUC 0.842</span>
              <span>PR-AUC 0.664</span>
            </div>
          </div>
        </aside>
      </div>

      <div className="grid border-t bg-surface-1 p-3 font-mono text-[8px] sm:grid-cols-3">
        {["Profile complete", "Run trace linked", "Version immutable"].map(
          (item) => (
            <span
              key={item}
              className="flex items-center gap-1.5 py-1 text-muted-foreground"
            >
              <MatrixGlyph
                name="check"
                size={12}
                dotSize={1}
                className="text-success"
              />{" "}
              {item}
            </span>
          )
        )}
      </div>
    </div>
  )
}
