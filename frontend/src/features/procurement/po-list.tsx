import { Check, Plus, X } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { toast } from 'sonner'

import { ConfirmDialog, type ConfirmRequest } from '@/components/ConfirmDialog'
import { type Column, DataTable, Pagination } from '@/components/data/DataTable'
import { ListToolbar, SearchInput } from '@/components/data/ListToolbar'
import { AccessDenied } from '@/components/data/states'
import { PageHeader } from '@/components/PageHeader'
import { POStatusBadge } from '@/components/procurement/DocStatusBadge'
import { ReasonDialog, type ReasonRequest } from '@/components/procurement/ReasonDialog'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { api } from '@/lib/api/client'
import { useList, useOptions, useWrite } from '@/lib/api/hooks'
import type { Partner, POListItem, POStatus, PurchaseOrder, Warehouse } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatBusinessDate } from '@/lib/format'
import { toastError } from '@/lib/forms'
import { formatCrates, formatKg, percent } from '@/lib/qty'

const ALL = '__all__'
const STATUSES: { value: POStatus; label: string }[] = [
  { value: 'DRAFT', label: 'Draft' },
  { value: 'PENDING_APPROVAL', label: 'Pending approval' },
  { value: 'APPROVED', label: 'Approved' },
  { value: 'PARTIALLY_RECEIVED', label: 'Partially received' },
  { value: 'FULLY_RECEIVED', label: 'Fully received' },
  { value: 'CANCELLED', label: 'Cancelled' },
]

export function ReceivedProgress({ ordered, received }: { ordered: string | number; received: string | number }) {
  const pct = percent(received, ordered)
  return (
    <div className="flex min-w-28 items-center gap-2" title={`${pct.toFixed(1)}% received`}>
      <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-muted">
        <div className="h-full rounded-full bg-primary" style={{ width: `${pct}%` }} />
      </div>
      <span className="tabular w-10 text-right text-xs text-muted-foreground">{Math.round(pct)}%</span>
    </div>
  )
}

