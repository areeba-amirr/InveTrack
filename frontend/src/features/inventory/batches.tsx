import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, ChevronRight, Factory, FileText, MapPin, PackageCheck, Printer, ScanLine, ShieldAlert, Tag } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'

import { type Column, DataTable, Pagination } from '@/components/data/DataTable'
import { ListToolbar, SearchInput } from '@/components/data/ListToolbar'
import { AccessDenied, ErrorState } from '@/components/data/states'
import { BarcodeImage, BatchStatusBadge, Qty, QuarantineBadge } from '@/components/inventory/common'
import { useBlobUrl } from '@/lib/blob'
import { PageHeader } from '@/components/PageHeader'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api/client'
import { useList } from '@/lib/api/hooks'
import type { BatchDetail, BatchListItem } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatBusinessDate, formatDateTime } from '@/lib/format'
import { fromGrams, toGrams } from '@/lib/qty'
import { cn } from '@/lib/utils'

const ALL = '__all__'

/** Actual supplied dates vs system estimates are always labelled differently. */
export function ExpiryText({ bestBefore, estimated }: { bestBefore: string | null; estimated: string | null }) {
  if (bestBefore) return <span title="Best-before supplied by the supplier">{formatBusinessDate(bestBefore)} <span className="text-[10px] text-muted-foreground uppercase">supplied</span></span>
  if (estimated) return <span title="Calculated from configured shelf-life rules: an estimate, not a spoilage prediction">~{formatBusinessDate(estimated)} <span className="text-[10px] text-muted-foreground uppercase">est.</span></span>
  return <span className="text-muted-foreground">—</span>
}

export function BatchListPage() {
  const { can } = useAuth()
  const navigate = useNavigate()
  const [q, setQ] = useState('')
  const [status, setStatus] = useState(ALL)
  const [kind, setKind] = useState(ALL)
  const [sort, setSort] = useState('-created_at')
  const [page, setPage] = useState(1)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const list = useList<BatchListItem>('/batches', { q, status: status === ALL ? undefined : status, quarantine: kind === ALL ? undefined : kind === 'quarantine', sort, page, page_size: 25 }, can('batches.read'))
  if (!can('batches.read')) return (<><PageHeader title="Batches" /><AccessDenied /></>)
  const toggle = (id: string) => setSelected((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n })
  const columns: Column<BatchListItem>[] = [
    { key: 'sel', header: '', className: 'w-8', cell: (r) => <span onClick={(e) => e.stopPropagation()}><Checkbox checked={selected.has(r.id)} onCheckedChange={() => toggle(r.id)} aria-label={`Select ${r.batch_code} for labels`} /></span> },
    { key: 'code', header: 'Batch', sortKey: 'batch_code', cell: (r) => <div><div className="font-mono text-[13px] font-medium">{r.batch_code}</div>{r.is_quarantine ? <QuarantineBadge /> : null}</div> },
    { key: 'product', header: 'Product · grade', cell: (r) => <div><div className="font-medium">{r.product.name}</div><div className="text-xs text-muted-foreground">{r.grade.name} · {r.supplier.name}</div></div> },
    { key: 'wh', header: 'Warehouse', cell: (r) => r.warehouse.code, hideBelow: 'lg' },
    { key: 'located', header: 'In locations', cell: (r) => <Qty crates={r.qty.initial_crates === null ? null : r.qty.located_crates} kg={r.qty.initial_kg === null ? null : r.qty.located_kg} />, hideBelow: 'md' },
    { key: 'pending', header: 'Awaiting putaway', cell: (r) => <Qty crates={r.qty.initial_crates === null ? null : r.qty.unassigned_crates} kg={r.qty.initial_kg === null ? null : r.qty.unassigned_kg} />, hideBelow: 'md' },
    { key: 'received', header: 'Received', sortKey: 'received_date', cell: (r) => <span className="tabular text-xs">{formatBusinessDate(r.dates.received_date)}</span>, hideBelow: 'lg' },
    { key: 'expiry', header: 'Best-before / est.', sortKey: 'estimated_expiry_date', cell: (r) => <span className="tabular text-xs"><ExpiryText bestBefore={r.dates.supplier_best_before} estimated={r.dates.estimated_expiry_date} /></span>, hideBelow: 'sm' },
    { key: 'status', header: 'Status', sortKey: 'status', cell: (r) => <BatchStatusBadge status={r.status} quarantine={r.is_quarantine} /> },
  ]
  return (
    <>
      <PageHeader
        title="Batches"
        description="Traceable lots created by quality inspection. Only put-away, non-quarantine quantities are saleable stock."
        actions={<Button disabled={selected.size === 0} onClick={() => navigate(`/batches/labels?ids=${[...selected].join(',')}`)}><Printer /> Print labels{selected.size ? ` (${selected.size})` : ''}</Button>}
      />
      <Card className="gap-0 overflow-hidden py-0">
        <ListToolbar>
          <SearchInput value={q} onChange={(v) => { setQ(v); setPage(1) }} placeholder="Batch code or GRN number" />
          <Select value={status} onValueChange={(v) => { setStatus(v); setPage(1) }}>
            <SelectTrigger className="w-full sm:w-48" aria-label="Status"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>All statuses</SelectItem>
              <SelectItem value="PENDING_PUTAWAY">Awaiting putaway</SelectItem>
              <SelectItem value="PARTIALLY_PUT_AWAY">Partially put away</SelectItem>
              <SelectItem value="PUT_AWAY">Put away</SelectItem>
            </SelectContent>
          </Select>
          <Select value={kind} onValueChange={(v) => { setKind(v); setPage(1) }}>
            <SelectTrigger className="w-full sm:w-44" aria-label="Accepted or quarantine"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>Accepted &amp; quarantine</SelectItem>
              <SelectItem value="accepted">Accepted only</SelectItem>
              <SelectItem value="quarantine">Quarantine only</SelectItem>
            </SelectContent>
          </Select>
        </ListToolbar>
        <DataTable columns={columns} rows={list.data?.items} rowKey={(r) => r.id} isLoading={list.isPending} error={list.error}
          onRetry={() => void list.refetch()} onRowClick={(r) => navigate(`/batches/${r.id}`)} sort={sort}
          onSort={(s) => { setSort(s); setPage(1) }} empty={{ title: 'No batches found', description: 'Batches are created when a quality inspection is completed.' }} />
        {list.data && list.data.total > 0 ? <Pagination page={page} pageSize={25} total={list.data.total} onPage={setPage} /> : null}
      </Card>
    </>
  )
}

