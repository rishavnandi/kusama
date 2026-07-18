"use client"

import { useEffect, useMemo, useRef, useState } from "react"
import {
  ColumnDef,
  ColumnFiltersState,
  ColumnSizingState,
  VisibilityState,
  flexRender,
  getCoreRowModel,
  PaginationState,
  SortingState,
  useReactTable,
} from "@tanstack/react-table"
import { useVirtualizer } from "@tanstack/react-virtual"

import { Button } from "@/components/ui/button"
import { authenticatedFetch } from "@/lib/api-client"
import { apiUrl, DatasetColumn } from "@/lib/datasets"

type DatasetRows = {
  total_rows: number
  offset: number
  limit: number
  rows: Record<string, unknown>[]
}

function formatValue(value: unknown) {
  if (value === null) return "NULL"
  if (typeof value === "object") return JSON.stringify(value)
  return String(value)
}

export function DatasetPreviewTable({
  versionId,
  schema,
}: {
  versionId: string
  schema: DatasetColumn[]
}) {
  const [data, setData] = useState<DatasetRows>({
    total_rows: 0,
    offset: 0,
    limit: 100,
    rows: [],
  })
  const [pagination, setPagination] = useState<PaginationState>({
    pageIndex: 0,
    pageSize: 100,
  })
  const [sorting, setSorting] = useState<SortingState>([])
  const [columnFilters, setColumnFilters] = useState<ColumnFiltersState>([])
  const [debouncedFilterColumn, setDebouncedFilterColumn] = useState("")
  const [debouncedFilterValue, setDebouncedFilterValue] = useState("")
  const [columnVisibility, setColumnVisibility] = useState<VisibilityState>({})
  const [columnSizing, setColumnSizing] = useState<ColumnSizingState>({})
  const [columnSearch, setColumnSearch] = useState("")
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState("")
  const scrollRef = useRef<HTMLDivElement>(null)

  const columns = useMemo<ColumnDef<Record<string, unknown>>[]>(
    () =>
      schema.map((column) => ({
        id: column.name,
        accessorKey: column.name,
        size: 180,
        minSize: 100,
        maxSize: 520,
        header: () => (
          <span className="block leading-4">
            <span className="block truncate text-[10px] text-foreground">
              {column.name}
            </span>
            <span className="block text-[8px] text-muted-foreground">
              {column.data_type} · {column.null_percentage}% NULL
            </span>
          </span>
        ),
        cell: ({ getValue }) => (
          <span className="block truncate">{formatValue(getValue())}</span>
        ),
      })),
    [schema]
  )

  // TanStack Table owns mutable table state; React Compiler intentionally skips it.
  // eslint-disable-next-line react-hooks/incompatible-library
  const table = useReactTable({
    data: data.rows,
    columns,
    rowCount: data.total_rows,
    manualPagination: true,
    manualSorting: true,
    enableMultiSort: false,
    manualFiltering: true,
    columnResizeMode: "onChange",
    state: {
      pagination,
      sorting,
      columnFilters,
      columnVisibility,
      columnSizing,
    },
    onPaginationChange: setPagination,
    onSortingChange: setSorting,
    onColumnFiltersChange: (updater) => {
      setColumnFilters(updater)
      setPagination((current) => ({ ...current, pageIndex: 0 }))
    },
    onColumnVisibilityChange: setColumnVisibility,
    onColumnSizingChange: setColumnSizing,
    getCoreRowModel: getCoreRowModel(),
  })

  useEffect(() => {
    const filter = columnFilters[0]
    const timer = window.setTimeout(() => {
      setDebouncedFilterColumn(filter?.id ?? "")
      setDebouncedFilterValue(String(filter?.value ?? "").trim())
    }, 300)
    return () => window.clearTimeout(timer)
  }, [columnFilters])

  useEffect(() => {
    const controller = new AbortController()
    const params = new URLSearchParams({
      offset: String(pagination.pageIndex * pagination.pageSize),
      limit: String(pagination.pageSize),
    })
    const sort = sorting[0]
    if (sort) {
      params.set("sort_by", sort.id)
      params.set("sort_order", sort.desc ? "desc" : "asc")
    }
    if (debouncedFilterColumn && debouncedFilterValue) {
      params.set("filter_column", debouncedFilterColumn)
      params.set("filter_value", debouncedFilterValue)
    }

    setLoading(true)
    setError("")
    void authenticatedFetch(`${apiUrl}/datasets/${versionId}/rows?${params}`, {
      signal: controller.signal,
    })
      .then(async (response) => {
        const body = await response.json()
        if (!response.ok)
          throw new Error(body.detail ?? "Could not load dataset rows")
        setData(body as DatasetRows)
      })
      .catch((reason) => {
        if (reason instanceof DOMException && reason.name === "AbortError")
          return
        setError(
          reason instanceof Error
            ? reason.message
            : "Could not load dataset rows"
        )
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => controller.abort()
  }, [
    debouncedFilterColumn,
    debouncedFilterValue,
    pagination,
    sorting,
    versionId,
  ])

  const rows = table.getRowModel().rows
  const virtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => 34,
    overscan: 8,
  })
  const visibleSchema = schema.filter((column) =>
    column.name.toLowerCase().includes(columnSearch.toLowerCase())
  )

  return (
    <section className="bg-background">
      <div className="flex flex-wrap items-center gap-2 border-b p-2">
        <input
          aria-label="Search columns"
          value={columnSearch}
          onChange={(event) => setColumnSearch(event.target.value)}
          placeholder="Search columns"
          className="h-8 w-40 border bg-background px-2 font-mono text-[10px] outline-none focus:border-primary"
        />
        <select
          aria-label="Filter column"
          value={columnFilters[0]?.id ?? ""}
          onChange={(event) => {
            setPagination((current) => ({ ...current, pageIndex: 0 }))
            setColumnFilters(
              event.target.value
                ? [
                    {
                      id: event.target.value,
                      value: columnFilters[0]?.value ?? "",
                    },
                  ]
                : []
            )
          }}
          className="h-8 border bg-background px-2 font-mono text-[10px]"
        >
          <option value="">Filter column</option>
          {schema.map((column) => (
            <option key={column.name} value={column.name}>
              {column.name}
            </option>
          ))}
        </select>
        <input
          aria-label="Filter value"
          value={String(columnFilters[0]?.value ?? "")}
          onChange={(event) => {
            const column = columnFilters[0]?.id
            if (column) {
              setPagination((current) => ({ ...current, pageIndex: 0 }))
              setColumnFilters([{ id: column, value: event.target.value }])
            }
          }}
          placeholder="Contains…"
          disabled={!columnFilters[0]}
          className="h-8 w-40 border bg-background px-2 font-mono text-[10px] outline-none focus:border-primary disabled:opacity-40"
        />
        <details className="relative">
          <summary className="cursor-pointer border px-3 py-2 font-mono text-[9px]">
            COLUMNS
          </summary>
          <div className="absolute z-20 mt-1 max-h-64 w-64 overflow-auto border bg-background p-2 shadow-xl">
            {visibleSchema.map((column) => (
              <label
                key={column.name}
                className="flex items-center gap-2 px-2 py-1 font-mono text-[10px]"
              >
                <input
                  type="checkbox"
                  checked={table.getColumn(column.name)?.getIsVisible() ?? true}
                  onChange={(event) =>
                    table
                      .getColumn(column.name)
                      ?.toggleVisibility(event.target.checked)
                  }
                />
                <span className="truncate">{column.name}</span>
              </label>
            ))}
          </div>
        </details>
        <span className="ml-auto font-mono text-[9px] text-muted-foreground">
          {loading ? "LOADING" : `${data.total_rows.toLocaleString()} ROWS`}
        </span>
      </div>

      {error ? (
        <p role="alert" className="p-4 text-xs text-destructive">
          {error}
        </p>
      ) : (
        <div ref={scrollRef} className="h-[52svh] overflow-auto">
          <table className="grid min-w-max text-left font-mono text-[10px]">
            <thead className="sticky top-0 z-10 grid border-b bg-background">
              {table.getHeaderGroups().map((headerGroup) => (
                <tr key={headerGroup.id} className="flex">
                  {headerGroup.headers.map((header) => (
                    <th
                      key={header.id}
                      style={{ width: header.getSize() }}
                      aria-sort={
                        header.column.getIsSorted() === "asc"
                          ? "ascending"
                          : header.column.getIsSorted() === "desc"
                            ? "descending"
                            : "none"
                      }
                      className="relative flex h-12 items-center border-r px-2 font-normal"
                    >
                      <button
                        className="w-full text-left"
                        onClick={header.column.getToggleSortingHandler()}
                      >
                        {flexRender(
                          header.column.columnDef.header,
                          header.getContext()
                        )}
                        {header.column.getIsSorted() === "asc"
                          ? " ↑"
                          : header.column.getIsSorted() === "desc"
                            ? " ↓"
                            : ""}
                      </button>
                      <button
                        aria-label={`Resize ${header.column.id}`}
                        onDoubleClick={() => header.column.resetSize()}
                        onMouseDown={header.getResizeHandler()}
                        onTouchStart={header.getResizeHandler()}
                        onKeyDown={(event) => {
                          if (event.key === "ArrowLeft") {
                            setColumnSizing((current) => ({
                              ...current,
                              [header.column.id]: Math.max(
                                header.column.columnDef.minSize ?? 20,
                                header.getSize() - 20
                              ),
                            }))
                          } else if (event.key === "ArrowRight") {
                            setColumnSizing((current) => ({
                              ...current,
                              [header.column.id]: Math.min(
                                header.column.columnDef.maxSize ?? 1000,
                                header.getSize() + 20
                              ),
                            }))
                          } else {
                            return
                          }
                          event.preventDefault()
                        }}
                        className="absolute right-0 h-full w-1 cursor-col-resize bg-border hover:bg-primary"
                      />
                    </th>
                  ))}
                </tr>
              ))}
            </thead>
            <tbody
              className="relative grid"
              style={{ height: `${virtualizer.getTotalSize()}px` }}
            >
              {virtualizer.getVirtualItems().map((virtualRow) => {
                const row = rows[virtualRow.index]
                return (
                  <tr
                    key={row.id}
                    data-index={virtualRow.index}
                    ref={virtualizer.measureElement}
                    className="absolute flex border-b hover:bg-muted/30"
                    style={{ transform: `translateY(${virtualRow.start}px)` }}
                  >
                    {row.getVisibleCells().map((cell) => (
                      <td
                        key={cell.id}
                        style={{ width: cell.column.getSize() }}
                        className="h-[34px] border-r px-2 py-2"
                      >
                        {flexRender(
                          cell.column.columnDef.cell,
                          cell.getContext()
                        )}
                      </td>
                    ))}
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      <div className="flex items-center justify-between border-t p-2">
        <span className="font-mono text-[9px] text-muted-foreground">
          PAGE {pagination.pageIndex + 1} OF {Math.max(1, table.getPageCount())}
        </span>
        <div className="flex gap-2">
          <Button
            size="xs"
            variant="outline"
            disabled={!table.getCanPreviousPage() || loading}
            onClick={() => table.previousPage()}
          >
            Previous
          </Button>
          <Button
            size="xs"
            variant="outline"
            disabled={!table.getCanNextPage() || loading}
            onClick={() => table.nextPage()}
          >
            Next
          </Button>
        </div>
      </div>
    </section>
  )
}
