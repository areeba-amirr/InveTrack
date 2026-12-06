import { Info } from 'lucide-react'
import { Controller } from 'react-hook-form'
import { z } from 'zod'

import { NONE, SelectField, TextAreaField, TextField } from '@/components/forms/fields'
import { type ResourceConfig, ResourcePage } from '@/components/resource/ResourcePage'
import { Badge } from '@/components/ui/badge'
import { Label } from '@/components/ui/label'
import { RadioGroup, RadioGroupItem } from '@/components/ui/radio-group'
import { useOptions } from '@/lib/api/hooks'
import type { Category, DurationUnit, Grade, Product, ShelfLifeRule } from '@/lib/api/types'
import { nullable } from '@/lib/forms'
import { optionalText } from '@/lib/validation'

const UNITS: { value: DurationUnit; label: string }[] = [
  { value: 'HOURS', label: 'Hours' },
  { value: 'DAYS', label: 'Days' },
  { value: 'WEEKS', label: 'Weeks' },
]

const schema = z
  .object({
    target: z.enum(['product', 'category']),
    product_id: z.string(),
    category_id: z.string(),
    grade_id: z.string(),
    duration_value: z
      .string()
      .trim()
      .regex(/^\d{1,4}$/, 'Whole number')
      .refine((v) => Number(v) > 0 && Number(v) <= 3650, 'Between 1 and 3650'),
    duration_unit: z.enum(['HOURS', 'DAYS', 'WEEKS']),
    storage_conditions: z.string().trim().max(200),
    notes: optionalText(),
  })
  .superRefine((v, ctx) => {
    if (v.target === 'product' && (!v.product_id || v.product_id === NONE)) ctx.addIssue({ code: 'custom', message: 'Choose a product', path: ['product_id'] })
    if (v.target === 'category' && (!v.category_id || v.category_id === NONE)) ctx.addIssue({ code: 'custom', message: 'Choose a category', path: ['category_id'] })
  })
type Form = z.infer<typeof schema>

const unitLabel = (u: DurationUnit, n: number) => `${n} ${u.toLowerCase().replace(/s$/, n === 1 ? '' : 's')}`

function Fields({ form, mode }: { form: Parameters<ResourceConfig<ShelfLifeRule, Form>['renderFields']>[0]; mode: string }) {
  const { register, control, watch, formState: { errors } } = form
  const target = watch('target')
  const creating = mode === 'create'
  const products = useOptions<Product>('/products')
  const categories = useOptions<Category>('/product-categories')
  const grades = useOptions<Grade>('/product-grades')
  return (
    <>
      <div className="flex flex-col gap-2">
        <Label>Applies to</Label>
        <Controller
          control={control}
          name="target"
          render={({ field }) => (
            <RadioGroup value={field.value} onValueChange={field.onChange} className="flex gap-6" disabled={!creating}>
              <label className="flex items-center gap-2 text-sm">
                <RadioGroupItem value="product" /> A product
              </label>
              <label className="flex items-center gap-2 text-sm">
                <RadioGroupItem value="category" /> A category
              </label>
            </RadioGroup>
          )}
        />
        {!creating ? <p className="text-xs text-muted-foreground">The target cannot be changed. Deactivate this rule and create a new one instead.</p> : null}
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        {target === 'product' ? (
          <SelectField control={control} name="product_id" label="Product" required disabled={!creating} error={errors.product_id?.message}
            options={(products.data ?? []).map((p) => ({ value: p.id, label: `${p.sku} · ${p.name}` }))} />
        ) : (
          <SelectField control={control} name="category_id" label="Category" required disabled={!creating} error={errors.category_id?.message}
            options={(categories.data ?? []).map((c) => ({ value: c.id, label: `${c.code} · ${c.name}` }))} />
        )}
        <SelectField control={control} name="grade_id" label="Grade" disabled={!creating} hint="Leave as 'Any grade' unless grades keep differently."
          options={[{ value: NONE, label: 'Any grade' }, ...(grades.data ?? []).map((g) => ({ value: g.id, label: g.name }))]} />
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        <TextField register={register} name="duration_value" label="Estimated shelf life" required inputMode="numeric" error={errors.duration_value?.message} />
        <SelectField control={control} name="duration_unit" label="Unit" required options={UNITS} />
      </div>
      <TextField register={register} name="storage_conditions" label="Storage conditions" placeholder="e.g. Cold store 4–8 °C, 85–90% RH" error={errors.storage_conditions?.message} />
      <TextAreaField register={register} name="notes" label="Notes / source of estimate" error={errors.notes?.message} />
    </>
  )
}

