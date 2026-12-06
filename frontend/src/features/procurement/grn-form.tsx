import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, Loader2, Save, Search, Send } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Controller, useFieldArray, useForm, useWatch, type UseFormReturn } from 'react-hook-form'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { toast } from 'sonner'

import { AccessDenied, EmptyState, ErrorState } from '@/components/data/states'
import { POStatusBadge } from '@/components/procurement/DocStatusBadge'
import { PageHeader } from '@/components/PageHeader'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'
import { api } from '@/lib/api/client'
import { useOptions, useWrite } from '@/lib/api/hooks'
import type { CrateType, GoodsReceipt, POLine, POListItem, PurchaseOrder } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatBusinessDate, isoToKarachiLocal, karachiLocalToIso } from '@/lib/format'
import { errorMessage, nullable } from '@/lib/forms'
import { formatCrates, formatKg, formatSigned, fromGrams, isKg, signOf, subKg, toGrams } from '@/lib/qty'
import { cn } from '@/lib/utils'

const NO_CRATE = '__none__'

interface LineForm {
  po_item_id: string
  include: boolean
  received_crates: string
  weight_method: 'NET' | 'GROSS_TARE'
  gross_kg: string
  tare_kg: string
  net_kg: string
  crate_type_id: string
  damaged_crates: string
  damaged_kg: string
  notes: string
}

interface Form {
  received_at: string
  delivery_reference: string
  vehicle_no: string
  driver_name: string
  notes: string
  lines: LineForm[]
}

function blankLine(l: POLine): LineForm {
  return { po_item_id: l.id, include: false, received_crates: '', weight_method: 'NET', gross_kg: '', tare_kg: '', net_kg: '', crate_type_id: NO_CRATE, damaged_crates: '', damaged_kg: '', notes: '' }
}

function nowKarachi(): string {
  return isoToKarachiLocal(new Date().toISOString())
}

/** Net weight for a line as entered: gross − tare when measured that way, else the net field. */
function effectiveNet(l: LineForm): string | null {
  if (l.weight_method === 'GROSS_TARE') {
    if (!isKg(l.gross_kg) || !isKg(l.tare_kg)) return null
    return subKg(l.gross_kg, l.tare_kg)
  }
  return isKg(l.net_kg) ? fromGrams(toGrams(l.net_kg)) : null
}

/** Client-side checks mirroring the server, returning messages per line (server re-validates). */
function lineProblems(l: LineForm, po: POLine): string[] {
  const out: string[] = []
  const p = po.product
  const crates = l.received_crates.trim()
  if (p.track_crates && crates === '') out.push('Enter crates received (0 if none).')
  if (crates !== '' && !/^\d+$/.test(crates)) out.push('Crates must be a whole number.')
  if (p.track_weight) {
    if (l.weight_method === 'GROSS_TARE') {
      if (!isKg(l.gross_kg) || !isKg(l.tare_kg)) out.push('Enter measured gross and tare (kg, up to 3 decimals).')
      else if (toGrams(l.tare_kg) > toGrams(l.gross_kg)) out.push('Tare cannot exceed gross: net weight would be negative.')
    } else if (!isKg(l.net_kg) || toGrams(l.net_kg) < 0n) out.push('Enter the net weight (kg, up to 3 decimals).')
  }
  const net = effectiveNet(l)
  if (!(Number(crates || 0) > 0 || (net !== null && toGrams(net) > 0n))) out.push('Enter a crate count and/or weight greater than zero.')
  if (l.damaged_crates && (!/^\d+$/.test(l.damaged_crates) || Number(l.damaged_crates) > Number(crates || 0))) out.push('Damaged crates cannot exceed received crates.')
  if (l.damaged_kg && (!isKg(l.damaged_kg) || net === null || toGrams(l.damaged_kg) > toGrams(net))) out.push('Damaged weight cannot exceed received net weight.')
  return out
}

