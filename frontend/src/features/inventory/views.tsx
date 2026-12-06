import { useQuery } from '@tanstack/react-query'
import { ArrowLeftRight, ClipboardList, Eye, FileClock, Layers, MinusCircle, PackageX, Scale, Truck } from 'lucide-react'
import { type ReactNode, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'

import { type Column, DataTable } from '@/components/data/DataTable'
import { AccessDenied, EmptyState, ErrorState } from '@/components/data/states'
import { Qty, QuarantineBadge } from '@/components/inventory/common'
import { Banner, DocStatusBadge, Meta, WarehouseFilter } from '@/components/inventory/stockops'
import { PageHeader } from '@/components/PageHeader'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api/client'
import { useList, useOptions } from '@/lib/api/hooks'
import type { BalanceRow, BatchDetail, Bucket, Grade, GroupRow, InventoryDashboard, LocationStock, Product, StockSummaryRow, Transfer, Warehouse } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatDateTime } from '@/lib/format'
import { formatCrates, formatKg } from '@/lib/qty'
import { cn } from '@/lib/utils'
import { ALL, opt } from '@/lib/stockops'

import { ExpiryText } from './batches'
import { MovementsTable } from './movements'

function Tile({ label, value, hint, tone, to }: { label: string; value: Bucket; hint: string; tone?: 'success' | 'danger' | 'warning'; to?: string }) {
  const body = (
    <Card className={cn('h-full gap-1 py-4', to && 'transition-colors hover:bg-muted/40')}>
      <CardContent className="flex flex-col gap-1 px-4">
        <span className="text-xs font-medium text-muted-foreground">{label}</span>
        <span className={cn('tabular text-xl font-semibold', tone === 'success' && 'text-success', tone === 'danger' && 'text-destructive', tone === 'warning' && 'text-warning-foreground dark:text-warning')}>{formatKg(value.kg)}</span>
        <span className="tabular text-sm">{formatCrates(value.crates)}</span>
        <span className="text-xs text-muted-foreground">{hint}</span>
      </CardContent>
    </Card>
  )
  return to ? <Link to={to}>{body}</Link> : body
}

function Queue({ icon: Icon, label, count, to }: { icon: typeof Truck; label: string; count: number; to: string }) {
  return (
    <Link to={to} className="flex items-center justify-between gap-3 rounded-md px-2 py-1.5 text-sm hover:bg-muted">
      <span className="flex items-center gap-2"><Icon className="size-4 text-muted-foreground" />{label}</span>
      <span className={cn('tabular rounded-full px-2 text-xs font-medium', count ? 'bg-primary/10 text-primary' : 'text-muted-foreground')}>{count}</span>
    </Link>
  )
}

