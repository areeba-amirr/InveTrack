/** Page configs for categories, grades, crate types, suppliers, customers and warehouses. */

import { z } from 'zod'

import { CodeText } from '@/components/data/StatusBadge'
import { SwitchField, TextAreaField, TextField } from '@/components/forms/fields'
import type { ResourceConfig } from '@/components/resource/ResourcePage'
import { Badge } from '@/components/ui/badge'
import type { Category, CrateType, Grade, Partner, Warehouse } from '@/lib/api/types'
import { nullable } from '@/lib/forms'
import { codeField, nameField, optionalEmail, optionalPhone, optionalText } from '@/lib/validation'

// ------------------------------------------------------------------ categories

const categorySchema = z.object({ code: codeField(), name: nameField(120), description: optionalText() })
type CategoryForm = z.infer<typeof categorySchema>

export const categoriesConfig: ResourceConfig<Category, CategoryForm> = {
  title: 'Product categories',
  description: 'Group products (e.g. Citrus) so shelf-life estimates can be configured per category.',
  path: '/product-categories',
  noun: 'category',
  readPermission: 'products.read',
  managePermission: 'products.manage',
  searchPlaceholder: 'Search code or name',
  columns: [
    { key: 'code', header: 'Code', cell: (r) => <CodeText>{r.code}</CodeText> },
    { key: 'name', header: 'Name', cell: (r) => r.name },
    { key: 'description', header: 'Description', cell: (r) => <span className="line-clamp-1 text-muted-foreground">{r.description}</span>, hideBelow: 'md' },
  ],
  schema: categorySchema,
  defaults: { code: '', name: '', description: '' },
  fieldNames: ['code', 'name', 'description'],
  toForm: (r) => ({ code: r.code, name: r.name, description: r.description ?? '' }),
  toCreate: (f) => ({ code: f.code, name: f.name, description: nullable(f.description) }),
  toUpdate: (f) => ({ name: f.name, description: nullable(f.description) }),
  rowLabel: (r) => `${r.code} · ${r.name}`,
  renderFields: ({ register, formState: { errors } }, mode) => (
    <>
      <TextField register={register} name="code" label="Code" required disabled={mode !== 'create'} error={errors.code?.message} hint={mode === 'create' ? 'Stored in upper case. Cannot be changed later.' : 'Codes cannot be changed.'} />
      <TextField register={register} name="name" label="Name" required error={errors.name?.message} />
      <TextAreaField register={register} name="description" label="Description" error={errors.description?.message} />
    </>
  ),
}

// ------------------------------------------------------------------ grades

const gradeSchema = z.object({
  code: codeField(),
  name: nameField(80),
  description: optionalText(),
  is_rejection: z.boolean(),
  sort_order: z
    .string()
    .trim()
    .regex(/^\d{1,5}$/, 'Whole number from 0 to 10000')
    .refine((v) => Number(v) <= 10000, 'Whole number from 0 to 10000'),
})
type GradeForm = z.infer<typeof gradeSchema>

export const gradesConfig: ResourceConfig<Grade, GradeForm> = {
  title: 'Product grades',
  description: 'Configurable quality classifications used at inspection (from Phase 3).',
  path: '/product-grades',
  noun: 'grade',
  readPermission: 'grades.read',
  managePermission: 'grades.manage',
  searchPlaceholder: 'Search code or name',
  banner: (
    <p className="mb-4 rounded-md border bg-muted/40 px-3 py-2 text-sm text-muted-foreground">
      A grade marked <strong>rejection</strong> is a quality classification only. How rejected goods are stored
      (quarantine) and excluded from sale is handled by the receiving workflow in a later phase.
    </p>
  ),
  columns: [
    { key: 'order', header: 'Order', cell: (r) => <span className="tabular text-muted-foreground">{r.sort_order}</span>, className: 'w-16' },
    { key: 'code', header: 'Code', cell: (r) => <CodeText>{r.code}</CodeText> },
    { key: 'name', header: 'Name', cell: (r) => r.name },
    { key: 'kind', header: 'Classification', cell: (r) => (r.is_rejection ? <Badge variant="destructive">Rejection</Badge> : <Badge variant="outline">Accepted</Badge>) },
  ],
  schema: gradeSchema,
  defaults: { code: '', name: '', description: '', is_rejection: false, sort_order: '0' },
  fieldNames: ['code', 'name', 'description', 'is_rejection', 'sort_order'],
  toForm: (r) => ({ code: r.code, name: r.name, description: r.description ?? '', is_rejection: r.is_rejection, sort_order: String(r.sort_order) }),
  toCreate: (f) => ({ code: f.code, name: f.name, description: nullable(f.description), is_rejection: f.is_rejection, sort_order: Number(f.sort_order) }),
  toUpdate: (f) => ({ name: f.name, description: nullable(f.description), is_rejection: f.is_rejection, sort_order: Number(f.sort_order) }),
  rowLabel: (r) => `${r.code} · ${r.name}`,
  renderFields: ({ register, control, formState: { errors } }, mode) => (
    <>
      <div className="grid gap-4 sm:grid-cols-2">
        <TextField register={register} name="code" label="Code" required disabled={mode !== 'create'} error={errors.code?.message} />
        <TextField register={register} name="sort_order" label="Display order" type="number" error={errors.sort_order?.message} />
      </div>
      <TextField register={register} name="name" label="Name" required error={errors.name?.message} />
      <TextAreaField register={register} name="description" label="Description" error={errors.description?.message} />
      <SwitchField control={control} name="is_rejection" label="Rejection grade" hint="Marks goods that failed quality inspection." />
    </>
  ),
}

