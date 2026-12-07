import { ChevronDown, KeyRound, LogOut } from 'lucide-react'
import { useState } from 'react'

import { ChangePasswordDialog } from '@/components/ChangePasswordDialog'
import { ConfirmDialog, type ConfirmRequest } from '@/components/ConfirmDialog'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { useAuth } from '@/lib/auth/auth-context'
import { toastError } from '@/lib/forms'
import { pendingFor } from '@/lib/offline/session'

function initials(name: string) {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((p) => p[0]?.toUpperCase()).join('')
}

export function UserMenu() {
  const { user, logout } = useAuth()
  const [changing, setChanging] = useState(false)
  const [confirm, setConfirm] = useState<ConfirmRequest | null>(null)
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
            <span className="text-xs font-normal text-muted-foreground">{user.role.name}</span>
          </DropdownMenuLabel>
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={() => setChanging(true)}>
            <KeyRound /> Change password
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={() => void signOut()}>
            <LogOut /> Sign out
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <ConfirmDialog request={confirm} onClose={() => setConfirm(null)} />
      {changing ? <ChangePasswordDialog open onOpenChange={setChanging} /> : null}
    </>
  )
}