function Filter<T extends string>({ label, value, onChange, options }: { label: string; value: T | typeof ALL; onChange: (v: T | typeof ALL) => void; options: { value: T; label: string }[] }) {
  return (
    <Select value={value} onValueChange={(v) => onChange(v as T)}>
      <SelectTrigger className="w-full sm:w-44" aria-label={label}>
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={ALL}>All {label.toLowerCase()}</SelectItem>
        {options.map((o) => (
          <SelectItem key={o.value} value={o.value}>
            {o.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}

/** Purchase order list. `approvals` = the approval queue (pending POs, inline approve/reject). */
export function PurchaseOrderListPage({ approvals = false }: { approvals?: boolean }) {
  const { can, user } = useAuth()
  const navigate = useNavigate()
  const canRead = can('purchase_orders.read') && (!approvals || can('purchase_orders.approve'))
  const [q, setQ] = useState('')
  const [status, setStatus] = useState<POStatus | typeof ALL>(ALL)
  const [supplier, setSupplier] = useState<string>(ALL)
  const [warehouse, setWarehouse] = useState<string>(ALL)
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [sort, setSort] = useState(approvals ? 'order_date' : '-created_at')
  const [page, setPage] = useState(1)
  const pageSize = 25

  const suppliers = useOptions<Partner>('/suppliers', can('suppliers.read'))
  const warehouses = useOptions<Warehouse>('/warehouses', can('warehouses.read'))
  const list = useList<POListItem>(
    '/purchase-orders',
    {
      q,
      status: approvals ? 'PENDING_APPROVAL' : status === ALL ? undefined : status,
      supplier_id: supplier === ALL ? undefined : supplier,
      warehouse_id: warehouse === ALL ? undefined : warehouse,
      date_from: from || undefined,
      date_to: to || undefined,
      sort,
      page,
      page_size: pageSize,
    },
    canRead,
  )

  const [confirm, setConfirm] = useState<ConfirmRequest | null>(null)
  const [reason, setReason] = useState<ReasonRequest | null>(null)
  const approve = useWrite<string, PurchaseOrder>((id, key) => api.post(`/purchase-orders/${id}/approve`, undefined, key), ['/purchase-orders'])
  const reject = useWrite<{ id: string; reason: string }, PurchaseOrder>(({ id, reason: r }, key) => api.post(`/purchase-orders/${id}/reject`, { reason: r }, key), ['/purchase-orders'])

  if (!canRead) {
    return (
      <>
        <PageHeader title={approvals ? 'Purchase order approvals' : 'Purchase orders'} />
        <AccessDenied />
      </>
    )
  }

  const reset = (fn: () => void) => () => {
    fn()
    setPage(1)
  }

  const columns: Column<POListItem>[] = [
    { key: 'po', header: 'PO number', sortKey: 'po_number', cell: (r) => <span className="font-mono text-[13px] font-medium">{r.po_number}</span> },
    { key: 'supplier', header: 'Supplier', sortKey: 'supplier', cell: (r) => <span className="font-medium">{r.supplier.name}</span> },
    { key: 'warehouse', header: 'Warehouse', cell: (r) => r.warehouse.code, hideBelow: 'lg' },
    { key: 'date', header: 'Order date', sortKey: 'order_date', cell: (r) => <span className="tabular whitespace-nowrap">{formatBusinessDate(r.order_date)}</span>, hideBelow: 'sm' },
    { key: 'expected', header: 'Expected', sortKey: 'expected_date', cell: (r) => <span className="tabular whitespace-nowrap text-muted-foreground">{formatBusinessDate(r.expected_date) ?? '—'}</span>, hideBelow: 'md' },
    {
      key: 'qty',
      header: 'Ordered',
      cell: (r) => (
        <div className="tabular flex flex-col text-xs">
          {r.totals.ordered_crates ? <span>{formatCrates(r.totals.ordered_crates)}</span> : null}
          {r.totals.ordered_kg !== '0.000' ? <span className="text-muted-foreground">{formatKg(r.totals.ordered_kg)}</span> : null}
        </div>
      ),
      hideBelow: 'md',
    },
    ...(approvals
      ? [{ key: 'by', header: 'Requested by', cell: (r: POListItem) => r.created_by?.full_name ?? '—' }]
      : [{
          key: 'progress',
          header: 'Received',
          cell: (r: POListItem) =>
            r.totals.ordered_kg !== '0.000' ? <ReceivedProgress ordered={r.totals.ordered_kg} received={r.totals.received_kg} /> : <ReceivedProgress ordered={r.totals.ordered_crates} received={r.totals.received_crates} />,
          hideBelow: 'lg' as const,
        }]),
    { key: 'status', header: 'Status', sortKey: 'status', cell: (r) => <POStatusBadge status={r.status} /> },
  ]

  const ownPo = (r: POListItem) => r.created_by?.id === user?.id && user?.role.code !== 'SUPER_ADMIN'

  return (
    <>
      <PageHeader
        title={approvals ? 'Purchase order approvals' : 'Purchase orders'}
        description={
          approvals
            ? 'Orders waiting for approval. You cannot approve orders you created yourself.'
            : 'Orders placed with suppliers. Purchase orders never change inventory.'
        }
        actions={
          !approvals && can('purchase_orders.manage') ? (
            <Button asChild>
              <Link to="/purchase-orders/new">
                <Plus /> New purchase order
              </Link>
            </Button>
          ) : null
        }
      />
      <Card className="gap-0 overflow-hidden py-0">
        <ListToolbar>
          <SearchInput value={q} onChange={(v) => { setQ(v); setPage(1) }} placeholder="Search PO number or supplier" />
          {!approvals ? <Filter label="Statuses" value={status} onChange={(v) => reset(() => setStatus(v))()} options={STATUSES} /> : null}
          <Filter label="Suppliers" value={supplier} onChange={(v) => reset(() => setSupplier(v))()} options={(suppliers.data ?? []).map((s) => ({ value: s.id, label: s.name }))} />
          <Filter label="Warehouses" value={warehouse} onChange={(v) => reset(() => setWarehouse(v))()} options={(warehouses.data ?? []).map((w) => ({ value: w.id, label: `${w.code} · ${w.name}` }))} />
          <div className="flex items-center gap-1.5">
            <Input type="date" value={from} onChange={(e) => reset(() => setFrom(e.target.value))()} className="w-full sm:w-38" aria-label="Order date from" />
            <span className="text-muted-foreground">–</span>
            <Input type="date" value={to} onChange={(e) => reset(() => setTo(e.target.value))()} className="w-full sm:w-38" aria-label="Order date to" />
          </div>
        </ListToolbar>
        <DataTable
          columns={columns}
          rows={list.data?.items}
          rowKey={(r) => r.id}
          isLoading={list.isPending}
          error={list.error}
          onRetry={() => void list.refetch()}
          onRowClick={(r) => navigate(`/purchase-orders/${r.id}`)}
          sort={sort}
          onSort={(s) => { setSort(s); setPage(1) }}
          empty={
            approvals
              ? { title: 'Nothing waiting for approval', description: 'Submitted purchase orders appear here.' }
              : { title: q || status !== ALL ? 'No matching purchase orders' : 'No purchase orders yet', description: can('purchase_orders.manage') ? 'Create a purchase order to start receiving goods.' : undefined }
          }
          actions={
            approvals
              ? (r) => (
                  <div className="flex justify-end gap-1.5">
                    <Button size="sm" variant="outline" onClick={() => setReason({
                      title: `Reject ${r.po_number}?`,
                      description: 'The order returns to draft so the requester can amend and resubmit it.',
                      confirmLabel: 'Reject',
                      destructive: true,
                      placeholder: 'e.g. Price above agreed rate',
                      onConfirm: async (text) => {
                        await reject.mutateAsync({ id: r.id, reason: text })
                        toast.success(`Rejected ${r.po_number}`)
                      },
                    })}>
                      <X /> Reject
                    </Button>
                    <Tooltip>
                      <TooltipTrigger asChild>
                        <span>
                          <Button size="sm" disabled={ownPo(r)} onClick={() => setConfirm({
                            title: `Approve ${r.po_number}?`,
                            description: `${r.supplier.name} · ${r.line_count} line(s). Once approved, goods can be received against it and it can no longer be edited freely.`,
                            confirmLabel: 'Approve',
                            onConfirm: async () => {
                              try {
                                await approve.mutateAsync(r.id)
                                toast.success(`Approved ${r.po_number}`)
                              } catch (err) {
                                toastError(err, 'Could not approve')
                                throw err
                              }
                            },
                          })}>
                            <Check /> Approve
                          </Button>
                        </span>
                      </TooltipTrigger>
                      {ownPo(r) ? <TooltipContent>You created this order; another approver must approve it.</TooltipContent> : null}
                    </Tooltip>
                  </div>
                )
              : undefined
          }
        />
        {list.data && list.data.total > 0 ? <Pagination page={page} pageSize={pageSize} total={list.data.total} onPage={setPage} /> : null}
      </Card>
      <ConfirmDialog request={confirm} onClose={() => setConfirm(null)} />
      <ReasonDialog request={reason} onClose={() => setReason(null)} />
    </>
  )
}
