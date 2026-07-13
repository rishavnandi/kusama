import {
  RiCheckboxCircleFill,
  RiDatabase2Line,
  RiSparkling2Line,
} from "@remixicon/react"

import { datasetColumns } from "@/lib/mock-data"

export function ProductPreview() {
  return (
    <div className="product-preview overflow-hidden border bg-background shadow-2xl shadow-primary/5">
      <div className="flex h-10 items-center justify-between border-b px-3 font-mono text-[10px] text-muted-foreground">
        <div className="flex items-center gap-2">
          <span className="size-1.5 bg-success" />
          SYSTEM ONLINE
        </div>
        <span>workspace / churn-analysis</span>
      </div>
      <div className="grid min-h-[420px] grid-cols-[46px_1fr] md:grid-cols-[180px_1fr]">
        <aside className="border-r p-2">
          <div className="mb-5 hidden items-center gap-2 px-2 font-mono text-[10px] text-muted-foreground md:flex">
            <RiDatabase2Line /> DATASETS
          </div>
          <div className="flex items-center gap-2 border-l border-primary bg-primary/8 p-2 font-mono text-[10px] text-primary">
            <span className="size-1 bg-primary" />
            <span className="hidden md:inline">customer_churn_v3</span>
          </div>
        </aside>
        <div className="grid min-w-0 grid-rows-[auto_1fr_auto]">
          <div className="flex items-start justify-between border-b p-4">
            <div>
              <p className="font-mono text-[9px] text-muted-foreground">
                DATASET / MANAGED
              </p>
              <p className="mt-1 text-base font-medium tracking-tight">
                customer_churn_v3
              </p>
            </div>
            <div className="flex items-center gap-1 font-mono text-[9px] text-primary">
              <RiSparkling2Line /> ANALYZE
            </div>
          </div>
          <div className="grid min-h-0 lg:grid-cols-[1fr_190px]">
            <div className="overflow-hidden border-r">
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
            <div className="hidden p-3 lg:block">
              <p className="font-mono text-[9px] text-muted-foreground">
                DATA HEALTH
              </p>
              <p className="mt-3 font-mono text-2xl">91.3%</p>
              <div className="mt-2 h-1 bg-muted">
                <div className="h-full w-[91%] bg-amber" />
              </div>
              <div className="mt-6 flex flex-col gap-2 font-mono text-[9px] text-muted-foreground">
                <span className="flex justify-between">
                  <span>validity</span>
                  <span className="text-cyan">99.7%</span>
                </span>
                <span className="flex justify-between">
                  <span>duplicates</span>
                  <span>0.02%</span>
                </span>
                <span className="flex justify-between">
                  <span>freshness</span>
                  <span className="text-success">2h ago</span>
                </span>
              </div>
            </div>
          </div>
          <div className="grid border-t bg-surface-1 p-3 font-mono text-[9px] md:grid-cols-3">
            {["Profile complete", "Schema inferred", "Version immutable"].map(
              (item) => (
                <span
                  key={item}
                  className="flex items-center gap-1.5 py-1 text-muted-foreground"
                >
                  <RiCheckboxCircleFill className="text-success" />
                  {item}
                </span>
              )
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
