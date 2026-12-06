import { zodResolver } from '@hookform/resolvers/zod'
import { useQuery } from '@tanstack/react-query'
import { Loader2, Lock, Plus, Save, ShieldCheck, Trash2, Undo2 } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useForm } from 'react-hook-form'
import { toast } from 'sonner'
import { z } from 'zod'

import { ConfirmDialog, type ConfirmRequest } from '@/components/ConfirmDialog'
import { AccessDenied, ErrorState } from '@/components/data/states'
import { CheckboxRow, TextAreaField, TextField } from '@/components/forms/fields'
import { FormDialog } from '@/components/forms/FormDialog'
import { PageHeader } from '@/components/PageHeader'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { api } from '@/lib/api/client'
import { useRoles, useWrite } from '@/lib/api/hooks'
import type { Permission, Role } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { applyServerErrors, nullable, toastError } from '@/lib/forms'
import { cn } from '@/lib/utils'

const createSchema = z.object({
  code: z.string().trim().min(2, 'At least 2 characters').max(40).regex(/^[A-Za-z][A-Za-z0-9_]*$/, 'Letters, digits and _ only, starting with a letter'),
  name: z.string().trim().min(1, 'Name is required').max(100),
  description: z.string().max(2000),
})
type CreateForm = z.infer<typeof createSchema>