function useBatch(id: string | undefined) {
  return useQuery({ queryKey: ['/batches', id], queryFn: ({ signal }) => api.get<BatchDetail>(`/batches/${id}`, undefined, signal), enabled: !!id })
}

function M({ label, children }: { label: string; children: React.ReactNode }) {
  return <div className="flex flex-col gap-0.5"><dt className="text-xs text-muted-foreground">{label}</dt><dd className="text-sm font-medium">{children}</dd></div>
}

export function BatchDetailPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const q = useBatch(id)
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />
  if (!q.data) return <Skeleton className="h-96 w-full" />
  const b = q.data
  const tracksC = b.qty.initial_crates !== null
  const tracksK = b.qty.initial_kg !== null
  return (
    <>
      <PageHeader
        title={b.batch_code}
        description={`${b.product.name} · ${b.grade.name} · ${b.supplier.name} → ${b.warehouse.code}`}
        actions={
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => navigate(-1)}><ArrowLeft /> Back</Button>
            <Button variant="outline" asChild><Link to={`/batches/${b.id}/trace`}><ScanLine /> Traceability</Link></Button>
            <Button variant="outline" asChild><Link to={`/batches/labels?ids=${b.id}`}><Printer /> Label</Link></Button>
            {b.actions.includes('putaway') ? <Button asChild><Link to={`/putaway/${b.id}`}><PackageCheck /> {b.is_quarantine ? 'Place in quarantine' : 'Put away'}</Link></Button> : null}
          </div>
        }
      />
      {b.is_quarantine ? (
        <p className="mb-4 flex items-center gap-2 rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive">
          <ShieldAlert className="size-4" /> Rejected at inspection ({b.inspection.rejection_reason}). Quarantine stock is never saleable or available for customer orders.
        </p>
      ) : null}
      <div className="grid gap-4 xl:grid-cols-[1fr_18rem]">
        <div className="flex min-w-0 flex-col gap-4">
          <Card>
            <CardContent>
              <dl className="grid grid-cols-2 gap-4 md:grid-cols-4">
                <M label="Status"><BatchStatusBadge status={b.status} quarantine={b.is_quarantine} /></M>
                <M label="Accepted at inspection"><Qty crates={b.qty.initial_crates} kg={b.qty.initial_kg} /></M>
                <M label="In locations"><Qty crates={tracksC ? b.qty.located_crates : null} kg={tracksK ? b.qty.located_kg : null} /></M>
                <M label="Awaiting putaway (not stock)"><Qty crates={tracksC ? b.qty.unassigned_crates : null} kg={tracksK ? b.qty.unassigned_kg : null} /></M>
                <M label="Received">{formatBusinessDate(b.dates.received_date)}</M>
                <M label="Harvest date (supplied)">{formatBusinessDate(b.dates.harvest_date) ?? '—'}</M>
                <M label="Best-before (supplied)">{formatBusinessDate(b.dates.supplier_best_before) ?? '—'}</M>
                <M label="Estimated expiry">
                  {b.dates.estimated_expiry_date ? <span title="Estimate from configured shelf-life rules, not a spoilage prediction">~{formatBusinessDate(b.dates.estimated_expiry_date)}<span className="block text-xs font-normal text-muted-foreground">estimate · {b.dates.shelf_life_value} {b.dates.shelf_life_unit?.toLowerCase()} rule</span></span> : <span className="text-muted-foreground">No shelf-life rule configured</span>}
                </M>
              </dl>
            </CardContent>
          </Card>
          <Card className="gap-0 overflow-hidden py-0">
            <CardHeader className="border-b py-4"><CardTitle className="text-base">Locations</CardTitle></CardHeader>
            {b.balances.length === 0 ? <p className="px-4 py-6 text-center text-sm text-muted-foreground">Not yet put away.</p> : (
              <Table>
                <TableHeader><TableRow className="hover:bg-transparent"><TableHead>Location</TableHead><TableHead>Quantity</TableHead><TableHead>Stock type</TableHead></TableRow></TableHeader>
                <TableBody>{b.balances.map((x) => (
                  <TableRow key={x.id}><TableCell className="font-mono text-[13px]">{x.location.full_code}</TableCell><TableCell><Qty crates={tracksC ? x.crates : null} kg={tracksK ? x.kg : null} /></TableCell><TableCell>{x.saleable ? <span className="text-xs font-medium text-success">Saleable</span> : <QuarantineBadge />}</TableCell></TableRow>
                ))}</TableBody>
              </Table>
            )}
          </Card>
          <Card className="gap-0 overflow-hidden py-0">
            <CardHeader className="border-b py-4"><CardTitle className="text-base">Stock ledger</CardTitle></CardHeader>
            {b.movements.length === 0 ? <p className="px-4 py-6 text-center text-sm text-muted-foreground">No movements yet. Stock starts at putaway.</p> : (
              <Table>
                <TableHeader><TableRow className="hover:bg-transparent"><TableHead>When (PKT)</TableHead><TableHead>Type</TableHead><TableHead>Location</TableHead><TableHead>Change</TableHead><TableHead className="hidden md:table-cell">Balance after</TableHead><TableHead className="hidden lg:table-cell">By</TableHead></TableRow></TableHeader>
                <TableBody>{b.movements.map((m) => (
                  <TableRow key={m.id}>
                    <TableCell className="tabular text-xs whitespace-nowrap">{formatDateTime(m.occurred_at)}</TableCell>
                    <TableCell className="text-xs">{m.movement_type === 'PUTAWAY' ? 'Putaway' : 'Quarantine placement'}</TableCell>
                    <TableCell className="font-mono text-xs">{m.location.full_code}</TableCell>
                    <TableCell><Qty crates={tracksC ? m.crates_delta : null} kg={tracksK ? m.kg_delta : null} className="text-success" /></TableCell>
                    <TableCell className="hidden md:table-cell"><Qty crates={tracksC ? m.balance_after_crates : null} kg={tracksK ? m.balance_after_kg : null} /></TableCell>
                    <TableCell className="hidden text-xs lg:table-cell">{m.actor?.full_name}</TableCell>
                  </TableRow>
                ))}</TableBody>
              </Table>
            )}
            <p className="border-t px-4 py-2 text-xs text-muted-foreground">Append-only: entries are never edited or deleted.</p>
          </Card>
        </div>
        <Card className="h-fit">
          <CardHeader><CardTitle className="text-base">Identification</CardTitle></CardHeader>
          <CardContent className="flex flex-col items-center gap-3">
            <BarcodeImage batchId={b.id} symbology="qr" className="size-40" alt={`QR code for ${b.batch_code}`} />
            <BarcodeImage batchId={b.id} symbology="code128" className="h-20 w-full object-contain" alt={`Code 128 barcode for ${b.batch_code}`} />
            <p className="text-center text-xs text-muted-foreground">Encodes only the batch code. A scan identifies the batch; it does not verify the physical quantity.</p>
          </CardContent>
        </Card>
      </div>
    </>
  )
}

