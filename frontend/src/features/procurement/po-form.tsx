import { zodResolver } from '@hookform/resolvers/zod'
import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, Loader2, Plus, Save, Trash2 } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Controller, useFieldArray, useForm, useWatch } from 'react-hook-form'
import { Link, useNavigate, useParams } from 'react-router'
import { toast } from 'sonner'
import { z } from 'zod'

import { AccessDenied, ErrorState } from '@/components/data/states'
import { FieldShell, NONE, SelectField, TextAreaField, TextField } from '@/components/forms/fields'
import { PageHeader } from '@/components/PageHeader'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { api } from '@/lib/api/client'
import { useOptions, useWrite } from '@/lib/api/hooks'
import type { Grade, Partner, Product, PurchaseOrder, Warehouse } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { businessToday } from '@/lib/format'
import { applyServerErrors, nullable } from '@/lib/forms'
import { formatKg, fromGrams, isKg, toGrams } from '@/lib/qty'
import { cn } from '@/lib/utils'

const kgText = z.string().trim().refine((v) => v === '' || (isKg(v) && toGrams(v) > 0n), 'kg > 0, up to 3 decimals')
const cratesText = z.string().trim().refine((v) => v === '' || (/^\d{1,7}$/.test(v) && Number(v) > 0), 'Whole number > 0')
const moneyText = z.string().trim().refine((v) => v === '' || /^\d{1,12}(\.\d{1,2})?$/.test(v), 'Amount, up to 2 decimals')

const lineSchema = z
  .object({
    product_id: z.string().min(1, 'Choose a product'),
    grade_id: z.string(),
    ordered_crates: cratesText,
    ordered_kg: kgText,
    unit_price: moneyText,
    price_unit: z.string(),
    notes: z.string().max(2000),
  })
  .superRefine((l, ctx) => {
    if (!l.ordered_crates && !l.ordered_kg) ctx.addIssue({ code: 'custom', path: ['ordered_kg'], message: 'Enter crates and/or kg' })
    if (l.unit_price && l.price_unit === NONE) ctx.addIssue({ code: 'custom', path: ['price_unit'], message: 'Per kg or per crate?' })
    if (l.unit_price && l.price_unit === 'KG' && !l.ordered_kg) ctx.addIssue({ code: 'custom', path: ['ordered_kg'], message: 'Needed for a per-kg price' })
    if (l.unit_price && l.price_unit === 'CRATE' && !l.ordered_crates) ctx.addIssue({ code: 'custom', path: ['ordered_crates'], message: 'Needed for a per-crate price' })
  })

const schema = z
  .object({
    supplier_id: z.string().min(1, 'Choose a supplier'),
    warehouse_id: z.string().min(1, 'Choose a warehouse'),
    order_date: z.string().min(1, 'Required'),
    expected_date: z.string(),
    notes: z.string().max(2000),
    lines: z.array(lineSchema).min(1, 'Add at least one line'),
  })
  .refine((v) => !v.expected_date || v.expected_date >= v.order_date, { path: ['expected_date'], message: 'Cannot be before the order date' })
type Form = z.infer<typeof schema>

const emptyLine: Form['lines'][number] = { product_id: '', grade_id: NONE, ordered_crates: '', ordered_kg: '', unit_price: '', price_unit: NONE, notes: '' }

function toForm(po: PurchaseOrder): Form {
  return {
    supplier_id: po.supplier.id,
    warehouse_id: po.warehouse.id,
    order_date: po.order_date,
    expected_date: po.expected_date ?? '',
    notes: po.notes ?? '',
    lines: po.lines.map((l) => ({
      product_id: l.product.id,
      grade_id: l.grade?.id ?? NONE,
      ordered_crates: l.ordered_crates ? String(l.ordered_crates) : '',
      ordered_kg: l.ordered_kg ?? '',
      unit_price: l.unit_price ?? '',
      price_unit: l.price_unit ?? NONE,
      notes: l.notes ?? '',
    })),
  }
}

