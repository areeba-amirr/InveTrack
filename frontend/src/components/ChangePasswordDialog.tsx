import { zodResolver } from '@hookform/resolvers/zod'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { toast } from 'sonner'
import { z } from 'zod'

import { TextField } from '@/components/forms/fields'
import { FormDialog } from '@/components/forms/FormDialog'
import { api } from '@/lib/api/client'
import { applyServerErrors } from '@/lib/forms'
import { passwordField } from '@/lib/validation'

const schema = z
  .object({ current_password: z.string().min(1, 'Required'), new_password: passwordField, confirm: z.string() })
  .refine((v) => v.new_password === v.confirm, { message: 'Passwords do not match', path: ['confirm'] })
type Form = z.infer<typeof schema>

/** Change the signed-in user's password (POST /auth/change-password).
 *  Mount it only while open (`{open ? <ChangePasswordDialog … /> : null}`) so each opening starts empty. */
export function ChangePasswordDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const [formError, setFormError] = useState<string | null>(null)
  const form = useForm<Form>({ resolver: zodResolver(schema), defaultValues: { current_password: '', new_password: '', confirm: '' } })
  const submit = form.handleSubmit(async (v) => {
    setFormError(null)
    try {
      await api.post('/auth/change-password', { current_password: v.current_password, new_password: v.new_password })
      toast.success('Password changed', { description: 'Your other sessions have been signed out.' })
      onOpenChange(false)
    } catch (err) {
      setFormError(applyServerErrors(err, form.setError, ['current_password', 'new_password']))
    }
  })

  return (
    <FormDialog open={open} onOpenChange={onOpenChange} title="Change password" description="Other devices will be signed out." onSubmit={submit} submitting={form.formState.isSubmitting} submitLabel="Change password" formError={formError}>
      <TextField register={form.register} name="current_password" label="Current password" type="password" autoComplete="current-password" required error={form.formState.errors.current_password?.message} />
      <TextField register={form.register} name="new_password" label="New password" type="password" autoComplete="new-password" required error={form.formState.errors.new_password?.message} hint="At least 10 characters with letters and digits." />
      <TextField register={form.register} name="confirm" label="Confirm new password" type="password" autoComplete="new-password" required error={form.formState.errors.confirm?.message} />
    </FormDialog>
  )
}
