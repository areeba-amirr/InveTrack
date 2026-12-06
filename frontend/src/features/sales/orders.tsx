import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, Ban, Boxes, Check, ClipboardList, Loader2, Pencil, Plus, RotateCcw, Scissors, Send, Trash2, Truck } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { toast } from 'sonner'

import { type Column, DataTable, Pagination } from '@/components/data/DataTable'
import { ListToolbar, SearchInput } from '@/components/data/ListToolbar'
import { AccessDenied, ErrorState } from '@/components/data/states'
import { Banner, Meta, Trail, WarehouseFilter } from '@/components/inventory/stockops'
import { PageHeader } from '@/components/PageHeader'
import { BasisCell, SalesStatusBadge, ShortageCell, UnitCell } from '@/components/sales/common'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Textarea } from '@/components/ui/textarea'
import { api } from '@/lib/api/client'
import { useList, useOptions, useWrite } from '@/lib/api/hooks'
import type { AllocationResult, Grade, OrderListItem, OrderStatus, Partner, PickingTask, Product, SalesOrder } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { businessToday, formatBusinessDate, formatDateTime } from '@/lib/format'
import { errorMessage } from '@/lib/forms'
import { formatCrates, formatKg, isKg } from '@/lib/qty'
import { hasShortage, ORDER_INVALIDATE } from '@/lib/sales'
import { ALL, opt, useDocActions } from '@/lib/stockops'

const STATUSES: OrderStatus[] = ['DRAFT', 'SUBMITTED', 'CONFIRMED', 'PARTIALLY_RESERVED', 'RESERVED', 'PICKING', 'PARTIALLY_DISPATCHED', 'DISPATCHED', 'CANCELLED']
const STATUS_LABEL: Record<OrderStatus, string> = {
  DRAFT: 'Draft', SUBMITTED: 'Awaiting confirmation', CONFIRMED: 'Confirmed', PARTIALLY_RESERVED: 'Partially reserved', RESERVED: 'Reserved',
  PICKING: 'Picking', PARTIALLY_DISPATCHED: 'Partially dispatched', DISPATCHED: 'Dispatched', CANCELLED: 'Cancelled',
}

// ------------------------------------------------------------------ dashboard

export function SalesDashboardPage() {
  const { can } = useAuth()
  const [wh, setWh] = useState(ALL)
  const summary = useQuery({ queryKey: ['/sales-orders/summary', wh], queryFn: ({ signal }) => api.get<Record<string, number>>('/sales-orders/summary', { warehouse_id: opt(wh) }, signal), enabled: can('sales_orders.read') })
  const recent = useList<OrderListItem>('/sales-orders', { warehouse_id: opt(wh), page_size: 8 }, can('sales_orders.read'))
  const tasks = useList<PickingTask>('/picking-tasks', { warehouse_id: opt(wh), status: ['PENDING', 'ASSIGNED', 'IN_PROGRESS', 'EXCEPTION'], page_size: 1 }, can('picking.read'))
  const exceptions = useList<unknown>('/picking-exceptions', { warehouse_id: opt(wh), status: 'OPEN', page_size: 1 }, can('picking.read'))
  const ready = useList<unknown>('/dispatches', { warehouse_id: opt(wh), status: ['DRAFT', 'READY'], page_size: 1 }, can('sales_orders.read'))
  if (!can('sales_orders.read')) return (<><PageHeader title="Sales" /><AccessDenied /></>)
  const n = (s: OrderStatus) => summary.data?.[s] ?? 0
  const tiles: { label: string; value: number; to: string; tone?: string }[] = [
    { label: 'Drafts', value: n('DRAFT'), to: '/sales-orders?status=DRAFT' },
    { label: 'Awaiting confirmation', value: n('SUBMITTED'), to: '/sales-orders?status=SUBMITTED', tone: 'text-warning-foreground dark:text-warning' },
    { label: 'Confirmed, not reserved', value: n('CONFIRMED') + n('PARTIALLY_RESERVED'), to: '/sales-orders?status=CONFIRMED' },
    { label: 'Reserved / picking', value: n('RESERVED') + n('PICKING'), to: '/sales-orders?status=PICKING' },
    { label: 'Partially dispatched', value: n('PARTIALLY_DISPATCHED'), to: '/sales-orders?status=PARTIALLY_DISPATCHED' },
    { label: 'Open picking tasks', value: tasks.data?.total ?? 0, to: '/picking' },
    { label: 'Open picking exceptions', value: exceptions.data?.total ?? 0, to: '/picking/exceptions', tone: 'text-destructive' },
    { label: 'Dispatches being prepared', value: ready.data?.total ?? 0, to: '/dispatches' },
  ]
  const cols: Column<OrderListItem>[] = [
    { key: 'no', header: 'Order', cell: (r) => <Link className="font-mono text-[13px] text-primary hover:underline" to={`/sales-orders/${r.id}`}>{r.order_number}</Link> },
    { key: 'cust', header: 'Customer', cell: (r) => r.customer.name },
    { key: 'qty', header: 'Ordered', cell: (r) => <span className="tabular text-xs">{formatCrates(r.ordered_crates)} · {formatKg(r.ordered_kg)}</span>, hideBelow: 'md' },
    { key: 'status', header: 'Status', cell: (r) => <SalesStatusBadge status={r.status} /> },
  ]
  return (
    <>
      <PageHeader title="Sales" description="Order pipeline from entry to dispatch. Creating or confirming an order never changes stock; reservations set stock aside, dispatch removes it."
        actions={<div className="flex flex-wrap gap-2"><WarehouseFilter value={wh} onChange={setWh} />{can('sales_orders.create') ? <Button asChild><Link to="/sales-orders/new"><Plus /> New order</Link></Button> : null}</div>} />
      {summary.error ? <ErrorState error={summary.error} /> : (
        <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4">
          {tiles.map((t) => (
            <Link key={t.label} to={t.to}>
              <Card className="h-full gap-1 py-4 transition-colors hover:bg-muted/40">
                <CardContent className="px-4">
                  <div className="text-xs text-muted-foreground">{t.label}</div>
                  <div className={`tabular text-2xl font-semibold ${t.tone ?? ''}`}>{summary.isPending ? '…' : t.value}</div>
                </CardContent>
              </Card>
            </Link>
          ))}
        </div>
      )}
      <Card className="gap-0 overflow-hidden py-0">
        <CardHeader className="flex flex-row items-center justify-between border-b py-3"><CardTitle className="text-sm">Recent orders</CardTitle><Button size="sm" variant="ghost" asChild><Link to="/sales-orders"><ClipboardList /> All orders</Link></Button></CardHeader>
        <DataTable columns={cols} rows={recent.data?.items} rowKey={(r) => r.id} isLoading={recent.isPending} error={recent.error} empty={{ title: 'No sales orders yet' }} />
      </Card>
    </>
  )
}

