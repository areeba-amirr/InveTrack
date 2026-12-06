import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, Ban, CheckCircle2, Loader2, Pencil, Plus, Save, Trash2 } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { toast } from 'sonner'

import { ConfirmDialog, type ConfirmRequest } from '@/components/ConfirmDialog'
import { AccessDenied, ErrorState } from '@/components/data/states'
import { InspectionStatusBadge, Qty, QuarantineBadge } from '@/components/inventory/common'
import { PageHeader } from '@/components/PageHeader'
import { ReasonDialog, type ReasonRequest } from '@/components/procurement/ReasonDialog'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Switch } from '@/components/ui/switch'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Textarea } from '@/components/ui/textarea'
import { api } from '@/lib/api/client'
import { useOptions, useWrite } from '@/lib/api/hooks'
import type { Grade, Inspection, PendingLine } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatDateTime, isoToKarachiLocal, karachiLocalToIso } from '@/lib/format'
import { errorMessage, nullable } from '@/lib/forms'
import { formatCrates, formatKg, fromGrams, isKg, toGrams } from '@/lib/qty'
import { cn } from '@/lib/utils'

interface Row {
  key: string
  grade_id: string
  crates: string
  kg: string
  reason: string
}

const newRow = (): Row => ({ key: crypto.randomUUID(), grade_id: '', crates: '', kg: '', reason: '' })

// ======================================================================= record / edit

export function RecordInspectionPage() {
  const { id } = useParams()
  const [params] = useSearchParams()
  const { can } = useAuth()
  const existing = useQuery({ queryKey: ['/quality/inspections', id], queryFn: ({ signal }) => api.get<Inspection>(`/quality/inspections/${id}`, undefined, signal), enabled: !!id })
  const itemId = id ? existing.data?.grn.grn_item_id : params.get('grn_item')
  const line = useQuery({ queryKey: ['/quality/lines', itemId], queryFn: ({ signal }) => api.get<PendingLine>(`/quality/lines/${itemId}`, undefined, signal), enabled: !!itemId })
  if (!can('quality.inspect')) return (<><PageHeader title="Record inspection" /><AccessDenied /></>)
  const err = existing.error ?? line.error
  if (err) return <ErrorState error={err} onRetry={() => { void existing.refetch(); void line.refetch() }} />
  if (!itemId) return <p className="text-sm text-muted-foreground">Open this page from <Link className="text-primary underline" to="/quality/pending">Pending inspections</Link>.</p>
  if ((id && !existing.data) || !line.data) return <Skeleton className="h-96 w-full" />
  if (existing.data && existing.data.status !== 'DRAFT') return <p className="text-sm">Only draft inspections can be edited. <Link className="text-primary underline" to={`/quality/inspections/${existing.data.id}`}>Back</Link></p>
  return <InspectionForm key={existing.data?.version ?? itemId} line={line.data} existing={existing.data ?? null} />
}

