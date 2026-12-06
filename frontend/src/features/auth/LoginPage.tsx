import { zodResolver } from '@hookform/resolvers/zod'
import { Loader2, LogIn } from 'lucide-react'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { Navigate, useLocation, useNavigate } from 'react-router'
import { z } from 'zod'

import { TextField } from '@/components/forms/fields'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { useOnlineStatus } from '@/hooks/use-online-status'
import { useAuth } from '@/lib/auth/auth-context'
import { errorMessage } from '@/lib/forms'

const schema = z.object({
  email: z.string().trim().min(1, 'Email is required').max(254),
  password: z.string().min(1, 'Password is required').max(128),
})
type Form = z.infer<typeof schema>

export function LoginPage() {
  const { status, login } = useAuth()
  const online = useOnlineStatus()
  const navigate = useNavigate()
  const location = useLocation()
  const from = (location.state as { from?: string } | null)?.from ?? '/'
  const [error, setError] = useState<string | null>(null)
  const form = useForm<Form>({ resolver: zodResolver(schema), defaultValues: { email: '', password: '' } })

  if (status === 'authenticated' || status === 'offline') return <Navigate to={from} replace />

  const onSubmit = form.handleSubmit(async ({ email, password }) => {
    setError(null)
    try {
      await login(email, password)
      navigate(from, { replace: true })
    } catch (err) {
      setError(errorMessage(err))
      form.resetField('password')
      form.setFocus('password')
    }
  })

  return (
    <div className="grid min-h-svh lg:grid-cols-2">
      <aside className="relative hidden flex-col justify-between overflow-hidden bg-sidebar p-10 text-sidebar-foreground lg:flex">
        <div className="flex items-center gap-2.5">
          <div className="grid size-9 place-items-center rounded-md bg-sidebar-primary font-bold text-sidebar-primary-foreground">IT</div>
          <div className="leading-tight">
            <p className="font-semibold text-sidebar-accent-foreground">InvTrack</p>
            <p className="text-xs tracking-wider text-sidebar-foreground/60 uppercase">Industrial</p>
          </div>
        </div>
        <div className="max-w-md">
          <h2 className="text-2xl font-semibold text-sidebar-accent-foreground">Perishable inventory, traced from supplier to customer.</h2>
          <p className="mt-3 text-sm text-sidebar-foreground/70">
            Receiving, quality grading, batch tracking and FEFO dispatch for fruit processing and cold storage.
          </p>
        </div>
        <p className="text-xs text-sidebar-foreground/50">Authorized personnel only. Activity is recorded in the audit log.</p>
      </aside>

      <main className="flex items-center justify-center bg-background p-4 sm:p-8">
        <Card className="w-full max-w-sm">
          <CardHeader>
            <div className="mb-2 flex items-center gap-2 lg:hidden">
              <div className="grid size-8 place-items-center rounded-md bg-primary text-sm font-bold text-primary-foreground">IT</div>
              <span className="font-semibold">InvTrack Industrial</span>
            </div>
            <CardTitle className="text-xl">Sign in</CardTitle>
            <CardDescription>Use the account provided by your administrator.</CardDescription>
          </CardHeader>
          <CardContent>
            {!online ? (
              <p role="status" className="mb-4 rounded-md border border-warning/40 bg-warning/10 p-3 text-xs">
                You are offline. Signing in needs a connection to the server. If you signed in on this device before and did not sign out, the app opens in offline mode automatically.
              </p>
            ) : null}
            <form onSubmit={onSubmit} noValidate className="flex flex-col gap-4">
              <fieldset disabled={form.formState.isSubmitting} className="flex flex-col gap-4">
                <TextField register={form.register} name="email" label="Email" type="email" autoComplete="username" error={form.formState.errors.email?.message} />
                <TextField register={form.register} name="password" label="Password" type="password" autoComplete="current-password" error={form.formState.errors.password?.message} />
              </fieldset>
              {error ? (
                <p className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive" role="alert">
                  {error}
                </p>
              ) : null}
              <Button type="submit" disabled={form.formState.isSubmitting} className="w-full">
                {form.formState.isSubmitting ? <Loader2 className="animate-spin" /> : <LogIn />}
                Sign in
              </Button>
              <p className="text-center text-xs text-muted-foreground">Forgot your password? Ask an administrator to reset it.</p>
            </form>
          </CardContent>
        </Card>
      </main>
    </div>
  )
}