// ------------------------------------------------------------------ list

export function OrderListPage() {
  const { can } = useAuth()
  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const status = params.get('status') ?? ALL
  const [q, setQ] = useState('')
  const [wh, setWh] = useState(ALL)
  const [customer, setCustomer] = useState(ALL)
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [page, setPage] = useState(1)
  const [sort, setSort] = useState('-created_at')
  const customers = useOptions<Partner>('/customers')
  const list = useList<OrderListItem>('/sales-orders', {
    q, status: opt(status), warehouse_id: opt(wh), customer_id: opt(customer), date_from: from || undefined, date_to: to || undefined, sort, page, page_size: 25,
  }, can('sales_orders.read'))
  if (!can('sales_orders.read')) return (<><PageHeader title="Sales orders" /><AccessDenied /></>)
  const cols: Column<OrderListItem>[] = [
    { key: 'no', header: 'Order', sortKey: 'order_number', cell: (r) => <span className="font-mono text-[13px] font-medium">{r.order_number}</span> },
    { key: 'cust', header: 'Customer', sortKey: 'customer', cell: (r) => <div><div className="font-medium">{r.customer.name}</div><div className="text-xs text-muted-foreground">{r.warehouse.code}</div></div> },
    { key: 'date', header: 'Order date', sortKey: 'order_date', cell: (r) => <span className="tabular text-xs">{formatBusinessDate(r.order_date)}</span>, hideBelow: 'md' },
    { key: 'due', header: 'Delivery', sortKey: 'requested_delivery_date', cell: (r) => <span className="tabular text-xs">{formatBusinessDate(r.requested_delivery_date) ?? '—'}</span>, hideBelow: 'lg' },
    { key: 'qty', header: 'Ordered', cell: (r) => <div className="tabular text-xs"><div>{r.line_count} line(s)</div><div className="text-muted-foreground">{formatCrates(r.ordered_crates)} · {formatKg(r.ordered_kg)}</div></div> },
    { key: 'status', header: 'Status', sortKey: 'status', cell: (r) => <SalesStatusBadge status={r.status} /> },
  ]
  return (
    <>
      <PageHeader title="Sales orders" description="Customer orders. Requested quantities are kept as ordered; shortages are reported, never hidden."
        actions={can('sales_orders.create') ? <Button asChild><Link to="/sales-orders/new"><Plus /> New order</Link></Button> : null} />
      <Card className="gap-0 overflow-hidden py-0">
        <ListToolbar>
          <SearchInput value={q} onChange={(v) => { setQ(v); setPage(1) }} placeholder="Order number or customer" />
          <Select value={status} onValueChange={(v) => { setParams(v === ALL ? {} : { status: v }); setPage(1) }}>
            <SelectTrigger className="w-full sm:w-48" aria-label="Status"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value={ALL}>All statuses</SelectItem>{STATUSES.map((s) => <SelectItem key={s} value={s}>{STATUS_LABEL[s]}</SelectItem>)}</SelectContent>
          </Select>
          <Select value={customer} onValueChange={(v) => { setCustomer(v); setPage(1) }}>
            <SelectTrigger className="w-full sm:w-48" aria-label="Customer"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value={ALL}>All customers</SelectItem>{(customers.data ?? []).map((c) => <SelectItem key={c.id} value={c.id}>{c.name}</SelectItem>)}</SelectContent>
          </Select>
          <WarehouseFilter value={wh} onChange={(v) => { setWh(v); setPage(1) }} />
          <div className="flex items-center gap-1.5">
            <Input type="date" aria-label="Ordered from" value={from} onChange={(e) => { setFrom(e.target.value); setPage(1) }} className="w-36" />
            <span className="text-xs text-muted-foreground">to</span>
            <Input type="date" aria-label="Ordered to" value={to} onChange={(e) => { setTo(e.target.value); setPage(1) }} className="w-36" />
          </div>
        </ListToolbar>
        <DataTable columns={cols} rows={list.data?.items} rowKey={(r) => r.id} isLoading={list.isPending} error={list.error} onRetry={() => void list.refetch()}
          onRowClick={(r) => navigate(`/sales-orders/${r.id}`)} sort={sort} onSort={setSort} empty={{ title: 'No sales orders match' }} />
        {list.data && list.data.total > 0 ? <Pagination page={page} pageSize={25} total={list.data.total} onPage={setPage} /> : null}
      </Card>
    </>
  )
}

