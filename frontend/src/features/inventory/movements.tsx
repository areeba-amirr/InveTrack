import { ArrowRight } from 'lucide-react'
import { useState } from 'react'
import { Link, useSearchParams } from 'react-router'

import { type Column, DataTable, Pagination } from '@/components/data/DataTable'
import { ListToolbar, SearchInput } from '@/components/data/ListToolbar'
import { AccessDenied } from '@/components/data/states'
import { MovementTypeBadge, WarehouseFilter } from '@/components/inventory/stockops'
import { PageHeader } from '@/components/PageHeader'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { useList } from '@/lib/api/hooks'
import type { MovementRow, MovementType } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatDateTime } from '@/lib/format'
import { formatCrates, formatKg, formatSigned } from '@/lib/qty'
import { cn } from '@/lib/utils'
import { ALL, MOVEMENT_LABEL, opt, referencePath } from '@/lib/stockops'

function Delta({ m }: { m: MovementRow }) {
  const tone = (v: number | string) => (String(v).startsWith('-') ? 'text-destructive' : Number(v) === 0 ? 'text-muted-foreground' : 'text-success')
  return (
    <div className="tabular flex flex-col text-xs leading-tight">
      {m.product.track_crates ? <span className={cn('font-medium', tone(m.crates_delta))}>{formatSigned(m.crates_delta, 'crates')} cr</span> : null}
      {m.product.track_weight ? <span className={tone(m.kg_delta)}>{formatSigned(m.kg_delta, 'kg')} kg</span> : null}
    </div>
  )
}

function Reference({ m }: { m: MovementRow }) {
  const path = referencePath(m.reference_type, m.reference_id)
  const label = m.reference_number ?? m.reference_type
  return path ? <Link to={path} className="font-mono text-[13px] text-primary hover:underline" onClick={(e) => e.stopPropagation()}>{label}</Link> : <span className="font-mono text-[13px]">{label}</span>
}