function toPayload(f: Form) {
  return {
    supplier_id: f.supplier_id,
    warehouse_id: f.warehouse_id,
    order_date: f.order_date,
    expected_date: f.expected_date || null,
    notes: nullable(f.notes),
    lines: f.lines.map((l) => ({
      product_id: l.product_id,
      grade_id: l.grade_id === NONE ? null : l.grade_id,
      ordered_crates: l.ordered_crates ? Number(l.ordered_crates) : null,
      ordered_kg: l.ordered_kg || null,
      unit_price: l.unit_price || null,
      price_unit: l.unit_price ? l.price_unit : null,
      notes: nullable(l.notes),
    })),
  }
}

function cents(price: string): bigint {
  const [int, frac = ''] = price.split('.')
  return BigInt(int) * 100n + BigInt((frac + '00').slice(0, 2))
}

function formatCents(c: bigint): string {
  const int = (c / 100n).toLocaleString('en-US')
  return `${int}.${(c % 100n).toString().padStart(2, '0')}`
}

/** Exact line value (no floating point): price × ordered kg or × ordered crates. */
function lineValue(l: Form['lines'][number]): string | null {
  if (!l.unit_price || l.price_unit === NONE || !/^\d+(\.\d{1,2})?$/.test(l.unit_price)) return null
  if (l.price_unit === 'KG' && isKg(l.ordered_kg)) {
    const c = cents(l.unit_price) * toGrams(l.ordered_kg)
    return formatCents((c + 500n) / 1000n) // round half up to the cent
  }
  if (l.price_unit === 'CRATE' && /^\d+$/.test(l.ordered_crates)) return formatCents(cents(l.unit_price) * BigInt(l.ordered_crates))
  return null
}

export function PurchaseOrderFormPage() {
  const { id } = useParams()
  const editing = Boolean(id)
  const { can } = useAuth()
  const existing = useQuery({
    queryKey: ['/purchase-orders', id],
    queryFn: ({ signal }) => api.get<PurchaseOrder>(`/purchase-orders/${id}`, undefined, signal),
    enabled: editing,
  })
  if (!can('purchase_orders.manage')) {
    return (
      <>
        <PageHeader title={editing ? 'Edit purchase order' : 'New purchase order'} />
        <AccessDenied />
      </>
    )
  }
  if (editing && existing.error) return <ErrorState error={existing.error} onRetry={() => void existing.refetch()} />
  if (editing && !existing.data) return <Skeleton className="h-96 w-full" />
  if (existing.data && existing.data.status !== 'DRAFT') {
    return (
      <>
        <PageHeader title={`Edit ${existing.data.po_number}`} />
        <Card><CardContent className="py-10 text-center text-sm text-muted-foreground">
          Only draft purchase orders can be edited. <Link className="text-primary underline" to={`/purchase-orders/${existing.data.id}`}>Back to the order</Link>
        </CardContent></Card>
      </>
    )
  }
  return <POForm key={existing.data?.version ?? 'new'} po={existing.data ?? null} />
}

