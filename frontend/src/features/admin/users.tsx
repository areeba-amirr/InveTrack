import { zodResolver } from '@hookform/resolvers/zod'
import { KeyRound } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Controller, useForm } from 'react-hook-form'
import { toast } from 'sonner'
import { z } from 'zod'

import { CheckboxRow, FieldShell, NONE, SelectField, SwitchField, TextField } from '@/components/forms/fields'
import { FormDialog } from '@/components/forms/FormDialog'
import { type ResourceConfig, ResourcePage } from '@/components/resource/ResourcePage'
import { Badge } from '@/components/ui/badge'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { api } from '@/lib/api/client'
import { useOptions, useRoles, useWrite } from '@/lib/api/hooks'
import type { Role, User, Warehouse } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { applyServerErrors } from '@/lib/forms'
import { formatDateTime } from '@/lib/format'
import { nameField, passwordField } from '@/lib/validation'

const schema = z
  .object({
    mode: z.enum(['create', 'edit', 'view']),
    email: z.string().trim().max(254),
    full_name: nameField(),
    password: z.string(),
    role_id: z.string().min(1, 'Choose a role'),
    all_warehouses: z.boolean(),
    warehouse_ids: z.array(z.string()),
  })
  .superRefine((v, ctx) => {
    if (v.mode !== 'create') return
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(v.email)) ctx.addIssue({ code: 'custom', path: ['email'], message: 'Enter a valid email address' })
    const pw = passwordField.safeParse(v.password)
    if (!pw.success) ctx.addIssue({ code: 'custom', path: ['password'], message: pw.error.issues[0]?.message ?? 'Invalid password' })
  })
type Form = z.infer<typeof schema>

const resetSchema = z.object({ new_password: passwordField })

