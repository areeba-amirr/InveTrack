import { z } from 'zod'

import { CodeText } from '@/components/data/StatusBadge'
import { NONE, SelectField, SwitchField, TextAreaField, TextField } from '@/components/forms/fields'
import { type ResourceConfig, ResourcePage } from '@/components/resource/ResourcePage'
import { Badge } from '@/components/ui/badge'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useOptions } from '@/lib/api/hooks'
import type { Category, CrateType, Product } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { nullable } from '@/lib/forms'
import { codeField, nameField, optionalText } from '@/lib/validation'

import { categoriesConfig } from './configs'

const productSchema = z
  .object({
    sku: codeField('SKU'),
    name: nameField(),
    description: optionalText(),
    category_id: z.string(),
    default_crate_type_id: z.string(),
    track_crates: z.boolean(),
    track_weight: z.boolean(),
  })
  .refine((v) => v.track_crates || v.track_weight, { message: 'Track at least one unit', path: ['track_weight'] })
type ProductForm = z.infer<typeof productSchema>

const idOrNull = (v: string) => (v && v !== NONE ? v : null)

function ProductFields({ form, mode }: { form: Parameters<ResourceConfig<Product, ProductForm>['renderFields']>[0]; mode: string }) {
  const { register, control, formState: { errors } } = form
  const categories = useOptions<Category>('/product-categories')
  const crates = useOptions<CrateType>('/crate-types', useAuth().can('crate_types.read'))
  return (
    <>
      <div className="grid gap-4 sm:grid-cols-3">
        <TextField register={register} name="sku" label="SKU / code" required disabled={mode !== 'create'} error={errors.sku?.message} />
        <TextField register={register} name="name" label="Product name" required error={errors.name?.message} className="sm:col-span-2" />
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        <SelectField
          control={control}
          name="category_id"
          label="Category"
          error={errors.category_id?.message}
          options={[{ value: NONE, label: 'No category' }, ...(categories.data ?? []).map((c) => ({ value: c.id, label: `${c.code} · ${c.name}` }))]}
        />
        <SelectField
          control={control}
          name="default_crate_type_id"
          label="Default crate type"
          hint="Suggested at receiving. Tare is still weighed."
          error={errors.default_crate_type_id?.message}
          options={[{ value: NONE, label: 'None' }, ...(crates.data ?? []).map((c) => ({ value: c.id, label: `${c.code} · ${c.name} (${c.tare_weight_kg} kg)` }))]}
        />
      </div>
      <TextAreaField register={register} name="description" label="Description" error={errors.description?.message} />
      <div className="grid gap-2 sm:grid-cols-2">
        <SwitchField control={control} name="track_crates" label="Track crates" hint="Count of crates" />
        <SwitchField control={control} name="track_weight" label="Track weight (kg)" hint="Measured net kilograms" error={errors.track_weight?.message} />
      </div>
      <p className="text-xs text-muted-foreground">
        Crates and kilograms are recorded independently. Weight is never derived from a crate count.
      </p>
    </>
  )
}

function CategoryFilter({ value, onChange }: { value: string | undefined; onChange: (v: string | undefined) => void }) {
  const categories = useOptions<Category>('/product-categories')
  return (
    <Select value={value ?? NONE} onValueChange={(v) => onChange(v === NONE ? undefined : v)}>
      <SelectTrigger className="w-full sm:w-48" aria-label="Category filter">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={NONE}>All categories</SelectItem>
        {(categories.data ?? []).map((c) => (
          <SelectItem key={c.id} value={c.id}>
            {c.name}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}

const productsConfig: ResourceConfig<Product, ProductForm> = {
  title: 'Products',
  description: 'Products tracked in inventory. Stock quantities arrive with receiving in a later phase.',
  path: '/products',
  noun: 'product',
  readPermission: 'products.read',
  managePermission: 'products.manage',
  searchPlaceholder: 'Search SKU or name',
  wideForm: true,
  filters: (set, current) => <CategoryFilter value={current.category_id as string | undefined} onChange={(v) => set({ category_id: v })} />,
  columns: [
    { key: 'sku', header: 'SKU', cell: (r) => <CodeText>{r.sku}</CodeText> },
    { key: 'name', header: 'Name', cell: (r) => <span className="font-medium">{r.name}</span> },
    { key: 'category', header: 'Category', cell: (r) => r.category?.name ?? <span className="text-muted-foreground">—</span>, hideBelow: 'md' },
    {
      key: 'units',
      header: 'Tracking',
      cell: (r) => (
        <div className="flex gap-1">
          {r.track_crates ? <Badge variant="outline">Crates</Badge> : null}
          {r.track_weight ? <Badge variant="outline">kg</Badge> : null}
        </div>
      ),
      hideBelow: 'sm',
    },
    { key: 'crate', header: 'Default crate', cell: (r) => r.default_crate_type?.code ?? '—', hideBelow: 'lg' },
  ],
  schema: productSchema,
  defaults: { sku: '', name: '', description: '', category_id: NONE, default_crate_type_id: NONE, track_crates: true, track_weight: true },
  fieldNames: ['sku', 'name', 'description', 'category_id', 'default_crate_type_id', 'track_crates', 'track_weight'],
  toForm: (r) => ({
    sku: r.sku,
    name: r.name,
    description: r.description ?? '',
    category_id: r.category?.id ?? NONE,
    default_crate_type_id: r.default_crate_type?.id ?? NONE,
    track_crates: r.track_crates,
    track_weight: r.track_weight,
  }),
  toCreate: (f) => ({
    sku: f.sku,
    name: f.name,
    description: nullable(f.description),
    category_id: idOrNull(f.category_id),
    default_crate_type_id: idOrNull(f.default_crate_type_id),
    track_crates: f.track_crates,
    track_weight: f.track_weight,
  }),
  toUpdate: (f) => ({
    name: f.name,
    description: nullable(f.description),
    category_id: idOrNull(f.category_id),
    default_crate_type_id: idOrNull(f.default_crate_type_id),
    track_crates: f.track_crates,
    track_weight: f.track_weight,
  }),
  rowLabel: (r) => `${r.sku} · ${r.name}`,
  renderFields: (form, mode) => <ProductFields form={form} mode={mode} />,
}

export function ProductsPage() {
  return (
    <Tabs defaultValue="products" className="gap-4">
      <TabsList>
        <TabsTrigger value="products">Products</TabsTrigger>
        <TabsTrigger value="categories">Categories</TabsTrigger>
      </TabsList>
      <TabsContent value="products">
        <ResourcePage config={productsConfig} />
      </TabsContent>
      <TabsContent value="categories">
        <ResourcePage config={categoriesConfig} />
      </TabsContent>
    </Tabs>
  )
}
