import { useQuery } from '@tanstack/react-query'
import { ClipboardCheck, ClipboardList, FilePen, ShieldAlert, Sprout } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router'

import { type Column, DataTable, Pagination } from '@/components/data/DataTable'
import { ListToolbar, SearchInput } from '@/components/data/ListToolbar'
import { AccessDenied, ErrorState } from '@/components/data/states'
import { InspectionStatusBadge, Qty } from '@/components/inventory/common'
import { PageHeader } from '@/components/PageHeader'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { api } from '@/lib/api/client'
import { useList } from '@/lib/api/hooks'
import type { InspectionListItem, PendingLine, QualitySummary } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatDateTime } from '@/lib/format'
import { formatKg } from '@/lib/qty'

const ALL = '__all__'

function PendingTable({ limit, q }: { limit?: number; q?: string }) {
  const navigate = useNavigate()
  const { can } = useAuth()
  const [page, setPage] = useState(1)
  const pageSize = limit ?? 25
  const list = useList<PendingLine>('/quality/pending', { q, page, page_size: pageSize })
  const columns: Column<PendingLine>[] = [
    { key: 'grn', header: 'GRN · line', cell: (r) => <span className="font-mono text-[13px]">{r.grn.grn_number} · {r.grn.line_no}</span> },
    { key: 'product', header: 'Product', cell: (r) => <div><div className="font-medium">{r.product.name}</div><div className="text-xs text-muted-foreground">{r.supplier.name}</div></div> },
    { key: 'wh', header: 'Warehouse', cell: (r) => r.warehouse.code, hideBelow: 'lg' },
    { key: 'received', header: 'Received', cell: (r) => <Qty crates={r.qty.received_crates} kg={r.qty.received_kg} />, hideBelow: 'md' },
    { key: 'classified', header: 'Classified', cell: (r) => <Qty crates={r.qty.classified_crates} kg={r.qty.classified_kg} />, hideBelow: 'md' },
    { key: 'remaining', header: 'Pending', cell: (r) => <Qty crates={r.qty.remaining_crates} kg={r.qty.remaining_kg} className="text-warning-foreground dark:text-warning" /> },
    { key: 'at', header: 'Received (PKT)', cell: (r) => <span className="tabular text-xs whitespace-nowrap">{formatDateTime(r.grn.received_at)}</span>, hideBelow: 'lg' },
  ]
  return (
    <>
      <DataTable
        columns={columns}
        rows={list.data?.items}
        rowKey={(r) => r.grn.grn_item_id}
        isLoading={list.isPending}
        error={list.error}
        onRetry={() => void list.refetch()}
        empty={{ title: 'Nothing awaiting inspection', description: 'Lines of verified receiving notes appear here until they are fully inspected.' }}
        actions={(r) =>
          can('quality.inspect') ? (
            r.draft_inspection_id ? (
              <Button size="sm" variant="outline" onClick={() => navigate(`/quality/inspections/${r.draft_inspection_id}`)}><FilePen /> Continue draft</Button>
            ) : (
              <Button size="sm" onClick={() => navigate(`/quality/inspections/new?grn_item=${r.grn.grn_item_id}`)}><ClipboardCheck /> Inspect</Button>
            )
          ) : null
        }
      />
      {!limit && list.data && list.data.total > 0 ? <Pagination page={page} pageSize={pageSize} total={list.data.total} onPage={setPage} /> : null}
    </>
  )
}

function Stat({ label, value, icon: Icon, tone }: { label: string; value: React.ReactNode; icon: typeof Sprout; tone?: string }) {
  return (
    <Card className="gap-1 py-4">
      <CardHeader className="flex flex-row items-center justify-between px-4">
        <CardDescription className="text-xs font-medium tracking-wide uppercase">{label}</CardDescription>
        <Icon className="size-4 text-muted-foreground" />
      </CardHeader>
      <CardContent className="px-4"><div className={`tabular text-2xl font-semibold ${tone ?? ''}`}>{value}</div></CardContent>
    </Card>
  )
}

export function QualityDashboardPage() {
  const { can } = useAuth()
  const summary = useQuery({ queryKey: ['/quality/summary'], queryFn: ({ signal }) => api.get<QualitySummary>('/quality/summary', undefined, signal), enabled: can('quality.read') })
  if (!can('quality.read')) return (<><PageHeader title="Quality control" /><AccessDenied /></>)
  const s = summary.data
  return (
    <>
      <PageHeader
        title="Quality control"
        description="Inspect verified deliveries, classify them by grade and create batches. Uninspected goods are never stock."
        actions={<div className="flex gap-2"><Button variant="outline" asChild><Link to="/quality/inspections"><ClipboardList /> All inspections</Link></Button><Button asChild><Link to="/quality/pending"><ClipboardCheck /> Pending inspections</Link></Button></div>}
      />
      {summary.error ? <ErrorState error={summary.error} onRetry={() => void summary.refetch()} /> : (
        <section className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          {s ? (
            <>
              <Stat label="Lines awaiting inspection" value={s.pending_lines} icon={ClipboardList} tone={s.pending_lines ? 'text-warning-foreground dark:text-warning' : ''} />
              <Stat label="Draft inspections" value={s.draft_inspections} icon={FilePen} />
              <Stat label="Completed today" value={s.completed_today} icon={ClipboardCheck} />
              <Stat label="Accepted / rejected today" value={<span className="text-lg">{formatKg(s.accepted_kg_today)} <span className="text-muted-foreground">/</span> <span className="text-destructive">{formatKg(s.rejected_kg_today)}</span></span>} icon={ShieldAlert} />
            </>
          ) : Array.from({ length: 4 }, (_, i) => <Skeleton key={i} className="h-24" />)}
        </section>
      )}
      <Card className="mt-6 gap-0 overflow-hidden py-0">
        <CardHeader className="border-b py-4"><CardTitle className="text-base">Oldest deliveries awaiting inspection</CardTitle></CardHeader>
        <PendingTable limit={8} />
      </Card>
    </>
  )
}

