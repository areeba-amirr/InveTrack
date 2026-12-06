import { zodResolver } from '@hookform/resolvers/zod'
import { ChevronDown, KeyRound, LogOut } from 'lucide-react'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { toast } from 'sonner'
import { z } from 'zod'

import { ConfirmDialog, type ConfirmRequest } from '@/components/ConfirmDialog'
import { TextField } from '@/components/forms/fields'
import { FormDialog } from '@/components/forms/FormDialog'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { api } from '@/lib/api/client'
import { useAuth } from '@/lib/auth/auth-context'
import { applyServerErrors, toastError } from '@/lib/forms'
import { pendingFor } from '@/lib/offline/session'
import { passwordField } from '@/lib/validation'

const schema = z
  .object({ current_password: z.string().min(1, 'Required'), new_password: passwordField, confirm: z.string() })
  .refine((v) => v.new_password === v.confirm, { message: 'Passwords do not match', path: ['confirm'] })
type Form = z.infer<typeof schema>

function initials(name: string) {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((p) => p[0]?.toUpperCase()).join('')
}

export function UserMenu() {
  const { user, logout } = useAuth()
  const [changing, setChanging] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)
  const [confirm, setConfirm] = useState<ConfirmRequest | null>(null)
  const form = useForm<Form>({ resolver: zodResolver(schema), defaultValues: { current_password: '', new_password: '', confirm: '' } })
  if (!user) return null

  const signOut = async () => {
    const doLogout = () => logout().catch((e) => toastError(e, 'Sign-out failed'))
    const pending = await pendingFor(user.id).catch(() => 0)
    if (!pending) return void doLogout()
    setConfirm({
      title: `${pending} transaction(s) not synchronized yet`,
      description: 'They have not reached the server. If you sign out now they stay on this device, hidden from other users, and are sent only after YOU sign in here again while online. Synchronize first if you can. The offline data cache is removed either way.',
      confirmLabel: 'Sign out anyway',
      destructive: true,
      onConfirm: doLogout,
    })
  }

  const submit = form.handleSubmit(async (v) => {
    setFormError(null)
    try {
      await api.post('/auth/change-password', { current_password: v.current_password, new_password: v.new_password })
      toast.success('Password changed', { description: 'Your other sessions have been signed out.' })
      setChanging(false)
    } catch (err) {
      setFormError(applyServerErrors(err, form.setError, ['current_password', 'new_password']))
    }
  })

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="ghost" className="h-9 gap-2 px-1.5 sm:px-2" aria-label="Account menu">
            <span className="grid size-7 place-items-center rounded-full bg-primary/15 text-xs font-semibold text-primary">{initials(user.full_name)}</span>
            <span className="hidden max-w-36 truncate text-sm md:inline">{user.full_name}</span>
            <ChevronDown className="hidden size-4 text-muted-foreground md:inline" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-64">
          <DropdownMenuLabel className="flex flex-col gap-0.5">
            <span className="truncate">{user.full_name}</span>
            <span className="truncate text-xs font-normal text-muted-foreground">{user.email}</span>
            <span className="text-xs font-normal text-muted-foreground">
              {user.role.name} · {user.all_warehouses ? 'All warehouses' : user.warehouses.map((w) => w.code).join(', ') || 'No warehouses'}
            </span>
          </DropdownMenuLabel>
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={() => { form.reset(); setFormError(null); setChanging(true) }}>
            <KeyRound /> Change password
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={() => void signOut()}>
            <LogOut /> Sign out
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <ConfirmDialog request={confirm} onClose={() => setConfirm(null)} />
      <FormDialog open={changing} onOpenChange={setChanging} title="Change password" description="Other devices will be signed out." onSubmit={submit} submitting={form.formState.isSubmitting} submitLabel="Change password" formError={formError}>
        <TextField register={form.register} name="current_password" label="Current password" type="password" autoComplete="current-password" required error={form.formState.errors.current_password?.message} />
        <TextField register={form.register} name="new_password" label="New password" type="password" autoComplete="new-password" required error={form.formState.errors.new_password?.message} hint="At least 10 characters with letters and digits." />
        <TextField register={form.register} name="confirm" label="Confirm new password" type="password" autoComplete="new-password" required error={form.formState.errors.confirm?.message} />
      </FormDialog>
    </>
  )
}