// ------------------------------------------------------------------ crate types

const crateSchema = z.object({
  code: codeField(),
  name: nameField(120),
  description: optionalText(),
  tare_weight_kg: z
    .string()
    .trim()
    .regex(/^\d{1,3}(\.\d{1,3})?$/, 'Enter kg with up to 3 decimals, e.g. 1.850')
    .refine((v) => Number(v) > 0, 'Must be greater than 0'),
})
type CrateForm = z.infer<typeof crateSchema>

export const crateTypesConfig: ResourceConfig<CrateType, CrateForm> = {
  title: 'Crate types',
  description: 'Crate types and their empty (tare) weight. Each type has its own tare; there is no universal crate weight.',
  path: '/crate-types',
  noun: 'crate type',
  readPermission: 'crate_types.read',
  managePermission: 'crate_types.manage',
  searchPlaceholder: 'Search code or name',
  banner: (
    <p className="mb-4 rounded-md border bg-muted/40 px-3 py-2 text-sm text-muted-foreground">
      Tare weight is a <strong>reference value</strong> for the empty crate. Net weight at receiving is always
      calculated from the actual weighed gross and tare, never from crate counts.
    </p>
  ),
  columns: [
    { key: 'code', header: 'Code', cell: (r) => <CodeText>{r.code}</CodeText> },
    { key: 'name', header: 'Name', cell: (r) => r.name },
    { key: 'tare', header: 'Tare (kg)', cell: (r) => <span className="tabular">{r.tare_weight_kg}</span>, className: 'text-right' },
  ],
  schema: crateSchema,
  defaults: { code: '', name: '', description: '', tare_weight_kg: '' },
  fieldNames: ['code', 'name', 'description', 'tare_weight_kg'],
  toForm: (r) => ({ code: r.code, name: r.name, description: r.description ?? '', tare_weight_kg: r.tare_weight_kg }),
  toCreate: (f) => ({ code: f.code, name: f.name, description: nullable(f.description), tare_weight_kg: f.tare_weight_kg }),
  toUpdate: (f) => ({ name: f.name, description: nullable(f.description), tare_weight_kg: f.tare_weight_kg }),
  rowLabel: (r) => `${r.code} · ${r.name}`,
  renderFields: ({ register, formState: { errors } }, mode) => (
    <>
      <div className="grid gap-4 sm:grid-cols-2">
        <TextField register={register} name="code" label="Code" required disabled={mode !== 'create'} error={errors.code?.message} />
        <TextField register={register} name="tare_weight_kg" label="Tare weight (kg)" required inputMode="decimal" placeholder="1.850" error={errors.tare_weight_kg?.message} />
      </div>
      <TextField register={register} name="name" label="Name" required error={errors.name?.message} />
      <TextAreaField register={register} name="description" label="Description" error={errors.description?.message} />
    </>
  ),
}

// ------------------------------------------------------------------ suppliers & customers

const partnerSchema = z.object({
  code: codeField(),
  name: nameField(),
  contact_person: z.string().trim().max(120),
  phone: optionalPhone,
  email: optionalEmail,
  address: optionalText(),
})
type PartnerForm = z.infer<typeof partnerSchema>

