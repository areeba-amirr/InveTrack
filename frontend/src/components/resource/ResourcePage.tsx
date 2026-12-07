/**
 * Generic master-data page: searchable, filterable, paginated table with create / view / edit
 * and deactivate / reactivate (with confirmation). Actions appear only when the signed-in user
 * holds the manage permission; the backend enforces the same permission independently.
 */

import { zodResolver } from '@hookform/resolvers/zod'
import { useQueryClient } from '@tanstack/react-query'
import { Eye, MoreHorizontal, Pencil, Plus, Power, PowerOff } from 'lucide-react'
import { type ReactNode, useCallback, useState } from 'react'
import { type DefaultValues, type FieldValues, type Resolver, useForm, type UseFormReturn } from 'react-hook-form'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'
import type { z } from 'zod'

import { ConfirmDialog, type ConfirmRequest } from '@/components/ConfirmDialog'
import { type Column, DataTable, Pagination } from '@/components/data/DataTable'
import { ListToolbar, SearchInput, StatusSelect } from '@/components/data/ListToolbar'
import { StatusBadge } from '@/components/data/StatusBadge'
import { AccessDenied } from '@/components/data/states'
import { FormDialog } from '@/components/forms/FormDialog'
import { PageHeader } from '@/components/PageHeader'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { api, type Query } from '@/lib/api/client'
import { useList, useWrite } from '@/lib/api/hooks'
import { useAuth } from '@/lib/auth/auth-context'
import { applyServerErrors, toastError } from '@/lib/forms'
import { type StatusFilter, statusParam } from '@/lib/list'

export interface Entity {
  id: string
  is_active: boolean
  version: number
}

export type FormMode = 'create' | 'edit' | 'view'

export interface ResourceConfig<T extends Entity, F extends FieldValues> {
  title: string
  description: string
  path: string
  /** Lower-case noun used in messages, e.g. "supplier". */
  noun: string
  readPermission: string
  managePermission: string
  searchPlaceholder: string
  columns: Column<T>[]
  schema: z.ZodType<F>
  defaults: F
  /** Form field names, used to place server-side field errors. */
  fieldNames: readonly string[]
  toForm: (row: T) => F
  toCreate: (form: F) => Record<string, unknown>
  toUpdate: (form: F, row: T) => Record<string, unknown>
  renderFields: (form: UseFormReturn<F>, mode: FormMode, row: T | null) => ReactNode
  rowLabel: (row: T) => string
  banner?: ReactNode
  /** Extra filters rendered in the toolbar; values are merged into the list query. */
  filters?: (set: (q: Query) => void, current: Query) => ReactNode
  wideForm?: boolean
  /** Additional row actions (only shown to users with the manage permission). */
  extraActions?: (row: T) => RowAction[]
  /** Override the deactivate confirmation text. */
  deactivateDescription?: (row: T) => string
  /** Rendered after the page (e.g. extra dialogs owned by the caller). */
  after?: ReactNode
  /** When set, clicking a row (or "View") opens this detail page instead of the view dialog. */
  detailPath?: (row: T) => string
  /**
   * Extra step after the record itself was saved (e.g. uploading a product photo). If it fails,
   * the record stays saved and the user is told what was not saved.
   */
  afterSave?: (saved: T, values: F) => Promise<void>
}

/** Runs `config.afterSave`; reports (does not throw) a failure, as the record itself is saved. */
export async function runAfterSave<T extends Entity, F extends FieldValues>(config: ResourceConfig<T, F>, saved: T, values: F, refresh: () => Promise<unknown>) {
  if (!config.afterSave) return
  try {
    await config.afterSave(saved, values)
  } catch (err) {
    toastError(err, `The ${config.noun} was saved, but not everything could be saved with it`)
  } finally {
    await refresh()
  }
}

export interface RowAction {
  key: string
  label: string
  icon: ReactNode
  onSelect: () => void
  disabled?: boolean
}

