import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, Ban, BadgeCheck, CircleAlert, FilePlus2, Info, Pencil, RotateCcw, Send, Undo2 } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { toast } from 'sonner'

import { ConfirmDialog, type ConfirmRequest } from '@/components/ConfirmDialog'
import { ErrorState } from '@/components/data/states'
import { PageHeader } from '@/components/PageHeader'
import { GRNStatusBadge } from '@/components/procurement/DocStatusBadge'
import { ReasonDialog, type ReasonRequest } from '@/components/procurement/ReasonDialog'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api/client'
import { useWrite } from '@/lib/api/hooks'
import { useAuth } from '@/lib/auth/auth-context'
import type { GoodsReceipt, GRNLine } from '@/lib/api/types'
import { formatDateTime } from '@/lib/format'
import { toastError } from '@/lib/forms'
import { formatCrates, formatKg, formatSigned, signOf } from '@/lib/qty'
import { cn } from '@/lib/utils'

function Variance({ value, kind }: { value: string | number | null; kind: 'kg' | 'crates' }) {
  if (value === null) return <span className="text-muted-foreground">—</span>
  const s = signOf(value)
  return (
    <span className={cn('font-medium', s > 0 ? 'text-destructive' : s < 0 ? 'text-warning-foreground dark:text-warning' : 'text-success')}>
      {s === 0 ? 'Exact' : `${formatSigned(value, kind)} ${s > 0 ? 'over' : 'short'}`}
    </span>
  )
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="text-sm font-medium">{children}</dd>
    </div>
  )
}

/** One unit's comparison block for a line. */
function UnitCompare({ line, kind }: { line: GRNLine; kind: 'kg' | 'crates' }) {
  const kg = kind === 'kg'
  const fmt = (v: string | number | null) => (kg ? formatKg(v === null ? null : String(v), false) : formatCrates(v === null ? null : Number(v), false))
  const ordered = kg ? line.ordered_kg : line.ordered_crates
  const received = kg ? line.net_kg : line.received_crates
  return (
    <div className="tabular grid grid-cols-[6.5rem_1fr] gap-x-3 gap-y-0.5 text-xs">
      <span className="text-muted-foreground">Ordered</span><span className="text-right">{ordered === null ? 'not ordered' : fmt(ordered)}</span>
      <span className="text-muted-foreground">Prev. received</span><span className="text-right">{fmt(kg ? line.previously_received_kg : line.previously_received_crates)}</span>
      <span className="text-muted-foreground">Remaining</span><span className="text-right">{fmt(kg ? line.remaining_before_kg : line.remaining_before_crates)}</span>
      <span className="font-medium text-foreground">This delivery</span><span className="text-right text-sm font-semibold">{fmt(received)}</span>
      <span className="text-muted-foreground">Variance</span><span className="text-right"><Variance value={kg ? line.variance_kg : line.variance_crates} kind={kind} /></span>
    </div>
  )
}

