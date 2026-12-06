import { useQuery } from '@tanstack/react-query'
import { Loader2, ScanBarcode, ShieldAlert } from 'lucide-react'
import { useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router'

import { type Column, DataTable, Pagination } from '@/components/data/DataTable'
import { SearchInput } from '@/components/data/ListToolbar'
import { AccessDenied, EmptyState, ErrorState } from '@/components/data/states'
import { BatchStatusBadge, Qty, QuarantineBadge } from '@/components/inventory/common'
import { WarehouseFilter } from '@/components/inventory/stockops'
import { PageHeader } from '@/components/PageHeader'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api, ApiError } from '@/lib/api/client'
import { useList, useOptions } from '@/lib/api/hooks'
import type { BalanceRow, BatchListItem, BatchLookup, Grade, Location, Page, Product, StockSummaryRow } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { errorMessage } from '@/lib/forms'
import { fromGrams, toGrams } from '@/lib/qty'
import { ALL, opt } from '@/lib/stockops'

import { ExpiryText } from './batches'

export function InventoryOverviewPage() {
  const { can } = useAuth()
  const [params, setParams] = useSearchParams()
  const wh = params.get('warehouse_id') ?? ALL
  const location = params.get('location_id') ?? ALL
  const [product, setProduct] = useState(ALL)
  const [grade, setGrade] = useState(ALL)
  const [status, setStatus] = useState<'saleable' | 'quarantine' | 'all'>('saleable')
  const [expiry, setExpiry] = useState('')
  const [q, setQ] = useState('')
  const [page, setPage] = useState(1)
  const [sort, setSort] = useState('location')
  const products = useOptions<Product>('/products')
  const grades = useOptions<Grade>('/product-grades')
  const locations = useQuery({
    queryKey: ['/locations', 'overview', wh],
    queryFn: ({ signal }) => api.get<Page<Location>>('/locations', { warehouse_id: wh, page_size: 500 }, signal),
    enabled: wh !== ALL && can('locations.read'),
  })
  const setParam = (key: string, v: string) => {
    const next = new URLSearchParams(params)
    if (v === ALL) next.delete(key)
    else next.set(key, v)
    if (key === 'warehouse_id') next.delete('location_id')
    setParams(next)
    setPage(1)
  }
  const summary = useQuery({ queryKey: ['/inventory/summary', wh, product], queryFn: ({ signal }) => api.get<StockSummaryRow[]>('/inventory/summary', { warehouse_id: opt(wh), product_id: opt(product) }, signal), enabled: can('inventory.read') })
  const balances = useList<BalanceRow>('/inventory/balances', {
    q, warehouse_id: opt(wh), product_id: opt(product), grade_id: opt(grade), location_id: opt(location),
    quarantine: status === 'all' ? undefined : status === 'quarantine', expiry_before: expiry || undefined, sort, page, page_size: 50,
  }, can('inventory.read'))
  if (!can('inventory.read')) return (<><PageHeader title="Stock overview" /><AccessDenied /></>)
  const t = (r: StockSummaryRow) => ({ c: r.product.track_crates, k: r.product.track_weight })
  const cols: Column<BalanceRow>[] = [
    { key: 'loc', header: 'Location', sortKey: 'location', cell: (r) => <span className="font-mono text-[13px]">{r.location.full_code}</span> },
    { key: 'batch', header: 'Batch', sortKey: 'batch_code', cell: (r) => <div><Link className="font-mono text-[13px] text-primary hover:underline" to={`/inventory/batches/${r.batch_id}`} onClick={(e) => e.stopPropagation()}>{r.batch_code}</Link>{r.is_quarantine ? <div><QuarantineBadge /></div> : null}</div> },
    { key: 'product', header: 'Product · grade', cell: (r) => <div><Link className="font-medium hover:underline" to={`/inventory/products/${r.product.id}`} onClick={(e) => e.stopPropagation()}>{r.product.name}</Link><div className="text-xs text-muted-foreground">{r.grade.name}</div></div> },
    { key: 'qty', header: 'On hand', sortKey: 'kg', cell: (r) => <Qty crates={r.product.track_crates ? r.crates : null} kg={r.product.track_weight ? r.kg : null} className={r.is_quarantine ? 'text-destructive' : ''} /> },
    { key: 'exp', header: 'Best-before / est.', sortKey: 'estimated_expiry_date', cell: (r) => <span className="tabular text-xs"><ExpiryText bestBefore={r.supplier_best_before} estimated={r.estimated_expiry_date} /></span>, hideBelow: 'md' },
    { key: 'wh', header: 'Warehouse', cell: (r) => r.warehouse.code, hideBelow: 'lg' },
  ]
  return (
    <>
      <PageHeader title="Stock overview" description="Saleable stock is accepted batches in bins. Pending, in-transit and quarantine quantities are separate buckets and are never saleable."
        actions={<WarehouseFilter value={wh} onChange={(v) => setParam('warehouse_id', v)} />} />
      <Card className="mb-6 gap-0 overflow-hidden py-0">
        {summary.error ? <ErrorState error={summary.error} onRetry={() => void summary.refetch()} /> : summary.isPending ? <Skeleton className="h-40 w-full" /> : summary.data.length === 0 ? (
          <EmptyState title="No stock or pending goods yet" description="Quantities appear here once goods are received, inspected and put away." />
        ) : (
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead>Product</TableHead>
                <TableHead className="text-success">Saleable</TableHead>
                <TableHead className="hidden md:table-cell">By grade (saleable)</TableHead>
                <TableHead className="hidden sm:table-cell">In transit (inbound)</TableHead>
                <TableHead>Awaiting putaway</TableHead>
                <TableHead className="hidden sm:table-cell">Pending inspection</TableHead>
                <TableHead className="text-destructive" title="Placed in quarantine + awaiting placement">Quarantine</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {summary.data.map((r) => (
                <TableRow key={`${r.warehouse.id}-${r.product.id}`} className="align-top">
                  <TableCell><Link className="font-medium hover:underline" to={`/inventory/products/${r.product.id}`}>{r.product.name}</Link><div className="text-xs text-muted-foreground">{r.warehouse.code}</div></TableCell>
                  <TableCell><Qty crates={t(r).c ? r.saleable_crates : null} kg={t(r).k ? r.saleable_kg : null} className="text-success" /></TableCell>
                  <TableCell className="hidden md:table-cell">{r.by_grade.length ? r.by_grade.map((g) => <div key={g.grade.id} className="flex justify-between gap-3 text-xs"><span>{g.grade.name}</span><Qty crates={t(r).c ? g.saleable_crates : null} kg={t(r).k ? g.saleable_kg : null} className="items-end" /></div>) : <span className="text-xs text-muted-foreground">—</span>}</TableCell>
                  <TableCell className="hidden sm:table-cell"><Qty crates={t(r).c ? r.in_transit_crates : null} kg={t(r).k ? r.in_transit_kg : null} /></TableCell>
                  <TableCell><Qty crates={t(r).c ? r.pending_putaway_crates : null} kg={t(r).k ? r.pending_putaway_kg : null} /></TableCell>
                  <TableCell className="hidden sm:table-cell"><Qty crates={t(r).c ? r.pending_inspection_crates : null} kg={t(r).k ? r.pending_inspection_kg : null} /></TableCell>
                  <TableCell><Qty crates={t(r).c ? r.quarantine_crates + r.pending_quarantine_crates : null} kg={t(r).k ? fromGrams(toGrams(r.quarantine_kg) + toGrams(r.pending_quarantine_kg)) : null} className="text-destructive" /></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Card>
      <Card className="gap-0 overflow-hidden py-0">
        <div className="flex flex-col gap-2 border-b p-3 sm:flex-row sm:flex-wrap sm:items-center">
          <SearchInput value={q} onChange={(v) => { setQ(v); setPage(1) }} placeholder="Batch code or location" />
          <Select value={status} onValueChange={(v) => { setStatus(v as typeof status); setPage(1) }}>
            <SelectTrigger className="w-full sm:w-40" aria-label="Status"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value="saleable">Saleable</SelectItem><SelectItem value="quarantine">Quarantine</SelectItem><SelectItem value="all">All stock</SelectItem></SelectContent>
          </Select>
          <Select value={product} onValueChange={(v) => { setProduct(v); setPage(1) }}>
            <SelectTrigger className="w-full sm:w-44" aria-label="Product"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value={ALL}>All products</SelectItem>{(products.data ?? []).map((p) => <SelectItem key={p.id} value={p.id}>{p.name}</SelectItem>)}</SelectContent>
          </Select>
          <Select value={grade} onValueChange={(v) => { setGrade(v); setPage(1) }}>
            <SelectTrigger className="w-full sm:w-36" aria-label="Grade"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value={ALL}>All grades</SelectItem>{(grades.data ?? []).map((g) => <SelectItem key={g.id} value={g.id}>{g.name}</SelectItem>)}</SelectContent>
          </Select>
          <Select value={location} onValueChange={(v) => setParam('location_id', v)} disabled={wh === ALL}>
            <SelectTrigger className="w-full sm:w-48" aria-label="Zone, rack or bin"><SelectValue placeholder="Zone / rack / bin" /></SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>{wh === ALL ? 'Pick a warehouse first' : 'All locations'}</SelectItem>
              {(locations.data?.items ?? []).map((l) => <SelectItem key={l.id} value={l.id}>{l.full_code} · {l.location_type.toLowerCase()}</SelectItem>)}
            </SelectContent>
          </Select>
          <label className="flex items-center gap-1.5 text-xs text-muted-foreground">Expires by<Input type="date" value={expiry} onChange={(e) => { setExpiry(e.target.value); setPage(1) }} className="w-36" aria-label="Estimated expiry on or before" /></label>
        </div>
        <DataTable columns={cols} rows={balances.data?.items} rowKey={(r) => r.id} isLoading={balances.isPending} error={balances.error} onRetry={() => void balances.refetch()} sort={sort} onSort={setSort} empty={{ title: 'No stock matches these filters' }} />
        {balances.data && balances.data.total > 0 ? <Pagination page={page} pageSize={50} total={balances.data.total} onPage={setPage} /> : null}
      </Card>
    </>
  )
}

export function QuarantinePage() {
  const { can } = useAuth()
  const navigate = useNavigate()
  const [wh, setWh] = useState(ALL)
  const placed = useList<BalanceRow>('/inventory/balances', { quarantine: true, warehouse_id: wh === ALL ? undefined : wh, page_size: 200 }, can('inventory.read'))
  const pending = useList<BatchListItem>('/batches', { quarantine: true, pending_putaway: true, warehouse_id: wh === ALL ? undefined : wh, page_size: 200 }, can('batches.read'))
  if (!can('inventory.read')) return (<><PageHeader title="Quarantine stock" /><AccessDenied /></>)
  const cols: Column<BalanceRow>[] = [
    { key: 'loc', header: 'Quarantine area', cell: (r) => <span className="font-mono text-[13px]">{r.location.full_code}</span> },
    { key: 'batch', header: 'Batch', cell: (r) => <span className="font-mono text-[13px]">{r.batch_code}</span> },
    { key: 'product', header: 'Product', cell: (r) => r.product.name },
    { key: 'qty', header: 'Quantity', cell: (r) => <Qty crates={r.product.track_crates ? r.crates : null} kg={r.product.track_weight ? r.kg : null} className="text-destructive" /> },
    { key: 'wh', header: 'Warehouse', cell: (r) => r.warehouse.code, hideBelow: 'md' },
  ]
  const pcols: Column<BatchListItem>[] = [
    { key: 'batch', header: 'Batch', cell: (r) => <span className="font-mono text-[13px]">{r.batch_code}</span> },
    { key: 'product', header: 'Product', cell: (r) => r.product.name },
    { key: 'qty', header: 'Not yet placed', cell: (r) => <Qty crates={r.qty.initial_crates === null ? null : r.qty.unassigned_crates} kg={r.qty.initial_kg === null ? null : r.qty.unassigned_kg} /> },
    { key: 'status', header: 'Status', cell: (r) => <BatchStatusBadge status={r.status} quarantine /> },
  ]
  return (
    <>
      <PageHeader title="Quarantine stock" description="Rejected goods. Never saleable and never available for customer allocation. Supplier returns and disposal arrive in a later phase." actions={<WarehouseFilter value={wh} onChange={setWh} />} />
      <p className="mb-4 flex items-center gap-2 rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive"><ShieldAlert className="size-4" /> Quarantine balances are excluded from saleable inventory.</p>
      <Card className="mb-6 gap-0 overflow-hidden py-0">
        <DataTable columns={cols} rows={placed.data?.items} rowKey={(r) => r.id} isLoading={placed.isPending} error={placed.error} onRetry={() => void placed.refetch()} onRowClick={(r) => navigate(`/batches/${r.batch_id}`)} empty={{ title: 'Nothing in quarantine areas' }} />
      </Card>
      <h3 className="mb-2 text-sm font-semibold">Rejected batches awaiting quarantine placement</h3>
      <Card className="gap-0 overflow-hidden py-0">
        <DataTable columns={pcols} rows={pending.data?.items} rowKey={(r) => r.id} isLoading={pending.isPending} error={pending.error} onRetry={() => void pending.refetch()} onRowClick={(r) => navigate(can('putaway.manage') ? `/putaway/${r.id}` : `/batches/${r.id}`)} empty={{ title: 'No rejected batches awaiting placement' }} />
      </Card>
    </>
  )
}

/** Batch lookup for USB scanners (keyboard wedge: types the code and presses Enter) or typing. */
export function ScannerPage() {
  const { can } = useAuth()
  const inputRef = useRef<HTMLInputElement>(null)
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [found, setFound] = useState<BatchLookup | null>(null)
  const [error, setError] = useState<string | null>(null)
  if (!can('batches.read')) return (<><PageHeader title="Scan batch" /><AccessDenied /></>)
  const lookup = async () => {
    const value = code.trim()
    if (!value) return
    setBusy(true)
    setError(null)
    try {
      setFound(await api.get<BatchLookup>('/batches/lookup', { code: value }))
    } catch (err) {
      setFound(null)
      setError(err instanceof ApiError && err.status === 404 ? `No batch found for “${value}”. Check the label or type the code manually.` : errorMessage(err))
    } finally {
      setBusy(false)
      setCode('')
      inputRef.current?.focus()
    }
  }
  return (
    <>
      <PageHeader title="Scan batch" description="Scan a batch label with a USB scanner, or type the code and press Enter. A scan identifies the batch; it does not count its contents." />
      <Card className="max-w-xl">
        <CardContent className="flex flex-col gap-4">
          <form onSubmit={(e) => { e.preventDefault(); void lookup() }} className="flex gap-2">
            <div className="relative flex-1">
              <ScanBarcode className="pointer-events-none absolute top-1/2 left-3 size-5 -translate-y-1/2 text-muted-foreground" />
              <Input ref={inputRef} autoFocus value={code} onChange={(e) => setCode(e.target.value)} placeholder="Scan or type batch code" className="h-11 pl-10 font-mono text-base" aria-label="Batch code" autoComplete="off" spellCheck={false} />
            </div>
            <Button type="submit" className="h-11" disabled={busy || !code.trim()}>{busy ? <Loader2 className="animate-spin" /> : null} Look up</Button>
          </form>
          {error ? <p className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive" role="alert">{error}</p> : null}
          {found ? (
            <div className="rounded-md border p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-mono text-lg font-semibold">{found.batch_code}</span>
                <BatchStatusBadge status={found.status} quarantine={found.is_quarantine} />
              </div>
              <p className="mt-1 text-sm">{found.product.name} · {found.grade.name} · {found.warehouse.code}</p>
              {found.is_quarantine ? <div className="mt-2"><QuarantineBadge /></div> : null}
              <div className="mt-3 flex flex-wrap gap-2">
                <Button size="sm" asChild><Link to={`/batches/${found.id}`}>Open batch</Link></Button>
                <Button size="sm" variant="outline" asChild><Link to={`/batches/${found.id}/trace`}>Traceability</Link></Button>
                {can('putaway.manage') && found.status !== 'PUT_AWAY' ? <Button size="sm" variant="outline" asChild><Link to={`/putaway/${found.id}`}>Put away</Link></Button> : null}
              </div>
            </div>
          ) : null}
        </CardContent>
      </Card>
    </>
  )
}
