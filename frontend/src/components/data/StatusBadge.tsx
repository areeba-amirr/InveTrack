import { cn } from '@/lib/utils'

export function StatusBadge({ active, className }: { active: boolean; className?: string }) {
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs font-medium',
        active ? 'border-success/30 bg-success/10 text-success' : 'border-border bg-muted text-muted-foreground',
        className,
      )}
    >
      <span className={cn('size-1.5 rounded-full', active ? 'bg-success' : 'bg-muted-foreground/60')} aria-hidden />
      {active ? 'Active' : 'Inactive'}
    </span>
  )
}

export function CodeText({ children }: { children: React.ReactNode }) {
  return <span className="font-mono text-[13px] font-medium tracking-tight">{children}</span>
}