export function RolesPage() {
  const { can, user } = useAuth()
  const canRead = can('roles.read')
  const canManage = can('roles.manage')
  const myPerms = useMemo(() => new Set(user?.permissions ?? []), [user])

  const roles = useRoles(canRead)
  const perms = useQuery({ queryKey: ['/permissions'], queryFn: ({ signal }) => api.get<Permission[]>('/permissions', undefined, signal), enabled: canRead, staleTime: 300_000 })

  const [selectedId, setSelectedId] = useState<string | null>(null)
  const selected = roles.data?.find((r) => r.id === selectedId) ?? roles.data?.[0] ?? null
  // Unsaved edits are tied to the role and the server state they started from; when either
  // changes (another role selected, or saved/refetched), the draft resets to the server value.
  const baseKey = `${selected?.id}:${selected?.permissions.join(',')}`
  const [edits, setEdits] = useState<{ key: string; perms: Set<string> } | null>(null)
  const draft = edits?.key === baseKey ? edits.perms : new Set(selected?.permissions ?? [])
  const setDraft = (update: (d: Set<string>) => Set<string>) => setEdits({ key: baseKey, perms: update(draft) })

  const grouped = useMemo(() => {
    const g = new Map<string, Permission[]>()
    for (const p of perms.data ?? []) g.set(p.category, [...(g.get(p.category) ?? []), p])
    return [...g.entries()]
  }, [perms.data])

  const dirty = selected ? draft.size !== selected.permissions.length || selected.permissions.some((p) => !draft.has(p)) : false
  const editable = canManage && selected && !selected.is_locked

  const savePerms = useWrite<{ role: Role; permissions: string[] }, Role>(({ role, permissions }, key) => api.patch<Role>(`/roles/${role.id}`, { permissions }, key), ['/roles'])
  const remove = useWrite<Role>((role, key) => api.delete(`/roles/${role.id}`, key), ['/roles'])

  const [creating, setCreating] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)
  const [confirm, setConfirm] = useState<ConfirmRequest | null>(null)
  const form = useForm<CreateForm>({ resolver: zodResolver(createSchema), defaultValues: { code: '', name: '', description: '' } })
  const create = useWrite<CreateForm, Role>((v, key) => api.post<Role>('/roles', { code: v.code, name: v.name, description: nullable(v.description), permissions: [] }, key), ['/roles'])

  const onCreate = form.handleSubmit(async (v) => {
    try {
      const role = await create.mutateAsync(v)
      toast.success(`Created role ${role.name}`, { description: 'Now choose its permissions.' })
      setCreating(false)
      setSelectedId(role.id)
    } catch (err) {
      setFormError(applyServerErrors(err, form.setError, ['code', 'name', 'description']))
    }
  })

  const onSave = async () => {
    if (!selected) return
    try {
      await savePerms.mutateAsync({ role: selected, permissions: [...draft].sort() })
      toast.success(`Saved permissions for ${selected.name}`, { description: 'Changes apply to its users on their next request.' })
    } catch (err) {
      toastError(err, 'Could not save permissions')
    }
  }

  if (!canRead) {
    return (
      <>
        <PageHeader title="Roles & permissions" />
        <AccessDenied />
      </>
    )
  }

  return (
    <>
      <PageHeader
        title="Roles & permissions"
        description="What each role may do. Permissions are enforced by the server on every request."
        actions={
          canManage ? (
            <Button onClick={() => { form.reset(); setFormError(null); create.rotateKey(); setCreating(true) }}>
              <Plus /> New role
            </Button>
          ) : (
            <Badge variant="secondary">Read-only access</Badge>
          )
        }
      />
      {roles.error || perms.error ? (
        <Card><ErrorState error={roles.error ?? perms.error} onRetry={() => { void roles.refetch(); void perms.refetch() }} /></Card>
      ) : (
        <div className="grid gap-4 lg:grid-cols-[18rem_1fr]">
          <Card className="gap-0 py-0">
            <nav aria-label="Roles" className="flex flex-col p-1.5">
              {roles.isPending
                ? Array.from({ length: 6 }, (_, i) => <Skeleton key={i} className="m-1.5 h-10" />)
                : roles.data?.map((r) => (
                    <button
                      key={r.id}
                      type="button"
                      onClick={() => setSelectedId(r.id)}
                      className={cn('flex items-center gap-2 rounded-md px-3 py-2 text-left text-sm hover:bg-muted', selected?.id === r.id && 'bg-muted font-medium')}
                      aria-current={selected?.id === r.id}
                    >
                      {r.is_locked ? <Lock className="size-3.5 text-muted-foreground" /> : <ShieldCheck className="size-3.5 text-muted-foreground" />}
                      <span className="flex-1 truncate">{r.name}</span>
                      <span className="tabular text-xs text-muted-foreground" title="Users with this role">{r.user_count}</span>
                    </button>
                  ))}
            </nav>
          </Card>

          {selected ? (
            <Card>
              <CardHeader className="flex flex-row items-start justify-between gap-3">
                <div className="min-w-0">
                  <CardTitle className="flex flex-wrap items-center gap-2">
                    {selected.name}
                    <code className="text-xs font-normal text-muted-foreground">{selected.code}</code>
                    {selected.is_system ? <Badge variant="outline">Built-in</Badge> : <Badge variant="secondary">Custom</Badge>}
                  </CardTitle>
                  <CardDescription className="mt-1">{selected.description}</CardDescription>
                </div>
                {canManage && !selected.is_system ? (
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={selected.user_count > 0}
                    title={selected.user_count > 0 ? 'Reassign its users before deleting' : undefined}
                    onClick={() =>
                      setConfirm({
                        title: `Delete role ${selected.name}?`,
                        description: 'This permanently removes the custom role. This cannot be undone.',
                        confirmLabel: 'Delete role',
                        destructive: true,
                        onConfirm: async () => {
                          try {
                            await remove.mutateAsync(selected)
                            toast.success(`Deleted role ${selected.name}`)
                            setSelectedId(null)
                          } catch (err) {
                            toastError(err, 'Could not delete role')
                            throw err
                          }
                        },
                      })
                    }
                  >
                    <Trash2 /> Delete
                  </Button>
                ) : null}
              </CardHeader>
              <CardContent className="flex flex-col gap-5">
                {selected.is_locked ? (
                  <p className="flex items-center gap-2 rounded-md border bg-muted/40 px-3 py-2 text-sm text-muted-foreground">
                    <Lock className="size-4" /> Super Admin always has every permission and cannot be changed.
                  </p>
                ) : !canManage ? (
                  <p className="rounded-md border bg-muted/40 px-3 py-2 text-sm text-muted-foreground">You can view permissions but not change them.</p>
                ) : null}
                {perms.isPending ? (
                  <Skeleton className="h-64" />
                ) : (
                  grouped.map(([category, items]) => (
                    <fieldset key={category}>
                      <legend className="mb-1.5 text-xs font-semibold tracking-wide text-muted-foreground uppercase">{category}</legend>
                      <div className="grid gap-0.5 sm:grid-cols-2">
                        {items.map((p) => {
                          const cannotGrant = !myPerms.has(p.code)
                          return (
                            <CheckboxRow
                              key={p.code}
                              id={`perm-${p.code}`}
                              checked={draft.has(p.code)}
                              disabled={!editable || cannotGrant}
                              onChange={(on) => setDraft((d) => { const n = new Set(d); if (on) n.add(p.code); else n.delete(p.code); return n })}
                              label={p.description}
                              description={<code>{p.code}</code>}
                            />
                          )
                        })}
                      </div>
                    </fieldset>
                  ))
                )}
                {editable ? (
                  <div className="flex flex-wrap items-center justify-end gap-2 border-t pt-4">
                    {dirty ? <span className="mr-auto text-sm text-muted-foreground">Unsaved changes</span> : null}
                    <Button variant="outline" disabled={!dirty || savePerms.isPending} onClick={() => setEdits(null)}>
                      <Undo2 /> Discard
                    </Button>
                    <Button disabled={!dirty || savePerms.isPending} onClick={() => void onSave()}>
                      {savePerms.isPending ? <Loader2 className="animate-spin" /> : <Save />} Save permissions
                    </Button>
                  </div>
                ) : null}
              </CardContent>
            </Card>
          ) : null}
        </div>
      )}

      <FormDialog open={creating} onOpenChange={setCreating} title="New role" description="Create the role, then choose its permissions." onSubmit={onCreate} submitting={create.isPending} submitLabel="Create role" formError={formError}>
        <div className="grid gap-4 sm:grid-cols-2">
          <TextField register={form.register} name="code" label="Code" required error={form.formState.errors.code?.message} hint="e.g. AUDITOR. Stored in upper case." />
          <TextField register={form.register} name="name" label="Name" required error={form.formState.errors.name?.message} />
        </div>
        <TextAreaField register={form.register} name="description" label="Description" error={form.formState.errors.description?.message} />
      </FormDialog>
      <ConfirmDialog request={confirm} onClose={() => setConfirm(null)} />
    </>
  )
}