export function GoodsReceiptDetailPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const auth = useAuth()
  const q = useQuery({ queryKey: ['/goods-receipts', id], queryFn: ({ signal }) => api.get<GoodsReceipt>(`/goods-receipts/${id}`, undefined, signal) })
  const [confirm, setConfirm] = useState<ConfirmRequest | null>(null)
  const [reason, setReason] = useState<ReasonRequest | null>(null)
  const action = useWrite<{ path: string; body?: unknown }, GoodsReceipt>(({ path, body }, key) => api.post(`/goods-receipts/${id}/${path}`, body, key), ['/goods-receipts', '/purchase-orders'])

  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />
  if (!q.data) return <Skeleton className="h-96 w-full" />
  const g = q.data
  const can = (a: string) => g.actions.includes(a)
  const tracksCrates = g.lines.some((l) => l.product.track_crates)
  const tracksKg = g.lines.some((l) => l.product.track_weight)

  const run = (path: string, success: string, body?: unknown) => async () => {
    try {
      await action.mutateAsync({ path, body })
      toast.success(success)
    } catch (err) {
      toastError(err, 'Action failed')
      throw err
    }
  }
  const withReason = (r: Omit<ReasonRequest, 'onConfirm'> & { path: string; success: string; field?: string }) =>
    setReason({
      ...r,
      onConfirm: async (text) => {
        await action.mutateAsync({ path: r.path, body: { [r.field ?? 'reason']: text } })
        toast.success(r.success)
      },
    })

  const verify = () => {
    if (g.has_over_receipt) {
      withReason({
        path: 'verify', field: 'over_receipt_reason', success: `${g.grn_number} verified with over-receipt`,
        title: `Authorize over-receipt and verify ${g.grn_number}?`,
        description: 'This delivery exceeds the remaining ordered quantity. Verifying adds it to the purchase order totals; the original ordered quantities do not change.',
        label: 'Reason for accepting the extra quantity', confirmLabel: 'Authorize & verify', placeholder: 'e.g. Supplier delivered extra at agreed price',
      })
    } else {
      setConfirm({
        title: `Verify ${g.grn_number}?`,
        description: `Adds ${formatCrates(g.totals.received_crates)} and ${formatKg(g.totals.net_kg)} to ${g.purchase_order.po_number}. Verified notes cannot be edited; corrections require a reversal. No stock is created at this stage.`,
        confirmLabel: 'Verify',
        onConfirm: run('verify', `${g.grn_number} verified`, {}),
      })
    }
  }
  const overBlocked = g.status === 'SUBMITTED' && g.has_over_receipt && !can('approve_over_receipt')

  return (
    <>
      <PageHeader
        title={g.grn_number}
        description={`${g.supplier.name} → ${g.warehouse.code} · against ${g.purchase_order.po_number}`}
        actions={
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => navigate(-1)}><ArrowLeft /> Back</Button>
            {can('edit') ? <Button variant="outline" asChild><Link to={`/receiving/${g.id}/edit`}><Pencil /> Edit</Link></Button> : null}
            {can('submit') ? (
              <Button onClick={() => setConfirm({ title: `Submit ${g.grn_number} for verification?`, description: 'The recorded values are then locked unless a verifier returns it.', confirmLabel: 'Submit', onConfirm: run('submit', 'Submitted for verification') })}>
                <Send /> Submit
              </Button>
            ) : null}
            {can('return') ? (
              <Button variant="outline" onClick={() => withReason({ path: 'return', success: 'Returned to draft', title: `Return ${g.grn_number} to draft?`, description: 'The receiving user can then correct and resubmit it.', confirmLabel: 'Return to draft', placeholder: 'e.g. Crate count differs from delivery note' })}>
                <Undo2 /> Return to draft
              </Button>
            ) : null}
            {can('verify') ? (
              <Button onClick={verify} disabled={overBlocked} title={overBlocked ? 'Over-receipt authorization required' : undefined}>
                <BadgeCheck /> {g.has_over_receipt ? 'Authorize & verify' : 'Verify'}
              </Button>
            ) : null}
            {can('cancel') ? (
              <Button variant="outline" onClick={() => withReason({ path: 'cancel', success: 'Receiving note cancelled', title: `Cancel ${g.grn_number}?`, description: 'A cancelled note never counts toward received quantities.', confirmLabel: 'Cancel note', destructive: true })}>
                <Ban /> Cancel
              </Button>
            ) : null}
            {can('reverse') ? (
              <Button variant="outline" onClick={() => withReason({ path: 'reverse', success: 'Receiving note reversed', destructive: true, title: `Reverse ${g.grn_number}?`, confirmLabel: 'Reverse', description: 'Its quantities are removed from the purchase order and it becomes cancelled. Record the correct delivery as a new receiving note afterwards.', placeholder: 'e.g. Crates keyed as 40 instead of 4' })}>
                <RotateCcw /> Reverse
              </Button>
            ) : null}
            {g.reversed_at && auth.can('goods_receipts.manage') ? (
              <Button variant="outline" asChild>
                <Link to={`/receiving/new?po=${g.purchase_order.id}&corrects=${g.id}`}><FilePlus2 /> Record correction</Link>
              </Button>
            ) : null}
          </div>
        }
      />

      {overBlocked ? (
        <Banner tone="danger" icon={CircleAlert}>
          This delivery exceeds the remaining ordered quantity. Only a user with <strong>over-receipt authorization</strong> can verify it.
        </Banner>
      ) : g.status === 'SUBMITTED' && g.has_over_receipt ? (
        <Banner tone="warning" icon={CircleAlert}>Over-receipt: verifying requires a reason, which is recorded with your name.</Banner>
      ) : null}
      {g.return_reason && g.status === 'DRAFT' ? <Banner tone="warning" icon={Undo2}><strong>Returned</strong> on {formatDateTime(g.returned_at)}: {g.return_reason}</Banner> : null}
      {g.over_receipt_reason ? (
        <Banner tone="info" icon={Info}>
          <strong>Over-receipt authorized</strong> by {g.over_receipt_approved_by?.full_name} on {formatDateTime(g.over_receipt_approved_at)}: {g.over_receipt_reason}
        </Banner>
      ) : null}
      {g.status === 'CANCELLED' ? (
        <Banner tone="danger" icon={g.reversed_at ? RotateCcw : Ban}>
          <strong>{g.reversed_at ? 'Reversed' : 'Cancelled'}</strong> by {g.cancelled_by?.full_name} on {formatDateTime(g.cancelled_at)}: {g.cancel_reason}
          {g.reversed_at ? ' Its quantities no longer count toward the purchase order.' : ''}
        </Banner>
      ) : null}
      {g.status === 'VERIFIED' ? (
        <Banner tone="info" icon={Info}>Verified goods are recorded as received. They are not yet stock: quality inspection and inventory onboarding come in a later phase.</Banner>
      ) : null}

      <div className="flex flex-col gap-4">
        <Card>
          <CardContent>
            <dl className="grid grid-cols-2 gap-4 md:grid-cols-4">
              <Row label="Status"><GRNStatusBadge status={g.status} reversed={!!g.reversed_at} /></Row>
              <Row label="Purchase order"><Link className="font-mono text-primary hover:underline" to={`/purchase-orders/${g.purchase_order.id}`}>{g.purchase_order.po_number}</Link></Row>
              <Row label="Arrived (Asia/Karachi)">{formatDateTime(g.received_at)}</Row>
              <Row label="Received by">{g.received_by?.full_name ?? '—'}</Row>
              <Row label="Delivery reference">{g.delivery_reference ?? '—'}</Row>
              <Row label="Vehicle / driver">{[g.vehicle_no, g.driver_name].filter(Boolean).join(' · ') || '—'}</Row>
              <Row label="Total received">{formatCrates(g.totals.received_crates)} · {formatKg(g.totals.net_kg)}</Row>
              <Row label="Damaged">{g.totals.damaged_crates || g.totals.damaged_kg !== '0.000' ? `${formatCrates(g.totals.damaged_crates)} · ${formatKg(g.totals.damaged_kg)}` : 'None recorded'}</Row>
              {g.verified_at ? <Row label="Verified">{g.verified_by?.full_name} · {formatDateTime(g.verified_at)}</Row> : null}
              {g.submitted_at ? <Row label="Submitted">{g.submitted_by?.full_name} · {formatDateTime(g.submitted_at)}</Row> : null}
              {g.corrects_grn_id ? <Row label="Corrects"><Link className="text-primary hover:underline" to={`/receiving/${g.corrects_grn_id}`}>Reversed receiving note</Link></Row> : null}
              {g.notes ? <div className="col-span-2"><Row label="Notes"><span className="font-normal whitespace-pre-wrap">{g.notes}</span></Row></div> : null}
            </dl>
          </CardContent>
        </Card>

        <Card className="gap-0 overflow-hidden py-0">
          <CardHeader className="border-b py-4">
            <CardTitle className="text-base">Ordered vs received</CardTitle>
            <p className="text-sm text-muted-foreground">
              {g.lines.some((l) => l.values_frozen) ? 'Values as they stood when this note was verified.' : 'Live comparison against the purchase order’s verified totals.'}
            </p>
          </CardHeader>
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead>Product</TableHead>
                {tracksCrates ? <TableHead>Crates</TableHead> : null}
                {tracksKg ? <TableHead>Net weight</TableHead> : null}
                {tracksKg ? <TableHead className="hidden lg:table-cell">Weighing</TableHead> : null}
              </TableRow>
            </TableHeader>
            <TableBody>
              {g.lines.map((l) => (
                <TableRow key={l.id} className="align-top">
                  <TableCell>
                    <div className="font-medium">{l.line_no}. {l.product.name}</div>
                    <div className="text-xs text-muted-foreground">{l.product.sku}{l.grade ? ` · ${l.grade.name}` : ''}{l.crate_type ? ` · ${l.crate_type.name} crates` : ''}</div>
                    {(l.over_crates ?? 0) > 0 || (l.over_kg && signOf(l.over_kg) > 0) ? <div className="mt-1 text-xs font-medium text-destructive">Over-receipt</div> : null}
                    {l.damaged_crates || l.damaged_kg ? <div className="mt-1 text-xs text-warning-foreground dark:text-warning">Damaged: {l.damaged_crates ? formatCrates(l.damaged_crates) : ''}{l.damaged_crates && l.damaged_kg ? ' · ' : ''}{l.damaged_kg ? formatKg(l.damaged_kg) : ''}</div> : null}
                    {l.notes ? <div className="mt-1 text-xs text-muted-foreground italic">{l.notes}</div> : null}
                  </TableCell>
                  {tracksCrates ? <TableCell>{l.product.track_crates ? <UnitCompare line={l} kind="crates" /> : <span className="text-xs text-muted-foreground">Not tracked</span>}</TableCell> : null}
                  {tracksKg ? <TableCell>{l.product.track_weight ? <UnitCompare line={l} kind="kg" /> : <span className="text-xs text-muted-foreground">Not tracked</span>}</TableCell> : null}
                  {tracksKg ? (
                    <TableCell className="tabular hidden text-xs lg:table-cell">
                      {l.weight_method === 'GROSS_TARE' ? (
                        <div className="grid grid-cols-[3.5rem_1fr] gap-x-2">
                          <span className="text-muted-foreground">Gross</span><span className="text-right">{formatKg(l.gross_kg)}</span>
                          <span className="text-muted-foreground">Tare</span><span className="text-right">−{formatKg(l.tare_kg)}</span>
                          <span className="text-muted-foreground">Net</span><span className="text-right font-medium">{formatKg(l.net_kg)}</span>
                        </div>
                      ) : l.weight_method === 'NET' ? (
                        <span className="text-muted-foreground">Net recorded directly (no gross/tare measured)</span>
                      ) : '—'}
                    </TableCell>
                  ) : null}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Card>
      </div>
      <ConfirmDialog request={confirm} onClose={() => setConfirm(null)} />
      <ReasonDialog request={reason} onClose={() => setReason(null)} />
    </>
  )
}

function Banner({ tone, icon: Icon, children }: { tone: 'warning' | 'danger' | 'info'; icon: typeof Info; children: React.ReactNode }) {
  return (
    <div className={cn('mb-4 flex gap-2.5 rounded-md border px-3 py-2.5 text-sm', tone === 'warning' && 'border-warning/40 bg-warning/10', tone === 'danger' && 'border-destructive/30 bg-destructive/5 text-destructive', tone === 'info' && 'border-chart-2/30 bg-chart-2/5')}>
      <Icon className="mt-0.5 size-4 shrink-0" />
      <div>{children}</div>
    </div>
  )
}
