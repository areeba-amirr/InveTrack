import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, Download, FileSpreadsheet, FileText, Loader2 } from 'lucide-react'
import { useState } from 'react'
import { Link, useParams } from 'react-router'
import { toast } from 'sonner'

import { Pagination } from '@/components/data/DataTable'
import { SearchInput } from '@/components/data/ListToolbar'
import { AccessDenied, EmptyState, ErrorState } from '@/components/data/states'
import { InsightFilterBar, Refreshed } from '@/components/insight/common'
import { PageHeader } from '@/components/PageHeader'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableFooter, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api/client'
import type { ReportColumn, ReportInfo, ReportResult } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { businessToday, formatBusinessDate, formatDateTime } from '@/lib/format'
import { errorMessage } from '@/lib/forms'
import { dateRangeError, toQuery, useInsightFilters } from '@/lib/insight'
import { formatKg } from '@/lib/qty'
import { cn } from '@/lib/utils'

export function ReportsPage() {
  const { can } = useAuth()
  const q = useQuery({ queryKey: ['/reports'], queryFn: ({ signal }) => api.get<ReportInfo[]>('/reports', undefined, signal), enabled: can('reports.read') })
  if (!can('reports.read')) return (<><PageHeader title="Reports" /><AccessDenied /></>)
  return (
    <>
      <PageHeader title="Reports" description="Operational reports from live data. Each can be filtered, sorted and exported to CSV or PDF with exactly the rows shown." />
      {q.error ? <ErrorState error={q.error} /> : !q.data ? <Skeleton className="h-64 w-full" /> : (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {q.data.map((r) => (
            <Link key={r.key} to={`/reports/${r.key}`}>
              <Card className="h-full gap-1 py-4 transition-colors hover:bg-muted/40">
                <CardHeader className="px-4"><CardTitle className="flex items-center gap-2 text-sm"><FileText className="size-4 text-muted-foreground" />{r.title}</CardTitle><CardDescription className="text-xs">{r.description}</CardDescription></CardHeader>
                <CardContent className="px-4 text-xs text-muted-foreground">{r.date_basis ? `Dates: ${r.date_basis.toLowerCase()}` : 'Snapshot (no date filter)'}</CardContent>
              </Card>
            </Link>
          ))}
        </div>
      )}
    </>
  )
}

function Cell({ v, c }: { v: unknown; c: ReportColumn }) {
  if (v === null || v === undefined || v === '') return <span className="text-muted-foreground">—</span>
  if (typeof v === 'boolean') return <>{v ? 'Yes' : 'No'}</>
  if (c.kind === 'kg') return <span className="tabular">{formatKg(String(v), false)}</span>
  if (c.kind === 'int') return <span className="tabular">{Number(v).toLocaleString('en-US')}</span>
  if (c.kind === 'date') return <span className="tabular">{formatBusinessDate(String(v))}</span>
  if (c.kind === 'datetime') return <span className="tabular">{formatDateTime(String(v))}</span>
  return <>{String(v).replaceAll('_', ' ')}</>
}

const numeric = (c: ReportColumn) => c.kind === 'int' || c.kind === 'kg' || c.kind === 'money'