const config: ResourceConfig<ShelfLifeRule, Form> = {
  title: 'Shelf-life configuration',
  description: 'Estimated shelf life per product or category, optionally per grade.',
  path: '/shelf-life-rules',
  noun: 'shelf-life rule',
  readPermission: 'shelf_life.read',
  managePermission: 'shelf_life.manage',
  searchPlaceholder: 'Search notes or storage conditions',
  wideForm: true,
  banner: (
    <div className="mb-4 flex gap-2.5 rounded-md border border-warning/40 bg-warning/10 px-3 py-2.5 text-sm">
      <Info className="mt-0.5 size-4 shrink-0" />
      <p>
        These values are <strong>configured estimates</strong> used to calculate an <em>estimated</em> best-before date
        for batches. They do not predict actual spoilage. A product-specific rule overrides a category rule, and a
        grade-specific rule overrides an "any grade" rule.
      </p>
    </div>
  ),
  columns: [
    {
      key: 'target',
      header: 'Applies to',
      cell: (r) =>
        r.product ? (
          <span><Badge variant="outline" className="mr-1.5">Product</Badge>{r.product.name}</span>
        ) : (
          <span><Badge variant="secondary" className="mr-1.5">Category</Badge>{r.category?.name}</span>
        ),
    },
    { key: 'grade', header: 'Grade', cell: (r) => r.grade?.name ?? <span className="text-muted-foreground">Any grade</span> },
    { key: 'duration', header: 'Est. shelf life', cell: (r) => <span className="tabular font-medium">~{unitLabel(r.duration_unit, r.duration_value)}</span> },
    { key: 'storage', header: 'Storage', cell: (r) => <span className="line-clamp-1 text-muted-foreground">{r.storage_conditions}</span>, hideBelow: 'lg' },
  ],
  schema,
  defaults: { target: 'product', product_id: '', category_id: '', grade_id: NONE, duration_value: '', duration_unit: 'DAYS', storage_conditions: '', notes: '' },
  fieldNames: ['product_id', 'category_id', 'grade_id', 'duration_value', 'duration_unit', 'storage_conditions', 'notes'],
  toForm: (r) => ({
    target: r.product ? 'product' : 'category',
    product_id: r.product?.id ?? '',
    category_id: r.category?.id ?? '',
    grade_id: r.grade?.id ?? NONE,
    duration_value: String(r.duration_value),
    duration_unit: r.duration_unit,
    storage_conditions: r.storage_conditions ?? '',
    notes: r.notes ?? '',
  }),
  toCreate: (f) => ({
    product_id: f.target === 'product' ? f.product_id : null,
    category_id: f.target === 'category' ? f.category_id : null,
    grade_id: f.grade_id === NONE ? null : f.grade_id,
    duration_value: Number(f.duration_value),
    duration_unit: f.duration_unit,
    storage_conditions: nullable(f.storage_conditions),
    notes: nullable(f.notes),
  }),
  toUpdate: (f) => ({
    duration_value: Number(f.duration_value),
    duration_unit: f.duration_unit,
    storage_conditions: nullable(f.storage_conditions),
    notes: nullable(f.notes),
  }),
  rowLabel: (r) => `${r.product?.name ?? r.category?.name ?? ''}${r.grade ? ` · ${r.grade.name}` : ''}`,
  renderFields: (form, mode) => <Fields form={form} mode={mode} />,
}

export const ShelfLifePage = () => <ResourcePage config={config} />
