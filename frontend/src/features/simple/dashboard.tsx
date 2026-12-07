import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, Boxes, ClipboardList, Package } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router'

import { AccessDenied, EmptyState, ErrorState } from '@/components/data/states'
import { PageHeader } from '@/components/PageHeader'
import { POStatusBadge } from '@/components/procurement/DocStatusBadge'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api/client'
import type { StockDashboard } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatBusinessDate, formatDateTime } from '@/lib/format'
import { movementLabel } from '@/lib/stock'
import { cn } from '@/lib/utils'

const NUMBER = new Intl.NumberFormat('en-US')

function StatCard({ label, value, icon, tone, to }: { label: string; value: number; icon: ReactNode; tone?: 'warning'; to?: string }) {
  const body = (
    <Card className={cn('h-full transition-colors', to && 'hover:border-primary/40', tone === 'warning' && value > 0 && 'border-amber-500/50')}>
      <CardContent className="flex items-center gap-4 p-5">
        <div className={cn('grid size-11 shrink-0 place-items-center rounded-lg bg-primary/10 text-primary', tone === 'warning' && value > 0 && 'bg-amber-500/15 text-amber-600 dark:text-amber-400')}>
          {icon}
        </div>
        <div className="min-w-0">
          <p className="text-sm text-muted-foreground">{label}</p>
          <p className="text-2xl font-semibold tabular-nums">{NUMBER.format(value)}</p>
        </div>
      </CardContent>
    </Card>
  )
  return to ? <Link to={to} className="block rounded-xl focus-visible:outline-2 focus-visible:outline-ring">{body}</Link> : body
}

export function SimpleDashboardPage() {
  const { can } = useAuth()
  const allowed = can('dashboard.read')
  const q = useQuery({
    queryKey: ['/stock/dashboard'],
    queryFn: ({ signal }) => api.get<StockDashboard>('/stock/dashboard', undefined, signal),
    enabled: allowed,
  })
  if (!allowed) return <AccessDenied />

  const d = q.data
  return (
    <>
      <PageHeader title="Dashboard" description="Your stock at a glance. All figures come from the database." />
      {q.isError ? (
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      ) : !d ? (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-[88px] rounded-xl" />)}
        </div>
      ) : (
        <div className="flex flex-col gap-6">
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard label="Total products" value={d.total_products} icon={<Package className="size-5" />} to="/products" />
            <StatCard label="Total stock quantity" value={d.total_stock_quantity} icon={<Boxes className="size-5" />} to="/products" />
            <StatCard label="Low-stock products" value={d.low_stock_count} icon={<AlertTriangle className="size-5" />} tone="warning" to="/alerts" />
            <StatCard label="Pending purchase orders" value={d.pending_po_count} icon={<ClipboardList className="size-5" />} to="/purchase-orders" />
          </div>

          <div className="grid gap-6 xl:grid-cols-3">
            <Card className="xl:col-span-2">
              <CardHeader>
                <CardTitle className="text-base">Recent stock activity</CardTitle>
              </CardHeader>
              <CardContent>
                {d.recent_activity.length === 0 ? (
                  <EmptyState title="No stock activity yet" description="Stock received and issued will appear here." />
                ) : (
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>When</TableHead>
                        <TableHead>Product</TableHead>
                        <TableHead>Activity</TableHead>
                        <TableHead className="text-right">Quantity</TableHead>
                        <TableHead className="hidden text-right md:table-cell">Batch left</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {d.recent_activity.map((a) => (
                        <TableRow key={a.id}>
                          <TableCell className="whitespace-nowrap text-muted-foreground">{formatDateTime(a.occurred_at)}</TableCell>
                          <TableCell>
                            <div className="font-medium">{a.product_name}</div>
                            <div className="text-xs text-muted-foreground">{a.sku} · batch {a.batch_code}</div>
                          </TableCell>
                          <TableCell>
                            <Badge variant={a.quantity > 0 ? 'secondary' : 'outline'}>{movementLabel(a.movement_type)}</Badge>
                          </TableCell>
                          <TableCell className={cn('text-right font-medium tabular-nums', a.quantity > 0 ? 'text-emerald-600 dark:text-emerald-400' : 'text-red-600 dark:text-red-400')}>
                            {a.quantity > 0 ? '+' : ''}{NUMBER.format(a.quantity)} {a.unit}
                          </TableCell>
                          <TableCell className="hidden text-right tabular-nums text-muted-foreground md:table-cell">{NUMBER.format(a.balance_after)}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                )}
              </CardContent>
            </Card>

            <div className="flex flex-col gap-6">
              <Card>
                <CardHeader>
                  <CardTitle className="text-base">Low-stock products</CardTitle>
                </CardHeader>
                <CardContent>
                  {d.low_stock.length === 0 ? (
                    <p className="text-sm text-muted-foreground">All products are above their minimum level.</p>
                  ) : (
                    <ul className="flex flex-col divide-y">
                      {d.low_stock.map((p) => (
                        <li key={p.product_id} className="flex items-center justify-between gap-3 py-2.5 first:pt-0 last:pb-0">
                          <div className="min-w-0">
                            <p className="truncate text-sm font-medium">{p.name}</p>
                            <p className="text-xs text-muted-foreground">Minimum {NUMBER.format(p.min_stock_level)} {p.unit}</p>
                          </div>
                          <span className="shrink-0 text-sm font-semibold tabular-nums text-amber-600 dark:text-amber-400">
                            {NUMBER.format(p.available)} {p.unit}
                          </span>
                        </li>
                      ))}
                    </ul>
                  )}
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle className="text-base">Pending purchase orders</CardTitle>
                </CardHeader>
                <CardContent>
                  {d.pending_purchase_orders.length === 0 ? (
                    <p className="text-sm text-muted-foreground">No purchase orders are waiting for a decision.</p>
                  ) : (
                    <ul className="flex flex-col divide-y">
                      {d.pending_purchase_orders.map((po) => (
                        <li key={po.id} className="py-2.5 first:pt-0 last:pb-0">
                          <Link to={`/purchase-orders/${po.id}`} className="flex items-center justify-between gap-3 hover:underline">
                            <div className="min-w-0">
                              <p className="truncate text-sm font-medium">{po.po_number}</p>
                              <p className="truncate text-xs text-muted-foreground">{po.supplier_name} · {formatBusinessDate(po.order_date)}</p>
                            </div>
                            <POStatusBadge status={po.status} />
                          </Link>
                        </li>
                      ))}
                    </ul>
                  )}
                </CardContent>
              </Card>
            </div>
          </div>
        </div>
      )}
    </>
  )
}
