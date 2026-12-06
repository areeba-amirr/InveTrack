/**
 * Offline Work pages (Phase 7). They work the same online and offline: everything is read
 * from the on-device cache and every action is QUEUED as a transaction that the server
 * validates on synchronization. Nothing here changes server data directly, and nothing here
 * claims a result before the server has accepted it.
 */

import { CheckCircle2, PackageCheck, Save, ScanLine, Search, XCircle } from 'lucide-react'
import { type FormEvent, type ReactNode, useMemo, useState } from 'react'
import { Link } from 'react-router'
import { toast } from 'sonner'

import { EmptyState } from '@/components/data/states'
import { CodeText } from '@/components/data/StatusBadge'
import { Pill } from '@/components/inventory/common'
import { CacheAge, LocalStatusBadge, OfflineGate, StaleStockNotice } from '@/components/offline/common'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import type { ExceptionType, OffBatch, OffLocation, OpType, PickingTask, PickLine } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatBusinessDate } from '@/lib/format'
import { errorMessage } from '@/lib/forms'
import { useCacheMeta, useLive, useOffline } from '@/lib/offline/context'
import type { OutboxItem, UserDb } from '@/lib/offline/db'
import { reserveBatchCodes } from '@/lib/offline/device'
import { normalizeCode } from '@/lib/offline/labels'
import { enqueue, type NewOperation } from '@/lib/offline/outbox'
import { formatCrates, formatKg } from '@/lib/qty'
import { cn } from '@/lib/utils'

// ------------------------------------------------------------------ helpers

const KG_RE = /^\d{1,9}(\.\d{1,3})?$/
const isKg = (s: string) => KG_RE.test(s.trim())
const toInt = (s: string) => (s.trim() === '' ? 0 : Number.parseInt(s, 10))
const toMilli = (s: string) => (isKg(s) ? Math.round(Number.parseFloat(s) * 1000) : 0)
const fromMilli = (n: number) => (n / 1000).toFixed(3)

function Select({ id, value, onChange, children, className }: { id?: string; value: string; onChange: (v: string) => void; children: ReactNode; className?: string }) {
  return (
    <select id={id} value={value} onChange={(e) => onChange(e.target.value)}
      className={cn('h-9 w-full rounded-md border border-input bg-transparent px-2 text-sm shadow-xs outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 dark:bg-input/30', className)}>
      {children}
    </select>
  )
}

/** Label + control. Without `htmlFor` the control is wrapped in the <label>, so every input
 *  has an accessible name either way. */
function Field({ label, htmlFor, children, hint }: { label: string; htmlFor?: string; children: ReactNode; hint?: string }) {
  const note = hint ? <span className="text-[11px] text-muted-foreground">{hint}</span> : null
  if (!htmlFor) {
    return (
      <label className="flex flex-col gap-1">
        <span className="text-xs leading-none font-medium">{label}</span>
        {children}
        {note}
      </label>
    )
  }
  return (
    <div className="flex flex-col gap-1">
      <Label htmlFor={htmlFor} className="text-xs">{label}</Label>
      {children}
      {note}
    </div>
  )
}

function useSave() {
  const { user } = useAuth()
  const { sync } = useOffline()
  const [busy, setBusy] = useState(false)
  const save = async (op: NewOperation, done: string): Promise<OutboxItem | null> => {
    if (!user) return null
    setBusy(true)
    try {
      const item = await enqueue(user.id, op)
      toast.success(done, { description: 'Saved on this device. It is sent to the server for validation when you are online.' })
      if (navigator.onLine) void sync({ trigger: 'enqueue' })
      return item
    } catch (err) {
      toast.error(errorMessage(err))
      return null
    } finally {
      setBusy(false)
    }
  }
  return { save, busy }
}

/** Queue items of given types that the server has not refused (still relevant locally). */
function useOps(db: UserDb | null, types: OpType[]) {
  return useLive(async () => (db ? (await db.outbox.where('opType').anyOf(types).toArray()).filter((o) => o.status !== 'REJECTED' && o.status !== 'CONFLICT').sort((a, b) => a.seq - b.seq) : []), [db, types.join()], [] as OutboxItem[])
}