/** Compact ledger table used on document and batch pages. */
export function MovementsTable({ rows, empty, showBatch = false }: { rows: MovementRow[]; empty: string; showBatch?: boolean }) {
  if (rows.length === 0) return <p className="p-4 text-sm text-muted-foreground">{empty}</p>
  return (
    <Table>
      <TableHeader>
        <TableRow className="hover:bg-transparent">
          <TableHead>When</TableHead>
          <TableHead>Type</TableHead>
          {showBatch ? <TableHead>Batch</TableHead> : null}
          <TableHead>Location</TableHead>
          <TableHead>Change</TableHead>
          <TableHead className="hidden md:table-cell">Balance after</TableHead>
          <TableHead className="hidden lg:table-cell">By</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((m) => (
          <TableRow key={m.id} className="align-top">
            <TableCell className="tabular text-xs">{formatDateTime(m.occurred_at)}</TableCell>
            <TableCell><MovementTypeBadge type={m.movement_type} /></TableCell>
            {showBatch ? <TableCell className="font-mono text-[13px]">{m.batch_code}</TableCell> : null}
            <TableCell><span className="font-mono text-[13px]">{m.warehouse.code}/{m.location.full_code}</span></TableCell>
            <TableCell><Delta m={m} /></TableCell>
            <TableCell className="tabular hidden text-xs md:table-cell">{[m.product.track_crates ? formatCrates(m.balance_after_crates) : null, m.product.track_weight ? formatKg(m.balance_after_kg) : null].filter(Boolean).join(' · ')}</TableCell>
            <TableCell className="hidden text-xs lg:table-cell">{m.actor?.full_name}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}

const TYPES = Object.keys(MOVEMENT_LABEL) as MovementType[]

export function MovementHistoryPage() {
  const { can } = useAuth()
  const [params] = useSearchParams()
  const [q, setQ] = useState('')
  const [wh, setWh] = useState(ALL)
  const [type, setType] = useState(ALL)
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [page, setPage] = useState(1)
  const batchId = params.get('batch_id') ?? undefined
  const dateErr = !!from && !!to && from > to
  const list = useList<MovementRow>('/inventory/movements', {
    q, batch_id: batchId, warehouse_id: opt(wh), movement_type: opt(type), date_from: from || undefined, date_to: to || undefined, page, page_size: 50,
  }, can('inventory.read') && !dateErr)
  if (!can('inventory.read')) return (<><PageHeader title="Stock movements" /><AccessDenied /></>)
  const cols: Column<MovementRow>[] = [
    { key: 'when', header: 'When', cell: (m) => <span className="tabular text-xs">{formatDateTime(m.occurred_at)}</span> },
    { key: 'type', header: 'Type', cell: (m) => <MovementTypeBadge type={m.movement_type} /> },
    { key: 'batch', header: 'Batch', cell: (m) => <div><Link className="font-mono text-[13px] text-primary hover:underline" to={`/inventory/batches/${m.batch_id}`}>{m.batch_code}</Link><div className="text-xs text-muted-foreground">{m.product.name}</div></div> },
    { key: 'loc', header: 'Location', cell: (m) => (
      <div className="text-xs">
        <span className="font-mono text-[13px]">{m.warehouse.code}/{m.location.full_code}</span>
        {m.from_location && m.to_location ? <div className="flex items-center gap-1 text-muted-foreground"><span className="font-mono">{m.from_location.full_code}</span><ArrowRight className="size-3" /><span className="font-mono">{m.to_location.full_code}</span></div> : null}
      </div>
    ) },
    { key: 'delta', header: 'Change', cell: (m) => <Delta m={m} /> },
    { key: 'after', header: 'Balance after', cell: (m) => <span className="tabular text-xs">{[m.product.track_crates ? formatCrates(m.balance_after_crates) : null, m.product.track_weight ? formatKg(m.balance_after_kg) : null].filter(Boolean).join(' · ')}</span>, hideBelow: 'md' },
    { key: 'ref', header: 'Document', cell: (m) => <Reference m={m} />, hideBelow: 'md' },
    { key: 'by', header: 'By', cell: (m) => <span className="text-xs">{m.actor?.full_name}</span>, hideBelow: 'lg' },
  ]
  return (
    <>
      <PageHeader title="Stock movements" description="The append-only stock ledger. Entries are never edited or deleted; corrections appear as new adjustment or count-variance entries." />
      <Card className="gap-0 overflow-hidden py-0">
        <ListToolbar>
          <SearchInput value={q} onChange={(v) => { setQ(v); setPage(1) }} placeholder="Batch code or location" />
          <Select value={type} onValueChange={(v) => { setType(v); setPage(1) }}>
            <SelectTrigger className="w-full sm:w-52" aria-label="Movement type"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>All types</SelectItem>
              {TYPES.map((t) => <SelectItem key={t} value={t}>{MOVEMENT_LABEL[t]}</SelectItem>)}
            </SelectContent>
          </Select>
          <WarehouseFilter value={wh} onChange={(v) => { setWh(v); setPage(1) }} />
          <div className="flex items-center gap-1.5">
            <Label htmlFor="from" className="text-xs text-muted-foreground">From</Label>
            <Input id="from" type="date" value={from} onChange={(e) => { setFrom(e.target.value); setPage(1) }} className="w-36" />
            <Label htmlFor="to" className="text-xs text-muted-foreground">to</Label>
            <Input id="to" type="date" value={to} onChange={(e) => { setTo(e.target.value); setPage(1) }} className="w-36" aria-invalid={dateErr} />
          </div>
        </ListToolbar>
        {batchId ? <p className="border-b px-3 py-2 text-xs text-muted-foreground">Showing one batch only. <Link to="/movements" className="text-primary hover:underline">Show all</Link></p> : null}
        {dateErr ? <p className="border-b px-3 py-2 text-xs text-destructive">“From” must be on or before “to”.</p> : null}
        <DataTable columns={cols} rows={dateErr ? [] : list.data?.items} rowKey={(m) => m.id} isLoading={!dateErr && list.isPending} error={dateErr ? null : list.error} onRetry={() => void list.refetch()} empty={{ title: 'No movements match these filters' }} />
        {list.data && list.data.total > 0 && !dateErr ? <Pagination page={page} pageSize={50} total={list.data.total} onPage={setPage} /> : null}
      </Card>
    </>
  )
}