function TraceStep({ icon: Icon, title, to, children }: { icon: typeof Tag; title: string; to?: string; children: React.ReactNode }) {
  return (
    <li className="relative flex gap-3 pb-6 last:pb-0">
      <span className="absolute top-8 bottom-0 left-4 w-px bg-border last:hidden" aria-hidden />
      <span className="grid size-8 shrink-0 place-items-center rounded-full border bg-background"><Icon className="size-4 text-primary" /></span>
      <div className="min-w-0 flex-1 rounded-md border p-3">
        <div className="mb-1 flex items-center justify-between gap-2">
          <span className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">{title}</span>
          {to ? <Link to={to} className="inline-flex items-center text-xs text-primary hover:underline">Open <ChevronRight className="size-3" /></Link> : null}
        </div>
        <div className="text-sm">{children}</div>
      </div>
    </li>
  )
}

export function BatchTracePage() {
  const { id } = useParams()
  const q = useBatch(id)
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />
  if (!q.data) return <Skeleton className="h-96 w-full" />
  const b = q.data
  const C = (c: number | null | undefined, k: string | null | undefined) => <Qty crates={c} kg={k} className="inline-flex" />
  return (
    <>
      <PageHeader title={`Traceability · ${b.batch_code}`} description="Backward trace from this batch to its source. Customer (forward) traceability arrives with dispatch." actions={<Button variant="outline" asChild><Link to={`/batches/${b.id}`}><ArrowLeft /> Batch</Link></Button>} />
      <Card className="max-w-3xl">
        <CardContent>
          <ol>
            <TraceStep icon={Tag} title="Batch" to={`/batches/${b.id}`}>
              <div className="font-mono font-medium">{b.batch_code}</div>
              <div>{b.product.name} · {b.grade.name} {b.is_quarantine ? <QuarantineBadge /> : null}</div>
              <div className="mt-1 grid grid-cols-2 gap-2 text-xs"><span>Accepted: {C(b.qty.initial_crates, b.qty.initial_kg)}</span><span>Current: {C(b.qty.initial_crates === null ? null : b.qty.located_crates + b.qty.unassigned_crates, b.qty.initial_kg === null ? null : fromGrams(toGrams(b.qty.located_kg) + toGrams(b.qty.unassigned_kg)))}</span></div>
            </TraceStep>
            <TraceStep icon={MapPin} title="Locations">
              {b.balances.length ? b.balances.map((x) => <div key={x.id} className="flex justify-between gap-2"><span className="font-mono text-xs">{x.location.full_code}</span>{C(b.qty.initial_crates === null ? null : x.crates, b.qty.initial_kg === null ? null : x.kg)}</div>) : <span className="text-muted-foreground">Not yet put away</span>}
            </TraceStep>
            <TraceStep icon={ScanLine} title="Quality inspection" to={`/quality/inspections/${b.inspection.id}`}>
              <div className="font-mono">{b.inspection.inspection_number}</div>
              <div className="text-xs text-muted-foreground">{formatDateTime(b.inspection.inspected_at)} · {b.inspection.inspector?.full_name}</div>
              <div className="mt-1 grid grid-cols-2 gap-2 text-xs"><span>Accepted: {C(b.qty.initial_crates === null ? null : b.inspection.accepted_crates, b.qty.initial_kg === null ? null : b.inspection.accepted_kg)}</span><span className="text-destructive">Rejected: {C(b.qty.initial_crates === null ? null : b.inspection.rejected_crates, b.qty.initial_kg === null ? null : b.inspection.rejected_kg)}</span></div>
              {b.inspection.observations ? <p className="mt-1 text-xs text-muted-foreground italic">{b.inspection.observations}</p> : null}
            </TraceStep>
            <TraceStep icon={FileText} title="Goods receiving note" to={`/receiving/${b.grn.id}`}>
              <div className="font-mono">{b.grn.grn_number} · line {b.grn.line_no}</div>
              <div className="text-xs text-muted-foreground">Received {formatDateTime(b.grn.received_at)}{b.grn.delivery_reference ? ` · ref. ${b.grn.delivery_reference}` : ''}</div>
              <div className="mt-1 text-xs">Received: {C(b.grn.received_crates, b.grn.received_net_kg)} <span className="text-muted-foreground">({b.grn.weight_method === 'GROSS_TARE' ? 'weighed gross − tare' : 'net recorded'})</span></div>
            </TraceStep>
            <TraceStep icon={FileText} title="Purchase order" to={`/purchase-orders/${b.purchase_order.id}`}>
              <div className="font-mono">{b.purchase_order.po_number} · line {b.purchase_order.line_no}</div>
              <div className="text-xs">Ordered {formatBusinessDate(b.purchase_order.order_date)}: {C(b.purchase_order.ordered_crates, b.purchase_order.ordered_kg)}</div>
            </TraceStep>
            <TraceStep icon={Factory} title="Supplier"><div className="font-medium">{b.supplier.name}</div><div className="font-mono text-xs text-muted-foreground">{b.supplier.code}</div></TraceStep>
          </ol>
        </CardContent>
      </Card>
    </>
  )
}