function RecentOps({ db, types, title }: { db: UserDb | null; types: OpType[]; title: string }) {
  const rows = useLive(async () => (db ? (await db.outbox.where('opType').anyOf(types).toArray()).sort((a, b) => b.seq - a.seq).slice(0, 15) : []), [db, types.join()], [] as OutboxItem[])
  if (!rows.length) return null
  return (
    <Card className="mt-4 gap-0 py-0">
      <CardHeader className="px-4 py-3"><CardTitle className="text-sm">{title}</CardTitle><CardDescription className="text-xs">Full details and retry options are in the <Link to="/sync" className="underline">Sync Center</Link>.</CardDescription></CardHeader>
      <Table>
        <TableBody>
          {rows.map((o) => (
            <TableRow key={o.id}>
              <TableCell className="text-xs">{o.label}</TableCell>
              <TableCell className="w-48"><LocalStatusBadge status={o.status} /></TableCell>
              <TableCell className="max-w-72 text-xs text-muted-foreground">{o.server?.message ?? o.lastError ?? ''}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Card>
  )
}

// ======================================================================== offline data

export function OfflineDataPage() {
  const { db } = useOffline()
  const meta = useCacheMeta(db)
  const [q, setQ] = useState('')
  const data = useLive(async () => {
    if (!db) return null
    const [products, grades, warehouses, locations, batches, balances] = await Promise.all([db.products.toArray(), db.grades.toArray(), db.warehouses.toArray(), db.locations.toArray(), db.batches.toArray(), db.balances.toArray()])
    return { products, grades, warehouses, locations, batches, balances }
  }, [db], null)
  const s = q.trim().toLowerCase()
  const maps = useMemo(() => data && ({
    product: new Map(data.products.map((p) => [p.id, p])),
    grade: new Map(data.grades.map((g) => [g.id, g])),
    wh: new Map(data.warehouses.map((w) => [w.id, w])),
    loc: new Map(data.locations.map((l) => [l.id, l])),
    batch: new Map(data.batches.map((b) => [b.id, b])),
  }), [data])
  return (
    <OfflineGate title="Offline Data" description="Data downloaded to this device for offline work: products, grades, warehouses, locations, batches and a stock snapshot.">
      <div className="mb-3 flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div className="relative max-w-sm flex-1"><Search className="absolute top-2.5 left-2.5 size-4 text-muted-foreground" /><Input aria-label="Search offline data" className="pl-8" placeholder="Search code, name, location" value={q} onChange={(e) => setQ(e.target.value)} /></div>
        <CacheAge meta={meta} />
      </div>
      {!data || !maps ? null : (
        <Tabs defaultValue="stock">
          <TabsList><TabsTrigger value="stock">Stock snapshot</TabsTrigger><TabsTrigger value="batches">Batches</TabsTrigger><TabsTrigger value="locations">Locations</TabsTrigger><TabsTrigger value="products">Products & grades</TabsTrigger></TabsList>
          <TabsContent value="stock">
            <StaleStockNotice meta={meta} />
            <Card className="gap-0 overflow-hidden py-0"><div className="overflow-x-auto"><Table>
              <TableHeader><TableRow><TableHead>Location</TableHead><TableHead>Batch</TableHead><TableHead>Product · grade</TableHead><TableHead className="text-right">On hand</TableHead><TableHead className="text-right">Reserved</TableHead></TableRow></TableHeader>
              <TableBody>
                {data.balances.map((b) => ({ b, batch: maps.batch.get(b.batch_id), loc: maps.loc.get(b.location_id) }))
                  .filter(({ batch, loc }) => !s || [batch?.batch_code, loc?.full_code, maps.product.get(batch?.product_id ?? '')?.name].some((v) => v?.toLowerCase().includes(s)))
                  .sort((x, y) => (x.loc?.full_code ?? '').localeCompare(y.loc?.full_code ?? ''))
                  .slice(0, 500)
                  .map(({ b, batch, loc }) => (
                    <TableRow key={`${b.batch_id}:${b.location_id}`}>
                      <TableCell className="text-xs">{maps.wh.get(b.warehouse_id)?.code} · <CodeText>{loc?.full_code ?? '?'}</CodeText></TableCell>
                      <TableCell><CodeText>{batch?.batch_code ?? '?'}</CodeText>{batch?.is_quarantine ? <Pill label="Quarantine" tone="danger" className="ml-1" /> : null}</TableCell>
                      <TableCell className="text-xs">{maps.product.get(batch?.product_id ?? '')?.name} · {maps.grade.get(batch?.grade_id ?? '')?.code}</TableCell>
                      <TableCell className="text-right text-xs tabular">{formatCrates(b.crates)} · {formatKg(b.kg)}</TableCell>
                      <TableCell className="text-right text-xs tabular">{b.reserved_crates || Number(b.reserved_kg) ? `${formatCrates(b.reserved_crates)} · ${formatKg(b.reserved_kg)}` : '—'}</TableCell>
                    </TableRow>
                  ))}
              </TableBody>
            </Table></div></Card>
          </TabsContent>
          <TabsContent value="batches">
            <Card className="gap-0 overflow-hidden py-0"><div className="overflow-x-auto"><Table>
              <TableHeader><TableRow><TableHead>Batch</TableHead><TableHead>Product · grade</TableHead><TableHead>Received</TableHead><TableHead>Best before / estimate</TableHead><TableHead className="text-right">Awaiting putaway</TableHead></TableRow></TableHeader>
              <TableBody>
                {data.batches.filter((b) => !s || b.batch_code.toLowerCase().includes(s) || maps.product.get(b.product_id)?.name.toLowerCase().includes(s)).slice(0, 500).map((b) => (
                  <TableRow key={b.id}>
                    <TableCell><CodeText>{b.batch_code}</CodeText>{b.created_offline ? <Pill label="Offline" tone="neutral" className="ml-1" /> : null}</TableCell>
                    <TableCell className="text-xs">{maps.product.get(b.product_id)?.name} · {maps.grade.get(b.grade_id)?.code}{b.is_quarantine ? ' (quarantine)' : ''}</TableCell>
                    <TableCell className="text-xs">{formatBusinessDate(b.received_date)}</TableCell>
                    <TableCell className="text-xs">{b.supplier_best_before ? formatBusinessDate(b.supplier_best_before) : b.estimated_expiry_date ? `${formatBusinessDate(b.estimated_expiry_date)} (estimate)` : '—'}</TableCell>
                    <TableCell className="text-right text-xs tabular">{b.unassigned_crates || Number(b.unassigned_kg) ? `${formatCrates(b.unassigned_crates)} · ${formatKg(b.unassigned_kg)}` : '—'}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table></div></Card>
          </TabsContent>
          <TabsContent value="locations">
            <Card className="gap-0 overflow-hidden py-0"><Table>
              <TableHeader><TableRow><TableHead>Warehouse</TableHead><TableHead>Location</TableHead><TableHead>Type</TableHead></TableRow></TableHeader>
              <TableBody>
                {data.locations.filter((l) => !s || l.full_code.toLowerCase().includes(s)).sort((a, b) => a.full_code.localeCompare(b.full_code)).slice(0, 500).map((l) => (
                  <TableRow key={l.id}><TableCell className="text-xs">{maps.wh.get(l.warehouse_id)?.name}</TableCell><TableCell><CodeText>{l.full_code}</CodeText></TableCell><TableCell className="text-xs">{l.location_type}</TableCell></TableRow>
                ))}
              </TableBody>
            </Table></Card>
          </TabsContent>
          <TabsContent value="products">
            <div className="grid gap-3 lg:grid-cols-2">
              <Card className="gap-0 overflow-hidden py-0"><Table><TableHeader><TableRow><TableHead>SKU</TableHead><TableHead>Product</TableHead><TableHead>Tracks</TableHead></TableRow></TableHeader><TableBody>
                {data.products.filter((p) => !s || p.name.toLowerCase().includes(s) || p.sku.toLowerCase().includes(s)).map((p) => <TableRow key={p.id}><TableCell><CodeText>{p.sku}</CodeText></TableCell><TableCell className="text-sm">{p.name}</TableCell><TableCell className="text-xs">{[p.track_crates && 'crates', p.track_weight && 'kg'].filter(Boolean).join(' + ')}</TableCell></TableRow>)}
              </TableBody></Table></Card>
              <Card className="gap-0 overflow-hidden py-0"><Table><TableHeader><TableRow><TableHead>Grade</TableHead><TableHead>Name</TableHead></TableRow></TableHeader><TableBody>
                {data.grades.map((g) => <TableRow key={g.id}><TableCell><CodeText>{g.code}</CodeText></TableCell><TableCell className="text-sm">{g.name}{g.is_rejection ? ' (rejection)' : ''}</TableCell></TableRow>)}
              </TableBody></Table></Card>
            </div>
          </TabsContent>
        </Tabs>
      )}
    </OfflineGate>
  )
}

// ======================================================================== receiving

interface RecvLine { crates: string; method: 'NET' | 'GROSS_TARE'; gross: string; tare: string; net: string; damaged: string }
const emptyRecv: RecvLine = { crates: '', method: 'GROSS_TARE', gross: '', tare: '', net: '', damaged: '' }

export function OfflineReceivingPage() {
  const { db } = useOffline()
  const meta = useCacheMeta(db)
  const pos = useLive(async () => (db ? db.purchaseOrders.toArray() : []), [db], [])
  const [poId, setPoId] = useState('')
  const [lines, setLines] = useState<Record<string, RecvLine>>({})
  const [vehicle, setVehicle] = useState('')
  const [driver, setDriver] = useState('')
  const [reference, setReference] = useState('')
  const [submit, setSubmit] = useState(true)
  const { save, busy } = useSave()
  const po = pos.find((p) => p.id === poId)
  const set = (id: string, patch: Partial<RecvLine>) => setLines((l) => ({ ...l, [id]: { ...(l[id] ?? emptyRecv), ...patch } }))

  const onSave = async (e: FormEvent) => {
    e.preventDefault()
    if (!po) return
    const out: Record<string, unknown>[] = []
    for (const pl of po.lines) {
      const v = lines[pl.id]
      if (!v || (!v.crates && !v.gross && !v.net)) continue
      const line: Record<string, unknown> = { po_item_id: pl.id, received_crates: pl.product.track_crates && v.crates ? toInt(v.crates) : null, weight_method: v.method }
      if (v.method === 'GROSS_TARE') {
        if (!isKg(v.gross) || !isKg(v.tare)) return toast.error(`Line ${pl.line_no}: enter gross and tare weight (kg, up to 3 decimals).`)
        if (toMilli(v.tare) > toMilli(v.gross)) return toast.error(`Line ${pl.line_no}: tare cannot exceed gross.`)
        line.gross_kg = v.gross.trim()
        line.tare_kg = v.tare.trim()
      } else {
        if (!isKg(v.net)) return toast.error(`Line ${pl.line_no}: enter the net weight (kg).`)
        line.net_kg = v.net.trim()
      }
      if (v.damaged) line.damaged_crates = toInt(v.damaged)
      out.push(line)
    }
    if (!out.length) return toast.error('Enter the received quantity for at least one line.')
    const item = await save({
      opType: 'grn.record',
      warehouseId: po.warehouse.id,
      label: `Receiving for ${po.po_number} (${out.length} line${out.length > 1 ? 's' : ''})${submit ? ', submitted for verification' : ', draft'}`,
      payload: { grn: { po_id: po.id, received_at: new Date().toISOString(), vehicle_no: vehicle || null, driver_name: driver || null, delivery_reference: reference || null, lines: out }, submit },
    }, 'Receiving record saved')
    if (item) { setLines({}); setVehicle(''); setDriver(''); setReference('') }
  }

  return (
    <OfflineGate title="Offline Receiving" permission="goods_receipts.manage" description="Record a delivery against an approved purchase order. It becomes a draft (or submitted) GRN on the server; a verifier must still verify it online. No stock is created by receiving.">
      <CacheAge meta={meta} className="mb-3 text-xs text-muted-foreground" />
      {!pos.length ? <EmptyState title="No open purchase orders on this device" description="Approved purchase orders are downloaded when you synchronize while online." /> : (
        <form onSubmit={(e) => void onSave(e)}>
          <Card className="mb-3 py-4"><CardContent className="grid gap-3 px-4 sm:grid-cols-2 lg:grid-cols-4">
            <Field label="Purchase order" htmlFor="po"><Select id="po" value={poId} onChange={(v) => { setPoId(v); setLines({}) }}><option value="">Choose…</option>{pos.map((p) => <option key={p.id} value={p.id}>{p.po_number} · {p.supplier.name} · {p.warehouse.code}</option>)}</Select></Field>
            <Field label="Vehicle no." htmlFor="veh"><Input id="veh" value={vehicle} onChange={(e) => setVehicle(e.target.value)} maxLength={30} /></Field>
            <Field label="Driver" htmlFor="drv"><Input id="drv" value={driver} onChange={(e) => setDriver(e.target.value)} maxLength={80} /></Field>
            <Field label="Delivery reference" htmlFor="ref"><Input id="ref" value={reference} onChange={(e) => setReference(e.target.value)} maxLength={80} /></Field>
          </CardContent></Card>
          {po ? (
            <Card className="gap-0 overflow-hidden py-0">
              <div className="overflow-x-auto"><Table>
                <TableHeader><TableRow><TableHead>Line</TableHead><TableHead>Remaining (as of download)</TableHead><TableHead>Crates</TableHead><TableHead>Weighing</TableHead><TableHead>Gross kg</TableHead><TableHead>Tare kg</TableHead><TableHead>Net kg</TableHead><TableHead>Damaged crates</TableHead></TableRow></TableHeader>
                <TableBody>
                  {po.lines.map((pl) => {
                    const v = lines[pl.id] ?? emptyRecv
                    const net = v.method === 'GROSS_TARE' && isKg(v.gross) && isKg(v.tare) ? fromMilli(toMilli(v.gross) - toMilli(v.tare)) : v.net
                    return (
                      <TableRow key={pl.id}>
                        <TableCell className="text-xs">{pl.line_no}. {pl.product.name}{pl.grade ? ` · ${pl.grade.code}` : ''}</TableCell>
                        <TableCell className="text-xs tabular">{pl.remaining_crates ?? '—'} cr · {pl.remaining_kg ? formatKg(pl.remaining_kg) : '—'}</TableCell>
                        <TableCell><Input aria-label="Crates" className="w-20" inputMode="numeric" disabled={!pl.product.track_crates} value={v.crates} onChange={(e) => set(pl.id, { crates: e.target.value.replace(/\D/g, '') })} /></TableCell>
                        <TableCell><Select value={v.method} onChange={(m) => set(pl.id, { method: m as RecvLine['method'] })} className="w-32"><option value="GROSS_TARE">Gross − tare</option><option value="NET">Net only</option></Select></TableCell>
                        <TableCell><Input aria-label="Gross kg" className="w-24" inputMode="decimal" disabled={v.method !== 'GROSS_TARE'} value={v.gross} onChange={(e) => set(pl.id, { gross: e.target.value })} /></TableCell>
                        <TableCell><Input aria-label="Tare kg" className="w-24" inputMode="decimal" disabled={v.method !== 'GROSS_TARE'} value={v.tare} onChange={(e) => set(pl.id, { tare: e.target.value })} /></TableCell>
                        <TableCell>{v.method === 'NET' ? <Input aria-label="Net kg" className="w-24" inputMode="decimal" value={v.net} onChange={(e) => set(pl.id, { net: e.target.value })} /> : <span className="text-xs tabular">{net ? formatKg(net) : '—'}</span>}</TableCell>
                        <TableCell><Input aria-label="Damaged crates" className="w-20" inputMode="numeric" value={v.damaged} onChange={(e) => set(pl.id, { damaged: e.target.value.replace(/\D/g, '') })} /></TableCell>
                      </TableRow>
                    )
                  })}
                </TableBody>
              </Table></div>
              <div className="flex flex-wrap items-center justify-between gap-2 border-t p-3">
                <label className="flex items-center gap-2 text-xs"><Checkbox checked={submit} onCheckedChange={(c) => setSubmit(c === true)} /> Submit for verification when synchronized</label>
                <Button type="submit" disabled={busy}><Save /> Save receiving record</Button>
              </div>
            </Card>
          ) : null}
        </form>
      )}
      <RecentOps db={db} types={['grn.record']} title="Receiving records from this device" />
    </OfflineGate>
  )
}

// ======================================================================== inspection

interface ResultRow { gradeId: string; crates: string; kg: string; reason: string }

export function OfflineInspectionPage() {
  const { db } = useOffline()
  const meta = useCacheMeta(db)
  const lines = useLive(async () => (db ? db.inspectionLines.toArray() : []), [db], [])
  const grades = useLive(async () => (db ? (await db.grades.toArray()).filter((g) => g.is_active) : []), [db], [])
  const pending = useOps(db, ['inspection.record'])
  const [lineId, setLineId] = useState('')
  const [rows, setRows] = useState<ResultRow[]>([{ gradeId: '', crates: '', kg: '', reason: '' }])
  const [bestBefore, setBestBefore] = useState('')
  const [harvest, setHarvest] = useState('')
  const [isFinal, setIsFinal] = useState(true)
  const [variance, setVariance] = useState('')
  const [issued, setIssued] = useState<string[] | null>(null)
  const { save, busy } = useSave()
  const line = lines.find((l) => l.grn.grn_item_id === lineId)
  const queued = new Set(pending.filter((o) => o.status !== 'SYNCED').map((o) => String((o.payload.inspection as { grn_item_id: string }).grn_item_id)))
  const gradeOf = (id: string) => grades.find((g) => g.id === id)

  const onSave = async (e: FormEvent) => {
    e.preventDefault()
    if (!line) return
    const results = []
    for (const [i, r] of rows.entries()) {
      const g = gradeOf(r.gradeId)
      if (!g) return toast.error(`Result ${i + 1}: choose a grade.`)
      if (line.product.track_weight && !isKg(r.kg)) return toast.error(`Result ${i + 1}: enter the weight in kg.`)
      if (g.is_rejection && r.reason.trim().length < 3) return toast.error(`Result ${i + 1}: give a rejection reason.`)
      results.push({ grade_id: g.id, crates: line.product.track_crates && r.crates ? toInt(r.crates) : null, kg: line.product.track_weight ? r.kg.trim() : null, rejection_reason: g.is_rejection ? r.reason.trim() : null })
    }
    let codes: string[]
    try {
      codes = await reserveBatchCodes(line.warehouse.code, results.length)
    } catch (err) {
      return toast.error(errorMessage(err))
    }
    const item = await save({
      opType: 'inspection.record',
      warehouseId: line.warehouse.id,
      issuedCodes: codes,
      label: `Inspection of ${line.grn.grn_number} line ${line.grn.line_no} (${line.product.name}) → ${codes.join(', ')}`,
      payload: {
        inspection: { grn_item_id: line.grn.grn_item_id, inspected_at: new Date().toISOString(), results, is_final: isFinal, variance_reason: isFinal && variance.trim() ? variance.trim() : null, supplier_best_before: bestBefore || null, harvest_date: harvest || null },
        batch_codes: codes,
      },
    }, 'Inspection saved')
    if (item) { setIssued(codes); setRows([{ gradeId: '', crates: '', kg: '', reason: '' }]); setLineId('') }
  }

  return (
    <OfflineGate title="Offline Quality Inspection" permission="quality.inspect" description="Grade a verified delivery line. On synchronization the server re-checks quantities and creates the batches with the codes issued here. Batches are not saleable until they are put away.">
      <CacheAge meta={meta} className="mb-3 text-xs text-muted-foreground" />
      {issued ? (
        <Card className="mb-3 border-success/40 py-3"><CardContent className="px-4 text-sm">
          <p className="flex items-center gap-2 font-medium"><CheckCircle2 className="size-4 text-success" /> Batch codes issued on this device</p>
          <p className="mt-1 font-mono text-base">{issued.join('   ')}</p>
          <p className="mt-1 text-xs text-muted-foreground">Mark the crates with these codes. Printed labels are available after synchronization. If the server refuses the inspection, these codes are not used.</p>
        </CardContent></Card>
      ) : null}
      {!lines.length ? <EmptyState title="No delivery lines awaiting inspection on this device" description="Verified GRN lines are downloaded when you synchronize while online." /> : (
        <form onSubmit={(e) => void onSave(e)} className="space-y-3">
          <Card className="py-4"><CardContent className="grid gap-3 px-4 sm:grid-cols-2 lg:grid-cols-4">
            <Field label="Delivery line" htmlFor="line"><Select id="line" value={lineId} onChange={setLineId}><option value="">Choose…</option>{lines.map((l) => <option key={l.grn.grn_item_id} value={l.grn.grn_item_id} disabled={queued.has(l.grn.grn_item_id)}>{l.grn.grn_number}/{l.grn.line_no} · {l.product.name} · {l.warehouse.code}{queued.has(l.grn.grn_item_id) ? ' (inspection queued)' : ''}</option>)}</Select></Field>
            <Field label="Supplier best-before (actual)" htmlFor="bb"><Input id="bb" type="date" value={bestBefore} onChange={(e) => setBestBefore(e.target.value)} /></Field>
            <Field label="Harvest date" htmlFor="hv"><Input id="hv" type="date" value={harvest} onChange={(e) => setHarvest(e.target.value)} /></Field>
            {line ? <div className="text-xs"><p className="text-muted-foreground">Still to classify (as of download)</p><p className="tabular">{line.qty.remaining_crates ?? '—'} crates · {line.qty.remaining_kg ? formatKg(line.qty.remaining_kg) : '—'}</p></div> : null}
          </CardContent></Card>
          {line ? (
            <Card className="py-4"><CardContent className="space-y-2 px-4">
              {rows.map((r, i) => {
                const g = gradeOf(r.gradeId)
                return (
                  <div key={i} className="grid items-end gap-2 sm:grid-cols-[1fr_7rem_8rem_2fr_auto]">
                    <Field label={`Grade ${i + 1}`}><Select value={r.gradeId} onChange={(v) => setRows((x) => x.map((y, j) => (j === i ? { ...y, gradeId: v } : y)))}><option value="">Choose…</option>{grades.map((gr) => <option key={gr.id} value={gr.id}>{gr.code} · {gr.name}</option>)}</Select></Field>
                    <Field label="Crates"><Input inputMode="numeric" disabled={!line.product.track_crates} value={r.crates} onChange={(e) => setRows((x) => x.map((y, j) => (j === i ? { ...y, crates: e.target.value.replace(/\D/g, '') } : y)))} /></Field>
                    <Field label="Kg"><Input inputMode="decimal" disabled={!line.product.track_weight} value={r.kg} onChange={(e) => setRows((x) => x.map((y, j) => (j === i ? { ...y, kg: e.target.value } : y)))} /></Field>
                    <Field label="Rejection reason"><Input disabled={!g?.is_rejection} value={r.reason} onChange={(e) => setRows((x) => x.map((y, j) => (j === i ? { ...y, reason: e.target.value } : y)))} /></Field>
                    <Button type="button" variant="ghost" size="sm" disabled={rows.length === 1} onClick={() => setRows((x) => x.filter((_, j) => j !== i))}>Remove</Button>
                  </div>
                )
              })}
              <Button type="button" variant="outline" size="sm" onClick={() => setRows((x) => [...x, { gradeId: '', crates: '', kg: '', reason: '' }])}>Add grade</Button>
              <div className="grid gap-2 pt-2 sm:grid-cols-[auto_1fr] sm:items-center">
                <label className="flex items-center gap-2 text-xs"><Checkbox checked={isFinal} onCheckedChange={(c) => setIsFinal(c === true)} /> Final inspection (closes the line)</label>
                <Input aria-label="Variance reason" placeholder="Variance reason, if quantities do not add up (e.g. sorting loss)" disabled={!isFinal} value={variance} onChange={(e) => setVariance(e.target.value)} />
              </div>
              <div className="flex justify-end"><Button type="submit" disabled={busy}><Save /> Save inspection</Button></div>
            </CardContent></Card>
          ) : null}
        </form>
      )}
      <RecentOps db={db} types={['inspection.record']} title="Inspections from this device" />
    </OfflineGate>
  )
}

// ======================================================================== putaway

interface PutCandidate { key: string; code: string; batchId: string | null; dependsOn: string[]; warehouseId: string; productName: string; grade: string; quarantine: boolean; crates: number; kgMilli: number; local: boolean }

export function OfflinePutawayPage() {
  const { db } = useOffline()
  const meta = useCacheMeta(db)
  const data = useLive(async () => {
    if (!db) return null
    const [batches, products, grades, locations, ops, lines] = await Promise.all([db.batches.toArray(), db.products.toArray(), db.grades.toArray(), db.locations.toArray(), db.outbox.where('opType').anyOf(['inspection.record', 'putaway.record']).toArray(), db.inspectionLines.toArray()])
    return { batches, products, grades, locations, ops, lines }
  }, [db], null)
  const [key, setKey] = useState('')
  const [rows, setRows] = useState<{ loc: string; crates: string; kg: string }[]>([{ loc: '', crates: '', kg: '' }])
  const { save, busy } = useSave()

  const candidates = useMemo<PutCandidate[]>(() => {
    if (!data) return []
    const live = data.ops.filter((o) => o.status !== 'REJECTED' && o.status !== 'CONFLICT')
    const queuedPut = (code: string, id: string | null) => live.filter((o) => o.opType === 'putaway.record' && o.status !== 'SYNCED' && (o.payload.batch_code === code || (id && o.payload.batch_id === id)))
      .reduce((acc, o) => { for (const l of o.payload.lines as { crates: number; kg: string }[]) { acc.c += l.crates; acc.k += toMilli(l.kg) } return acc }, { c: 0, k: 0 })
    const product = new Map(data.products.map((p) => [p.id, p]))
    const grade = new Map(data.grades.map((g) => [g.id, g]))
    const out: PutCandidate[] = []
    const known = new Set(data.batches.map((b) => b.batch_code))
    for (const b of data.batches as OffBatch[]) {
      const q = queuedPut(b.batch_code, b.id)
      const c = b.unassigned_crates - q.c
      const k = toMilli(b.unassigned_kg) - q.k
      if (c > 0 || k > 0) out.push({ key: b.id, code: b.batch_code, batchId: b.id, dependsOn: [], warehouseId: b.warehouse_id, productName: product.get(b.product_id)?.name ?? '?', grade: grade.get(b.grade_id)?.code ?? '?', quarantine: b.is_quarantine, crates: c, kgMilli: k, local: false })
    }
    // Batches issued by inspections recorded on this device and not yet downloaded.
    for (const o of live.filter((x) => x.opType === 'inspection.record')) {
      const insp = o.payload.inspection as { grn_item_id: string; results: { grade_id: string; crates: number | null; kg: string | null }[] }
      const line = data.lines.find((l) => l.grn.grn_item_id === insp.grn_item_id)
      o.issuedCodes.forEach((code, i) => {
        if (known.has(code)) return
        const r = insp.results[i]
        const g = grade.get(r.grade_id)
        const q = queuedPut(code, null)
        const c = (r.crates ?? 0) - q.c
        const k = toMilli(r.kg ?? '0') - q.k
        if ((c > 0 || k > 0) && line) out.push({ key: code, code, batchId: null, dependsOn: o.status === 'SYNCED' ? [] : [o.id], warehouseId: line.warehouse.id, productName: line.product.name, grade: g?.code ?? '?', quarantine: g?.is_rejection ?? false, crates: c, kgMilli: k, local: true })
      })
    }
    return out
  }, [data])

  const cand = candidates.find((c) => c.key === key)
  const locs: OffLocation[] = data && cand ? data.locations.filter((l) => l.warehouse_id === cand.warehouseId && l.location_type === (cand.quarantine ? 'QUARANTINE' : 'BIN')).sort((a, b) => a.full_code.localeCompare(b.full_code)) : []

  const onSave = async (e: FormEvent) => {
    e.preventDefault()
    if (!cand) return
    const lines = []
    let c = 0
    let k = 0
    for (const [i, r] of rows.entries()) {
      if (!r.loc) return toast.error(`Line ${i + 1}: choose a location.`)
      if (r.kg && !isKg(r.kg)) return toast.error(`Line ${i + 1}: invalid kg.`)
      c += toInt(r.crates)
      k += toMilli(r.kg || '0')
      lines.push({ location_id: r.loc, crates: toInt(r.crates), kg: r.kg.trim() || '0' })
    }
    if (c > cand.crates || k > cand.kgMilli) return toast.error(`More than is awaiting putaway on this device's data (${cand.crates} crates / ${fromMilli(cand.kgMilli)} kg).`)
    if (!c && !k) return toast.error('Enter a quantity.')
    const names = lines.map((l) => locs.find((x) => x.id === l.location_id)?.full_code).join(', ')
    const item = await save({
      opType: 'putaway.record',
      warehouseId: cand.warehouseId,
      dependsOn: cand.dependsOn,
      label: `Putaway ${cand.code} → ${names} (${c} crates / ${fromMilli(k)} kg)`,
      payload: cand.batchId ? { batch_id: cand.batchId, lines } : { batch_code: cand.code, lines },
    }, 'Putaway saved')
    if (item) { setRows([{ loc: '', crates: '', kg: '' }]); setKey('') }
  }

  return (
    <OfflineGate title="Offline Putaway" permission="putaway.manage" description="Place inspected batches into bins (or rejected ones into quarantine). The server checks the batch, the remaining quantity and the location again before posting stock.">
      <StaleStockNotice meta={meta} />
      {!candidates.length ? <EmptyState title="Nothing awaiting putaway on this device" description="Batches awaiting putaway are downloaded when you synchronize; batches from inspections recorded here also appear." /> : (
        <form onSubmit={(e) => void onSave(e)}>
          <Card className="py-4"><CardContent className="space-y-3 px-4">
            <Field label="Batch" htmlFor="batch"><Select id="batch" value={key} onChange={(v) => { setKey(v); setRows([{ loc: '', crates: '', kg: '' }]) }}><option value="">Choose…</option>{candidates.map((c) => <option key={c.key} value={c.key}>{c.code} · {c.productName} {c.grade}{c.quarantine ? ' (quarantine)' : ''} · {c.crates} cr / {fromMilli(c.kgMilli)} kg{c.local ? ' · from this device, not yet synchronized' : ''}</option>)}</Select></Field>
            {cand ? (
              <>
                {rows.map((r, i) => (
                  <div key={i} className="grid items-end gap-2 sm:grid-cols-[2fr_7rem_8rem_auto]">
                    <Field label={`${cand.quarantine ? 'Quarantine location' : 'Bin'} ${i + 1}`}><Select value={r.loc} onChange={(v) => setRows((x) => x.map((y, j) => (j === i ? { ...y, loc: v } : y)))}><option value="">Choose…</option>{locs.map((l) => <option key={l.id} value={l.id}>{l.full_code}</option>)}</Select></Field>
                    <Field label="Crates"><Input inputMode="numeric" value={r.crates} onChange={(e) => setRows((x) => x.map((y, j) => (j === i ? { ...y, crates: e.target.value.replace(/\D/g, '') } : y)))} /></Field>
                    <Field label="Kg"><Input inputMode="decimal" value={r.kg} onChange={(e) => setRows((x) => x.map((y, j) => (j === i ? { ...y, kg: e.target.value } : y)))} /></Field>
                    <Button type="button" variant="ghost" size="sm" disabled={rows.length === 1} onClick={() => setRows((x) => x.filter((_, j) => j !== i))}>Remove</Button>
                  </div>
                ))}
                <div className="flex justify-between">
                  <Button type="button" variant="outline" size="sm" onClick={() => setRows((x) => [...x, { loc: '', crates: '', kg: '' }])}>Split to another location</Button>
                  <Button type="submit" disabled={busy}><PackageCheck /> Save putaway</Button>
                </div>
              </>
            ) : null}
          </CardContent></Card>
        </form>
      )}
      <RecentOps db={db} types={['putaway.record']} title="Putaways from this device" />
    </OfflineGate>
  )
}

// ======================================================================== picking

const WORKABLE = new Set(['IN_PROGRESS', 'PARTIALLY_PICKED', 'EXCEPTION'])

export function OfflinePickingPage() {
  const { db } = useOffline()
  const meta = useCacheMeta(db)
  const tasks = useLive(async () => (db ? db.pickingTasks.toArray() : []), [db], [] as PickingTask[])
  const ops = useOps(db, ['picking.scan', 'picking.pick', 'picking.exception'])
  const [taskId, setTaskId] = useState('')
  const task = tasks.find((t) => t.id === taskId)
  return (
    <OfflineGate title="Offline Picking" permission="picking.complete" description="Scan and pick reserved batches. Picking moves no stock. The server checks the scan, the reservation and the quantity again on synchronization.">
      <CacheAge meta={meta} className="mb-3 text-xs text-muted-foreground" />
      {!tasks.length ? <EmptyState title="No picking tasks on this device" description="Tasks assigned to you are downloaded when you synchronize while online." /> : (
        <Card className="mb-3 py-4"><CardContent className="px-4">
          <Field label="Picking task" htmlFor="task"><Select id="task" value={taskId} onChange={setTaskId}><option value="">Choose…</option>{tasks.map((t) => <option key={t.id} value={t.id}>{t.picking_number} · {t.order_number} · {t.customer.name} · {t.status.replaceAll('_', ' ').toLowerCase()}</option>)}</Select></Field>
        </CardContent></Card>
      )}
      {task && !WORKABLE.has(task.status) ? <EmptyState title="Start this task online first" description={`The task is ${task.status.replaceAll('_', ' ').toLowerCase()}. Starting a task needs the server; once started, scanning and picking work offline.`} /> : null}
      {task && WORKABLE.has(task.status) ? task.lines.slice().sort((a, b) => a.sequence - b.sequence).map((l) => <PickLineCard key={l.id} task={task} line={l} ops={ops.filter((o) => o.payload.line_id === l.id)} />) : null}
      <RecentOps db={db} types={['picking.scan', 'picking.pick', 'picking.exception']} title="Picking work from this device" />
    </OfflineGate>
  )
}

const EXCEPTIONS: [ExceptionType, string][] = [['SHORTAGE', 'Shortage'], ['DAMAGED', 'Damaged'], ['LOCATION_DISCREPANCY', 'Not at location'], ['WRONG_BATCH', 'Wrong batch']]

function PickLineCard({ task, line, ops }: { task: PickingTask; line: PickLine; ops: OutboxItem[] }) {
  const { save, busy } = useSave()
  const [code, setCode] = useState('')
  const [crates, setCrates] = useState(String(line.to_pick_crates ?? ''))
  const [kg, setKg] = useState(line.to_pick_kg ?? '')
  const [exType, setExType] = useState<ExceptionType>('SHORTAGE')
  const [exNotes, setExNotes] = useState('')
  const expected = line.batch.batch_code
  const scans = ops.filter((o) => o.opType === 'picking.scan')
  const goodScan = scans.filter((o) => normalizeCode(String(o.payload.code)) === expected).at(-1)
  const lastScan = scans.at(-1)
  const scannedOk = line.scanned || !!goodScan
  const picks = ops.filter((o) => o.opType === 'picking.pick')
  const ids = { task_id: task.id, line_id: line.id }

  const scan = async (e: FormEvent) => {
    e.preventDefault()
    const c = normalizeCode(code)
    if (!c) return
    const match = c === expected
    await save({ opType: 'picking.scan', warehouseId: task.warehouse.id, label: `Scan ${c} on ${task.picking_number} line ${line.sequence} (${match ? 'matches' : 'does NOT match'} ${expected})`, payload: { ...ids, code: c } }, match ? 'Scan matches the reserved batch (server confirms on sync)' : 'Scan does not match the reserved batch')
    setCode('')
  }
  const pick = async () => {
    if (!scannedOk) return toast.error('Scan the batch label first.')
    if (kg && !isKg(kg)) return toast.error('Invalid kg.')
    const c = toInt(crates)
    if ((line.to_pick_crates !== null && c > line.to_pick_crates) || (line.to_pick_kg !== null && toMilli(kg || '0') > toMilli(line.to_pick_kg))) return toast.error('More than reserved for this line.')
    await save({ opType: 'picking.pick', warehouseId: task.warehouse.id, dependsOn: goodScan && goodScan.status !== 'SYNCED' ? [goodScan.id] : [], label: `Pick ${c} crates / ${kg || '0'} kg of ${expected} (${task.picking_number} line ${line.sequence})`, payload: { ...ids, picked_crates: c, picked_kg: (kg || '0').trim() } }, 'Picked quantity saved')
  }
  const exception = async () => {
    if (exNotes.trim().length < 3) return toast.error('Describe the problem.')
    await save({ opType: 'picking.exception', warehouseId: task.warehouse.id, label: `${exType.toLowerCase()} on ${task.picking_number} line ${line.sequence}`, payload: { ...ids, exception: { exception_type: exType, notes: exNotes.trim() } } }, 'Exception saved for supervisor review')
    setExNotes('')
  }
  return (
    <Card className="mb-3 gap-2 py-4">
      <CardHeader className="px-4">
        <CardTitle className="flex flex-wrap items-center gap-2 text-sm">#{line.sequence} <CodeText>{expected}</CodeText> at <CodeText>{line.location.full_code}</CodeText>
          {scannedOk ? <Pill label={line.scanned ? 'Scanned' : 'Scanned on device'} tone="success" /> : lastScan ? <Pill label="Last scan did not match" tone="danger" /> : <Pill label="Not scanned" tone="neutral" />}
          {picks.length ? <LocalStatusBadge status={picks.at(-1)!.status} /> : null}
        </CardTitle>
        <CardDescription className="text-xs">{line.batch.product.name} · {line.batch.grade.code} · to pick {formatCrates(line.to_pick_crates)} / {formatKg(line.to_pick_kg)} · picked (server) {formatCrates(line.picked_crates)} / {formatKg(line.picked_kg)}</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-3 px-4 lg:grid-cols-3">
        <form onSubmit={(e) => void scan(e)} className="flex items-end gap-2">
          <Field label="Scan batch label" htmlFor={`scan-${line.id}`}><Input id={`scan-${line.id}`} value={code} onChange={(e) => setCode(e.target.value)} placeholder="Scan or type the code" autoComplete="off" /></Field>
          <Button type="submit" variant="outline" disabled={busy || !code.trim()}><ScanLine /> Scan</Button>
        </form>
        <div className="flex items-end gap-2">
          <Field label="Crates"><Input className="w-20" inputMode="numeric" disabled={!line.batch.tracks_crates} value={crates} onChange={(e) => setCrates(e.target.value.replace(/\D/g, ''))} /></Field>
          <Field label="Kg"><Input className="w-24" inputMode="decimal" disabled={!line.batch.tracks_kg} value={kg} onChange={(e) => setKg(e.target.value)} /></Field>
          <Button type="button" disabled={busy || !scannedOk} onClick={() => void pick()}>{scannedOk ? <CheckCircle2 /> : <XCircle />} Record pick</Button>
        </div>
        <div className="flex items-end gap-2">
          <Field label="Problem"><Select value={exType} onChange={(v) => setExType(v as ExceptionType)} className="w-36">{EXCEPTIONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</Select></Field>
          <Input aria-label="Problem description" placeholder="What happened" value={exNotes} onChange={(e) => setExNotes(e.target.value)} />
          <Button type="button" variant="outline" disabled={busy} onClick={() => void exception()}>Report</Button>
        </div>
      </CardContent>
    </Card>
  )
}

// ======================================================================== dispatch

interface DispatchLine { pickingLineId: string; label: string; crates: number; kgMilli: number; dependsOn: string[] }

export function OfflineDispatchPage() {
  const { can } = useAuth()
  const { db } = useOffline()
  const meta = useCacheMeta(db)
  const data = useLive(async () => (db ? { orders: await db.dispatchable.toArray(), tasks: await db.pickingTasks.toArray(), picks: (await db.outbox.where('opType').anyOf(['picking.pick', 'dispatch.record']).toArray()).filter((o) => o.status !== 'REJECTED' && o.status !== 'CONFLICT') } : null), [db], null)
  const [orderId, setOrderId] = useState('')
  const [qty, setQty] = useState<Record<string, { crates: string; kg: string }>>({})
  const [vehicle, setVehicle] = useState('')
  const [driver, setDriver] = useState('')
  const [phone, setPhone] = useState('')
  const { save, busy } = useSave()

  // Orders with picked stock: server-picked (downloaded) plus picks recorded on this device.
  const orders = useMemo(() => {
    if (!data) return []
    const map = new Map<string, { id: string; number: string; customer: string; warehouseId: string; lines: DispatchLine[] }>()
    for (const o of data.orders) {
      map.set(o.order_id, { id: o.order_id, number: o.order_number, customer: o.customer, warehouseId: o.warehouse_id, lines: o.lines.map((l) => ({ pickingLineId: l.picking_line_id, label: `${l.batch.batch_code} @ ${l.location.full_code}`, crates: l.remaining_crates, kgMilli: toMilli(l.remaining_kg), dependsOn: [] })) })
    }
    for (const p of data.picks.filter((x) => x.opType === 'picking.pick' && x.status !== 'SYNCED')) {
      const t = data.tasks.find((x) => x.id === p.payload.task_id)
      const l = t?.lines.find((x) => x.id === p.payload.line_id)
      if (!t || !l) continue
      const entry = map.get(t.order_id) ?? { id: t.order_id, number: t.order_number, customer: t.customer.name, warehouseId: t.warehouse.id, lines: [] }
      const c = Number(p.payload.picked_crates) - l.dispatched_crates
      const k = toMilli(String(p.payload.picked_kg)) - toMilli(l.dispatched_kg)
      entry.lines = entry.lines.filter((x) => x.pickingLineId !== l.id) // the latest pick replaces earlier totals
      if (c > 0 || k > 0) entry.lines.push({ pickingLineId: l.id, label: `${l.batch.batch_code} @ ${l.location.full_code} (picked on this device)`, crates: c, kgMilli: k, dependsOn: [p.id] })
      map.set(t.order_id, entry)
    }
    const queued = new Set(data.picks.filter((x) => x.opType === 'dispatch.record' && x.status !== 'SYNCED').map((x) => String((x.payload.dispatch as { order_id: string }).order_id)))
    return [...map.values()].filter((o) => o.lines.length).map((o) => ({ ...o, queued: queued.has(o.id) }))
  }, [data])
  const order = orders.find((o) => o.id === orderId)

  const onSave = async (e: FormEvent) => {
    e.preventDefault()
    if (!order) return
    const lines = []
    const deps: string[] = []
    for (const l of order.lines) {
      const v = qty[l.pickingLineId] ?? { crates: String(l.crates), kg: fromMilli(l.kgMilli) }
      const c = toInt(v.crates)
      if (v.kg && !isKg(v.kg)) return toast.error(`${l.label}: invalid kg.`)
      const k = toMilli(v.kg || '0')
      if (c > l.crates || k > l.kgMilli) return toast.error(`${l.label}: more than picked.`)
      if (c || k) { lines.push({ picking_line_id: l.pickingLineId, crates: c, kg: fromMilli(k) }); deps.push(...l.dependsOn) }
    }
    if (!lines.length) return toast.error('Nothing to dispatch.')
    const item = await save({
      opType: 'dispatch.record',
      warehouseId: order.warehouseId,
      dependsOn: deps,
      label: `Dispatch request for ${order.number} (${lines.length} line${lines.length > 1 ? 's' : ''}). NOT confirmed until the server accepts it`,
      payload: { dispatch: { order_id: order.id, lines, vehicle_no: vehicle || null, driver_name: driver || null, driver_phone: phone || null } },
    }, 'Dispatch request saved. It is NOT confirmed yet')
    if (item) { setQty({}); setOrderId('') }
  }

  return (
    <OfflineGate title="Offline Dispatch" permission="dispatch.create" description="Prepare a dispatch from picked stock. It is only a REQUEST until synchronized: the server then checks reservations and current stock and confirms it, or refuses it for supervisor review without deducting anything.">
      {!can('dispatch.confirm') ? <EmptyState title="Dispatch confirmation permission needed" description="Offline dispatch requests are confirmed by the server under your account, so they need the dispatch confirmation permission. Use the online Dispatch page to prepare dispatches for a supervisor." /> : (
        <>
          <StaleStockNotice meta={meta} />
          {!orders.length ? <EmptyState title="No picked stock to dispatch on this device" /> : (
            <form onSubmit={(e) => void onSave(e)}>
              <Card className="mb-3 py-4"><CardContent className="grid gap-3 px-4 sm:grid-cols-2 lg:grid-cols-4">
                <Field label="Order" htmlFor="order"><Select id="order" value={orderId} onChange={(v) => { setOrderId(v); setQty({}) }}><option value="">Choose…</option>{orders.map((o) => <option key={o.id} value={o.id} disabled={o.queued}>{o.number} · {o.customer}{o.queued ? ' (request already queued)' : ''}</option>)}</Select></Field>
                <Field label="Vehicle no." htmlFor="dv"><Input id="dv" value={vehicle} onChange={(e) => setVehicle(e.target.value)} maxLength={60} /></Field>
                <Field label="Driver" htmlFor="dd"><Input id="dd" value={driver} onChange={(e) => setDriver(e.target.value)} maxLength={60} /></Field>
                <Field label="Driver phone" htmlFor="dp"><Input id="dp" value={phone} onChange={(e) => setPhone(e.target.value)} maxLength={60} /></Field>
              </CardContent></Card>
              {order ? (
                <Card className="gap-0 overflow-hidden py-0">
                  <Table>
                    <TableHeader><TableRow><TableHead>Picked line</TableHead><TableHead className="text-right">Available to dispatch</TableHead><TableHead>Crates</TableHead><TableHead>Kg</TableHead></TableRow></TableHeader>
                    <TableBody>
                      {order.lines.map((l) => {
                        const v = qty[l.pickingLineId] ?? { crates: String(l.crates), kg: fromMilli(l.kgMilli) }
                        return (
                          <TableRow key={l.pickingLineId}>
                            <TableCell className="text-xs">{l.label}</TableCell>
                            <TableCell className="text-right text-xs tabular">{l.crates} cr · {formatKg(fromMilli(l.kgMilli))}</TableCell>
                            <TableCell><Input aria-label={`Crates to dispatch, ${l.label}`} className="w-20" inputMode="numeric" value={v.crates} onChange={(e) => setQty((q) => ({ ...q, [l.pickingLineId]: { ...v, crates: e.target.value.replace(/\D/g, '') } }))} /></TableCell>
                            <TableCell><Input aria-label={`Kg to dispatch, ${l.label}`} className="w-24" inputMode="decimal" value={v.kg} onChange={(e) => setQty((q) => ({ ...q, [l.pickingLineId]: { ...v, kg: e.target.value } }))} /></TableCell>
                          </TableRow>
                        )
                      })}
                    </TableBody>
                  </Table>
                  <div className="flex flex-col gap-2 border-t p-3 sm:flex-row sm:items-center sm:justify-between">
                    <p className="text-xs text-muted-foreground">Saved as a request on this device. Stock is deducted only when the server confirms it.</p>
                    <Button type="submit" disabled={busy}><Save /> Save dispatch request</Button>
                  </div>
                </Card>
              ) : null}
            </form>
          )}
        </>
      )}
      <RecentOps db={db} types={['dispatch.record']} title="Dispatch requests from this device" />
    </OfflineGate>
  )
}
