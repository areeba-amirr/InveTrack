import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, Loader2, PackageCheck, Plus, ShieldAlert, Trash2 } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { toast } from 'sonner'

import { ConfirmDialog, type ConfirmRequest } from '@/components/ConfirmDialog'
import { type Column, DataTable, Pagination } from '@/components/data/DataTable'
import { ListToolbar, SearchInput } from '@/components/data/ListToolbar'
import { AccessDenied, ErrorState } from '@/components/data/states'
import { BatchStatusBadge, Qty, QuarantineBadge } from '@/components/inventory/common'
import { PageHeader } from '@/components/PageHeader'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'
import { api } from '@/lib/api/client'
import { useList, useWrite } from '@/lib/api/hooks'
import type { BatchDetail, BatchListItem, Location, PutawayOut } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatBusinessDate } from '@/lib/format'
import { errorMessage, nullable } from '@/lib/forms'
import { formatCrates, formatKg, fromGrams, isKg, toGrams } from '@/lib/qty'
import { cn } from '@/lib/utils'

import { ExpiryText } from './batches'

export function PutawayDashboardPage() {
  const { can } = useAuth()
  const navigate = useNavigate()
  const [q, setQ] = useState('')
  const [page, setPage] = useState(1)
  const list = useList<BatchListItem>('/batches', { q, pending_putaway: true, sort: 'created_at', page, page_size: 25 }, can('batches.read'))
  if (!can('batches.read')) return (<><PageHeader title="Putaway" /><AccessDenied /></>)
  const columns: Column<BatchListItem>[] = [
    { key: 'code', header: 'Batch', cell: (r) => <div><div className="font-mono text-[13px] font-medium">{r.batch_code}</div>{r.is_quarantine ? <QuarantineBadge /> : null}</div> },
    { key: 'product', header: 'Product · grade', cell: (r) => <div><div className="font-medium">{r.product.name}</div><div className="text-xs text-muted-foreground">{r.grade.name}</div></div> },
    { key: 'wh', header: 'Warehouse', cell: (r) => r.warehouse.code, hideBelow: 'md' },
    { key: 'pending', header: 'Awaiting putaway', cell: (r) => <Qty crates={r.qty.initial_crates === null ? null : r.qty.unassigned_crates} kg={r.qty.initial_kg === null ? null : r.qty.unassigned_kg} className="text-warning-foreground dark:text-warning" /> },
    { key: 'expiry', header: 'Best-before / est.', cell: (r) => <span className="tabular text-xs"><ExpiryText bestBefore={r.dates.supplier_best_before} estimated={r.dates.estimated_expiry_date} /></span>, hideBelow: 'lg' },
    { key: 'status', header: 'Status', cell: (r) => <BatchStatusBadge status={r.status} quarantine={r.is_quarantine} /> },
  ]
  return (
    <>
      <PageHeader title="Putaway" description="Inspected batches awaiting placement. Accepted goods go into bins (saleable); rejected goods into quarantine (never saleable)." />
      <Card className="gap-0 overflow-hidden py-0">
        <ListToolbar><SearchInput value={q} onChange={(v) => { setQ(v); setPage(1) }} placeholder="Batch code or GRN number" /></ListToolbar>
        <DataTable columns={columns} rows={list.data?.items} rowKey={(r) => r.id} isLoading={list.isPending} error={list.error}
          onRetry={() => void list.refetch()} onRowClick={(r) => navigate(`/batches/${r.id}`)}
          empty={{ title: 'Nothing awaiting putaway', description: 'Batches appear here after a quality inspection is completed.' }}
          actions={(r) => can('putaway.manage') ? <Button size="sm" onClick={() => navigate(`/putaway/${r.id}`)}><PackageCheck /> {r.is_quarantine ? 'Quarantine' : 'Put away'}</Button> : null} />
        {list.data && list.data.total > 0 ? <Pagination page={page} pageSize={25} total={list.data.total} onPage={setPage} /> : null}
      </Card>
    </>
  )
}

interface Line {
  key: string
  location_id: string
  crates: string
  kg: string
}

