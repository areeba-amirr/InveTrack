import { ArrowDown, ArrowUp, ArrowUpDown, ChevronLeft, ChevronRight } from 'lucide-react'
import type { ReactNode } from 'react'

import { EmptyState, ErrorState } from '@/components/data/states'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { cn } from '@/lib/utils'

export interface Column<T> {
  key: string
  header: string
  cell: (row: T) => ReactNode
  className?: string
  /** Hide on narrow screens to keep tables usable on tablets/phones. */
  hideBelow?: 'sm' | 'md' | 'lg'
  /** Server-side sort key; makes the header clickable when the table has `onSort`. */
  sortKey?: string
}

const HIDE: Record<NonNullable<Column<unknown>['hideBelow']>, string> = {
  sm: 'hidden sm:table-cell',
  md: 'hidden md:table-cell',
  lg: 'hidden lg:table-cell',
}

interface DataTableProps<T> {
  columns: Column<T>[]
  rows: T[] | undefined
  rowKey: (row: T) => string
  isLoading: boolean
  error: unknown
  onRetry?: () => void
  empty: { title: string; description?: string; action?: ReactNode }
  onRowClick?: (row: T) => void
  actions?: (row: T) => ReactNode
  /** Current sort, e.g. "-order_date". */
  sort?: string
  onSort?: (sort: string) => void
}

function SortHeader({ label, sortKey, sort, onSort }: { label: string; sortKey: string; sort?: string; onSort: (s: string) => void }) {
  const active = sort?.replace(/^-/, '') === sortKey
  const desc = active && sort?.startsWith('-')
  const Icon = !active ? ArrowUpDown : desc ? ArrowDown : ArrowUp
  return (
    <button
      type="button"
      className="inline-flex items-center gap-1 uppercase hover:text-foreground"
      onClick={() => onSort(active && !desc ? `-${sortKey}` : sortKey)}
      aria-label={`Sort by ${label}`}
    >
      {label}
      <Icon className={cn('size-3.5', !active && 'opacity-40')} />
    </button>
  )
}

export function DataTable<T>({ columns, rows, rowKey, isLoading, error, onRetry, empty, onRowClick, actions, sort, onSort }: DataTableProps<T>) {
  if (error) return <ErrorState error={error} onRetry={onRetry} />
  if (!isLoading && rows && rows.length === 0) return <EmptyState {...empty} />

  return (
    <Table>
      <TableHeader>
        <TableRow className="hover:bg-transparent">
          {columns.map((c) => (
            <TableHead key={c.key} className={cn('text-xs font-semibold uppercase tracking-wide text-muted-foreground', c.hideBelow && HIDE[c.hideBelow], c.className)}>
              {c.sortKey && onSort ? <SortHeader label={c.header} sortKey={c.sortKey} sort={sort} onSort={onSort} /> : c.header}
            </TableHead>
          ))}
          {actions ? <TableHead className="w-0 text-right"><span className="sr-only">Actions</span></TableHead> : null}
        </TableRow>
      </TableHeader>
      <TableBody>
        {isLoading || !rows
          ? Array.from({ length: 5 }, (_, i) => (
              <TableRow key={i}>
                {columns.map((c) => (
                  <TableCell key={c.key} className={cn(c.hideBelow && HIDE[c.hideBelow])}>
                    <Skeleton className="h-4 w-full max-w-40" />
                  </TableCell>
                ))}
                {actions ? <TableCell /> : null}
              </TableRow>
            ))
          : rows.map((row) => (
              <TableRow
                key={rowKey(row)}
                className={cn(onRowClick && 'cursor-pointer')}
                onClick={onRowClick ? () => onRowClick(row) : undefined}
              >
                {columns.map((c) => (
                  <TableCell key={c.key} className={cn('py-2.5', c.hideBelow && HIDE[c.hideBelow], c.className)}>
                    {c.cell(row)}
                  </TableCell>
                ))}
                {actions ? (
                  <TableCell className="py-1.5 text-right" onClick={(e) => e.stopPropagation()}>
                    {actions(row)}
                  </TableCell>
                ) : null}
              </TableRow>
            ))}
      </TableBody>
    </Table>
  )
}

export function Pagination({
  page,
  pageSize,
  total,
  onPage,
}: {
  page: number
  pageSize: number
  total: number
  onPage: (page: number) => void
}) {
  const pages = Math.max(1, Math.ceil(total / pageSize))
  const from = total === 0 ? 0 : (page - 1) * pageSize + 1
  const to = Math.min(page * pageSize, total)
  return (
    <div className="flex items-center justify-between gap-2 border-t px-4 py-2.5 text-sm text-muted-foreground">
      <span className="tabular">
        {from}–{to} of {total}
      </span>
      <div className="flex items-center gap-1">
        <Button variant="ghost" size="icon" disabled={page <= 1} onClick={() => onPage(page - 1)} aria-label="Previous page">
          <ChevronLeft />
        </Button>
        <span className="tabular px-1">
          {page} / {pages}
        </span>
        <Button variant="ghost" size="icon" disabled={page >= pages} onClick={() => onPage(page + 1)} aria-label="Next page">
          <ChevronRight />
        </Button>
      </div>
    </div>
  )
}