// ------------------------------------------------------------------ create / edit

interface LineDraft { key: string; product_id: string; grade_id: string; crates: string; kg: string; unit_price: string; price_unit: 'KG' | 'CRATE'; notes: string }
const blank = (): LineDraft => ({ key: crypto.randomUUID(), product_id: '', grade_id: ALL, crates: '', kg: '', unit_price: '', price_unit: 'KG', notes: '' })

export function OrderFormPage() {
  const { id } = useParams()
  const { can } = useAuth()
  const existing = useQuery({ queryKey: ['/sales-orders', id], queryFn: ({ signal }) => api.get<SalesOrder>(`/sales-orders/${id}`, undefined, signal), enabled: !!id })
  if (!can(id ? 'sales_orders.edit' : 'sales_orders.create')) return (<><PageHeader title="Sales order" /><AccessDenied /></>)
  if (id && existing.error) return <ErrorState error={existing.error} />
  if (id && !existing.data) return <Skeleton className="h-96 w-full" />
  return <OrderForm key={id ?? 'new'} existing={existing.data} />
}

function OrderForm({ existing }: { existing: SalesOrder | undefined }) {
  const navigate = useNavigate()
  const { can } = useAuth()
  const customers = useOptions<Partner>('/customers')
  const products = useOptions<Product>('/products')
  const grades = useOptions<Grade>('/product-grades')
  const [customer, setCustomer] = useState(existing?.customer.id ?? '')
  const [wh, setWh] = useState(existing?.warehouse.id ?? '')
  const [orderDate, setOrderDate] = useState(existing?.order_date ?? businessToday())
  const [delivery, setDelivery] = useState(existing?.requested_delivery_date ?? '')
  const [address, setAddress] = useState(existing?.delivery_address ?? '')
  const [notes, setNotes] = useState(existing?.notes ?? '')
  const [lines, setLines] = useState<LineDraft[]>(() => existing?.lines.map((l) => ({
    key: l.id, product_id: l.product.id, grade_id: l.grade?.id ?? ALL, crates: l.ordered.crates === null ? '' : String(l.ordered.crates),
    kg: l.ordered.kg ?? '', unit_price: l.unit_price ?? '', price_unit: l.price_unit === 'CRATE' ? 'CRATE' : 'KG', notes: l.notes ?? '',
  })) ?? [blank()])
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [formError, setFormError] = useState<string | null>(null)
  const save = useWrite<{ submit: boolean }, SalesOrder>(({ submit }, key) => {
    const body = {
      customer_id: customer, warehouse_id: wh, order_date: orderDate || null, requested_delivery_date: delivery || null,
      delivery_address: address || null, notes: notes || null,
      lines: lines.map((l) => ({
        product_id: l.product_id, grade_id: l.grade_id === ALL ? null : l.grade_id,
        ordered_crates: l.crates.trim() === '' ? null : Number(l.crates), ordered_kg: l.kg.trim() === '' ? null : l.kg.trim(),
        unit_price: l.unit_price.trim() === '' ? null : l.unit_price.trim(), price_unit: l.price_unit, notes: l.notes || null,
      })),
    }
    return existing ? api.put(`/sales-orders/${existing.id}`, { ...body, version: existing.version }, key) : api.post('/sales-orders', { ...body, submit }, key)
  }, ['/sales-orders'])
  const productOf = (pid: string) => products.data?.find((p) => p.id === pid)
  const set = (k: string, patch: Partial<LineDraft>) => setLines((ls) => ls.map((l) => (l.key === k ? { ...l, ...patch } : l)))
  const onCustomer = (v: string) => {
    setCustomer(v)
    const c = customers.data?.find((x) => x.id === v)
    if (c && !address) setAddress(c.address ?? '')
  }
  const validate = () => {
    const e: Record<string, string> = {}
    if (!customer) e.customer = 'Choose a customer.'
    if (!wh) e.warehouse = 'Choose the fulfilment warehouse.'
    if (delivery && orderDate && delivery < orderDate) e.delivery = 'Delivery cannot be before the order date.'
    lines.forEach((l) => {
      const p = productOf(l.product_id)
      if (!l.product_id) e[`${l.key}.product`] = 'Choose a product.'
      const c = l.crates.trim(), k = l.kg.trim()
      if (!c && !k) e[`${l.key}.qty`] = 'Enter crates and/or kg.'
      if (c && (!/^\d+$/.test(c) || Number(c) <= 0)) e[`${l.key}.qty`] = 'Crates: a whole number above 0.'
      if (k && (!isKg(k) || k.startsWith('-') || Number(k) <= 0)) e[`${l.key}.qty`] = 'Kg: above 0, up to 3 decimals.'
      if (p && c && !p.track_crates) e[`${l.key}.qty`] = `${p.name} is not tracked in crates.`
      if (p && k && !p.track_weight) e[`${l.key}.qty`] = `${p.name} is not tracked by weight.`
      if (l.unit_price.trim() && !/^\d+(\.\d{1,2})?$/.test(l.unit_price.trim())) e[`${l.key}.price`] = 'Price: up to 2 decimals.'
    })
    setErrors(e)
    return Object.keys(e).length === 0
  }
  const submit = async (asSubmit: boolean) => {
    setFormError(null)
    if (!validate()) return
    try {
      const o = await save.mutateAsync({ submit: asSubmit })
      toast.success(existing ? 'Order saved' : asSubmit ? 'Order submitted for confirmation' : 'Draft order saved')
      navigate(`/sales-orders/${o.id}`)
    } catch (err) {
      setFormError(errorMessage(err))
    }
  }
  const saleableGrades = (grades.data ?? []).filter((g) => !g.is_rejection)
  return (
    <>
      <PageHeader title={existing ? `Edit ${existing.order_number}` : 'New sales order'} description="Quantities are recorded exactly as the customer requests. Crates and kg are independent; kg is never calculated from crates."
        actions={<Button variant="outline" onClick={() => navigate(-1)}><ArrowLeft /> Back</Button>} />
      <div className="grid max-w-5xl gap-4">
        <Card>
          <CardHeader><CardTitle className="text-base">Customer and delivery</CardTitle></CardHeader>
          <CardContent className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            <div className="flex flex-col gap-1.5">
              <Label>Customer</Label>
              <Select value={customer} onValueChange={onCustomer}>
                <SelectTrigger aria-label="Customer" aria-invalid={!!errors.customer}><SelectValue placeholder="Choose customer" /></SelectTrigger>
                <SelectContent>{(customers.data ?? []).map((c) => <SelectItem key={c.id} value={c.id}>{c.code} · {c.name}</SelectItem>)}</SelectContent>
              </Select>
              {errors.customer ? <p className="text-xs text-destructive">{errors.customer}</p> : null}
            </div>
            <div className="flex flex-col gap-1.5">
              <Label>Fulfilment warehouse</Label>
              <WarehouseFilter value={wh} onChange={setWh} allLabel={null} />
              {errors.warehouse ? <p className="text-xs text-destructive">{errors.warehouse}</p> : null}
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div className="flex flex-col gap-1.5"><Label htmlFor="od">Order date</Label><Input id="od" type="date" value={orderDate} onChange={(e) => setOrderDate(e.target.value)} /></div>
              <div className="flex flex-col gap-1.5"><Label htmlFor="dd">Requested delivery</Label><Input id="dd" type="date" value={delivery} onChange={(e) => setDelivery(e.target.value)} aria-invalid={!!errors.delivery} /></div>
              {errors.delivery ? <p className="col-span-2 text-xs text-destructive">{errors.delivery}</p> : null}
            </div>
            <div className="flex flex-col gap-1.5 sm:col-span-2 lg:col-span-2"><Label htmlFor="addr">Delivery address</Label><Textarea id="addr" rows={2} value={address} onChange={(e) => setAddress(e.target.value)} placeholder="Defaults to the customer's address" /></div>
            <div className="flex flex-col gap-1.5"><Label htmlFor="notes">Notes</Label><Textarea id="notes" rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} /></div>
          </CardContent>
        </Card>
        <Card className="gap-0 py-0">
          <CardHeader className="flex flex-row items-center justify-between border-b py-4"><CardTitle className="text-base">Lines</CardTitle><Button size="sm" variant="outline" onClick={() => setLines((ls) => [...ls, blank()])}><Plus /> Add line</Button></CardHeader>
          <div className="divide-y">
            {lines.map((l, i) => {
              const p = productOf(l.product_id)
              return (
                <div key={l.key} className="grid gap-3 p-4 md:grid-cols-[2fr_1.2fr_1fr_1fr_1.4fr_auto] md:items-start">
                  <div className="flex flex-col gap-1.5">
                    <Label className="text-xs">Line {i + 1}: product</Label>
                    <Select value={l.product_id} onValueChange={(v) => set(l.key, { product_id: v })}>
                      <SelectTrigger aria-label={`Product line ${i + 1}`} aria-invalid={!!errors[`${l.key}.product`]}><SelectValue placeholder="Choose product" /></SelectTrigger>
                      <SelectContent>{(products.data ?? []).map((x) => <SelectItem key={x.id} value={x.id}>{x.name}</SelectItem>)}</SelectContent>
                    </Select>
                    {errors[`${l.key}.product`] ? <p className="text-xs text-destructive">{errors[`${l.key}.product`]}</p> : null}
                  </div>
                  <div className="flex flex-col gap-1.5">
                    <Label className="text-xs">Grade</Label>
                    <Select value={l.grade_id} onValueChange={(v) => set(l.key, { grade_id: v })}>
                      <SelectTrigger aria-label={`Grade line ${i + 1}`}><SelectValue /></SelectTrigger>
                      <SelectContent><SelectItem value={ALL}>Any saleable grade</SelectItem>{saleableGrades.map((g) => <SelectItem key={g.id} value={g.id}>{g.name}</SelectItem>)}</SelectContent>
                    </Select>
                  </div>
                  <div className="flex flex-col gap-1.5">
                    <Label className="text-xs">Crates</Label>
                    <Input inputMode="numeric" className="tabular" value={l.crates} disabled={p ? !p.track_crates : false} onChange={(e) => set(l.key, { crates: e.target.value })} aria-label={`Crates line ${i + 1}`} />
                  </div>
                  <div className="flex flex-col gap-1.5">
                    <Label className="text-xs">Kg</Label>
                    <Input inputMode="decimal" className="tabular" value={l.kg} disabled={p ? !p.track_weight : false} onChange={(e) => set(l.key, { kg: e.target.value })} aria-label={`Kg line ${i + 1}`} />
                  </div>
                  <div className="flex flex-col gap-1.5">
                    <Label className="text-xs">Unit price (optional)</Label>
                    <div className="flex gap-1">
                      <Input inputMode="decimal" className="tabular" value={l.unit_price} onChange={(e) => set(l.key, { unit_price: e.target.value })} aria-label={`Price line ${i + 1}`} />
                      <Select value={l.price_unit} onValueChange={(v) => set(l.key, { price_unit: v as 'KG' | 'CRATE' })}>
                        <SelectTrigger className="w-24" aria-label="Price unit"><SelectValue /></SelectTrigger>
                        <SelectContent><SelectItem value="KG">/kg</SelectItem><SelectItem value="CRATE">/crate</SelectItem></SelectContent>
                      </Select>
                    </div>
                    {errors[`${l.key}.price`] ? <p className="text-xs text-destructive">{errors[`${l.key}.price`]}</p> : null}
                  </div>
                  <div className="flex items-end pt-5">
                    <Button size="icon" variant="ghost" aria-label={`Remove line ${i + 1}`} disabled={lines.length === 1} onClick={() => setLines((ls) => ls.filter((x) => x.key !== l.key))}><Trash2 /></Button>
                  </div>
                  {errors[`${l.key}.qty`] ? <p className="text-xs text-destructive md:col-span-6">{errors[`${l.key}.qty`]}</p> : null}
                  <Input className="md:col-span-6" placeholder="Line notes (optional)" value={l.notes} onChange={(e) => set(l.key, { notes: e.target.value })} aria-label={`Notes line ${i + 1}`} />
                </div>
              )
            })}
          </div>
        </Card>
        {formError ? <p className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive" role="alert">{formError}</p> : null}
        <div className="flex flex-wrap justify-end gap-2">
          <Button variant={existing ? 'default' : 'outline'} disabled={save.isPending} onClick={() => void submit(false)}>{save.isPending ? <Loader2 className="animate-spin" /> : null} {existing ? 'Save changes' : 'Save draft'}</Button>
          {!existing && can('sales_orders.submit') ? <Button disabled={save.isPending} onClick={() => void submit(true)}><Send /> Submit for confirmation</Button> : null}
        </div>
      </div>
    </>
  )
}