export function PendingInspectionsPage() {
  const { can } = useAuth()
  const [q, setQ] = useState('')
  if (!can('quality.read')) return (<><PageHeader title="Pending inspections" /><AccessDenied /></>)
  return (
    <>
      <PageHeader title="Pending inspections" description="Verified receiving lines not yet fully inspected, oldest first. Pending quantities cannot become stock." />
      <Card className="gap-0 overflow-hidden py-0">
        <ListToolbar><SearchInput value={q} onChange={setQ} placeholder="Search GRN number" /></ListToolbar>
        <PendingTable q={q} />
      </Card>
    </>
  )
}

export function InspectionListPage() {
  const { can } = useAuth()
  const navigate = useNavigate()
  const [q, setQ] = useState('')
  const [status, setStatus] = useState(ALL)
  const [sort, setSort] = useState('-inspected_at')
  const [page, setPage] = useState(1)
  const list = useList<InspectionListItem>('/quality/inspections', { q, status: status === ALL ? undefined : status, sort, page, page_size: 25 }, can('quality.read'))
  if (!can('quality.read')) return (<><PageHeader title="Inspections" /><AccessDenied /></>)
  const columns: Column<InspectionListItem>[] = [
    { key: 'no', header: 'Inspection', sortKey: 'inspection_number', cell: (r) => <span className="font-mono text-[13px] font-medium">{r.inspection_number}</span> },
    { key: 'grn', header: 'GRN · line', cell: (r) => <span className="font-mono text-xs">{r.grn.grn_number} · {r.grn.line_no}</span>, hideBelow: 'md' },
    { key: 'product', header: 'Product', cell: (r) => <div><div className="font-medium">{r.product.name}</div><div className="text-xs text-muted-foreground">{r.supplier.name}</div></div> },
    { key: 'acc', header: 'Accepted', cell: (r) => <Qty crates={r.product.track_crates ? r.totals.accepted_crates : null} kg={r.product.track_weight ? r.totals.accepted_kg : null} />, hideBelow: 'sm' },
    { key: 'rej', header: 'Rejected', cell: (r) => <Qty crates={r.product.track_crates ? r.totals.rejected_crates : null} kg={r.product.track_weight ? r.totals.rejected_kg : null} className="text-destructive" />, hideBelow: 'sm' },
    { key: 'at', header: 'Inspected (PKT)', sortKey: 'inspected_at', cell: (r) => <span className="tabular text-xs whitespace-nowrap">{formatDateTime(r.inspected_at)}<div className="text-muted-foreground">{r.inspector?.full_name}</div></span>, hideBelow: 'lg' },
    { key: 'status', header: 'Status', sortKey: 'status', cell: (r) => <div className="flex flex-wrap gap-1"><InspectionStatusBadge status={r.status} />{r.is_final ? <Badge variant="outline">Final</Badge> : null}</div> },
  ]
  return (
    <>
      <PageHeader title="Inspections" description="All quality inspections. Completed inspections are final and created their batches." />
      <Card className="gap-0 overflow-hidden py-0">
        <ListToolbar>
          <SearchInput value={q} onChange={(v) => { setQ(v); setPage(1) }} placeholder="Inspection or GRN number" />
          <Select value={status} onValueChange={(v) => { setStatus(v); setPage(1) }}>
            <SelectTrigger className="w-full sm:w-40" aria-label="Status"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>All statuses</SelectItem>
              <SelectItem value="DRAFT">Draft</SelectItem>
              <SelectItem value="COMPLETED">Completed</SelectItem>
              <SelectItem value="CANCELLED">Cancelled</SelectItem>
            </SelectContent>
          </Select>
        </ListToolbar>
        <DataTable columns={columns} rows={list.data?.items} rowKey={(r) => r.id} isLoading={list.isPending} error={list.error}
          onRetry={() => void list.refetch()} onRowClick={(r) => navigate(`/quality/inspections/${r.id}`)} sort={sort}
          onSort={(s) => { setSort(s); setPage(1) }} empty={{ title: 'No inspections found' }} />
        {list.data && list.data.total > 0 ? <Pagination page={page} pageSize={25} total={list.data.total} onPage={setPage} /> : null}
      </Card>
    </>
  )
}
