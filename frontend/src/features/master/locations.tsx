import { zodResolver } from '@hookform/resolvers/zod'
import { ChevronDown, ChevronRight, Grid3x3, Layers, MoreHorizontal, Pencil, Plus, Power, PowerOff, ShieldAlert, Square } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useForm, useWatch } from 'react-hook-form'
import { toast } from 'sonner'
import { z } from 'zod'

import { ConfirmDialog, type ConfirmRequest } from '@/components/ConfirmDialog'
import { CodeText, StatusBadge } from '@/components/data/StatusBadge'
import { AccessDenied, EmptyState, ErrorState } from '@/components/data/states'
import { TextAreaField, TextField } from '@/components/forms/fields'
import { FormDialog } from '@/components/forms/FormDialog'
import { PageHeader } from '@/components/PageHeader'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Switch } from '@/components/ui/switch'
import { api } from '@/lib/api/client'
import { useList, useOptions, useWrite } from '@/lib/api/hooks'
import type { Location, LocationType, Warehouse } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { applyServerErrors, nullable, toastError } from '@/lib/forms'
import { cn } from '@/lib/utils'
import { locationCodeField } from '@/lib/validation'

const CHILD: Record<LocationType, LocationType | null> = { ZONE: 'RACK', RACK: 'BIN', BIN: null, QUARANTINE: null }
const ICON: Record<LocationType, typeof Layers> = { ZONE: Layers, RACK: Grid3x3, BIN: Square, QUARANTINE: ShieldAlert }
const LABEL: Record<LocationType, string> = { ZONE: 'Zone', RACK: 'Rack', BIN: 'Bin', QUARANTINE: 'Quarantine area' }
const MAX = 500

const schema = z.object({ code: locationCodeField, name: z.string().trim().max(120), description: z.string().max(2000) })
type Form = z.infer<typeof schema>

type DialogState =
  | { mode: 'create'; type: LocationType; parent: Location | null }
  | { mode: 'edit'; loc: Location }
  | null

