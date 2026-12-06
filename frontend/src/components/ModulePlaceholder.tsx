import { Construction } from 'lucide-react'

import type { NavItem } from '@/app/navigation'
import { PageHeader } from '@/components/PageHeader'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent } from '@/components/ui/card'

/** Shown for modules scheduled in a later delivery phase. */
export function ModulePlaceholder({ item }: { item: NavItem }) {
  return (
    <>
      <PageHeader title={item.title} description={item.description} />
      <Card className="border-dashed">
        <CardContent className="flex flex-col items-center gap-3 py-16 text-center">
          <div className="grid size-12 place-items-center rounded-full bg-muted text-muted-foreground">
            <Construction className="size-6" />
          </div>
          <Badge variant="secondary">Scheduled for Phase {item.phase}</Badge>
          <p className="max-w-md text-sm text-muted-foreground">
            This module is part of the approved roadmap and will be built in Phase {item.phase}.
          </p>
        </CardContent>
      </Card>
    </>
  )
}