export function ResourcePage<T extends Entity, F extends FieldValues>({ config }: { config: ResourceConfig<T, F> }) {
  const { can } = useAuth()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const canRead = can(config.readPermission)
  const canManage = can(config.managePermission)

  const [q, setQ] = useState('')
  const [status, setStatus] = useState<StatusFilter>('active')
  const [page, setPage] = useState(1)
  const [extra, setExtra] = useState<Query>({})
  const pageSize = 25

  const list = useList<T>(config.path, { q, is_active: statusParam(status), page, page_size: pageSize, ...extra }, canRead)

  const [dialog, setDialog] = useState<{ mode: FormMode; row: T | null } | null>(null)
  const [confirm, setConfirm] = useState<ConfirmRequest | null>(null)
  const [formError, setFormError] = useState<string | null>(null)

  const form = useForm<F>({
    resolver: zodResolver(config.schema as never) as unknown as Resolver<F>,
    defaultValues: config.defaults as DefaultValues<F>,
  })

  const save = useWrite<{ mode: FormMode; row: T | null; values: F }, T>(
    ({ mode, row, values }, key) =>
      mode === 'create'
        ? api.post<T>(config.path, config.toCreate(values), key)
        : api.patch<T>(`${config.path}/${row!.id}`, { ...config.toUpdate(values, row!), version: row!.version }, key),
    [config.path],
  )
  const toggle = useWrite<T, T>((row, key) => api.patch<T>(`${config.path}/${row.id}`, { is_active: !row.is_active, version: row.version }, key), [config.path])

  const open = useCallback(
    (mode: FormMode, row: T | null) => {
      setFormError(null)
      save.rotateKey()
      form.reset((row ? config.toForm(row) : config.defaults) as DefaultValues<F>)
      setDialog({ mode, row })
    },
    [config, form, save],
  )

  const onSubmit = form.handleSubmit(async (values) => {
    if (!dialog) return
    setFormError(null)
    try {
      const saved = await save.mutateAsync({ mode: dialog.mode, row: dialog.row, values })
      await runAfterSave(config, saved, values, () => qc.invalidateQueries({ queryKey: [config.path] }))
      toast.success(dialog.mode === 'create' ? `Created ${config.noun}` : `Saved ${config.noun}`, { description: config.rowLabel(saved) })
      setDialog(null)
    } catch (err) {
      setFormError(applyServerErrors(err, form.setError, config.fieldNames))
    }
  })

  const askToggle = (row: T) =>
    setConfirm({
      title: row.is_active ? `Deactivate ${config.noun}?` : `Reactivate ${config.noun}?`,
      description: row.is_active
        ? (config.deactivateDescription?.(row) ??
          `"${config.rowLabel(row)}" will no longer be available for selection. Existing references are kept, and you can reactivate it later.`)
        : `"${config.rowLabel(row)}" will be available again.`,
      confirmLabel: row.is_active ? 'Deactivate' : 'Reactivate',
      destructive: row.is_active,
      onConfirm: async () => {
        try {
          await toggle.mutateAsync(row)
          toast.success(row.is_active ? `Deactivated ${config.noun}` : `Reactivated ${config.noun}`)
        } catch (err) {
          toastError(err, row.is_active ? 'Could not deactivate' : 'Could not reactivate')
          throw err
        }
      },
    })

  if (!canRead) {
    return (
      <>
        <PageHeader title={config.title} description={config.description} />
        <AccessDenied />
      </>
    )
  }

  const columns: Column<T>[] = [...config.columns, { key: 'status', header: 'Status', cell: (r) => <StatusBadge active={r.is_active} /> }]

  return (
    <>
      <PageHeader
        title={config.title}
        description={config.description}
        actions={
          canManage ? (
            <Button onClick={() => open('create', null)}>
              <Plus /> New {config.noun}
            </Button>
          ) : (
            <Badge variant="secondary" title="Your role can view but not change these records">
              Read-only access
            </Badge>
          )
        }
      />
      {config.banner}
      <Card className="gap-0 overflow-hidden py-0">
        <ListToolbar>
          <SearchInput value={q} onChange={(v) => { setQ(v); setPage(1) }} placeholder={config.searchPlaceholder} />
          {config.filters?.((patch) => { setExtra((e) => ({ ...e, ...patch })); setPage(1) }, extra)}
          <StatusSelect value={status} onChange={(v) => { setStatus(v); setPage(1) }} />
        </ListToolbar>
        <DataTable
          columns={columns}
          rows={list.data?.items}
          rowKey={(r) => r.id}
          isLoading={list.isPending}
          error={list.error}
          onRetry={() => void list.refetch()}
          onRowClick={(r) => (config.detailPath ? navigate(config.detailPath(r)) : open(canManage ? 'edit' : 'view', r))}
          empty={{
            title: q || status !== 'active' || Object.values(extra).some(Boolean) ? 'No matching records' : `No ${config.noun}s yet`,
            description: q ? 'Try a different search or status filter.' : canManage ? `Create the first ${config.noun} to get started.` : undefined,
          }}
          actions={(row) => (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="ghost" size="icon" aria-label={`Actions for ${config.rowLabel(row)}`}>
                  <MoreHorizontal />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem onSelect={() => (config.detailPath ? navigate(config.detailPath(row)) : open('view', row))}>
                  <Eye /> View
                </DropdownMenuItem>
                {canManage ? (
                  <>
                    <DropdownMenuItem onSelect={() => open('edit', row)}>
                      <Pencil /> Edit
                    </DropdownMenuItem>
                    {config.extraActions?.(row).map((a) => (
                      <DropdownMenuItem key={a.key} onSelect={a.onSelect} disabled={a.disabled}>
                        {a.icon} {a.label}
                      </DropdownMenuItem>
                    ))}
                    <DropdownMenuItem onSelect={() => askToggle(row)} variant={row.is_active ? 'destructive' : 'default'}>
                      {row.is_active ? <PowerOff /> : <Power />}
                      {row.is_active ? 'Deactivate' : 'Reactivate'}
                    </DropdownMenuItem>
                  </>
                ) : null}
              </DropdownMenuContent>
            </DropdownMenu>
          )}
        />
        {list.data && list.data.total > 0 ? <Pagination page={page} pageSize={pageSize} total={list.data.total} onPage={setPage} /> : null}
      </Card>

      <FormDialog
        open={dialog !== null}
        onOpenChange={(o) => !o && setDialog(null)}
        title={dialog?.mode === 'create' ? `New ${config.noun}` : dialog?.mode === 'edit' ? `Edit ${config.noun}` : `View ${config.noun}`}
        description={dialog?.row ? config.rowLabel(dialog.row) : undefined}
        onSubmit={onSubmit}
        submitting={save.isPending || form.formState.isSubmitting}
        submitLabel={dialog?.mode === 'create' ? 'Create' : 'Save changes'}
        readOnly={dialog?.mode === 'view'}
        formError={formError}
        wide={config.wideForm}
      >
        {dialog ? config.renderFields(form, dialog.mode, dialog.row) : null}
      </FormDialog>
      <ConfirmDialog request={confirm} onClose={() => setConfirm(null)} />
      {config.after}
    </>
  )
}
