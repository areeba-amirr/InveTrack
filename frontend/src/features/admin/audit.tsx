import { useState } from 'react'

import { type Column, DataTable, Pagination } from '@/components/data/DataTable'
import { AccessDenied } from '@/components/data/states'
import { PageHeader } from '@/components/PageHeader'
import { Badge } from '@/components/ui/badge'
import { Card } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { useList } from '@/lib/api/hooks'
import type { AuditLog } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatDateTime } from '@/lib/format'

const ALL = '__all__'
const ACTIONS = ['CREATE', 'UPDATE', 'DEACTIVATE', 'ACTIVATE', 'DELETE', 'LOGIN', 'LOGIN_FAILED', 'LOGOUT', 'PASSWORD_CHANGED', 'PASSWORD_RESET', 'TOKEN_REUSE_DETECTED']
const ENTITIES = ['user', 'role', 'product', 'product_category', 'product_grade', 'shelf_life_rule', 'crate_type', 'supplier', 'customer', 'warehouse', 'warehouse_location']

const tone = (action: string) =>
  action.includes('FAILED') || action.includes('REUSE') || action === 'DELETE' || action === 'DEACTIVATE' ? 'destructive' : action === 'CREATE' ? 'default' : 'outline'

function FilterSelect({ label, value, options, onChange }: { label: string; value: string; options: string[]; onChange: (v: string) => void }) {
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger className="w-full sm:w-44" aria-label={label}>
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={ALL}>All {label.toLowerCase()}s</SelectItem>
        {options.map((o) => (
          <SelectItem key={o} value={o}>
            {o.replaceAll('_', ' ').toLowerCase()}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}

function Changes({ before, after }: { before: Record<string, unknown> | null; after: Record<string, unknown> | null }) {
  const keys = [...new Set([...Object.keys(before ?? {}), ...Object.keys(after ?? {})])]
  if (keys.length === 0) return <p className="text-sm text-muted-foreground">No field values recorded.</p>
  const show = (v: unknown) => (v === undefined ? '' : v === null ? '∅' : typeof v === 'object' ? JSON.stringify(v) : String(v))
  return (
    <table className="w-full text-sm">
      <thead>
        <tr className="text-left text-xs text-muted-foreground uppercase">
          <th className="py-1 pr-3 font-semibold">Field</th>
          {before ? <th className="py-1 pr-3 font-semibold">Before</th> : null}
          <th className="py-1 font-semibold">{before ? 'After' : 'Value'}</th>
        </tr>
      </thead>
      <tbody>
        {keys.map((k) => (
          <tr key={k} className="border-t align-top">
            <td className="py-1.5 pr-3 font-mono text-xs">{k}</td>
            {before ? <td className="py-1.5 pr-3 break-all text-muted-foreground">{show(before[k])}</td> : null}
            <td className="py-1.5 break-all">{show(after?.[k])}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

export function AuditPage() {
  const { can } = useAuth()
  const canRead = can('audit.read')
  const [action, setAction] = useState(ALL)
  const [entity, setEntity] = useState(ALL)
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [page, setPage] = useState(1)
  const pageSize = 50
  const list = useList<AuditLog>(
    '/audit-logs',
    { action: action === ALL ? undefined : action, entity_type: entity === ALL ? undefined : entity, date_from: from || undefined, date_to: to || undefined, page, page_size: pageSize },
    canRead,
  )
  const [detail, setDetail] = useState<AuditLog | null>(null)

  if (!canRead) {
    return (
      <>
        <PageHeader title="Audit log" />
        <AccessDenied />
      </>
    )
  }

  const columns: Column<AuditLog>[] = [
    { key: 'time', header: 'Time (PKT)', cell: (r) => <span className="tabular whitespace-nowrap">{formatDateTime(r.occurred_at)}</span> },
    { key: 'actor', header: 'User', cell: (r) => r.actor?.full_name ?? <span className="text-muted-foreground">System / anonymous</span> },
    { key: 'action', header: 'Action', cell: (r) => <Badge variant={tone(r.action)}>{r.action.replaceAll('_', ' ').toLowerCase()}</Badge> },
    { key: 'entity', header: 'Record', cell: (r) => <span className="text-sm">{r.entity_type.replaceAll('_', ' ')}</span>, hideBelow: 'sm' },
    { key: 'summary', header: 'Details', cell: (r) => <span className="line-clamp-1 font-mono text-xs text-muted-foreground">{Object.keys(r.after ?? r.before ?? {}).join(', ')}</span>, hideBelow: 'lg' },
  ]

  return (
    <>
      <PageHeader title="Audit log" description="Read-only record of sign-ins and changes. Entries cannot be edited or deleted." />
      <Card className="gap-0 overflow-hidden py-0">
        <div className="flex flex-col gap-2 border-b p-3 sm:flex-row sm:flex-wrap sm:items-end">
          <FilterSelect label="Action" value={action} options={ACTIONS} onChange={(v) => { setAction(v); setPage(1) }} />
          <FilterSelect label="Record type" value={entity} options={ENTITIES} onChange={(v) => { setEntity(v); setPage(1) }} />
          <div className="flex items-center gap-2">
            <Label htmlFor="from" className="text-xs text-muted-foreground">From</Label>
            <Input id="from" type="date" value={from} onChange={(e) => { setFrom(e.target.value); setPage(1) }} className="w-40" />
            <Label htmlFor="to" className="text-xs text-muted-foreground">To</Label>
            <Input id="to" type="date" value={to} onChange={(e) => { setTo(e.target.value); setPage(1) }} className="w-40" />
          </div>
        </div>
        <DataTable
          columns={columns}
          rows={list.data?.items}
          rowKey={(r) => String(r.id)}
          isLoading={list.isPending}
          error={list.error}
          onRetry={() => void list.refetch()}
          onRowClick={setDetail}
          empty={{ title: 'No audit entries match these filters' }}
        />
        {list.data && list.data.total > 0 ? <Pagination page={page} pageSize={pageSize} total={list.data.total} onPage={setPage} /> : null}
      </Card>

      <Dialog open={detail !== null} onOpenChange={(o) => !o && setDetail(null)}>
        <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl">
          {detail ? (
            <>
              <DialogHeader>
                <DialogTitle>
                  {detail.action.replaceAll('_', ' ').toLowerCase()} · {detail.entity_type.replaceAll('_', ' ')}
                </DialogTitle>
                <DialogDescription>
                  {formatDateTime(detail.occurred_at)} (Asia/Karachi) by {detail.actor ? `${detail.actor.full_name} <${detail.actor.email}>` : 'system / anonymous'}
                </DialogDescription>
              </DialogHeader>
              <dl className="grid grid-cols-[8rem_1fr] gap-x-3 gap-y-1 text-sm">
                <dt className="text-muted-foreground">Record ID</dt>
                <dd className="font-mono text-xs break-all">{detail.entity_id ?? '—'}</dd>
                <dt className="text-muted-foreground">Request ID</dt>
                <dd className="font-mono text-xs break-all">{detail.request_id ?? '—'}</dd>
                <dt className="text-muted-foreground">IP address</dt>
                <dd className="font-mono text-xs">{detail.ip ?? '—'}</dd>
              </dl>
              <Changes before={detail.before} after={detail.after} />
            </>
          ) : null}
        </DialogContent>
      </Dialog>
    </>
  )
}