function POForm({ po }: { po: PurchaseOrder | null }) {
  const navigate = useNavigate()
  const suppliers = useOptions<Partner>('/suppliers')
  const warehouses = useOptions<Warehouse>('/warehouses')
  const products = useOptions<Product>('/products')
  const grades = useOptions<Grade>('/product-grades')
  const productById = useMemo(() => new Map((products.data ?? []).map((p) => [p.id, p])), [products.data])
  const [formError, setFormError] = useState<string | null>(null)

  const form = useForm<Form>({
    resolver: zodResolver(schema),
    defaultValues: po ? toForm(po) : { supplier_id: '', warehouse_id: '', order_date: businessToday(), expected_date: '', notes: '', lines: [emptyLine] },
  })
  const { fields, append, remove } = useFieldArray({ control: form.control, name: 'lines' })
  const lines = useWatch({ control: form.control, name: 'lines' })
  const errors = form.formState.errors

  const save = useWrite<Form, PurchaseOrder>(
    (f, key) => (po ? api.put<PurchaseOrder>(`/purchase-orders/${po.id}`, { ...toPayload(f), version: po.version }, key) : api.post<PurchaseOrder>('/purchase-orders', toPayload(f), key)),
    ['/purchase-orders'],
  )

  const onSubmit = form.handleSubmit(async (f) => {
    setFormError(null)
    try {
      const saved = await save.mutateAsync(f)
      toast.success(po ? `Saved ${saved.po_number}` : `Created ${saved.po_number}`, { description: 'Saved as draft. Submit it for approval when ready.' })
      navigate(`/purchase-orders/${saved.id}`)
    } catch (err) {
      setFormError(applyServerErrors(err, form.setError, ['supplier_id', 'warehouse_id', 'order_date', 'expected_date', 'notes']))
    }
  })

  const totalKg = fromGrams(lines.reduce((s, l) => s + (isKg(l.ordered_kg) ? toGrams(l.ordered_kg) : 0n), 0n))
  const totalCrates = lines.reduce((s, l) => s + (/^\d+$/.test(l.ordered_crates) ? Number(l.ordered_crates) : 0), 0)

  return (
    <form onSubmit={onSubmit} noValidate>
      <PageHeader
        title={po ? `Edit ${po.po_number}` : 'New purchase order'}
        description="Saved as a draft. A purchase order records what was ordered; it never changes inventory."
        actions={
          <>
            <Button type="button" variant="outline" asChild>
              <Link to={po ? `/purchase-orders/${po.id}` : '/purchase-orders'}>
                <ArrowLeft /> Back
              </Link>
            </Button>
            <Button type="submit" disabled={save.isPending}>
              {save.isPending ? <Loader2 className="animate-spin" /> : <Save />} Save draft
            </Button>
          </>
        }
      />
      <fieldset disabled={save.isPending} className="flex flex-col gap-4">
        <Card>
          <CardHeader><CardTitle className="text-base">Order details</CardTitle></CardHeader>
          <CardContent className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
            <SelectField control={form.control} name="supplier_id" label="Supplier" required error={errors.supplier_id?.message}
              options={(suppliers.data ?? []).map((s) => ({ value: s.id, label: `${s.code} · ${s.name}` }))} />
            <SelectField control={form.control} name="warehouse_id" label="Destination warehouse" required error={errors.warehouse_id?.message}
              options={(warehouses.data ?? []).map((w) => ({ value: w.id, label: `${w.code} · ${w.name}` }))} />
            <TextField register={form.register} name="order_date" label="Order date" type="date" required error={errors.order_date?.message} />
            <TextField register={form.register} name="expected_date" label="Expected delivery" type="date" error={errors.expected_date?.message} />
            <TextAreaField register={form.register} name="notes" label="Notes" rows={2} className="md:col-span-2 lg:col-span-4" error={errors.notes?.message} />
          </CardContent>
        </Card>

        <Card className="gap-0 py-0">
          <CardHeader className="flex flex-row items-center justify-between border-b py-4">
            <CardTitle className="text-base">Lines</CardTitle>
            <Button type="button" variant="outline" size="sm" onClick={() => append(emptyLine)}>
              <Plus /> Add line
            </Button>
          </CardHeader>
          <CardContent className="flex flex-col divide-y p-0">
            {fields.map((field, i) => {
              const line = lines[i] ?? emptyLine
              const product = productById.get(line.product_id)
              const e = errors.lines?.[i]
              const value = lineValue(line)
              return (
                <div key={field.id} className="grid gap-3 p-4 lg:grid-cols-12">
                  <div className="flex items-start gap-2 lg:col-span-4">
                    <span className="tabular mt-8 w-5 shrink-0 text-xs text-muted-foreground">{i + 1}</span>
                    <SelectField control={form.control} name={`lines.${i}.product_id`} label="Product" required error={e?.product_id?.message} className="flex-1"
                      options={(products.data ?? []).map((p) => ({ value: p.id, label: `${p.sku} · ${p.name}` }))} />
                  </div>
                  <SelectField control={form.control} name={`lines.${i}.grade_id`} label="Grade" className="lg:col-span-2"
                    options={[{ value: NONE, label: 'Any grade' }, ...(grades.data ?? []).filter((g) => !g.is_rejection).map((g) => ({ value: g.id, label: g.name }))]} />
                  <TextField register={form.register} name={`lines.${i}.ordered_crates`} label="Crates" inputMode="numeric" className="lg:col-span-2"
                    disabled={product ? !product.track_crates : false} error={e?.ordered_crates?.message}
                    hint={product && !product.track_crates ? 'Not tracked in crates' : undefined} />
                  <TextField register={form.register} name={`lines.${i}.ordered_kg`} label="Weight (kg)" inputMode="decimal" placeholder="0.000" className="lg:col-span-2"
                    disabled={product ? !product.track_weight : false} error={e?.ordered_kg?.message}
                    hint={product && !product.track_weight ? 'Not tracked by weight' : undefined} />
                  <div className="flex items-start justify-end lg:col-span-2">
                    <Button type="button" variant="ghost" size="sm" className="mt-6 text-muted-foreground" onClick={() => remove(i)} disabled={fields.length === 1} aria-label={`Remove line ${i + 1}`}>
                      <Trash2 /> Remove
                    </Button>
                  </div>
                  <div className="grid gap-3 sm:grid-cols-3 lg:col-span-12 lg:grid-cols-12 lg:pl-7">
                    <TextField register={form.register} name={`lines.${i}.unit_price`} label="Unit price (PKR)" inputMode="decimal" className="lg:col-span-2" error={e?.unit_price?.message} />
                    <Controller control={form.control} name={`lines.${i}.price_unit`} render={({ field: f }) => (
                      <FieldShell id={`price-unit-${i}`} label="Per" error={e?.price_unit?.message} className="lg:col-span-2">
                        <Select value={f.value} onValueChange={f.onChange}>
                          <SelectTrigger id={`price-unit-${i}`} className="w-full"><SelectValue /></SelectTrigger>
                          <SelectContent>
                            <SelectItem value={NONE}>No price</SelectItem>
                            <SelectItem value="KG">per kg</SelectItem>
                            <SelectItem value="CRATE">per crate</SelectItem>
                          </SelectContent>
                        </Select>
                      </FieldShell>
                    )} />
                    <TextField register={form.register} name={`lines.${i}.notes`} label="Line notes" className="lg:col-span-6" />
                    <div className="flex flex-col justify-end lg:col-span-2">
                      <span className="text-xs text-muted-foreground">Line value</span>
                      <span className={cn('tabular text-sm font-medium', !value && 'text-muted-foreground')}>{value ? `PKR ${value}` : '—'}</span>
                    </div>
                  </div>
                </div>
              )
            })}
            {errors.lines?.root?.message || errors.lines?.message ? <p className="p-4 text-sm text-destructive">{errors.lines?.root?.message ?? errors.lines?.message}</p> : null}
          </CardContent>
          <div className="flex flex-wrap items-center justify-end gap-x-6 gap-y-1 border-t bg-muted/30 px-4 py-3 text-sm">
            <span className="text-muted-foreground">Totals</span>
            <span className="tabular font-medium">{totalCrates.toLocaleString('en-US')} crates</span>
            <span className="tabular font-medium">{formatKg(totalKg)}</span>
          </div>
        </Card>
        <p className="text-xs text-muted-foreground">
          Crates and kilograms are ordered independently. Weight is never calculated from a crate count.
        </p>
        {formError ? <p className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive" role="alert">{formError}</p> : null}
      </fieldset>
    </form>
  )
}