function InspectionForm({ line, existing }: { line: PendingLine; existing: Inspection | null }) {
  const navigate = useNavigate()
  const grades = useOptions<Grade>('/product-grades')
  const gradeById = useMemo(() => new Map((grades.data ?? []).map((g) => [g.id, g])), [grades.data])
  const p = line.product
  const [inspectedAt, setInspectedAt] = useState(() => isoToKarachiLocal(existing?.inspected_at ?? new Date().toISOString()))
  const [observations, setObservations] = useState(existing?.observations ?? '')
  const [notes, setNotes] = useState(existing?.notes ?? '')
  const [harvest, setHarvest] = useState(existing?.harvest_date ?? '')
  const [bestBefore, setBestBefore] = useState(existing?.supplier_best_before ?? '')
  const [isFinal, setFinal] = useState(existing?.is_final ?? false)
  const [variance, setVariance] = useState(existing?.variance_reason ?? '')
  const [rows, setRows] = useState<Row[]>(existing ? existing.results.map((r) => ({ key: r.id, grade_id: r.grade.id, crates: r.crates === null ? '' : String(r.crates), kg: r.kg ?? '', reason: r.rejection_reason ?? '' })) : [newRow()])
  const [error, setError] = useState<string | null>(null)
  const [confirm, setConfirm] = useState<ConfirmRequest | null>(null)

  const sumCrates = rows.reduce((s, r) => s + (/^\d+$/.test(r.crates) ? Number(r.crates) : 0), 0)
  const sumKg = rows.reduce((s, r) => s + (isKg(r.kg) ? toGrams(r.kg) : 0n), 0n)
  const remC = line.qty.remaining_crates
  const remK = line.qty.remaining_kg
  const afterC = remC === null ? null : remC - sumCrates
  const afterK = remK === null ? null : toGrams(remK) - sumKg
  const over = (afterC !== null && afterC < 0) || (afterK !== null && afterK < 0n)
  const leftover = (afterC ?? 0) > 0 || (afterK ?? 0n) > 0n

  const save = useWrite<void, Inspection>((_, key) => {
    const body = {
      inspected_at: karachiLocalToIso(inspectedAt), observations: nullable(observations), notes: nullable(notes),
      harvest_date: harvest || null, supplier_best_before: bestBefore || null, is_final: isFinal,
      variance_reason: isFinal ? nullable(variance) : null,
      results: rows.map((r) => ({
        grade_id: r.grade_id, crates: p.track_crates ? Number(r.crates || 0) : null, kg: p.track_weight ? r.kg || '0' : null,
        rejection_reason: gradeById.get(r.grade_id)?.is_rejection ? nullable(r.reason) : null,
      })),
    }
    return existing ? api.put<Inspection>(`/quality/inspections/${existing.id}`, { ...body, version: existing.version }, key) : api.post<Inspection>('/quality/inspections', { ...body, grn_item_id: line.grn.grn_item_id }, key)
  }, ['/quality/inspections', '/quality/pending', '/quality/summary', '/quality/lines'])
  const completeIt = useWrite<string, Inspection>((inspId, key) => api.post(`/quality/inspections/${inspId}/complete`, undefined, key), ['/quality/inspections', '/quality/pending', '/quality/summary', '/batches', '/inventory/summary'])

  const validate = (): string | null => {
    if (rows.some((r) => !r.grade_id)) return 'Choose a grade on every line.'
    if (new Set(rows.map((r) => r.grade_id)).size !== rows.length) return 'Each grade may appear only once.'
    for (const r of rows) {
      if (p.track_crates && !/^\d+$/.test(r.crates || '0')) return 'Crates must be whole numbers.'
      if (p.track_weight && r.kg && !isKg(r.kg)) return 'Weights must be kg with up to 3 decimals.'
      if (!(Number(r.crates || 0) > 0 || (isKg(r.kg) && toGrams(r.kg) > 0n))) return 'Every grade line needs crates and/or kg greater than zero.'
      if (gradeById.get(r.grade_id)?.is_rejection && r.reason.trim().length < 3) return 'Give a reason for every rejected quantity.'
    }
    if (over) return 'Accepted + rejected quantities exceed what remains to be inspected.'
    if (isFinal && leftover && variance.trim().length < 3) return 'This closes the line with quantities unclassified: record a variance reason.'
    return null
  }

  const submit = async (andComplete: boolean) => {
    const v = validate()
    setError(v)
    if (v) return
    let saved: Inspection
    try {
      saved = await save.mutateAsync()
    } catch (err) {
      setError(errorMessage(err))
      return
    }
    if (!andComplete) {
      toast.success(`${saved.inspection_number} saved as draft`)
      navigate(`/quality/inspections/${saved.id}`)
      return
    }
    setConfirm({
      title: `Complete ${saved.inspection_number}?`,
      description: `${rows.length} batch(es) will be created${rows.some((r) => gradeById.get(r.grade_id)?.is_rejection) ? ', including a quarantine batch for rejected goods' : ''}. Completed inspections cannot be edited.`,
      confirmLabel: 'Complete inspection',
      onConfirm: async () => {
        try {
          await completeIt.mutateAsync(saved.id)
          toast.success(`${saved.inspection_number} completed`, { description: 'Batches created and awaiting putaway.' })
          navigate(`/quality/inspections/${saved.id}`)
        } catch (err) {
          toast.error('Saved as draft but not completed', { description: errorMessage(err) })
          navigate(`/quality/inspections/${saved.id}`)
        }
      },
    })
  }

  const update = (key: string, patch: Partial<Row>) => setRows((rs) => rs.map((r) => (r.key === key ? { ...r, ...patch } : r)))
  const busy = save.isPending || completeIt.isPending

  return (
    <>
      <PageHeader
        title={existing ? `Edit ${existing.inspection_number}` : 'Record inspection'}
        description={`${line.product.name} · ${line.grn.grn_number} line ${line.grn.line_no} · ${line.supplier.name} → ${line.warehouse.code}`}
        actions={
          <>
            <Button variant="outline" onClick={() => navigate(-1)}><ArrowLeft /> Back</Button>
            <Button variant="outline" onClick={() => void submit(false)} disabled={busy}>{save.isPending ? <Loader2 className="animate-spin" /> : <Save />} Save draft</Button>
            <Button onClick={() => void submit(true)} disabled={busy}><CheckCircle2 /> Save &amp; complete</Button>
          </>
        }
      />
      <div className="grid gap-4 xl:grid-cols-[1fr_22rem]">
        <div className="flex min-w-0 flex-col gap-4">
          <Card>
            <CardHeader><CardTitle className="text-base">Inspection</CardTitle></CardHeader>
            <CardContent className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
              <F id="at" label="Inspected at (Asia/Karachi)"><Input id="at" type="datetime-local" value={inspectedAt} onChange={(e) => setInspectedAt(e.target.value)} /></F>
              <F id="hv" label="Harvest date (supplied)"><Input id="hv" type="date" value={harvest} onChange={(e) => setHarvest(e.target.value)} /></F>
              <F id="bb" label="Best-before (supplied)"><Input id="bb" type="date" value={bestBefore} onChange={(e) => setBestBefore(e.target.value)} /></F>
              <div className="hidden lg:block" />
              <F id="obs" label="Quality observations" className="md:col-span-2"><Textarea id="obs" rows={3} value={observations} onChange={(e) => setObservations(e.target.value)} placeholder="Size, colour, firmness, defects, brix…" /></F>
              <F id="notes" label="Notes" className="md:col-span-2"><Textarea id="notes" rows={3} value={notes} onChange={(e) => setNotes(e.target.value)} /></F>
            </CardContent>
          </Card>

          <Card className="gap-0 overflow-hidden py-0">
            <CardHeader className="flex flex-row items-center justify-between border-b py-4">
              <CardTitle className="text-base">Classification by grade</CardTitle>
              <Button variant="outline" size="sm" onClick={() => setRows((r) => [...r, newRow()])}><Plus /> Add grade</Button>
            </CardHeader>
            <div className="divide-y">
              {rows.map((r) => {
                const g = gradeById.get(r.grade_id)
                return (
                  <div key={r.key} className={cn('grid gap-3 p-4 sm:grid-cols-12', g?.is_rejection && 'bg-destructive/5')}>
                    <F id={`g-${r.key}`} label="Grade" className="sm:col-span-4">
                      <Select value={r.grade_id || undefined} onValueChange={(v) => update(r.key, { grade_id: v })}>
                        <SelectTrigger id={`g-${r.key}`} className="w-full"><SelectValue placeholder="Select grade" /></SelectTrigger>
                        <SelectContent>{(grades.data ?? []).map((x) => <SelectItem key={x.id} value={x.id}>{x.name}{x.is_rejection ? ' (rejection)' : ''}</SelectItem>)}</SelectContent>
                      </Select>
                    </F>
                    {p.track_crates ? <F id={`c-${r.key}`} label="Crates" className="sm:col-span-2"><Input id={`c-${r.key}`} inputMode="numeric" value={r.crates} onChange={(e) => update(r.key, { crates: e.target.value })} /></F> : null}
                    {p.track_weight ? <F id={`k-${r.key}`} label="Weight (kg)" className="sm:col-span-3"><Input id={`k-${r.key}`} inputMode="decimal" placeholder="0.000" value={r.kg} onChange={(e) => update(r.key, { kg: e.target.value })} /></F> : null}
                    <div className="flex items-end justify-end sm:col-span-3">
                      <Button variant="ghost" size="sm" className="text-muted-foreground" onClick={() => setRows((rs) => rs.filter((x) => x.key !== r.key))} disabled={rows.length === 1}><Trash2 /> Remove</Button>
                    </div>
                    {g?.is_rejection ? (
                      <F id={`r-${r.key}`} label="Rejection reason *" className="sm:col-span-12">
                        <Input id={`r-${r.key}`} value={r.reason} onChange={(e) => update(r.key, { reason: e.target.value })} placeholder="e.g. Mould, split skins, frost damage" />
                        <p className="mt-1 text-xs text-destructive">Rejected goods become a quarantine batch and are never saleable.</p>
                      </F>
                    ) : null}
                  </div>
                )
              })}
            </div>
          </Card>

          <Card>
            <CardContent className="flex flex-col gap-3">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <Label htmlFor="final">Final inspection for this line</Label>
                  <p className="text-xs text-muted-foreground">Closes the line. Anything not classified must be explained (sorting loss, scale variance…).</p>
                </div>
                <Switch id="final" checked={isFinal} onCheckedChange={setFinal} />
              </div>
              {isFinal && leftover && !over ? (
                <F id="var" label={`Variance reason (${afterC !== null ? formatCrates(afterC) : ''}${afterC !== null && afterK !== null ? ' · ' : ''}${afterK !== null ? formatKg(fromGrams(afterK)) : ''} unclassified) *`}>
                  <Textarea id="var" rows={2} value={variance} onChange={(e) => setVariance(e.target.value)} />
                </F>
              ) : null}
            </CardContent>
          </Card>
          {error ? <p className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive" role="alert">{error}</p> : null}
        </div>

        <Card className="h-fit">
          <CardHeader><CardTitle className="text-base">Line balance</CardTitle></CardHeader>
          <CardContent className="tabular grid grid-cols-[1fr_auto_auto] gap-x-3 gap-y-1.5 text-sm">
            <span />
            {p.track_crates ? <span className="text-right text-xs text-muted-foreground">Crates</span> : <span />}
            {p.track_weight ? <span className="text-right text-xs text-muted-foreground">kg</span> : <span />}
            <BalRow label="Received" c={line.qty.received_crates} k={line.qty.received_kg} />
            <BalRow label="Already classified" c={line.qty.classified_crates} k={line.qty.classified_kg} />
            <BalRow label="Remaining" c={remC} k={remK} bold />
            <BalRow label="This inspection" c={p.track_crates ? sumCrates : null} k={p.track_weight ? fromGrams(sumKg) : null} />
            <BalRow label="After this" c={afterC} k={afterK === null ? null : fromGrams(afterK)} bold danger={over} />
            {over ? <p className="col-span-3 mt-2 text-xs text-destructive">Accepted + rejected would exceed what was received.</p> : null}
            {!over && leftover && !isFinal ? <p className="col-span-3 mt-2 text-xs text-muted-foreground">The rest stays pending for a later inspection and cannot become stock.</p> : null}
          </CardContent>
        </Card>
      </div>
      <ConfirmDialog request={confirm} onClose={() => setConfirm(null)} />
    </>
  )
}

function BalRow({ label, c, k, bold, danger }: { label: string; c: number | null; k: string | null; bold?: boolean; danger?: boolean }) {
  return (
    <>
      <span className={cn('text-muted-foreground', bold && 'font-medium text-foreground')}>{label}</span>
      <span className={cn('text-right', bold && 'font-semibold', danger && 'text-destructive')}>{c === null ? '' : formatCrates(c, false)}</span>
      <span className={cn('text-right', bold && 'font-semibold', danger && 'text-destructive')}>{k === null ? '' : formatKg(k, false)}</span>
    </>
  )
}

function F({ id, label, className, children }: { id: string; label: string; className?: string; children: React.ReactNode }) {
  return <div className={cn('flex flex-col gap-1.5', className)}><Label htmlFor={id}>{label}</Label>{children}</div>
}

// ======================================================================= detail

export function InspectionDetailPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const q = useQuery({ queryKey: ['/quality/inspections', id], queryFn: ({ signal }) => api.get<Inspection>(`/quality/inspections/${id}`, undefined, signal) })
  const [confirm, setConfirm] = useState<ConfirmRequest | null>(null)
  const [reason, setReason] = useState<ReasonRequest | null>(null)
  const act = useWrite<{ path: string; body?: unknown }, Inspection>(({ path, body }, key) => api.post(`/quality/inspections/${id}/${path}`, body, key), ['/quality/inspections', '/quality/pending', '/quality/summary', '/batches', '/inventory/summary'])
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />
  if (!q.data) return <Skeleton className="h-96 w-full" />
  const d = q.data
  const can = (a: string) => d.actions.includes(a)
  const p = d.product
  return (
    <>
      <PageHeader
        title={d.inspection_number}
        description={`${p.name} · ${d.grn.grn_number} line ${d.grn.line_no} · ${d.supplier.name} → ${d.warehouse.code}`}
        actions={
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => navigate(-1)}><ArrowLeft /> Back</Button>
            {can('edit') ? <Button variant="outline" asChild><Link to={`/quality/inspections/${d.id}/edit`}><Pencil /> Edit</Link></Button> : null}
            {can('cancel') ? <Button variant="outline" onClick={() => setReason({ title: `Cancel ${d.inspection_number}?`, description: 'Cancelled inspections classify nothing; the quantities stay pending.', confirmLabel: 'Cancel inspection', destructive: true, onConfirm: async (r) => { await act.mutateAsync({ path: 'cancel', body: { reason: r } }); toast.success('Inspection cancelled') } })}><Ban /> Cancel</Button> : null}
            {can('complete') ? <Button onClick={() => setConfirm({ title: `Complete ${d.inspection_number}?`, description: `Creates ${d.results.length} batch(es). Completed inspections cannot be edited.`, confirmLabel: 'Complete inspection', onConfirm: async () => { try { await act.mutateAsync({ path: 'complete' }); toast.success('Inspection completed', { description: 'Batches created and awaiting putaway.' }) } catch (err) { toast.error('Could not complete', { description: errorMessage(err) }); throw err } } })}><CheckCircle2 /> Complete</Button> : null}
          </div>
        }
      />
      <div className="grid gap-4 xl:grid-cols-[1fr_22rem]">
        <div className="flex min-w-0 flex-col gap-4">
          <Card>
            <CardContent>
              <dl className="grid grid-cols-2 gap-4 md:grid-cols-4">
                <M label="Status"><div className="flex gap-1"><InspectionStatusBadge status={d.status} />{d.is_final ? <Badge variant="outline">Final</Badge> : null}</div></M>
                <M label="Inspected (PKT)">{formatDateTime(d.inspected_at)}</M>
                <M label="Inspector">{d.inspector?.full_name ?? '—'}</M>
                <M label="Receiving note"><Link className="font-mono text-primary hover:underline" to={`/receiving/${d.grn.grn_id}`}>{d.grn.grn_number}</Link></M>
                <M label="Harvest date (supplied)">{d.harvest_date ?? '—'}</M>
                <M label="Best-before (supplied)">{d.supplier_best_before ?? '—'}</M>
                {d.completed_at ? <M label="Completed">{d.completed_by?.full_name} · {formatDateTime(d.completed_at)}</M> : null}
                {d.cancel_reason ? <M label="Cancelled">{d.cancel_reason}</M> : null}
                {d.observations ? <div className="col-span-2"><M label="Observations"><span className="font-normal whitespace-pre-wrap">{d.observations}</span></M></div> : null}
                {d.notes ? <div className="col-span-2"><M label="Notes"><span className="font-normal whitespace-pre-wrap">{d.notes}</span></M></div> : null}
              </dl>
            </CardContent>
          </Card>
          <Card className="gap-0 overflow-hidden py-0">
            <CardHeader className="border-b py-4"><CardTitle className="text-base">Results</CardTitle></CardHeader>
            <Table>
              <TableHeader><TableRow className="hover:bg-transparent"><TableHead>Grade</TableHead><TableHead>Quantity</TableHead><TableHead>Batch</TableHead></TableRow></TableHeader>
              <TableBody>
                {d.results.map((r) => (
                  <TableRow key={r.id} className={cn(r.is_rejection && 'bg-destructive/5')}>
                    <TableCell><div className="font-medium">{r.grade.name}</div>{r.rejection_reason ? <div className="text-xs text-destructive">{r.rejection_reason}</div> : null}</TableCell>
                    <TableCell><Qty crates={r.crates} kg={r.kg} /></TableCell>
                    <TableCell>{r.batch_id ? <div className="flex flex-col gap-1"><Link className="font-mono text-[13px] text-primary hover:underline" to={`/batches/${r.batch_id}`}>{r.batch_code}</Link>{r.is_rejection ? <QuarantineBadge /> : null}</div> : <span className="text-xs text-muted-foreground">Created on completion</span>}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            {d.is_final && d.status === 'COMPLETED' ? (
              <p className="border-t px-4 py-2 text-xs text-muted-foreground">
                Line closed. Unclassified: {p.track_crates ? formatCrates(d.unaccounted_crates ?? 0) : ''}{p.track_crates && p.track_weight ? ' · ' : ''}{p.track_weight ? formatKg(d.unaccounted_kg ?? '0') : ''}
                {d.variance_reason ? ` (${d.variance_reason})` : ''}
              </p>
            ) : null}
          </Card>
        </div>
        <Card className="h-fit">
          <CardHeader><CardTitle className="text-base">Whole GRN line</CardTitle></CardHeader>
          <CardContent className="tabular grid grid-cols-[1fr_auto_auto] gap-x-3 gap-y-1.5 text-sm">
            <span />{p.track_crates ? <span className="text-right text-xs text-muted-foreground">Crates</span> : <span />}{p.track_weight ? <span className="text-right text-xs text-muted-foreground">kg</span> : <span />}
            <BalRow label="Received" c={d.line.received_crates} k={d.line.received_kg} />
            <BalRow label="Accepted" c={d.line.accepted_crates} k={d.line.accepted_kg} />
            <BalRow label="Rejected" c={d.line.rejected_crates} k={d.line.rejected_kg} danger />
            <BalRow label="Pending inspection" c={d.line.remaining_crates} k={d.line.remaining_kg} bold />
            <p className="col-span-3 mt-2 text-xs text-muted-foreground">Totals of completed inspections only.</p>
          </CardContent>
        </Card>
      </div>
      <ConfirmDialog request={confirm} onClose={() => setConfirm(null)} />
      <ReasonDialog request={reason} onClose={() => setReason(null)} />
    </>
  )
}

function M({ label, children }: { label: string; children: React.ReactNode }) {
  return <div className="flex flex-col gap-0.5"><dt className="text-xs text-muted-foreground">{label}</dt><dd className="text-sm font-medium">{children}</dd></div>
}