function toPayloadLine(l: LineForm, po: POLine) {
  const p = po.product
  return {
    po_item_id: l.po_item_id,
    received_crates: p.track_crates ? Number(l.received_crates || 0) : null,
    weight_method: p.track_weight ? l.weight_method : null,
    gross_kg: p.track_weight && l.weight_method === 'GROSS_TARE' ? l.gross_kg : null,
    tare_kg: p.track_weight && l.weight_method === 'GROSS_TARE' ? l.tare_kg : null,
    net_kg: p.track_weight && l.weight_method === 'NET' ? l.net_kg : null,
    crate_type_id: l.crate_type_id === NO_CRATE ? null : l.crate_type_id,
    damaged_crates: l.damaged_crates ? Number(l.damaged_crates) : null,
    damaged_kg: l.damaged_kg || null,
    notes: nullable(l.notes),
  }
}

// ======================================================================= page shell

export function GoodsReceiptFormPage() {
  const { id } = useParams()
  const [params, setParams] = useSearchParams()
  const { can } = useAuth()
  const editing = Boolean(id)
  const grn = useQuery({ queryKey: ['/goods-receipts', id], queryFn: ({ signal }) => api.get<GoodsReceipt>(`/goods-receipts/${id}`, undefined, signal), enabled: editing })
  const poId = editing ? grn.data?.purchase_order.id : (params.get('po') ?? undefined)
  const po = useQuery({ queryKey: ['/purchase-orders', poId], queryFn: ({ signal }) => api.get<PurchaseOrder>(`/purchase-orders/${poId}`, undefined, signal), enabled: !!poId })

  if (!can('goods_receipts.manage')) {
    return (
      <>
        <PageHeader title="Receive goods" />
        <AccessDenied />
      </>
    )
  }
  if (!editing && !poId) return <POPicker onPick={(picked) => setParams({ po: picked, ...(params.get('corrects') ? { corrects: params.get('corrects')! } : {}) })} />
  const err = grn.error ?? po.error
  if (err) return <ErrorState error={err} onRetry={() => { void grn.refetch(); void po.refetch() }} />
  if ((editing && !grn.data) || !po.data) return <Skeleton className="h-[32rem] w-full" />
  if (grn.data && grn.data.status !== 'DRAFT') {
    return (
      <Card><CardContent className="py-10 text-center text-sm text-muted-foreground">
        Only draft receiving notes can be edited. <Link className="text-primary underline" to={`/receiving/${grn.data.id}`}>Back to {grn.data.grn_number}</Link>
      </CardContent></Card>
    )
  }
  return <GRNForm key={grn.data?.version ?? po.data.id} po={po.data} grn={grn.data ?? null} corrects={params.get('corrects')} />
}

