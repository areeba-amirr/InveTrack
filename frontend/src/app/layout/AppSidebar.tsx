import { NavLink, useLocation } from 'react-router'

import { CURRENT_PHASE, isNavItemActive, visibleGroups } from '@/app/navigation'
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarRail,
  useSidebar,
} from '@/components/ui/sidebar'
import { useAuth } from '@/lib/auth/auth-context'

function BrandMark() {
  return (
    <div className="flex items-center gap-2.5 px-1 py-1.5">
      <div className="grid size-8 shrink-0 place-items-center rounded-md bg-sidebar-primary text-sm font-bold text-sidebar-primary-foreground">
        IT
      </div>
      <div className="flex min-w-0 flex-col leading-tight group-data-[collapsible=icon]:hidden">
        <span className="truncate text-sm font-semibold text-sidebar-accent-foreground">InvTrack</span>
        <span className="truncate text-[11px] uppercase tracking-wider text-sidebar-foreground/60">
          Industrial
        </span>
      </div>
    </div>
  )
}

export function AppSidebar() {
  const { pathname } = useLocation()
  const { isMobile, setOpenMobile } = useSidebar()
  const { can } = useAuth()
  const groups = visibleGroups(can)

  return (
    <Sidebar collapsible="icon">
      <SidebarHeader>
        <BrandMark />
      </SidebarHeader>
      <SidebarContent>
        {groups.map((group) => (
          <SidebarGroup key={group.label}>
            <SidebarGroupLabel className="uppercase tracking-wider text-[11px] text-sidebar-foreground/50">
              {group.label}
            </SidebarGroupLabel>
            <SidebarGroupContent>
              <SidebarMenu>
                {group.items.map((item) => {
                  const active = isNavItemActive(item, pathname)
                  return (
                    <SidebarMenuItem key={item.path}>
                      <SidebarMenuButton asChild isActive={active} tooltip={item.title}>
                        <NavLink to={item.path} onClick={() => isMobile && setOpenMobile(false)}>
                          <item.icon />
                          <span>{item.title}</span>
                          {item.phase > CURRENT_PHASE ? (
                            <span className="ml-auto text-[10px] text-sidebar-foreground/40 group-data-[collapsible=icon]:hidden">P{item.phase}</span>
                          ) : null}
                        </NavLink>
                      </SidebarMenuButton>
                    </SidebarMenuItem>
                  )
                })}
              </SidebarMenu>
            </SidebarGroupContent>
          </SidebarGroup>
        ))}
      </SidebarContent>
      <SidebarFooter>
        <p className="px-2 pb-1 text-[11px] text-sidebar-foreground/50 group-data-[collapsible=icon]:hidden">
          v0.9.0 · Phase 8
        </p>
      </SidebarFooter>
      <SidebarRail />
    </Sidebar>
  )
}