function GroupTable({ title, rows, linkTo }: { title: string; rows: GroupRow[]; linkTo?: (r: GroupRow) => string }) {
  return (
    <Card className="gap-0 overflow-hidden py-0">
      <CardHeader className="border-b py-3"><CardTitle className="text-sm">{title}</CardTitle></CardHeader>
      {rows.length === 0 ? <p className="p-4 text-sm text-muted-foreground">No stock.</p> : (
        <Table>
          <TableHeader><TableRow className="hover:bg-transparent"><TableHead>{title.replace('By ', '')}</TableHead><TableHead className="text-right">Saleable</TableHead><TableHead className="text-right">Quarantine</TableHead><TableHead className="hidden text-right sm:table-cell">Batches</TableHead></TableRow></TableHeader>
          <TableBody>
            {rows.map((r) => (
              <TableRow key={r.key}>
                <TableCell>{linkTo ? <Link className="font-medium text-primary hover:underline" to={linkTo(r)}>{r.label}</Link> : <span className="font-medium">{r.label}</span>}{r.sub_label ? <div className="text-xs text-muted-foreground">{r.sub_label}</div> : null}</TableCell>
                <TableCell className="text-right"><Qty crates={r.saleable_crates} kg={r.saleable_kg} className="items-end text-success" /></TableCell>
                <TableCell className="text-right">{r.quarantine_crates || Number(r.quarantine_kg) ? <Qty crates={r.quarantine_crates} kg={r.quarantine_kg} className="items-end text-destructive" /> : <span className="text-xs text-muted-foreground">—</span>}</TableCell>
                <TableCell className="tabular hidden text-right text-sm sm:table-cell">{r.batches}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </Card>
  )
}

export function InventoryDashboardPage() {
  const { can } = useAuth()
  const [wh, setWh] = useState(ALL)
  const q = useQuery({ queryKey: ['/inventory/dashboard', wh], queryFn: ({ signal }) => api.get<InventoryDashboard>('/inventory/dashboard', { warehouse_id: opt(wh) }, signal), enabled: can('inventory.read') })
  if (!can('inventory.read')) return (<><PageHeader title="Inventory" /><AccessDenied /></>)
  const d = q.data
  return (
    <>
      <PageHeader title="Inventory" description="Each figure is a separate bucket and is never added to another. Only saleable stock (accepted batches in bins) is available."
        actions={<div className="flex flex-wrap gap-2"><WarehouseFilter value={wh} onChange={setWh} /><Button variant="outline" asChild><Link to="/inventory/overview"><Eye /> Stock overview</Link></Button></div>} />
      {q.error ? <ErrorState error={q.error} onRetry={() => void q.refetch()} /> : !d ? <Skeleton className="h-96 w-full" /> : (
        <div className="flex flex-col gap-4">
          <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
            <Tile label="Saleable" value={d.totals.saleable} hint="Accepted, in bins" tone="success" to="/inventory/overview" />
            <Tile label="Quarantine" value={d.totals.quarantine} hint="Rejected, never saleable" tone="danger" to="/inventory/quarantine" />
            <Tile label="In transit" value={d.totals.in_transit} hint="Between warehouses" tone="warning" to="/transfers?status=IN_TRANSIT" />
            <Tile label="Awaiting putaway" value={d.totals.pending_putaway} hint="Not stock yet" to="/putaway" />
            <Tile label="Awaiting quarantine" value={d.totals.pending_quarantine} hint="Rejected, not placed" to="/inventory/quarantine" />
            <Tile label="Pending inspection" value={d.totals.pending_inspection} hint="Received, not graded" to="/quality/pending" />
          </div>
          <div className="grid gap-4 lg:grid-cols-[1fr_20rem]">
            <div className="grid min-w-0 gap-4 md:grid-cols-2">
              <GroupTable title="By product" rows={d.by_product} linkTo={(r) => `/inventory/products/${r.key}`} />
              <GroupTable title="By grade" rows={d.by_grade} />
              <GroupTable title="By warehouse" rows={d.by_warehouse} />
              <GroupTable title="By zone" rows={d.by_zone} />
            </div>
            <div className="flex flex-col gap-4">
              <Card className="gap-2 py-4">
                <CardHeader className="px-4"><CardTitle className="text-sm">At a glance</CardTitle></CardHeader>
                <CardContent className="flex flex-col gap-1 px-4 text-sm">
                  <div className="flex justify-between"><span className="text-muted-foreground">Batches in stock</span><span className="tabular font-medium">{d.totals.batches_in_stock}</span></div>
                  <div className="flex justify-between"><span className="text-muted-foreground">Locations in use</span><span className="tabular font-medium">{d.totals.locations_in_use}</span></div>
                  <div className="flex justify-between"><span className="text-muted-foreground">Wastage, last 30 days</span><span className="tabular font-medium text-destructive">{formatKg(d.wastage_applied_30d.kg)}</span></div>
                </CardContent>
              </Card>
              <Card className="gap-2 py-4">
                <CardHeader className="px-4"><CardTitle className="text-sm">Work queues</CardTitle></CardHeader>
                <CardContent className="flex flex-col px-2">
                  <Queue icon={ArrowLeftRight} label="Transfers awaiting approval" count={d.pending.transfers_pending_approval} to="/transfers?status=PENDING_APPROVAL" />
                  <Queue icon={ArrowLeftRight} label="Transfers to execute" count={d.pending.transfers_approved} to="/transfers?status=APPROVED" />
                  <Queue icon={Truck} label="Transfers in transit" count={d.pending.transfers_in_transit} to="/transfers?status=IN_TRANSIT" />
                  <Queue icon={Scale} label="Adjustments awaiting approval" count={d.pending.adjustments_pending_approval} to="/adjustments?status=PENDING_APPROVAL" />
                  <Queue icon={Scale} label="Adjustments to apply" count={d.pending.adjustments_approved} to="/adjustments?status=APPROVED" />
                  <Queue icon={PackageX} label="Wastage awaiting approval" count={d.pending.wastage_pending_approval} to="/wastage?status=PENDING_APPROVAL" />
                  <Queue icon={PackageX} label="Wastage to apply" count={d.pending.wastage_approved} to="/wastage?status=APPROVED" />
                  <Queue icon={ClipboardList} label="Counts in progress" count={d.pending.counts_open} to="/stock-counts" />
                  <Queue icon={ClipboardList} label="Counts awaiting review" count={d.pending.counts_submitted} to="/stock-counts" />
                </CardContent>
              </Card>
            </div>
          </div>
          <Card className="gap-0 overflow-hidden py-0">
            <CardHeader className="flex flex-row items-center justify-between border-b py-3"><CardTitle className="text-sm">Recent movements</CardTitle><Button size="sm" variant="ghost" asChild><Link to="/movements"><FileClock /> Full ledger</Link></Button></CardHeader>
            <MovementsTable rows={d.recent_movements} empty="No stock movements yet." showBatch />
          </Card>
        </div>
      )}
    </>
  )
}

function BucketRow({ label, crates, kg, tone }: { label: string; crates: number; kg: string; tone?: string }) {
  return <div className="flex items-start justify-between gap-3 text-sm"><span className="text-muted-foreground">{label}</span><Qty crates={crates} kg={kg} className={cn('items-end', tone)} /></div>
}

export function ProductStockPage() {
  const { productId } = useParams()
  const navigate = useNavigate()
  const { can } = useAuth()
  const products = useOptions<Product>('/products')
  const product = products.data?.find((p) => p.id === productId)
  const summary = useQuery({ queryKey: ['/inventory/summary', 'product', productId], queryFn: ({ signal }) => api.get<StockSummaryRow[]>('/inventory/summary', { product_id: productId }, signal), enabled: can('inventory.read') })
  const balances = useList<BalanceRow>('/inventory/balances', { product_id: productId, sort: 'estimated_expiry_date', page_size: 200 }, can('inventory.read'))
  if (!can('inventory.read')) return (<><PageHeader title="Product stock" /><AccessDenied /></>)
  const rows = summary.data ?? []
  const tc = product?.track_crates ?? true
  const tk = product?.track_weight ?? true
  const cols: Column<BalanceRow>[] = [
    { key: 'batch', header: 'Batch', cell: (r) => <div><Link className="font-mono text-[13px] text-primary hover:underline" to={`/inventory/batches/${r.batch_id}`} onClick={(e) => e.stopPropagation()}>{r.batch_code}</Link><div className="text-xs text-muted-foreground">{r.grade.name}</div>{r.is_quarantine ? <QuarantineBadge /> : null}</div> },
    { key: 'loc', header: 'Location', cell: (r) => <span className="font-mono text-[13px]">{r.warehouse.code}/{r.location.full_code}</span> },
    { key: 'qty', header: 'On hand', cell: (r) => <Qty crates={tc ? r.crates : null} kg={tk ? r.kg : null} /> },
    { key: 'exp', header: 'Best-before / est.', cell: (r) => <span className="tabular text-xs"><ExpiryText bestBefore={r.supplier_best_before} estimated={r.estimated_expiry_date} /></span>, hideBelow: 'md' },
  ]
  return (
    <>
      <PageHeader title={product?.name ?? 'Product stock'} description={product ? `${product.sku} · stock by warehouse, grade and batch` : undefined} />
      {summary.error ? <ErrorState error={summary.error} /> : !summary.data ? <Skeleton className="h-40 w-full" /> : rows.length === 0 ? <EmptyState title="No stock or pending goods for this product" /> : (
        <div className="mb-4 grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {rows.map((r) => (
            <Card key={r.warehouse.id} className="gap-2 py-4">
              <CardHeader className="px-4"><CardTitle className="text-sm">{r.warehouse.code} · {r.warehouse.name}</CardTitle></CardHeader>
              <CardContent className="flex flex-col gap-2 px-4">
                <BucketRow label="Saleable" crates={r.saleable_crates} kg={r.saleable_kg} tone="text-success" />
                {r.by_grade.map((g) => <BucketRow key={g.grade.id} label={`· ${g.grade.name}`} crates={g.saleable_crates} kg={g.saleable_kg} />)}
                <BucketRow label="Quarantine" crates={r.quarantine_crates} kg={r.quarantine_kg} tone="text-destructive" />
                <BucketRow label="In transit (inbound)" crates={r.in_transit_crates} kg={r.in_transit_kg} />
                <BucketRow label="Awaiting putaway" crates={r.pending_putaway_crates} kg={r.pending_putaway_kg} />
                <BucketRow label="Pending inspection" crates={r.pending_inspection_crates} kg={r.pending_inspection_kg} />
              </CardContent>
            </Card>
          ))}
        </div>
      )}
      <Card className="gap-0 overflow-hidden py-0">
        <CardHeader className="border-b py-3"><CardTitle className="text-sm">Batches in stock (earliest estimated expiry first)</CardTitle></CardHeader>
        <DataTable columns={cols} rows={balances.data?.items} rowKey={(r) => r.id} isLoading={balances.isPending} error={balances.error} onRowClick={(r) => navigate(`/inventory/batches/${r.batch_id}`)} empty={{ title: 'No batches in stock' }} />
      </Card>
    </>
  )
}

function ActionLinks({ b, r }: { b: BatchDetail; r: { location: { id: string } } }) {
  const { can } = useAuth()
  const qs = `?batch_id=${b.id}&location_id=${r.location.id}`
  return (
    <div className="flex flex-wrap justify-end gap-1">
      {can('transfers.request') ? <Button size="sm" variant="outline" asChild><Link to={`/transfers/new${qs}`}><ArrowLeftRight /> Transfer</Link></Button> : null}
      {can('adjustments.request') ? <Button size="sm" variant="outline" asChild><Link to={`/adjustments/new${qs}`}><Scale /> Adjust</Link></Button> : null}
      {can('wastage.record') ? <Button size="sm" variant="outline" asChild><Link to={`/wastage/new${qs}`}><MinusCircle /> Wastage</Link></Button> : null}
    </div>
  )
}

export function BatchStockPage() {
  const { id } = useParams()
  const { can } = useAuth()
  const q = useQuery({ queryKey: ['/batches', id], queryFn: ({ signal }) => api.get<BatchDetail>(`/batches/${id}`, undefined, signal), enabled: can('batches.read') })
  const transfers = useList<Transfer>('/transfers', { batch_id: id, page_size: 50 }, can('inventory.read'))
  if (!can('batches.read')) return (<><PageHeader title="Batch stock" /><AccessDenied /></>)
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />
  if (!q.data) return <Skeleton className="h-96 w-full" />
  const b = q.data
  const tc = b.qty.initial_crates !== null
  const tk = b.qty.initial_kg !== null
  const live = b.balances.filter((x) => x.crates > 0 || Number(x.kg) > 0)
  const open = (transfers.data?.items ?? []).filter((t) => !['COMPLETED', 'REJECTED', 'CANCELLED'].includes(t.status))
  return (
    <>
      <PageHeader title={b.batch_code} description={`${b.product.name} · ${b.grade.name} · received at ${b.warehouse.code}`}
        actions={<div className="flex flex-wrap gap-2"><Button variant="outline" asChild><Link to={`/batches/${b.id}`}><Layers /> Batch record</Link></Button><Button variant="outline" asChild><Link to={`/movements?batch_id=${b.id}`}><FileClock /> Ledger</Link></Button></div>} />
      {b.is_quarantine ? <Banner tone="danger">Rejected batch: held in quarantine, never saleable.</Banner> : null}
      <Card className="mb-4">
        <CardContent>
          <dl className="grid grid-cols-2 gap-4 md:grid-cols-5">
            <Meta label="Accepted / initial"><Qty crates={tc ? b.qty.initial_crates : null} kg={tk ? b.qty.initial_kg : null} /></Meta>
            <Meta label="In locations"><Qty crates={tc ? b.qty.located_crates : null} kg={tk ? b.qty.located_kg : null} className={b.is_quarantine ? 'text-destructive' : 'text-success'} /></Meta>
            <Meta label="In transit"><Qty crates={tc ? b.qty.in_transit_crates : null} kg={tk ? b.qty.in_transit_kg : null} /></Meta>
            <Meta label="Awaiting putaway"><Qty crates={tc ? b.qty.unassigned_crates : null} kg={tk ? b.qty.unassigned_kg : null} /></Meta>
            <Meta label="Best-before / est."><span className="tabular text-xs"><ExpiryText bestBefore={b.dates.supplier_best_before} estimated={b.dates.estimated_expiry_date} /></span></Meta>
          </dl>
        </CardContent>
      </Card>
      <Card className="mb-4 gap-0 overflow-hidden py-0">
        <CardHeader className="border-b py-3"><CardTitle className="text-sm">Where it is</CardTitle></CardHeader>
        {live.length === 0 ? <p className="p-4 text-sm text-muted-foreground">Not in any location.</p> : (
          <Table>
            <TableHeader><TableRow className="hover:bg-transparent"><TableHead>Warehouse / location</TableHead><TableHead>On hand</TableHead><TableHead className="hidden md:table-cell">Updated</TableHead><TableHead /></TableRow></TableHeader>
            <TableBody>
              {live.map((r) => (
                <TableRow key={r.id}>
                  <TableCell><span className="font-mono text-[13px]">{r.warehouse.code} / {r.location.full_code}</span></TableCell>
                  <TableCell><Qty crates={tc ? r.crates : null} kg={tk ? r.kg : null} /></TableCell>
                  <TableCell className="tabular hidden text-xs md:table-cell">{formatDateTime(r.updated_at)}</TableCell>
                  <TableCell><ActionLinks b={b} r={r} /></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Card>
      {open.length ? (
        <Card className="mb-4 gap-0 overflow-hidden py-0">
          <CardHeader className="border-b py-3"><CardTitle className="text-sm">Open transfers</CardTitle></CardHeader>
          <Table>
            <TableBody>
              {open.map((t) => (
                <TableRow key={t.id}>
                  <TableCell><Link className="font-mono text-[13px] text-primary hover:underline" to={`/transfers/${t.id}`}>{t.transfer_number}</Link></TableCell>
                  <TableCell className="font-mono text-xs">{t.source_location.full_code} → {t.dest_warehouse.code}/{t.dest_location.full_code}</TableCell>
                  <TableCell><Qty crates={tc ? t.crates : null} kg={tk ? t.kg : null} /></TableCell>
                  <TableCell><DocStatusBadge status={t.status} /></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Card>
      ) : null}
      <Card className="gap-0 overflow-hidden py-0">
        <CardHeader className="border-b py-3"><CardTitle className="text-sm">Movement history</CardTitle></CardHeader>
        <MovementsTable rows={[...b.movements].reverse()} empty="No movements yet." />
      </Card>
    </>
  )
}

function Indent({ loc, children }: { loc: LocationStock; children: ReactNode }) {
  const depth = loc.location.location_type === 'RACK' ? 1 : loc.location.location_type === 'BIN' ? 2 : 0
  return <div style={{ paddingLeft: `${depth * 1.25}rem` }}>{children}</div>
}

export function LocationStockPage() {
  const { can } = useAuth()
  const navigate = useNavigate()
  const warehouses = useOptions<Warehouse>('/warehouses')
  const [wh, setWh] = useState('')
  const [product, setProduct] = useState(ALL)
  const [grade, setGrade] = useState(ALL)
  const [empty, setEmpty] = useState(false)
  const products = useOptions<Product>('/products')
  const grades = useOptions<Grade>('/product-grades')
  const warehouseId = wh || warehouses.data?.[0]?.id || ''
  const q = useQuery({
    queryKey: ['/inventory/locations', warehouseId, product, grade, empty],
    queryFn: ({ signal }) => api.get<LocationStock[]>('/inventory/locations', { warehouse_id: warehouseId, product_id: opt(product), grade_id: opt(grade), include_empty: empty }, signal),
    enabled: !!warehouseId && can('inventory.read'),
  })
  if (!can('inventory.read')) return (<><PageHeader title="Stock by location" /><AccessDenied /></>)
  return (
    <>
      <PageHeader title="Stock by location" description="Zones and racks show the total of everything below them. Click a location to see its batches." />
      <Card className="gap-0 overflow-hidden py-0">
        <div className="flex flex-col gap-2 border-b p-3 sm:flex-row sm:flex-wrap sm:items-center">
          <WarehouseFilter value={warehouseId} onChange={setWh} allLabel={null} />
          <Select value={product} onValueChange={setProduct}>
            <SelectTrigger className="w-full sm:w-48" aria-label="Product"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value={ALL}>All products</SelectItem>{(products.data ?? []).map((p) => <SelectItem key={p.id} value={p.id}>{p.name}</SelectItem>)}</SelectContent>
          </Select>
          <Select value={grade} onValueChange={setGrade}>
            <SelectTrigger className="w-full sm:w-40" aria-label="Grade"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value={ALL}>All grades</SelectItem>{(grades.data ?? []).map((g) => <SelectItem key={g.id} value={g.id}>{g.name}</SelectItem>)}</SelectContent>
          </Select>
          <label className="flex items-center gap-2 text-sm"><Checkbox checked={empty} onCheckedChange={(v) => setEmpty(v === true)} /> Show empty locations</label>
        </div>
        {q.error ? <ErrorState error={q.error} onRetry={() => void q.refetch()} /> : q.isPending ? <Skeleton className="h-64 w-full" /> : q.data.length === 0 ? <EmptyState title="No stock in this warehouse" /> : (
          <Table>
            <TableHeader><TableRow className="hover:bg-transparent"><TableHead>Location</TableHead><TableHead>Type</TableHead><TableHead className="text-right">Stock</TableHead><TableHead className="text-right">Batches</TableHead></TableRow></TableHeader>
            <TableBody>
              {q.data.map((r) => (
                <TableRow key={r.location.id} className="cursor-pointer" onClick={() => navigate(`/inventory/overview?location_id=${r.location.id}&warehouse_id=${r.warehouse.id}`)}>
                  <TableCell><Indent loc={r}><span className={cn('font-mono text-[13px]', r.location.location_type !== 'BIN' && 'font-semibold')}>{r.location.full_code}</span>{!r.is_active ? <span className="ml-2 text-xs text-muted-foreground">(inactive)</span> : null}{r.location.location_type === 'QUARANTINE' ? <span className="ml-2"><QuarantineBadge /></span> : null}</Indent></TableCell>
                  <TableCell className="text-xs text-muted-foreground">{r.location.location_type.toLowerCase()}</TableCell>
                  <TableCell className="text-right"><Qty crates={r.crates} kg={r.kg} className={cn('items-end', !r.saleable && 'text-destructive')} /></TableCell>
                  <TableCell className="tabular text-right text-sm">{r.batches}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Card>
    </>
  )
}