export function LabelPreviewPage() {
  const [params, setParams] = useSearchParams()
  const { can } = useAuth()
  const ids = params.get('ids') ?? ''
  const copies = Math.min(20, Math.max(1, Number(params.get('copies') ?? 1) || 1))
  const pdf = useBlobUrl(ids && can('batches.read') ? '/batches/labels.pdf' : null, { ids, copies })
  if (!can('batches.read')) return (<><PageHeader title="Batch labels" /><AccessDenied /></>)
  const count = ids ? ids.split(',').filter(Boolean).length : 0
  const print = () => {
    if (!pdf.url) return
    const w = window.open(pdf.url, '_blank')
    if (!w) window.location.href = pdf.url // pop-up blocked: open in this tab
  }
  return (
    <>
      <PageHeader
        title="Batch labels"
        description={`${count} batch(es) × ${copies} cop${copies === 1 ? 'y' : 'ies'} · 100 × 60 mm, one label per page. Print on plain or label printers.`}
        actions={
          <div className="flex items-end gap-2">
            <div className="flex flex-col gap-1"><Label htmlFor="copies" className="text-xs">Copies each</Label>
              <Input id="copies" type="number" min={1} max={20} value={copies} onChange={(e) => setParams({ ids, copies: String(Math.min(20, Math.max(1, Number(e.target.value) || 1))) })} className="w-24" /></div>
            <Button onClick={print} disabled={!pdf.url}><Printer /> Open &amp; print PDF</Button>
          </div>
        }
      />
      {!ids ? <p className="text-sm text-muted-foreground">Select batches on the <Link className="text-primary underline" to="/batches">Batches</Link> page to print labels.</p> : pdf.error ? <ErrorState error={pdf.error} /> : (
        <Card className="overflow-hidden p-0">
          {pdf.url ? <iframe title="Label print preview" src={pdf.url} className={cn('h-[70vh] w-full bg-muted')} /> : <Skeleton className="h-[70vh] w-full" />}
        </Card>
      )}
    </>
  )
}