export function LocationsPage() {
  const { can } = useAuth()
  const canRead = can('locations.read') && can('warehouses.read')
  const canManage = can('locations.manage')

  const warehouses = useOptions<Warehouse>('/warehouses', canRead)
  const [chosenWarehouseId, setWarehouseId] = useState<string | undefined>()
  // Default to the first accessible warehouse until the user picks one.
  const warehouseId = chosenWarehouseId ?? warehouses.data?.[0]?.id
  const warehouse = warehouses.data?.find((w) => w.id === warehouseId)

  const [showInactive, setShowInactive] = useState(false)
  const list = useList<Location>('/locations', { warehouse_id: warehouseId, page_size: MAX, is_active: showInactive ? undefined : true }, canRead && !!warehouseId)

  const [expanded, setExpanded] = useState<Set<string>>(new Set())
  const children = useMemo(() => {
    const map = new Map<string | null, Location[]>()
    for (const l of list.data?.items ?? []) {
      const k = l.parent_id
      map.set(k, [...(map.get(k) ?? []), l])
    }
    return map
  }, [list.data])

  const [dialog, setDialog] = useState<DialogState>(null)
  const [confirm, setConfirm] = useState<ConfirmRequest | null>(null)
  const [formError, setFormError] = useState<string | null>(null)
  const form = useForm<Form>({ resolver: zodResolver(schema), defaultValues: { code: '', name: '', description: '' } })
  const typedCode = useWatch({ control: form.control, name: 'code' })

  const save = useWrite<{ d: NonNullable<DialogState>; v: Form }, Location>(({ d, v }, key) => {
    if (d.mode === 'create') {
      return api.post<Location>('/locations', {
        warehouse_id: warehouseId,
        parent_id: d.parent?.id ?? null,
        location_type: d.type,
        code: v.code,
        name: nullable(v.name),
        description: nullable(v.description),
      }, key)
    }
    return api.patch<Location>(`/locations/${d.loc.id}`, { name: nullable(v.name), description: nullable(v.description), version: d.loc.version }, key)
  }, ['/locations'])
  const toggle = useWrite<Location, Location>((l, key) => api.patch<Location>(`/locations/${l.id}`, { is_active: !l.is_active, version: l.version }, key), ['/locations'])

  const openCreate = (type: LocationType, parent: Location | null) => {
    setFormError(null)
    save.rotateKey()
    form.reset({ code: '', name: '', description: '' })
    setDialog({ mode: 'create', type, parent })
    if (parent) setExpanded((e) => new Set(e).add(parent.id))
  }
  const openEdit = (loc: Location) => {
    setFormError(null)
    save.rotateKey()
    form.reset({ code: loc.code, name: loc.name ?? '', description: loc.description ?? '' })
    setDialog({ mode: 'edit', loc })
  }
  const onSubmit = form.handleSubmit(async (v) => {
    if (!dialog) return
    try {
      const saved = await save.mutateAsync({ d: dialog, v })
      toast.success(dialog.mode === 'create' ? `Created ${LABEL[saved.location_type].toLowerCase()} ${saved.full_code}` : `Saved ${saved.full_code}`)
      setDialog(null)
    } catch (err) {
      setFormError(applyServerErrors(err, form.setError, ['code', 'name', 'description']))
    }
  })
  const askToggle = (l: Location) =>
    setConfirm({
      title: `${l.is_active ? 'Deactivate' : 'Reactivate'} ${LABEL[l.location_type].toLowerCase()} ${l.full_code}?`,
      description: l.is_active
        ? 'It will no longer be available for new assignments. Locations inside it must be deactivated first.'
        : 'It will be available again. Its parent must be active.',
      confirmLabel: l.is_active ? 'Deactivate' : 'Reactivate',
      destructive: l.is_active,
      onConfirm: async () => {
        try {
          await toggle.mutateAsync(l)
          toast.success(`${l.is_active ? 'Deactivated' : 'Reactivated'} ${l.full_code}`)
        } catch (err) {
          toastError(err, 'Could not change status')
          throw err
        }
      },
    })

  if (!canRead) {
    return (
      <>
        <PageHeader title="Warehouse locations" />
        <AccessDenied />
      </>
    )
  }

  const zones = children.get(null) ?? []
  const toggleExpand = (id: string) => setExpanded((e) => { const n = new Set(e); if (n.has(id)) n.delete(id); else n.add(id); return n })
  const expandAll = () => setExpanded(new Set((list.data?.items ?? []).filter((l) => l.location_type !== 'BIN').map((l) => l.id)))

  const renderNode = (loc: Location, depth: number) => {
    const kids = children.get(loc.id) ?? []
    const open = expanded.has(loc.id)
    const Icon = ICON[loc.location_type]
    const childType = CHILD[loc.location_type]
    return (
      <div key={loc.id}>
        <div className={cn('group flex items-center gap-2 border-b px-3 py-2 hover:bg-muted/40', !loc.is_active && 'opacity-60')} style={{ paddingLeft: 12 + depth * 24 }}>
          <button
            type="button"
            className={cn('grid size-6 place-items-center rounded text-muted-foreground hover:bg-muted', !childType && 'invisible')}
            onClick={() => toggleExpand(loc.id)}
            aria-label={open ? `Collapse ${loc.full_code}` : `Expand ${loc.full_code}`}
            aria-expanded={open}
          >
            {open ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
          </button>
          <Icon className="size-4 shrink-0 text-muted-foreground" />
          <CodeText>{loc.full_code}</CodeText>
          {loc.name ? <span className="truncate text-sm text-muted-foreground">{loc.name}</span> : null}
          <div className="ml-auto flex items-center gap-2">
            {childType ? <span className="hidden text-xs text-muted-foreground sm:inline">{loc.child_count} {LABEL[childType].toLowerCase()}{loc.child_count === 1 ? '' : 's'}</span> : null}
            <StatusBadge active={loc.is_active} className="hidden sm:inline-flex" />
            {canManage ? (
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button variant="ghost" size="icon" aria-label={`Actions for ${loc.full_code}`}>
                    <MoreHorizontal />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  {childType && loc.is_active ? (
                    <DropdownMenuItem onSelect={() => openCreate(childType, loc)}>
                      <Plus /> Add {LABEL[childType].toLowerCase()}
                    </DropdownMenuItem>
                  ) : null}
                  <DropdownMenuItem onSelect={() => openEdit(loc)}>
                    <Pencil /> Edit
                  </DropdownMenuItem>
                  <DropdownMenuItem variant={loc.is_active ? 'destructive' : 'default'} onSelect={() => askToggle(loc)}>
                    {loc.is_active ? <PowerOff /> : <Power />} {loc.is_active ? 'Deactivate' : 'Reactivate'}
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            ) : null}
          </div>
        </div>
        {open ? kids.map((k) => renderNode(k, depth + 1)) : null}
      </div>
    )
  }

  const dialogTitle =
    dialog?.mode === 'create'
      ? `New ${LABEL[dialog.type].toLowerCase()}${dialog.parent ? ` in ${dialog.parent.full_code}` : ` in ${warehouse?.code ?? ''}`}`
      : dialog?.mode === 'edit'
        ? `Edit ${dialog.loc.full_code}`
        : ''

  return (
    <>
      <PageHeader
        title="Warehouse locations"
        description="Warehouse → Zone → Rack → Bin for saleable stock; quarantine areas hold rejected stock only."
        actions={
          canManage && warehouse?.is_active ? (
            <div className="flex gap-2">
              <Button variant="outline" onClick={() => openCreate('QUARANTINE', null)} title="Holds rejected stock only; never saleable">
                <ShieldAlert /> New quarantine area
              </Button>
              <Button onClick={() => openCreate('ZONE', null)}>
                <Plus /> New zone
              </Button>
            </div>
          ) : !canManage ? (
            <Badge variant="secondary">Read-only access</Badge>
          ) : null
        }
      />
      <Card className="gap-0 overflow-hidden py-0">
        <div className="flex flex-col gap-3 border-b p-3 sm:flex-row sm:items-center">
          <div className="flex items-center gap-2">
            <Label htmlFor="wh-select" className="shrink-0">Warehouse</Label>
            <Select value={warehouseId} onValueChange={(v) => { setWarehouseId(v); setExpanded(new Set()) }}>
              <SelectTrigger id="wh-select" className="w-full sm:w-64">
                <SelectValue placeholder={warehouses.isPending ? 'Loading…' : 'No warehouses available'} />
              </SelectTrigger>
              <SelectContent>
                {(warehouses.data ?? []).map((w) => (
                  <SelectItem key={w.id} value={w.id}>
                    {w.code} · {w.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="flex items-center gap-2 sm:ml-auto">
            <Switch id="show-inactive" checked={showInactive} onCheckedChange={setShowInactive} />
            <Label htmlFor="show-inactive">Show inactive</Label>
            <Button variant="outline" size="sm" onClick={expandAll} disabled={!zones.length}>
              Expand all
            </Button>
          </div>
        </div>
        {warehouses.error ? (
          <ErrorState error={warehouses.error} onRetry={() => void warehouses.refetch()} />
        ) : warehouses.data && warehouses.data.length === 0 ? (
          <EmptyState title="No warehouses assigned" description="Ask an administrator to assign you to a warehouse, or create one on the Warehouses page." />
        ) : list.error ? (
          <ErrorState error={list.error} onRetry={() => void list.refetch()} />
        ) : list.isPending || !warehouseId ? (
          <div className="flex flex-col gap-2 p-4">{Array.from({ length: 4 }, (_, i) => <Skeleton key={i} className="h-6 w-full" />)}</div>
        ) : zones.length === 0 ? (
          <EmptyState
            title="No locations yet"
            description={canManage ? 'Start by adding a zone, then racks inside it and bins inside racks.' : 'No locations have been set up in this warehouse.'}
          />
        ) : (
          <div role="tree" aria-label="Location hierarchy">{zones.map((z) => renderNode(z, 0))}</div>
        )}
        {list.data && list.data.total > MAX ? (
          <p className="border-t px-3 py-2 text-xs text-warning-foreground dark:text-warning">Showing the first {MAX} of {list.data.total} locations.</p>
        ) : null}
      </Card>

      <FormDialog
        open={dialog !== null}
        onOpenChange={(o) => !o && setDialog(null)}
        title={dialogTitle}
        onSubmit={onSubmit}
        submitting={save.isPending}
        submitLabel={dialog?.mode === 'create' ? 'Create' : 'Save changes'}
        formError={formError}
      >
        <TextField
          register={form.register}
          name="code"
          label="Code"
          required
          disabled={dialog?.mode === 'edit'}
          error={form.formState.errors.code?.message}
          hint={
            dialog?.mode === 'create'
              ? `Full code will be ${dialog.parent ? `${dialog.parent.full_code}-` : ''}${(typedCode || 'CODE').toUpperCase()}. Codes cannot be changed later.`
              : 'Codes cannot be changed.'
          }
        />
        <TextField register={form.register} name="name" label="Name" placeholder="Optional, e.g. Cold room A" error={form.formState.errors.name?.message} />
        <TextAreaField register={form.register} name="description" label="Description" error={form.formState.errors.description?.message} />
      </FormDialog>
      <ConfirmDialog request={confirm} onClose={() => setConfirm(null)} />
    </>
  )
}