export function PutawayAssignPage() {
  const { batchId } = useParams()
  const { can } = useAuth()
  const navigate = useNavigate()
  const batch = useQuery({ queryKey: ['/batches', batchId], queryFn: ({ signal }) => api.get<BatchDetail>(`/batches/${batchId}`, undefined, signal) })
  const b = batch.data
  const targetType = b?.is_quarantine ? 'QUARANTINE' : 'BIN'
  const locs = useQuery({
    queryKey: ['/locations', 'putaway', b?.warehouse.id, targetType],
    queryFn: ({ signal }) => api.get<{ items: Location[] }>('/locations', { warehouse_id: b!.warehouse.id, location_type: targetType, is_active: true, page_size: 500 }, signal),
    enabled: !!b && can('locations.read'),
  })
  const [lines, setLines] = useState<Line[]>([{ key: crypto.randomUUID(), location_id: '', crates: '', kg: '' }])
  const [notes, setNotes] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [confirm, setConfirm] = useState<ConfirmRequest | null>(null)
  const save = useWrite<void, PutawayOut>((_, key) => api.post<PutawayOut>('/putaways', {
    batch_id: batchId, notes: nullable(notes),
    lines: lines.map((l) => ({ location_id: l.location_id, crates: Number(l.crates || 0), kg: l.kg || '0' })),
  }, key), ['/batches', '/inventory/summary', '/inventory/balances', '/inventory/movements'])

  const tracksC = b?.qty.initial_crates !== null
  const tracksK = b?.qty.initial_kg !== null
  const sumC = lines.reduce((s, l) => s + (/^\d+$/.test(l.crates) ? Number(l.crates) : 0), 0)
  const sumK = lines.reduce((s, l) => s + (isKg(l.kg) ? toGrams(l.kg) : 0n), 0n)
  const leftC = b ? b.qty.unassigned_crates - sumC : 0
  const leftK = b ? toGrams(b.qty.unassigned_kg) - sumK : 0n
  const usable = useMemo(() => (locs.data?.items ?? []).filter((l) => l.is_active), [locs.data])

  if (!can('putaway.manage')) return (<><PageHeader title="Putaway assignment" /><AccessDenied /></>)
  if (batch.error) return <ErrorState error={batch.error} onRetry={() => void batch.refetch()} />
  if (!b) return <Skeleton className="h-96 w-full" />
  if (b.qty.unassigned_crates === 0 && b.qty.unassigned_kg === '0.000') {
    return <p className="text-sm">This batch has been fully put away. <Link className="text-primary underline" to={`/batches/${b.id}`}>View batch</Link></p>
  }

  const update = (key: string, patch: Partial<Line>) => setLines((ls) => ls.map((l) => (l.key === key ? { ...l, ...patch } : l)))
  /** Fill a line with whatever the other lines have not claimed. */
  const fillRemaining = (key: string) => {
    const others = lines.filter((l) => l.key !== key)
    const otherC = others.reduce((s, l) => s + (/^\d+$/.test(l.crates) ? Number(l.crates) : 0), 0)
    const otherK = others.reduce((s, l) => s + (isKg(l.kg) ? toGrams(l.kg) : 0n), 0n)
    const restK = toGrams(b.qty.unassigned_kg) - otherK
    update(key, {
      crates: tracksC ? String(Math.max(b.qty.unassigned_crates - otherC, 0)) : '',
      kg: tracksK ? fromGrams(restK > 0n ? restK : 0n) : '',
    })
  }

  const submit = () => {
    if (lines.some((l) => !l.location_id)) return setError('Choose a location on every line.')
    if (new Set(lines.map((l) => l.location_id)).size !== lines.length) return setError('Each location may be used only once.')
    if (lines.some((l) => (l.crates && !/^\d+$/.test(l.crates)) || (l.kg && !isKg(l.kg)))) return setError('Crates must be whole numbers; kg up to 3 decimals.')
    if (lines.some((l) => !(Number(l.crates || 0) > 0 || (isKg(l.kg) && toGrams(l.kg) > 0n)))) return setError('Every line needs crates and/or kg greater than zero.')
    if (leftC < 0 || leftK < 0n) return setError('You are assigning more than remains unassigned.')
    setError(null)
    setConfirm({
      title: b.is_quarantine ? 'Confirm quarantine placement?' : 'Confirm putaway?',
      description: `${tracksC ? formatCrates(sumC) : ''}${tracksC && tracksK ? ' · ' : ''}${tracksK ? formatKg(fromGrams(sumK)) : ''} into ${lines.length} location(s). This posts to the stock ledger and cannot be edited afterwards.`,
      confirmLabel: b.is_quarantine ? 'Place in quarantine' : 'Confirm putaway',
      onConfirm: async () => {
        try {
          const op = await save.mutateAsync()
          toast.success(`${op.putaway_number} recorded`, { description: b.is_quarantine ? 'Quarantine stock updated (not saleable).' : 'Stock is now available in the bins.' })
          navigate(`/batches/${b.id}`)
        } catch (err) {
          setError(errorMessage(err))
          throw err
        }
      },
    })
  }

  return (
    <>
      <PageHeader
        title={b.is_quarantine ? `Quarantine placement · ${b.batch_code}` : `Putaway · ${b.batch_code}`}
        description={`${b.product.name} · ${b.grade.name} · ${b.warehouse.code} · received ${formatBusinessDate(b.dates.received_date)}`}
        actions={<><Button variant="outline" onClick={() => navigate(-1)}><ArrowLeft /> Back</Button><Button onClick={submit} disabled={save.isPending}>{save.isPending ? <Loader2 className="animate-spin" /> : <PackageCheck />} Confirm</Button></>}
      />
      {b.is_quarantine ? <p className="mb-4 flex items-center gap-2 rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive"><ShieldAlert className="size-4" /> Rejected goods can only be placed in quarantine areas and never become saleable.</p> : null}
      <div className="grid gap-4 xl:grid-cols-[1fr_20rem]">
        <Card className="gap-0 overflow-hidden py-0">
          <CardHeader className="flex flex-row items-center justify-between border-b py-4">
            <CardTitle className="text-base">{b.is_quarantine ? 'Quarantine areas' : 'Bins'} (split across several if needed)</CardTitle>
            <Button variant="outline" size="sm" onClick={() => setLines((ls) => [...ls, { key: crypto.randomUUID(), location_id: '', crates: '', kg: '' }])}><Plus /> Add location</Button>
          </CardHeader>
          <div className="divide-y">
            {lines.map((l) => (
              <div key={l.key} className="grid gap-3 p-4 sm:grid-cols-12">
                <div className="flex flex-col gap-1.5 sm:col-span-5">
                  <Label htmlFor={`loc-${l.key}`}>{b.is_quarantine ? 'Quarantine area' : 'Bin'}</Label>
                  <Select value={l.location_id || undefined} onValueChange={(v) => update(l.key, { location_id: v })}>
                    <SelectTrigger id={`loc-${l.key}`} className="w-full"><SelectValue placeholder={locs.isPending ? 'Loading…' : usable.length ? 'Select location' : 'No active locations'} /></SelectTrigger>
                    <SelectContent>{usable.map((x) => <SelectItem key={x.id} value={x.id}>{x.full_code}{x.name ? ` · ${x.name}` : ''}</SelectItem>)}</SelectContent>
                  </Select>
                </div>
                {tracksC ? <div className="flex flex-col gap-1.5 sm:col-span-2"><Label htmlFor={`c-${l.key}`}>Crates</Label><Input id={`c-${l.key}`} inputMode="numeric" value={l.crates} onChange={(e) => update(l.key, { crates: e.target.value })} /></div> : null}
                {tracksK ? <div className="flex flex-col gap-1.5 sm:col-span-3"><Label htmlFor={`k-${l.key}`}>kg</Label><Input id={`k-${l.key}`} inputMode="decimal" placeholder="0.000" value={l.kg} onChange={(e) => update(l.key, { kg: e.target.value })} /></div> : null}
                <div className="flex items-end justify-end gap-1 sm:col-span-2">
                  <Button variant="ghost" size="sm" onClick={() => fillRemaining(l.key)} title="Fill with everything still unassigned">Rest</Button>
                  <Button variant="ghost" size="icon" onClick={() => setLines((ls) => ls.filter((x) => x.key !== l.key))} disabled={lines.length === 1} aria-label="Remove line"><Trash2 /></Button>
                </div>
              </div>
            ))}
          </div>
          <div className="border-t p-4"><Label htmlFor="notes">Notes</Label><Textarea id="notes" rows={2} className="mt-1.5" value={notes} onChange={(e) => setNotes(e.target.value)} /></div>
          {error ? <p className="mx-4 mb-4 rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive" role="alert">{error}</p> : null}
        </Card>
        <Card className="h-fit">
          <CardHeader><CardTitle className="text-base">Batch quantities</CardTitle></CardHeader>
          <CardContent className="tabular grid grid-cols-[1fr_auto_auto] gap-x-3 gap-y-1.5 text-sm">
            <span />{tracksC ? <span className="text-right text-xs text-muted-foreground">Crates</span> : <span />}{tracksK ? <span className="text-right text-xs text-muted-foreground">kg</span> : <span />}
            <R label="Accepted" c={b.qty.initial_crates} k={b.qty.initial_kg} />
            <R label="Already put away" c={tracksC ? b.qty.located_crates : null} k={tracksK ? b.qty.located_kg : null} />
            <R label="Unassigned" c={tracksC ? b.qty.unassigned_crates : null} k={tracksK ? b.qty.unassigned_kg : null} bold />
            <R label="This putaway" c={tracksC ? sumC : null} k={tracksK ? fromGrams(sumK) : null} />
            <R label="Left unassigned" c={tracksC ? leftC : null} k={tracksK ? fromGrams(leftK) : null} bold danger={leftC < 0 || leftK < 0n} />
            <p className="col-span-3 mt-2 text-xs text-muted-foreground">Unassigned quantity stays pending and is not saleable.</p>
          </CardContent>
        </Card>
      </div>
      <ConfirmDialog request={confirm} onClose={() => setConfirm(null)} />
    </>
  )
}

function R({ label, c, k, bold, danger }: { label: string; c: number | null; k: string | null; bold?: boolean; danger?: boolean }) {
  return (
    <>
      <span className={cn('text-muted-foreground', bold && 'font-medium text-foreground')}>{label}</span>
      <span className={cn('text-right', bold && 'font-semibold', danger && 'text-destructive')}>{c === null ? '' : formatCrates(c, false)}</span>
      <span className={cn('text-right', bold && 'font-semibold', danger && 'text-destructive')}>{k === null ? '' : formatKg(k, false)}</span>
    </>
  )
}