// ------------------------------------------------------------------ detail

export function OrderDetailPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const q = useQuery({ queryKey: ['/sales-orders', id], queryFn: ({ signal }) => api.get<SalesOrder>(`/sales-orders/${id}`, undefined, signal) })
  const act = useDocActions<unknown>(`/sales-orders/${id}`, ORDER_INVALIDATE)
  const genTask = useWrite<void, PickingTask>((_, key) => api.post(`/sales-orders/${id}/picking-tasks`, {}, key), ORDER_INVALIDATE)
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />
  if (!q.data) return <Skeleton className="h-96 w-full" />
  const o = q.data
  const can = (a: string) => o.actions.includes(a)
  const shortLines = o.lines.filter((l) => hasShortage(l.shortage))
  const confirmedStage = !['DRAFT', 'SUBMITTED', 'CANCELLED'].includes(o.status)
  return (
    <>
      <PageHeader title={o.order_number} description={`${o.customer.name} · ${o.warehouse.code} · ordered ${formatBusinessDate(o.order_date)}`}
        actions={
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => navigate(-1)}><ArrowLeft /> Back</Button>
            {can('edit') ? <Button variant="outline" asChild><Link to={`/sales-orders/${o.id}/edit`}><Pencil /> Edit</Link></Button> : null}
            {can('submit') ? <Button onClick={() => act.ask('submit', `Submit ${o.order_number}?`, 'It goes to a manager for confirmation. Stock is not affected.', 'Submit', 'Submitted for confirmation')}><Send /> Submit</Button> : null}
            {can('reopen') ? <Button variant="outline" onClick={() => act.askReason('reopen', `Return ${o.order_number} to draft?`, 'It can then be edited and submitted again.', 'Return to draft', 'Returned to draft')}><RotateCcw /> Reopen</Button> : null}
            {can('confirm') ? <Button asChild><Link to={`/sales-orders/${o.id}/confirm`}><Check /> Review &amp; confirm</Link></Button> : null}
            {can('allocate') || can('preview') ? <Button variant={can('allocate') ? 'default' : 'outline'} asChild><Link to={`/sales-orders/${o.id}/allocation`}><Boxes /> {can('allocate') ? 'Allocate stock' : 'Allocation plan'}</Link></Button> : null}
            {can('generate_picking') ? <Button disabled={genTask.isPending} onClick={() => void genTask.mutateAsync().then((t) => { toast.success(`${t.picking_number} created`); navigate(`/picking/${t.id}`) }).catch((err: unknown) => toast.error(errorMessage(err)))}><ClipboardList /> Create picking task</Button> : null}
            {can('dispatch') ? <Button asChild><Link to={`/dispatches/new?order=${o.id}`}><Truck /> Dispatch</Link></Button> : null}
            {can('short_close') ? <Button variant="outline" onClick={() => act.askReason('short-close', `Short-close ${o.order_number}?`, 'The undispatched remainder is released and the order is closed as dispatched. Quantities ordered stay on record.', 'Short-close', 'Order short-closed', { destructive: true })}><Scissors /> Short-close</Button> : null}
            {can('cancel') ? <Button variant="outline" onClick={() => act.askReason('cancel', `Cancel ${o.order_number}?`, 'All reservations are released and open picking tasks and draft dispatches are cancelled. Stock is not otherwise affected.', 'Cancel order', 'Order cancelled', { destructive: true })}><Ban /> Cancel</Button> : null}
          </div>
        } />
      {o.status === 'SUBMITTED' && !can('confirm') ? <Banner tone="info">Waiting for confirmation by a manager. The person who created an order cannot confirm it.</Banner> : null}
      {confirmedStage && shortLines.length ? <Banner tone="warning">{shortLines.length} line(s) are not fully covered by stock. The shortage is shown per line{can('allocate') ? '; allocate again when stock arrives' : ''}.</Banner> : null}
      {o.status === 'CANCELLED' ? <Banner tone="danger"><strong>Cancelled by {o.cancelled_by?.full_name}</strong> on {formatDateTime(o.cancelled_at)}: {o.cancel_reason}</Banner> : null}
      {o.short_close_reason ? <Banner tone="warning"><strong>Short-closed by {o.short_closed_by?.full_name}</strong>: {o.short_close_reason}</Banner> : null}
      <div className="grid gap-4 xl:grid-cols-[1fr_20rem]">
        <div className="flex min-w-0 flex-col gap-4">
          <Card>
            <CardContent>
              <dl className="grid grid-cols-2 gap-4 md:grid-cols-4">
                <Meta label="Status"><SalesStatusBadge status={o.status} /></Meta>
                <Meta label="Customer">{o.customer.name}</Meta>
                <Meta label="Warehouse">{o.warehouse.code} · {o.warehouse.name}</Meta>
                <Meta label="Requested delivery">{formatBusinessDate(o.requested_delivery_date) ?? '—'}</Meta>
                <Meta label="Delivery address" className="col-span-2"><span className="font-normal whitespace-pre-wrap">{o.delivery_address ?? '—'}</span></Meta>
                {o.notes ? <Meta label="Notes" className="col-span-2"><span className="font-normal whitespace-pre-wrap">{o.notes}</span></Meta> : null}
              </dl>
            </CardContent>
          </Card>
          <Card className="gap-0 overflow-hidden py-0">
            <CardHeader className="border-b py-4"><CardTitle className="text-base">Lines: ordered → reserved → picked → dispatched</CardTitle></CardHeader>
            <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow className="hover:bg-transparent">
                    <TableHead className="w-10">#</TableHead><TableHead>Product</TableHead><TableHead>Ordered</TableHead><TableHead>Reserved</TableHead>
                    <TableHead>Picked</TableHead><TableHead>Dispatched</TableHead><TableHead>Shortage</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {o.lines.map((l) => (
                    <TableRow key={l.id} className="align-top">
                      <TableCell className="tabular text-muted-foreground">{l.line_no}</TableCell>
                      <TableCell><div className="font-medium">{l.product.name}</div><div className="text-xs text-muted-foreground">{l.grade ? l.grade.name : 'Any saleable grade'}{l.unit_price ? ` · PKR ${l.unit_price}/${l.price_unit === 'KG' ? 'kg' : 'crate'}` : ''}</div>{l.notes ? <div className="text-xs italic text-muted-foreground">{l.notes}</div> : null}</TableCell>
                      <TableCell><UnitCell q={l.ordered} /></TableCell>
                      <TableCell><UnitCell q={l.reserved} /></TableCell>
                      <TableCell><UnitCell q={l.picked} /></TableCell>
                      <TableCell><UnitCell q={l.dispatched} tone="text-success" /></TableCell>
                      <TableCell>{confirmedStage ? <ShortageCell q={l.shortage} /> : <span className="text-xs text-muted-foreground">—</span>}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          </Card>
          {o.reservations.length ? (
            <Card className="gap-0 overflow-hidden py-0">
              <CardHeader className="flex flex-row items-center justify-between border-b py-4"><CardTitle className="text-base">Reservations (FEFO / FIFO)</CardTitle><Button size="sm" variant="ghost" asChild><Link to={`/sales-orders/${o.id}/allocation`}>Allocation details</Link></Button></CardHeader>
              <Table>
                <TableHeader><TableRow className="hover:bg-transparent"><TableHead>Line</TableHead><TableHead>Batch · location</TableHead><TableHead>Ranked by</TableHead><TableHead>Reserved</TableHead><TableHead>Still reserved</TableHead><TableHead>Status</TableHead></TableRow></TableHeader>
                <TableBody>
                  {o.reservations.map((r) => (
                    <TableRow key={r.id} className="align-top">
                      <TableCell className="tabular">{r.line_no}</TableCell>
                      <TableCell><Link className="font-mono text-[13px] text-primary hover:underline" to={`/inventory/batches/${r.batch.id}`}>{r.batch.batch_code}</Link><div className="font-mono text-xs text-muted-foreground">{r.location.full_code}</div></TableCell>
                      <TableCell><BasisCell basis={r.allocation_basis} date={r.allocation_date} estimatePassed={r.estimate_passed} rank={r.allocation_rank} /></TableCell>
                      <TableCell><UnitCell q={{ crates: r.reserved_crates, kg: r.reserved_kg }} /></TableCell>
                      <TableCell><UnitCell q={{ crates: r.remaining_crates, kg: r.remaining_kg }} /></TableCell>
                      <TableCell><SalesStatusBadge status={r.status} /></TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </Card>
          ) : null}
        </div>
        <div className="flex flex-col gap-4">
          {o.picking_tasks.length || o.dispatches.length ? (
            <Card>
              <CardHeader><CardTitle className="text-base">Picking and dispatch</CardTitle></CardHeader>
              <CardContent className="flex flex-col gap-2 text-sm">
                {o.picking_tasks.map((t) => <div key={t.id} className="flex items-center justify-between gap-2"><Link className="font-mono text-primary hover:underline" to={`/picking/${t.id}`}>{t.picking_number}</Link><SalesStatusBadge status={t.status} /></div>)}
                {o.dispatches.map((d) => <div key={d.id} className="flex items-center justify-between gap-2"><Link className="font-mono text-primary hover:underline" to={`/dispatches/${d.id}`}>{d.dispatch_number}</Link><SalesStatusBadge status={d.status} /></div>)}
              </CardContent>
            </Card>
          ) : null}
          <Card>
            <CardHeader><CardTitle className="text-base">History</CardTitle></CardHeader>
            <CardContent>
              <Trail steps={[
                { label: 'Created', who: o.created_by, at: o.created_at },
                { label: 'Submitted', who: o.submitted_by, at: o.submitted_at },
                { label: 'Confirmed', who: o.confirmed_by, at: o.confirmed_at },
                { label: 'Short-closed', who: o.short_closed_by, at: o.short_closed_at, note: o.short_close_reason },
                { label: 'Cancelled', who: o.cancelled_by, at: o.cancelled_at, note: o.cancel_reason },
              ]} />
            </CardContent>
          </Card>
        </div>
      </div>
      {act.dialogs}
    </>
  )
}

// ------------------------------------------------------------------ confirmation

export function OrderConfirmPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const { can } = useAuth()
  const q = useQuery({ queryKey: ['/sales-orders', id], queryFn: ({ signal }) => api.get<SalesOrder>(`/sales-orders/${id}`, undefined, signal) })
  const plan = useQuery({ queryKey: ['/sales-orders', id, 'preview'], queryFn: ({ signal }) => api.get<AllocationResult>(`/sales-orders/${id}/allocation-preview`, undefined, signal), enabled: !!q.data && q.data.status === 'SUBMITTED' && can('stock.availability') })
  const confirm = useWrite<void, SalesOrder>((_, key) => api.post(`/sales-orders/${id}/confirm`, {}, key), ORDER_INVALIDATE)
  const [err, setErr] = useState<string | null>(null)
  if (q.error) return <ErrorState error={q.error} />
  if (!q.data) return <Skeleton className="h-96 w-full" />
  const o = q.data
  if (o.status !== 'SUBMITTED') return (<><PageHeader title={`Confirm ${o.order_number}`} /><Banner tone="info">This order is {o.status.toLowerCase().replaceAll('_', ' ')}. <Link className="text-primary hover:underline" to={`/sales-orders/${o.id}`}>Open the order</Link>.</Banner></>)
  const mayConfirm = o.actions.includes('confirm')
  return (
    <>
      <PageHeader title={`Confirm ${o.order_number}`} description={`${o.customer.name} · ${o.warehouse.code}. Confirming does not reserve stock; allocation is the next step.`}
        actions={<Button variant="outline" onClick={() => navigate(-1)}><ArrowLeft /> Back</Button>} />
      {!mayConfirm ? <Banner tone="info">You cannot confirm this order (no permission, or you created it).</Banner> : null}
      <Card className="mb-4 gap-0 overflow-hidden py-0">
        <CardHeader className="border-b py-4"><CardTitle className="text-base">What stock could cover it now (preview, nothing reserved)</CardTitle></CardHeader>
        {!can('stock.availability') ? <p className="p-4 text-sm text-muted-foreground">You cannot view stock availability.</p> : plan.error ? <ErrorState error={plan.error} /> : !plan.data ? <Skeleton className="h-32 w-full" /> : (
          <Table>
            <TableHeader><TableRow className="hover:bg-transparent"><TableHead>#</TableHead><TableHead>Product</TableHead><TableHead>Ordered</TableHead><TableHead>Coverable now</TableHead><TableHead>Shortage</TableHead></TableRow></TableHeader>
            <TableBody>
              {plan.data.lines.map((l) => (
                <TableRow key={l.order_line_id} className="align-top">
                  <TableCell className="tabular">{l.line_no}</TableCell>
                  <TableCell><div className="font-medium">{l.product.name}</div><div className="text-xs text-muted-foreground">{l.grade?.name ?? 'Any saleable grade'}</div>{l.message ? <div className="text-xs text-destructive">{l.message}</div> : null}</TableCell>
                  <TableCell><UnitCell q={l.wanted} /></TableCell>
                  <TableCell><UnitCell q={l.allocated} /></TableCell>
                  <TableCell><ShortageCell q={l.shortage} /></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Card>
      {err ? <p className="mb-3 rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive" role="alert">{err}</p> : null}
      <div className="flex flex-wrap justify-end gap-2">
        <Button variant="outline" asChild><Link to={`/sales-orders/${o.id}`}>Open order</Link></Button>
        <Button disabled={!mayConfirm || confirm.isPending} onClick={() => void confirm.mutateAsync().then(() => { toast.success('Order confirmed'); navigate(can('stock.allocate') ? `/sales-orders/${o.id}/allocation` : `/sales-orders/${o.id}`) }).catch((e: unknown) => setErr(errorMessage(e)))}>
          {confirm.isPending ? <Loader2 className="animate-spin" /> : <Check />} Confirm order
        </Button>
      </div>
    </>
  )
}