function POPicker({ onPick }: { onPick: (id: string) => void }) {
  const [q, setQ] = useState('')
  const list = useQuery({ queryKey: ['/purchase-orders/receivable', q], queryFn: ({ signal }) => api.get<POListItem[]>('/purchase-orders/receivable', { q }, signal) })
  return (
    <>
      <PageHeader title="Receive goods" description="Choose the approved purchase order this delivery belongs to." />
      <Card className="gap-0 overflow-hidden py-0">
        <div className="border-b p-3">
          <div className="relative w-full sm:w-96">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
            <Input autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder="PO number or supplier" className="pl-8" aria-label="Search purchase orders" />
          </div>
        </div>
        {list.error ? <ErrorState error={list.error} onRetry={() => void list.refetch()} /> : list.isPending ? (
          <div className="flex flex-col gap-2 p-4">{Array.from({ length: 3 }, (_, i) => <Skeleton key={i} className="h-12" />)}</div>
        ) : list.data.length === 0 ? (
          <EmptyState title="No purchase orders awaiting delivery" description="Only approved or partially received orders can be received against." />
        ) : (
          <ul className="divide-y">
            {list.data.map((p) => (
              <li key={p.id}>
                <button type="button" onClick={() => onPick(p.id)} className="flex w-full flex-wrap items-center gap-x-4 gap-y-1 px-4 py-3 text-left hover:bg-muted/50">
                  <span className="font-mono text-[13px] font-medium">{p.po_number}</span>
                  <span className="font-medium">{p.supplier.name}</span>
                  <span className="text-sm text-muted-foreground">{p.warehouse.code} · ordered {formatBusinessDate(p.order_date)}{p.expected_date ? ` · expected ${formatBusinessDate(p.expected_date)}` : ''}</span>
                  <span className="ml-auto"><POStatusBadge status={p.status} /></span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </>
  )
}

// ======================================================================= form

function GRNForm({ po, grn, corrects }: { po: PurchaseOrder; grn: GoodsReceipt | null; corrects: string | null }) {
  const navigate = useNavigate()
  const { can } = useAuth()
  const crates = useOptions<CrateType>('/crate-types', can('crate_types.read'))
  const [formError, setFormError] = useState<string | null>(null)
  const [problems, setProblems] = useState<Record<number, string[]>>({})

  const defaults = useMemo<Form>(() => {
    const byItem = new Map((grn?.lines ?? []).map((l) => [l.po_item_id, l]))
    return {
      received_at: grn ? isoToKarachiLocal(grn.received_at) : nowKarachi(),
      delivery_reference: grn?.delivery_reference ?? '',
      vehicle_no: grn?.vehicle_no ?? '',
      driver_name: grn?.driver_name ?? '',
      notes: grn?.notes ?? '',
      lines: po.lines.map((pl) => {
        const g = byItem.get(pl.id)
        if (!g) return blankLine(pl)
        return {
          po_item_id: pl.id,
          include: true,
          received_crates: g.received_crates === null ? '' : String(g.received_crates),
          weight_method: g.weight_method ?? 'NET',
          gross_kg: g.gross_kg ?? '',
          tare_kg: g.tare_kg ?? '',
          net_kg: g.weight_method === 'NET' ? (g.net_kg ?? '') : '',
          crate_type_id: g.crate_type?.id ?? NO_CRATE,
          damaged_crates: g.damaged_crates === null ? '' : String(g.damaged_crates),
          damaged_kg: g.damaged_kg ?? '',
          notes: g.notes ?? '',
        }
      }),
    }
  }, [po, grn])

  const form = useForm<Form>({ defaultValues: defaults })
  const { fields } = useFieldArray({ control: form.control, name: 'lines' })
  const lines = useWatch({ control: form.control, name: 'lines' })

  const save = useWrite<Form, GoodsReceipt>(async (values, key) => {
    const included = values.lines.map((l, i) => ({ l, pl: po.lines[i] })).filter(({ l }) => l.include)
    const body = {
      received_at: karachiLocalToIso(values.received_at),
      delivery_reference: nullable(values.delivery_reference),
      vehicle_no: nullable(values.vehicle_no),
      driver_name: nullable(values.driver_name),
      notes: nullable(values.notes),
      lines: included.map(({ l, pl }) => toPayloadLine(l, pl)),
    }
    return grn
      ? api.put<GoodsReceipt>(`/goods-receipts/${grn.id}`, { ...body, version: grn.version }, key)
      : api.post<GoodsReceipt>('/goods-receipts', { ...body, po_id: po.id, corrects_grn_id: corrects }, key)
  }, ['/goods-receipts', '/purchase-orders'])
  const submitNote = useWrite<string, GoodsReceipt>((grnId, key) => api.post<GoodsReceipt>(`/goods-receipts/${grnId}/submit`, undefined, key), ['/goods-receipts'])

  const handle = (submit: boolean) =>
    form.handleSubmit(async (values) => {
      setFormError(null)
      if (!values.received_at) return setFormError('Enter when the goods arrived.')
      const found: Record<number, string[]> = {}
      values.lines.forEach((l, i) => {
        if (!l.include) return
        const p = lineProblems(l, po.lines[i])
        if (p.length) found[i] = p
      })
      setProblems(found)
      if (!values.lines.some((l) => l.include)) return setFormError('Select at least one line that was delivered.')
      if (Object.keys(found).length) return setFormError('Fix the highlighted lines.')
      let saved: GoodsReceipt
      try {
        saved = await save.mutateAsync(values)
      } catch (err) {
        setFormError(errorMessage(err))
        return
      }
      if (!submit) {
        toast.success(`${saved.grn_number} saved as draft`)
        navigate(`/receiving/${saved.id}`)
        return
      }
      try {
        await submitNote.mutateAsync(saved.id)
        toast.success(`${saved.grn_number} submitted for verification`)
      } catch (err) {
        // The draft is safely saved; show it so the user can submit again from there.
        toast.error(`${saved.grn_number} was saved as a draft but not submitted`, { description: errorMessage(err) })
      }
      navigate(`/receiving/${saved.id}`)
    })

  const anyOver = lines.some((l, i) => {
    if (!l.include) return false
    const pl = po.lines[i]
    const overC = pl.remaining_crates !== null && /^\d+$/.test(l.received_crates) && Number(l.received_crates) > pl.remaining_crates
    const net = effectiveNet(l)
    const overK = pl.remaining_kg !== null && net !== null && toGrams(net) > toGrams(pl.remaining_kg)
    return overC || overK
  })

  return (
    <form noValidate onSubmit={handle(false)}>
      <PageHeader
        title={grn ? `Edit ${grn.grn_number}` : 'Receive goods'}
        description={`Against ${po.po_number} · ${po.supplier.name} → ${po.warehouse.code}. Recording a delivery does not create inventory.`}
        actions={
          <>
            <Button type="button" variant="outline" asChild>
              <Link to={grn ? `/receiving/${grn.id}` : `/purchase-orders/${po.id}`}><ArrowLeft /> Back</Link>
            </Button>
            <Button type="submit" variant="outline" disabled={save.isPending || submitNote.isPending}>
              {save.isPending ? <Loader2 className="animate-spin" /> : <Save />} Save draft
            </Button>
            <Button type="button" onClick={handle(true)} disabled={save.isPending}>
              <Send /> Save &amp; submit
            </Button>
          </>
        }
      />
      {corrects ? <p className="mb-4 rounded-md border border-chart-2/30 bg-chart-2/5 px-3 py-2 text-sm">This receiving note corrects a reversed one. Enter the correct quantities as actually delivered.</p> : null}
      <fieldset disabled={save.isPending} className="flex flex-col gap-4">
        <Card>
          <CardHeader><CardTitle className="text-base">Delivery</CardTitle></CardHeader>
          <CardContent className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
            <Field id="received_at" label="Arrived at (Asia/Karachi)" required>
              <Input id="received_at" type="datetime-local" {...form.register('received_at')} max={nowKarachi()} />
            </Field>
            <Field id="delivery_reference" label="Supplier delivery note / ref."><Input id="delivery_reference" {...form.register('delivery_reference')} maxLength={80} /></Field>
            <Field id="vehicle_no" label="Vehicle no."><Input id="vehicle_no" {...form.register('vehicle_no')} maxLength={30} /></Field>
            <Field id="driver_name" label="Driver"><Input id="driver_name" {...form.register('driver_name')} maxLength={80} /></Field>
            <Field id="notes" label="Notes" className="md:col-span-2 lg:col-span-4"><Textarea id="notes" rows={2} {...form.register('notes')} maxLength={2000} /></Field>
          </CardContent>
        </Card>

        <Card className="gap-0 overflow-hidden py-0">
          <CardHeader className="border-b py-4">
            <CardTitle className="text-base">What arrived</CardTitle>
            <p className="text-sm text-muted-foreground">
              Tick each delivered line. Record crates and weight as counted and weighed. Weight is never derived from crates.
            </p>
          </CardHeader>
          <div className="divide-y">
            {fields.map((f, i) => (
              <LineEditor key={f.id} index={i} form={form} line={lines[i]} po={po.lines[i]} crateTypes={crates.data ?? []} problems={problems[i] ?? []} />
            ))}
          </div>
        </Card>
        {anyOver ? (
          <p className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive">
            Some quantities exceed what remains on the order. You can still record them; a user with over-receipt authorization must verify this note and give a reason.
          </p>
        ) : null}
        {formError ? <p className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive" role="alert">{formError}</p> : null}
      </fieldset>
    </form>
  )
}

function Field({ id, label, required, className, children }: { id: string; label: string; required?: boolean; className?: string; children: React.ReactNode }) {
  return (
    <div className={cn('flex flex-col gap-1.5', className)}>
      <Label htmlFor={id}>{label}{required ? <span className="text-destructive"> *</span> : null}</Label>
      {children}
    </div>
  )
}

function Compare({ label, ordered, prev, remaining, received, kind }: { label: string; ordered: string | number | null; prev: string | number; remaining: string | number | null; received: string | number | null; kind: 'kg' | 'crates' }) {
  const fmt = (v: string | number | null) => (kind === 'kg' ? formatKg(v === null ? null : String(v), false) : formatCrates(v === null ? null : Number(v), false))
  const variance =
    ordered === null || remaining === null || received === null
      ? null
      : kind === 'kg' ? subKg(String(received), String(remaining)) : Number(received) - Number(remaining)
  const sign = signOf(variance)
  return (
    <div className="tabular grid grid-cols-5 gap-2 text-right text-xs">
      <div className="text-left text-muted-foreground">{label}</div>
      <div><div className="text-muted-foreground">Ordered</div><div>{ordered === null ? 'n/a' : fmt(ordered)}</div></div>
      <div><div className="text-muted-foreground">Prev. recv.</div><div>{fmt(prev)}</div></div>
      <div><div className="text-muted-foreground">Remaining</div><div className="font-medium">{remaining === null ? 'n/a' : fmt(remaining)}</div></div>
      <div>
        <div className="text-muted-foreground">This delivery · Variance</div>
        <div className="font-medium">{received === null ? '—' : fmt(received)}</div>
        {variance !== null ? (
          <div className={cn(sign > 0 ? 'text-destructive' : sign < 0 ? 'text-warning-foreground dark:text-warning' : 'text-success')}>
            {sign === 0 ? 'Exact' : `${formatSigned(variance, kind)} ${sign > 0 ? 'over' : 'short'}`}
          </div>
        ) : null}
      </div>
    </div>
  )
}

function LineEditor({ index: i, form, line, po, crateTypes, problems }: { index: number; form: UseFormReturn<Form>; line: LineForm; po: POLine; crateTypes: CrateType[]; problems: string[] }) {
  const p = po.product
  const reg = form.register
  const net = effectiveNet(line)
  const receivedCrates = /^\d+$/.test(line.received_crates) ? Number(line.received_crates) : null
  return (
    <div className={cn('p-4', !line.include && 'bg-muted/20')}>
      <div className="flex flex-wrap items-center gap-3">
        <Controller control={form.control} name={`lines.${i}.include`} render={({ field }) => (
          <label className="flex cursor-pointer items-center gap-2.5">
            <Checkbox checked={field.value} onCheckedChange={(v) => field.onChange(v === true)} aria-label={`Delivered: ${p.name}`} />
            <span className="font-medium">{po.line_no}. {p.name}</span>
          </label>
        )} />
        <span className="text-xs text-muted-foreground">{p.sku}{po.grade ? ` · ${po.grade.name}` : ''}</span>
        {problems.length ? <Badge variant="destructive">Check this line</Badge> : null}
      </div>

      <div className="mt-3 grid gap-3 rounded-md border bg-background p-3">
        {p.track_crates ? <Compare label="Crates" kind="crates" ordered={po.ordered_crates} prev={po.received_crates} remaining={po.remaining_crates} received={line.include ? receivedCrates : null} /> : null}
        {p.track_weight ? <Compare label="Net kg" kind="kg" ordered={po.ordered_kg} prev={po.received_kg} remaining={po.remaining_kg} received={line.include ? net : null} /> : null}
      </div>

      {line.include ? (
        <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-6">
          {p.track_crates ? (
            <Field id={`c-${i}`} label="Crates received" required><Input id={`c-${i}`} inputMode="numeric" {...reg(`lines.${i}.received_crates`)} /></Field>
          ) : null}
          {p.track_weight ? (
            <>
              <Field id={`m-${i}`} label="Weight measured as">
                <Controller control={form.control} name={`lines.${i}.weight_method`} render={({ field }) => (
                  <Select value={field.value} onValueChange={field.onChange}>
                    <SelectTrigger id={`m-${i}`} className="w-full"><SelectValue /></SelectTrigger>
                    <SelectContent>
                      <SelectItem value="GROSS_TARE">Gross &amp; tare (weighed)</SelectItem>
                      <SelectItem value="NET">Net recorded directly</SelectItem>
                    </SelectContent>
                  </Select>
                )} />
              </Field>
              {line.weight_method === 'GROSS_TARE' ? (
                <>
                  <Field id={`g-${i}`} label="Gross (kg)" required><Input id={`g-${i}`} inputMode="decimal" placeholder="0.000" {...reg(`lines.${i}.gross_kg`)} /></Field>
                  <Field id={`t-${i}`} label="Tare (kg)" required><Input id={`t-${i}`} inputMode="decimal" placeholder="0.000" {...reg(`lines.${i}.tare_kg`)} /></Field>
                  <Field id={`n-${i}`} label="Net = gross − tare"><Input id={`n-${i}`} readOnly tabIndex={-1} value={net === null ? '' : net} className={cn('bg-muted/50', net !== null && toGrams(net) < 0n && 'text-destructive')} /></Field>
                </>
              ) : (
                <Field id={`n-${i}`} label="Net weight (kg)" required><Input id={`n-${i}`} inputMode="decimal" placeholder="0.000" {...reg(`lines.${i}.net_kg`)} /></Field>
              )}
            </>
          ) : null}
          <Field id={`ct-${i}`} label="Crate type">
            <Controller control={form.control} name={`lines.${i}.crate_type_id`} render={({ field }) => (
              <Select value={field.value} onValueChange={field.onChange}>
                <SelectTrigger id={`ct-${i}`} className="w-full"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value={NO_CRATE}>Not recorded</SelectItem>
                  {crateTypes.map((c) => <SelectItem key={c.id} value={c.id}>{c.code} · {c.name} (ref. tare {c.tare_weight_kg} kg)</SelectItem>)}
                </SelectContent>
              </Select>
            )} />
          </Field>
          {p.track_crates ? <Field id={`dc-${i}`} label="Damaged crates"><Input id={`dc-${i}`} inputMode="numeric" {...reg(`lines.${i}.damaged_crates`)} /></Field> : null}
          {p.track_weight ? <Field id={`dk-${i}`} label="Damaged kg"><Input id={`dk-${i}`} inputMode="decimal" {...reg(`lines.${i}.damaged_kg`)} /></Field> : null}
          <Field id={`no-${i}`} label="Receiving notes" className="sm:col-span-2 lg:col-span-6"><Input id={`no-${i}`} {...reg(`lines.${i}.notes`)} maxLength={2000} /></Field>
        </div>
      ) : null}
      {problems.length ? (
        <ul className="mt-2 list-disc pl-5 text-xs text-destructive">{problems.map((m) => <li key={m}>{m}</li>)}</ul>
      ) : null}
    </div>
  )
}
