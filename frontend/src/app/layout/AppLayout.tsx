import { Loader2, Moon, Sun } from 'lucide-react'
import { Suspense } from 'react'
import { Outlet, useLocation } from 'react-router'

import { AppSidebar } from '@/app/layout/AppSidebar'
import { findNavItem } from '@/app/navigation'
import { BackendStatusPill } from '@/components/BackendStatus'
import { OfflineBanner, SyncIndicator, UpdatePrompt } from '@/components/offline/indicators'
import { UserMenu } from '@/components/UserMenu'
import { Button } from '@/components/ui/button'
import { Separator } from '@/components/ui/separator'
import { SidebarInset, SidebarProvider, SidebarTrigger } from '@/components/ui/sidebar'
import { useTheme } from '@/lib/theme-context'

export function AppLayout() {
  const { pathname } = useLocation()
  const { theme, toggle } = useTheme()
  const current = findNavItem(pathname)

  return (
    <SidebarProvider>
      <AppSidebar />
      <SidebarInset className="min-w-0">
        <header className="sticky top-0 z-10 flex h-14 shrink-0 items-center gap-2 border-b bg-background/90 px-4 backdrop-blur">
          <SidebarTrigger className="-ml-1" aria-label="Toggle navigation" />
          <Separator orientation="vertical" className="mr-1 data-[orientation=vertical]:h-5" />
          <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-1.5 text-sm">
            {current?.group ? (
              <>
                <span className="hidden truncate text-muted-foreground sm:inline">{current.group}</span>
                <span className="hidden text-muted-foreground/50 sm:inline">/</span>
              </>
            ) : null}
            <h1 className="truncate font-semibold">{current?.item.title ?? 'Not found'}</h1>
          </nav>
          <div className="ml-auto flex items-center gap-1.5">
            <BackendStatusPill />
            <SyncIndicator />
            <Button
              variant="ghost"
              size="icon"
              onClick={toggle}
              aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
            >
              {theme === 'dark' ? <Sun /> : <Moon />}
            </Button>
            <UserMenu />
          </div>
        </header>
        <OfflineBanner />
        <UpdatePrompt />
        <main className="mx-auto w-full max-w-[1600px] flex-1 p-4 md:p-6">
          <Suspense
            fallback={
              <div className="flex items-center gap-2 py-10 text-sm text-muted-foreground" role="status">
                <Loader2 className="size-4 animate-spin" /> Loading…
              </div>
            }
          >
            <Outlet />
          </Suspense>
        </main>
      </SidebarInset>
    </SidebarProvider>
  )
}
