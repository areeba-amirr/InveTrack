import { CircleAlert, Plus } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router'

import { type Column, DataTable, Pagination } from '@/components/data/DataTable'
import { ListToolbar, SearchInput } from '@/components/data/ListToolbar'
import { AccessDenied } from '@/components/data/states'
import { PageHeader } from '@/components/PageHeader'
import { GRNStatusBadge } from '@/components/procurement/DocStatusBadge'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { useList, useOptions } from '@/lib/api/hooks'
import type { GRNListItem, GRNStatus, Warehouse } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatDateTime } from '@/lib/format'
import { formatCrates, formatKg } from '@/lib/qty'

const ALL = '__all__'
const STATUSES: { value: GRNStatus; label: string }[] = [
  { value: 'DRAFT', label: 'Draft' },
  { value: 'SUBMITTED', label: 'Awaiting verification' },
  { value: 'VERIFIED', label: 'Verified' },
  { value: 'CANCELLED', label: 'Cancelled / reversed' },
]

/** Goods receiving notes. `verification` = queue of SUBMITTED notes for verifiers. */
export function GoodsReceiptListPage({ verification = false }: { verification?: boolean }) {
  const { can } = useAuth()
  const navigate = useNavigate()
  const canRead = can('goods_receipts.read') && (!verification || can('goods_receipts.verify'))
  const [q, setQ] = useState('')
  const [status, setStatus] = useState<string>(ALL)
  const [warehouse, setWarehouse] = useState<string>(ALL)
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [sort, setSort] = useState(verification ? 'received_at' : '-received_at')
  const [page, setPage] = useState(1)
  const pageSize = 25
  const warehouses = useOptions<Warehouse>('/warehouses', can('warehouses.read'))
  const list = useList<GRNListItem>(
    '/goods-receipts',
    {
      q,
      status: verification ? 'SUBMITTED' : status === ALL ? undefined : status,
      warehouse_id: warehouse === ALL ? undefined : warehouse,
      date_from: from || undefined,
      date_to: to || undefined,
      sort,
      page,
      page_size: pageSize,
    },
    canRead,
  )

  if (!canRead) {
    return (
      <>
        <PageHeader title={verification ? 'Receiving verification' : 'Goods receiving'} />
        <AccessDenied />
      </>
    )
  }

  const columns: Column<GRNListItem>[] = [
    { key: 'grn', header: 'GRN', sortKey: 'grn_number', cell: (r) => <span className="font-mono text-[13px] font-medium">{r.grn_number}</span> },
    { key: 'po', header: 'PO', cell: (r) => <span className="font-mono text-[13px] text-muted-foreground">{r.purchase_order.po_number}</span>, hideBelow: 'md' },
    { key: 'supplier', header: 'Supplier', sortKey: 'supplier', cell: (r) => <span className="font-medium">{r.supplier.name}</span> },
    { key: 'wh', header: 'Warehouse', cell: (r) => r.warehouse.code, hideBelow: 'lg' },
    { key: 'at', header: 'Received (PKT)', sortKey: 'received_at', cell: (r) => <span className="tabular whitespace-nowrap">{formatDateTime(r.received_at)}</span>, hideBelow: 'sm' },
    { key: 'ref', header: 'Delivery ref.', cell: (r) => r.delivery_reference ?? <span className="text-muted-foreground">—</span>, hideBelow: 'lg' },
    {
      key: 'qty',
      header: 'Received',
      cell: (r) => (
        <div className="tabular flex flex-col text-xs">
          <span>{formatCrates(r.totals.received_crates)}</span>
          <span className="text-muted-foreground">{formatKg(r.totals.net_kg)}</span>
        </div>
      ),
    },
    {
      key: 'status',
      header: 'Status',
      sortKey: 'status',
      cell: (r) => (
        <div className="flex flex-wrap items-center gap-1.5">
          <GRNStatusBadge status={r.status} reversed={r.reversed} />
          {r.has_over_receipt && r.status !== 'CANCELLED' ? (
            <Badge variant="destructive" title="More than the remaining ordered quantity"><CircleAlert /> Over-receipt</Badge>
          ) : null}
        </div>
      ),
    },
  ]

  const reset = (fn: () => void) => { fn(); setPage(1) }

  return (
    <>
      <PageHeader
        title={verification ? 'Receiving verification' : 'Goods receiving'}
        description={
          verification
            ? 'Submitted receiving notes awaiting verification. Verifying adds the quantities to the purchase order; it does not create stock.'
            : 'Deliveries recorded against approved purchase orders.'
        }
        actions={
          !verification && can('goods_receipts.manage') ? (
            <Button asChild><Link to="/receiving/new"><Plus /> Receive goods</Link></Button>
          ) : null
        }
      />
      <Card className="gap-0 overflow-hidden py-0">
        <ListToolbar>
          <SearchInput value={q} onChange={(v) => reset(() => setQ(v))} placeholder="GRN, PO, supplier or delivery ref." />
          {!verification ? (
            <Select value={status} onValueChange={(v) => reset(() => setStatus(v))}>
              <SelectTrigger className="w-full sm:w-48" aria-label="Status"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value={ALL}>All statuses</SelectItem>
                {STATUSES.map((s) => <SelectItem key={s.value} value={s.value}>{s.label}</SelectItem>)}
              </SelectContent>
            </Select>
          ) : null}
          <Select value={warehouse} onValueChange={(v) => reset(() => setWarehouse(v))}>
            <SelectTrigger className="w-full sm:w-44" aria-label="Warehouse"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>All warehouses</SelectItem>
              {(warehouses.data ?? []).map((w) => <SelectItem key={w.id} value={w.id}>{w.code} · {w.name}</SelectItem>)}
            </SelectContent>
          </Select>
          <div className="flex items-center gap-1.5">
            <Input type="date" value={from} onChange={(e) => reset(() => setFrom(e.target.value))} className="w-full sm:w-38" aria-label="Received from" />
            <span className="text-muted-foreground">–</span>
            <Input type="date" value={to} onChange={(e) => reset(() => setTo(e.target.value))} className="w-full sm:w-38" aria-label="Received to" />
          </div>
        </ListToolbar>
        <DataTable
          columns={columns}
          rows={list.data?.items}
          rowKey={(r) => r.id}
          isLoading={list.isPending}
          error={list.error}
          onRetry={() => void list.refetch()}
          onRowClick={(r) => navigate(`/receiving/${r.id}`)}
          sort={sort}
          onSort={(s) => reset(() => setSort(s))}
          empty={verification ? { title: 'Nothing awaiting verification', description: 'Submitted receiving notes appear here.' } : { title: 'No receiving notes found' }}
        />
        {list.data && list.data.total > 0 ? <Pagination page={page} pageSize={pageSize} total={list.data.total} onPage={setPage} /> : null}
      </Card>
    </>
  )
}