function RoleFilter({ value, onChange, roles }: { value?: string; onChange: (v?: string) => void; roles: Role[] }) {
  return (
    <Select value={value ?? NONE} onValueChange={(v) => onChange(v === NONE ? undefined : v)}>
      <SelectTrigger className="w-full sm:w-48" aria-label="Role filter">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={NONE}>All roles</SelectItem>
        {roles.map((r) => (
          <SelectItem key={r.id} value={r.id}>
            {r.name}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}

export function UsersPage() {
  const { user: me, can } = useAuth()
  const rolesQuery = useRoles(can('roles.read'))
  const roles = useMemo(() => rolesQuery.data ?? [], [rolesQuery.data])
  const warehouses = useOptions<Warehouse>('/warehouses', can('warehouses.read'))
  const [resetFor, setResetFor] = useState<User | null>(null)

  const config = useMemo<ResourceConfig<User, Form>>(
    () => ({
      title: 'Users',
      description: 'User accounts, roles and warehouse access. Only administrators can register users.',
      path: '/users',
      noun: 'user',
      readPermission: 'users.read',
      managePermission: 'users.manage',
      searchPlaceholder: 'Search name or email',
      wideForm: true,
      filters: (set, current) => <RoleFilter roles={roles} value={current.role_id as string | undefined} onChange={(v) => set({ role_id: v })} />,
      columns: [
        {
          key: 'name',
          header: 'User',
          cell: (r) => (
            <div className="flex flex-col">
              <span className="font-medium">
                {r.full_name} {r.id === me?.id ? <Badge variant="secondary" className="ml-1">You</Badge> : null}
              </span>
              <span className="text-xs text-muted-foreground">{r.email}</span>
            </div>
          ),
        },
        { key: 'role', header: 'Role', cell: (r) => r.role.name },
        {
          key: 'warehouses',
          header: 'Warehouses',
          cell: (r) => (r.all_warehouses ? <Badge variant="outline">All warehouses</Badge> : r.warehouses.map((w) => w.code).join(', ') || <span className="text-muted-foreground">None</span>),
          hideBelow: 'md',
        },
        {
          key: 'last',
          header: 'Last sign-in',
          cell: (r) => (
            <span className="text-sm text-muted-foreground">
              {r.locked_until && new Date(r.locked_until) > new Date() ? <Badge variant="destructive">Locked</Badge> : formatDateTime(r.last_login_at) ?? 'Never'}
            </span>
          ),
          hideBelow: 'lg',
        },
      ],
      schema,
      defaults: { mode: 'create', email: '', full_name: '', password: '', role_id: '', all_warehouses: false, warehouse_ids: [] },
      fieldNames: ['email', 'full_name', 'password', 'role_id', 'all_warehouses', 'warehouse_ids'],
      toForm: (r) => ({
        mode: 'edit',
        email: r.email,
        full_name: r.full_name,
        password: '',
        role_id: r.role.id,
        all_warehouses: r.all_warehouses,
        warehouse_ids: r.warehouses.map((w) => w.id),
      }),
      toCreate: (f) => ({
        email: f.email,
        full_name: f.full_name,
        password: f.password,
        role_id: f.role_id,
        all_warehouses: f.all_warehouses,
        warehouse_ids: f.all_warehouses ? [] : f.warehouse_ids,
      }),
      toUpdate: (f, row) =>
        row.id === me?.id
          ? { full_name: f.full_name }
          : { full_name: f.full_name, role_id: f.role_id, all_warehouses: f.all_warehouses, warehouse_ids: f.all_warehouses ? [] : f.warehouse_ids },
      rowLabel: (r) => `${r.full_name} (${r.email})`,
      deactivateDescription: (r) => `${r.full_name} will be signed out on all devices and will not be able to sign in until reactivated.`,
      extraActions: (r) => [
        { key: 'reset', label: 'Reset password', icon: <KeyRound />, onSelect: () => setResetFor(r), disabled: r.id === me?.id },
      ],
      renderFields: (form, mode, row) => {
        const { register, control, watch, formState: { errors } } = form
        const isSelf = row?.id === me?.id
        const allWh = watch('all_warehouses')
        const selected = new Set(watch('warehouse_ids'))
        return (
          <>
            <div className="grid gap-4 sm:grid-cols-2">
              <TextField register={register} name="full_name" label="Full name" required error={errors.full_name?.message} autoComplete="off" />
              <TextField register={register} name="email" label="Email" type="email" required disabled={mode !== 'create'} error={errors.email?.message} autoComplete="off" hint={mode !== 'create' ? 'Email cannot be changed.' : undefined} />
            </div>
            {mode === 'create' ? (
              <TextField register={register} name="password" label="Initial password" type="password" required autoComplete="new-password" error={errors.password?.message} hint="At least 10 characters with letters and digits. Share it securely; the user can change it after signing in." />
            ) : null}
            <SelectField
              control={control}
              name="role_id"
              label="Role"
              required
              disabled={isSelf}
              hint={isSelf ? 'You cannot change your own role.' : undefined}
              error={errors.role_id?.message}
              options={roles.map((r) => ({ value: r.id, label: r.name }))}
            />
            <SwitchField control={control} name="all_warehouses" label="Access to all warehouses" disabled={isSelf || !me?.all_warehouses}
              hint={!me?.all_warehouses ? 'Only users with all-warehouse access can grant it.' : 'Includes warehouses created in the future.'} />
            {!allWh ? (
              <Controller
                control={control}
                name="warehouse_ids"
                render={({ field }) => (
                  <FieldShell id="f-warehouse_ids" label="Assigned warehouses" error={errors.warehouse_ids?.message}
                    hint={isSelf ? 'You cannot change your own warehouse access.' : 'The user can only see and work in these warehouses.'}>
                    <div className="grid max-h-48 gap-0.5 overflow-y-auto rounded-md border p-1 sm:grid-cols-2">
                      {(warehouses.data ?? []).length === 0 ? (
                        <p className="p-2 text-sm text-muted-foreground">No warehouses available.</p>
                      ) : (
                        (warehouses.data ?? []).map((w) => (
                          <CheckboxRow
                            key={w.id}
                            id={`wh-${w.id}`}
                            checked={selected.has(w.id)}
                            disabled={isSelf || mode === 'view'}
                            onChange={(on) => field.onChange(on ? [...field.value, w.id] : field.value.filter((x: string) => x !== w.id))}
                            label={`${w.code} · ${w.name}`}
                          />
                        ))
                      )}
                    </div>
                  </FieldShell>
                )}
              />
            ) : null}
          </>
        )
      },
      after: <ResetPasswordDialog user={resetFor} onClose={() => setResetFor(null)} />,
    }),
    [roles, warehouses.data, me, resetFor],
  )

  return <ResourcePage config={config} />
}

function ResetPasswordDialog({ user, onClose }: { user: User | null; onClose: () => void }) {
  const form = useForm<{ new_password: string }>({ resolver: zodResolver(resetSchema), defaultValues: { new_password: '' } })
  const [formError, setFormError] = useState<string | null>(null)
  const reset = useWrite<{ id: string; pw: string }>(({ id, pw }, key) => api.put(`/users/${id}/password`, { new_password: pw }, key), ['/users'])
  const submit = form.handleSubmit(async ({ new_password }) => {
    if (!user) return
    try {
      await reset.mutateAsync({ id: user.id, pw: new_password })
      toast.success('Password reset', { description: `${user.full_name} has been signed out everywhere.` })
      form.reset()
      onClose()
    } catch (err) {
      setFormError(applyServerErrors(err, form.setError, ['new_password']))
    }
  })
  return (
    <FormDialog
      open={user !== null}
      onOpenChange={(o) => { if (!o) { form.reset(); setFormError(null); onClose() } }}
      title="Reset password"
      description={user ? `Set a new password for ${user.full_name}. They will be signed out on all devices.` : undefined}
      onSubmit={submit}
      submitting={reset.isPending}
      submitLabel="Reset password"
      formError={formError}
    >
      <TextField register={form.register} name="new_password" label="New password" type="password" required autoComplete="new-password" error={form.formState.errors.new_password?.message} hint="At least 10 characters with letters and digits." />
    </FormDialog>
  )
}