export function ReportViewPage() {
  const { key } = useParams()
  const { can } = useAuth()
  const { f, set } = useInsightFilters()
  const [search, setSearch] = useState('')
  const [sort, setSort] = useState<string | undefined>(undefined)
  const [page, setPage] = useState(1)
  const [exporting, setExporting] = useState<string | null>(null)
  const info = useQuery({ queryKey: ['/reports'], queryFn: ({ signal }) => api.get<ReportInfo[]>('/reports', undefined, signal), enabled: can('reports.read') })
  const meta = info.data?.find((r) => r.key === key)
  const query = { ...toQuery(f), batch_status: undefined, q: search || undefined, sort }
  const ok = can('reports.read') && !dateRangeError(f)
  const res = useQuery({ queryKey: ['/reports', key, query, page], queryFn: ({ signal }) => api.get<ReportResult>(`/reports/${key}`, { ...query, page, page_size: 50 }, signal), enabled: ok })
  if (!can('reports.read')) return (<><PageHeader title="Report" /><AccessDenied /></>)
  const show = ['warehouse', ...(meta?.filters.includes('product') ? ['product'] : []), ...(meta?.filters.includes('grade') ? ['grade'] : []), ...(meta?.filters.includes('date') ? ['date'] : [])]
  const r = res.data
  const onSort = (c: ReportColumn) => {
    if (!c.sortable) return
    setSort((s) => (s === c.key ? `-${c.key}` : c.key))
    setPage(1)
  }
  const download = async (format: 'csv' | 'pdf') => {
    setExporting(format)
    try {
      const blob = await api.blob(`/reports/${key}/export`, { ...query, format })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `invtrack-${key}-${businessToday()}.${format}`
      a.click()
      URL.revokeObjectURL(url)
    } catch (err) {
      toast.error(errorMessage(err))
    } finally {
      setExporting(null)
    }
  }
  return (
    <>
      <PageHeader title={meta?.title ?? 'Report'} description={meta?.description}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="outline" asChild><Link to="/reports"><ArrowLeft /> Reports</Link></Button>
            {can('reports.export') ? (
              <>
                <Button variant="outline" disabled={!!exporting || !r} onClick={() => void download('csv')}>{exporting === 'csv' ? <Loader2 className="animate-spin" /> : <FileSpreadsheet />} CSV</Button>
                <Button variant="outline" disabled={!!exporting || !r} onClick={() => void download('pdf')}>{exporting === 'pdf' ? <Loader2 className="animate-spin" /> : <Download />} PDF</Button>
              </>
            ) : null}
          </div>
        } />
      <Card className="mb-3 py-3">
        <CardContent className="flex flex-col gap-2 px-3 lg:flex-row lg:flex-wrap lg:items-center">
          <SearchInput value={search} onChange={(x) => { setSearch(x); setPage(1) }} placeholder="Search" />
          <InsightFilterBar f={f} set={(p) => { set(p); setPage(1) }} show={show} />
        </CardContent>
      </Card>
      {meta?.date_basis ? <p className="mb-2 text-xs text-muted-foreground">Date filter applies to: {meta.date_basis.toLowerCase()} (Asia/Karachi business days).</p> : null}
      {res.error ? <ErrorState error={res.error} onRetry={() => void res.refetch()} /> : !r ? <Skeleton className="h-96 w-full" /> : (
        <Card className="gap-0 overflow-hidden py-0">
          <div className="flex items-center justify-between border-b px-4 py-2 text-xs text-muted-foreground"><span>{r.total} row(s)</span><Refreshed at={r.generated_at} /></div>
          {r.rows.length === 0 ? <EmptyState title="No rows match these filters" /> : (
            <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow className="hover:bg-transparent">
                    {r.columns.map((c) => (
                      <TableHead key={c.key} className={cn(numeric(c) && 'text-right', c.sortable && 'cursor-pointer select-none hover:text-foreground')} onClick={() => onSort(c)} aria-sort={sort === c.key ? 'ascending' : sort === `-${c.key}` ? 'descending' : undefined}>
                        {c.label}{sort === c.key ? ' ▲' : sort === `-${c.key}` ? ' ▼' : ''}
                      </TableHead>
                    ))}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {r.rows.map((row, i) => <TableRow key={i}>{r.columns.map((c) => <TableCell key={c.key} className={cn('text-xs', numeric(c) && 'text-right')}><Cell v={row[c.key]} c={c} /></TableCell>)}</TableRow>)}
                </TableBody>
                {Object.keys(r.totals).length ? (
                  <TableFooter>
                    <TableRow>{r.columns.map((c, i) => <TableCell key={c.key} className={cn('text-xs font-semibold', numeric(c) && 'text-right')}>{c.key in r.totals ? <Cell v={r.totals[c.key]} c={c} /> : i === 0 ? 'Total (all pages)' : ''}</TableCell>)}</TableRow>
                  </TableFooter>
                ) : null}
              </Table>
            </div>
          )}
          {r.total > 0 ? <Pagination page={page} pageSize={50} total={r.total} onPage={setPage} /> : null}
        </Card>
      )}
    </>
  )
}
