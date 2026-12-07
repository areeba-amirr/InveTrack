import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, Pencil, Power, PowerOff } from 'lucide-react'
import { useState } from 'react'
import { Link, useParams } from 'react-router'

import { CodeText, StatusBadge } from '@/components/data/StatusBadge'
import { AccessDenied, ErrorState } from '@/components/data/states'
import { PageHeader } from '@/components/PageHeader'
import { EditRecordDialog } from '@/components/resource/EditRecordDialog'
import { ResourcePage } from '@/components/resource/ResourcePage'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { suppliersConfig } from '@/features/master/configs'
import { api } from '@/lib/api/client'
import type { Partner } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatDateTime } from '@/lib/format'

import { CurrentPricesCard, PriceHistoryCard } from './prices'
import { useToggleActive } from './products'

/**
 * Dealers are the existing suppliers (same table, API and permissions), shown with simpler
 * wording. Open a dealer to see the products it supplies and its prices.
 */
export const dealersConfig = {
  ...suppliersConfig,
  title: 'Dealers',
  description: 'The dealers you buy from. Open a dealer to see the products it supplies and its prices.',
  noun: 'dealer',
  searchPlaceholder: 'Search name, code, contact or phone',
  detailPath: (r: Partner) => `/dealers/${r.id}`,
}

export const DealersPage = () => <ResourcePage config={dealersConfig} />

function Detail({ label, value }: { label: string; value: string | null }) {
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="text-xs uppercase tracking-wide text-muted-foreground">{label}</dt>
      <dd className="text-sm font-medium">{value || <span className="font-normal text-muted-foreground">—</span>}</dd>
    </div>
  )
}

export function DealerDetailPage() {
  const { id = '' } = useParams()
  const { can } = useAuth()
  const canManage = can('suppliers.manage')
  const q = useQuery({ queryKey: ['/suppliers', id], queryFn: ({ signal }) => api.get<Partner>(`/suppliers/${id}`, undefined, signal), enabled: can('suppliers.read') })
  const [editing, setEditing] = useState(false)
  const toggle = useToggleActive<Partner>('/suppliers', 'dealer', (r) => r.name)

  if (!can('suppliers.read')) return <AccessDenied />
  const back = (
    <Button asChild variant="ghost" size="sm" className="-ml-2 mb-2">
      <Link to="/dealers"><ArrowLeft /> All dealers</Link>
    </Button>
  )
  if (q.isError) return <>{back}<ErrorState error={q.error} onRetry={() => void q.refetch()} /></>
  if (!q.data) return <>{back}<Skeleton className="h-40 w-full" /></>
  const d = q.data

  return (
    <>
      {back}
      <PageHeader
        title={d.name}
        description={`Dealer code ${d.code}`}
        actions={
          canManage ? (
            <>
              <Button variant="outline" onClick={() => toggle.ask(d)}>
                {d.is_active ? <PowerOff /> : <Power />} {d.is_active ? 'Deactivate' : 'Reactivate'}
              </Button>
              <Button onClick={() => setEditing(true)}>
                <Pencil /> Edit
              </Button>
            </>
          ) : null
        }
      />
      <div className="grid gap-6">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-3 text-base">
              Dealer details <StatusBadge active={d.is_active} />
            </CardTitle>
          </CardHeader>
          <CardContent>
            <dl className="grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
              <div className="flex flex-col gap-0.5">
                <dt className="text-xs uppercase tracking-wide text-muted-foreground">Dealer code</dt>
                <dd><CodeText>{d.code}</CodeText></dd>
              </div>
              <Detail label="Contact person" value={d.contact_person} />
              <Detail label="Phone" value={d.phone} />
              <Detail label="Email" value={d.email} />
              <div className="sm:col-span-2 lg:col-span-3">
                <Detail label="Address" value={d.address} />
              </div>
              <Detail label="Last changed" value={formatDateTime(d.updated_at)} />
            </dl>
          </CardContent>
        </Card>
        <CurrentPricesCard scope={{ supplierId: d.id }} canRecord={canManage && d.is_active} />
        <PriceHistoryCard scope={{ supplierId: d.id }} />
      </div>
      {editing ? <EditRecordDialog config={dealersConfig} row={d} onClose={() => setEditing(false)} /> : null}
      {toggle.dialog}
    </>
  )
}