function partnerConfig(kind: 'supplier' | 'customer'): ResourceConfig<Partner, PartnerForm> {
  const supplier = kind === 'supplier'
  return {
    title: supplier ? 'Suppliers' : 'Customers',
    description: supplier ? 'Farms and vendors supplying goods.' : 'Buyers receiving dispatched goods.',
    path: supplier ? '/suppliers' : '/customers',
    noun: kind,
    readPermission: `${kind}s.read`,
    managePermission: `${kind}s.manage`,
    searchPlaceholder: 'Search code, name, contact or phone',
    columns: [
      { key: 'code', header: 'Code', cell: (r) => <CodeText>{r.code}</CodeText> },
      { key: 'name', header: 'Name', cell: (r) => <span className="font-medium">{r.name}</span> },
      { key: 'contact', header: 'Contact', cell: (r) => r.contact_person ?? <span className="text-muted-foreground">—</span>, hideBelow: 'md' },
      { key: 'phone', header: 'Phone', cell: (r) => <span className="tabular">{r.phone ?? '—'}</span>, hideBelow: 'lg' },
      { key: 'email', header: 'Email', cell: (r) => r.email ?? <span className="text-muted-foreground">—</span>, hideBelow: 'lg' },
    ],
    schema: partnerSchema,
    defaults: { code: '', name: '', contact_person: '', phone: '', email: '', address: '' },
    fieldNames: ['code', 'name', 'contact_person', 'phone', 'email', 'address'],
    toForm: (r) => ({ code: r.code, name: r.name, contact_person: r.contact_person ?? '', phone: r.phone ?? '', email: r.email ?? '', address: r.address ?? '' }),
    toCreate: (f) => ({ code: f.code, name: f.name, contact_person: nullable(f.contact_person), phone: nullable(f.phone), email: nullable(f.email), address: nullable(f.address) }),
    toUpdate: (f) => ({ name: f.name, contact_person: nullable(f.contact_person), phone: nullable(f.phone), email: nullable(f.email), address: nullable(f.address) }),
    rowLabel: (r) => `${r.code} · ${r.name}`,
    wideForm: true,
    renderFields: ({ register, formState: { errors } }, mode) => (
      <>
        <div className="grid gap-4 sm:grid-cols-3">
          <TextField register={register} name="code" label="Code" required disabled={mode !== 'create'} error={errors.code?.message} />
          <TextField register={register} name="name" label="Name" required error={errors.name?.message} className="sm:col-span-2" />
        </div>
        <div className="grid gap-4 sm:grid-cols-3">
          <TextField register={register} name="contact_person" label="Contact person" error={errors.contact_person?.message} />
          <TextField register={register} name="phone" label="Phone" type="tel" error={errors.phone?.message} />
          <TextField register={register} name="email" label="Email" type="email" error={errors.email?.message} />
        </div>
        <TextAreaField register={register} name="address" label="Address" error={errors.address?.message} />
      </>
    ),
  }
}

export const suppliersConfig = partnerConfig('supplier')
export const customersConfig = partnerConfig('customer')

// ------------------------------------------------------------------ warehouses

const warehouseSchema = z.object({ code: codeField(), name: nameField(), address: optionalText(), description: optionalText() })
type WarehouseForm = z.infer<typeof warehouseSchema>

export const warehousesConfig: ResourceConfig<Warehouse, WarehouseForm> = {
  title: 'Warehouses',
  description: 'Company warehouses. You only see warehouses assigned to you.',
  path: '/warehouses',
  noun: 'warehouse',
  readPermission: 'warehouses.read',
  managePermission: 'warehouses.manage',
  searchPlaceholder: 'Search code or name',
  columns: [
    { key: 'code', header: 'Code', cell: (r) => <CodeText>{r.code}</CodeText> },
    { key: 'name', header: 'Name', cell: (r) => <span className="font-medium">{r.name}</span> },
    { key: 'address', header: 'Address', cell: (r) => <span className="line-clamp-1 text-muted-foreground">{r.address}</span>, hideBelow: 'md' },
  ],
  schema: warehouseSchema,
  defaults: { code: '', name: '', address: '', description: '' },
  fieldNames: ['code', 'name', 'address', 'description'],
  toForm: (r) => ({ code: r.code, name: r.name, address: r.address ?? '', description: r.description ?? '' }),
  toCreate: (f) => ({ code: f.code, name: f.name, address: nullable(f.address), description: nullable(f.description) }),
  toUpdate: (f) => ({ name: f.name, address: nullable(f.address), description: nullable(f.description) }),
  rowLabel: (r) => `${r.code} · ${r.name}`,
  renderFields: ({ register, formState: { errors } }, mode) => (
    <>
      <div className="grid gap-4 sm:grid-cols-3">
        <TextField register={register} name="code" label="Code" required disabled={mode !== 'create'} error={errors.code?.message} hint={mode === 'create' ? 'e.g. KHI1. Appears in batch codes later.' : undefined} />
        <TextField register={register} name="name" label="Name" required error={errors.name?.message} className="sm:col-span-2" />
      </div>
      <TextAreaField register={register} name="address" label="Address" error={errors.address?.message} />
      <TextAreaField register={register} name="description" label="Description" error={errors.description?.message} />
    </>
  ),
}
