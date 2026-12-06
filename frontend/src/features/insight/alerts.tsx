import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, Check, CheckCheck, Loader2, Plus, RefreshCw, Settings2, Trash2, XCircle } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { toast } from 'sonner'

import { ConfirmDialog, type ConfirmRequest } from '@/components/ConfirmDialog'
import { type Column, DataTable, Pagination } from '@/components/data/DataTable'
import { ListToolbar, SearchInput } from '@/components/data/ListToolbar'
import { AccessDenied, ErrorState } from '@/components/data/states'
import { AlertStatusBadge, Refreshed, SeverityBadge } from '@/components/insight/common'
import { Banner, Meta, WarehouseFilter } from '@/components/inventory/stockops'
import { PageHeader } from '@/components/PageHeader'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Switch } from '@/components/ui/switch'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api/client'
import { useList, useOptions, useWrite } from '@/lib/api/hooks'
import type { AlertItem, AlertRuleItem, AlertType, EvaluationOut, Product, RuleField, Severity } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatDateTime } from '@/lib/format'
import { errorMessage } from '@/lib/forms'
import { ALERT_TYPE_LABEL, ANY, RULE_FIELD_LABEL, SEVERITIES, useStaleAlertEvaluation } from '@/lib/insight'
import { useDocActions } from '@/lib/stockops'

const INVALIDATE = ['/alerts', '/dashboard/summary', '/alert-rules']
const OPEN = 'OPEN'
const v = (x: string) => (x === ANY ? undefined : [x])

function useEvaluate() {
  return useWrite<boolean, EvaluationOut>((force, key) => api.post('/alerts/evaluate', { only_if_stale: !force }, key), INVALIDATE)
}

export function AlertsPage() {
  const { can } = useAuth()
  const navigate = useNavigate()
  const [q, setQ] = useState('')
  const [status, setStatus] = useState(OPEN)
  const [sev, setSev] = useState(ANY)
  const [type, setType] = useState(ANY)
  const [wh, setWh] = useState('__all__')
  const [page, setPage] = useState(1)
  useStaleAlertEvaluation(can('alerts.read'))
  const list = useList<AlertItem>('/alerts', {
    q, status: status === OPEN ? ['ACTIVE', 'ACKNOWLEDGED'] : v(status), severity: v(sev), alert_type: v(type),
    warehouse_id: wh === '__all__' ? undefined : wh, page, page_size: 25,
  }, can('alerts.read'))
  const evaluate = useEvaluate()
  if (!can('alerts.read')) return (<><PageHeader title="Alerts" /><AccessDenied /></>)
  const cols: Column<AlertItem>[] = [
    { key: 'sev', header: 'Severity', cell: (a) => <SeverityBadge severity={a.severity} /> },
    { key: 'title', header: 'Alert', cell: (a) => <div><div className="font-medium">{a.title}</div><div className="text-xs text-muted-foreground">{ALERT_TYPE_LABEL[a.alert_type]}{a.warehouse ? ` · ${a.warehouse.code}` : ''}</div></div> },
    { key: 'status', header: 'Status', cell: (a) => <AlertStatusBadge status={a.status} /> },
    { key: 'seen', header: 'Last seen', cell: (a) => <div className="tabular text-xs"><div>{formatDateTime(a.last_seen_at)}</div><div className="text-muted-foreground">since {formatDateTime(a.first_seen_at)}</div></div>, hideBelow: 'md' },
  ]
  return (
    <>
      <PageHeader title="Alerts" description="Raised automatically from the configured rules. Alerts never change stock; they point to where action is needed."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {can('alerts.manage') ? <Button variant="outline" disabled={evaluate.isPending} onClick={() => void evaluate.mutateAsync(true).then((r) => toast.success(`Evaluated: ${r.raised} new, ${r.resolved} auto-resolved`)).catch((e: unknown) => toast.error(errorMessage(e)))}><RefreshCw className={evaluate.isPending ? 'animate-spin' : ''} /> Re-evaluate now</Button> : null}
            <Button variant="outline" asChild><Link to="/alerts/rules"><Settings2 /> Rules</Link></Button>
          </div>
        } />
      <Card className="gap-0 overflow-hidden py-0">
        <ListToolbar>
          <SearchInput value={q} onChange={(x) => { setQ(x); setPage(1) }} placeholder="Search alerts" />
          <Select value={status} onValueChange={(x) => { setStatus(x); setPage(1) }}>
            <SelectTrigger className="w-full sm:w-40" aria-label="Status"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value={OPEN}>Open</SelectItem><SelectItem value="ACTIVE">Active</SelectItem><SelectItem value="ACKNOWLEDGED">Acknowledged</SelectItem><SelectItem value="RESOLVED">Resolved</SelectItem><SelectItem value="DISMISSED">Dismissed</SelectItem><SelectItem value={ANY}>All</SelectItem></SelectContent>
          </Select>
          <Select value={sev} onValueChange={(x) => { setSev(x); setPage(1) }}>
            <SelectTrigger className="w-full sm:w-36" aria-label="Severity"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value={ANY}>All severities</SelectItem>{SEVERITIES.map((s) => <SelectItem key={s} value={s}>{s.toLowerCase()}</SelectItem>)}</SelectContent>
          </Select>
          <Select value={type} onValueChange={(x) => { setType(x); setPage(1) }}>
            <SelectTrigger className="w-full sm:w-52" aria-label="Type"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value={ANY}>All types</SelectItem>{Object.entries(ALERT_TYPE_LABEL).map(([k, l]) => <SelectItem key={k} value={k}>{l}</SelectItem>)}</SelectContent>
          </Select>
          <WarehouseFilter value={wh} onChange={(x) => { setWh(x); setPage(1) }} />
        </ListToolbar>
        <DataTable columns={cols} rows={list.data?.items} rowKey={(a) => a.id} isLoading={list.isPending} error={list.error} onRetry={() => void list.refetch()}
          onRowClick={(a) => navigate(`/alerts/${a.id}`)} empty={{ title: 'No alerts match', description: 'Alerts appear when a rule condition is met.' }} />
        {list.data && list.data.total > 0 ? <Pagination page={page} pageSize={25} total={list.data.total} onPage={setPage} /> : null}
      </Card>
    </>
  )
}

export function AlertDetailPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const q = useQuery({ queryKey: ['/alerts', id], queryFn: ({ signal }) => api.get<AlertItem>(`/alerts/${id}`, undefined, signal) })
  const act = useDocActions<AlertItem>(`/alerts/${id}`, INVALIDATE)
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />
  if (!q.data) return <Skeleton className="h-96 w-full" />
  const a = q.data
  const can = (x: string) => a.actions.includes(x)
  return (
    <>
      <PageHeader title={a.title} description={`${ALERT_TYPE_LABEL[a.alert_type]}${a.warehouse ? ` · ${a.warehouse.code}` : ''}`}
        actions={
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => navigate(-1)}><ArrowLeft /> Back</Button>
            {a.entity_path ? <Button variant="outline" asChild><Link to={a.entity_path}>Open {a.entity_label ?? 'record'}</Link></Button> : null}
            {can('acknowledge') ? <Button variant="outline" onClick={() => act.ask('acknowledge', 'Acknowledge this alert?', 'Shows the team someone is handling it. It stays open until the condition clears or it is resolved.', 'Acknowledge', 'Alert acknowledged')}><Check /> Acknowledge</Button> : null}
            {can('resolve') ? <Button onClick={() => act.ask('resolve', 'Resolve this alert?', 'If the condition still holds, the next evaluation raises a new alert.', 'Resolve', 'Alert resolved')}><CheckCheck /> Resolve</Button> : null}
            {can('dismiss') ? <Button variant="outline" onClick={() => act.askReason('dismiss', 'Dismiss this alert?', 'Suppresses this condition until it clears. Critical alerts cannot be dismissed.', 'Dismiss', 'Alert dismissed', { destructive: true })}><XCircle /> Dismiss</Button> : null}
          </div>
        } />
      {a.status === 'DISMISSED' ? <Banner tone="info">Dismissed by {a.dismissed_by?.full_name}: {a.dismiss_reason}{a.condition_cleared_at ? ` · condition cleared ${formatDateTime(a.condition_cleared_at)}` : ' · suppressed while the condition persists'}</Banner> : null}
      <div className="grid gap-4 xl:grid-cols-[1fr_22rem]">
        <Card>
          <CardContent>
            <dl className="grid grid-cols-2 gap-4 md:grid-cols-4">
              <Meta label="Severity"><SeverityBadge severity={a.severity} /></Meta>
              <Meta label="Status"><AlertStatusBadge status={a.status} /></Meta>
              <Meta label="First seen">{formatDateTime(a.first_seen_at)}</Meta>
              <Meta label="Last seen">{formatDateTime(a.last_seen_at)} · {a.occurrences}×</Meta>
              <Meta label="Description" className="col-span-2 md:col-span-4"><span className="font-normal">{a.description}</span></Meta>
              {a.product ? <Meta label="Product">{a.product.name}</Meta> : null}
              {a.resolved_at ? <Meta label="Resolved">{formatDateTime(a.resolved_at)} · {a.resolution === 'AUTO' ? 'automatically' : a.resolved_by?.full_name}</Meta> : null}
              {a.acknowledged_at ? <Meta label="Acknowledged">{formatDateTime(a.acknowledged_at)} · {a.acknowledged_by?.full_name}</Meta> : null}
            </dl>
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle className="text-base">History</CardTitle></CardHeader>
          <CardContent>
            <ol className="flex flex-col gap-3">
              {a.history.map((h) => (
                <li key={h.id} className="flex gap-3 text-sm">
                  <span className="mt-1.5 size-2 shrink-0 rounded-full bg-primary" aria-hidden />
                  <div><div className="font-medium">{h.event.replaceAll('_', ' ').toLowerCase()}{h.actor ? <span className="font-normal text-muted-foreground"> · {h.actor.full_name}</span> : <span className="font-normal text-muted-foreground"> · system</span>}</div><div className="tabular text-xs text-muted-foreground">{formatDateTime(h.at)}</div>{h.note ? <div className="text-xs">{h.note}</div> : null}</div>
                </li>
              ))}
            </ol>
          </CardContent>
        </Card>
      </div>
      {act.dialogs}
    </>
  )
}

// ------------------------------------------------------------------ rules

const FIELDS: RuleField[] = ['threshold_kg', 'threshold_crates', 'threshold_pct', 'threshold_days', 'threshold_hours']

function RuleDialog({ rule, create, onClose }: { rule: AlertRuleItem | null; create: boolean; onClose: () => void }) {
  const products = useOptions<Product>('/products')
  const [type, setType] = useState<AlertType>(rule?.rule_type ?? 'LOW_STOCK')
  const [product, setProduct] = useState(ANY)
  const [wh, setWh] = useState('__all__')
  const [vals, setVals] = useState<Record<RuleField, string>>(() => Object.fromEntries(FIELDS.map((k) => [k, rule?.[k] === null || rule?.[k] === undefined ? '' : String(rule[k])])) as Record<RuleField, string>)
  const [severity, setSeverity] = useState<Severity>(rule?.severity ?? 'HIGH')
  const [enabled, setEnabled] = useState(rule?.is_enabled ?? true)
  const [err, setErr] = useState<string | null>(null)
  const rules = useQuery({ queryKey: ['/alert-rules'], queryFn: ({ signal }) => api.get<AlertRuleItem[]>('/alert-rules', undefined, signal) })
  const fields = create ? (rules.data?.find((r) => r.rule_type === type)?.fields ?? []) : (rule?.fields ?? [])
  const save = useWrite<void, AlertRuleItem>((_, key) => {
    const body: Record<string, unknown> = { severity, is_enabled: enabled }
    for (const k of fields) body[k] = vals[k].trim() === '' ? null : vals[k].trim()
    if (create) return api.post('/alert-rules', { ...body, rule_type: type, product_id: product === ANY ? null : product, warehouse_id: wh === '__all__' ? null : wh }, key)
    return api.put(`/alert-rules/${rule!.id}`, { ...body, version: rule!.version }, key)
  }, INVALIDATE)
  const submit = async () => {
    setErr(null)
    for (const k of fields) if (vals[k].trim() && !/^\d+(\.\d{1,3})?$/.test(vals[k].trim())) return setErr(`${RULE_FIELD_LABEL[k]} must be a number ≥ 0.`)
    try {
      await save.mutateAsync()
      toast.success('Rule saved')
      onClose()
    } catch (e) {
      setErr(errorMessage(e))
    }
  }
  return (
    <Dialog open onOpenChange={(o) => !o && !save.isPending && onClose()}>
      <DialogContent>
        <DialogHeader><DialogTitle>{create ? 'New rule override' : `Edit: ${ALERT_TYPE_LABEL[rule!.rule_type]}`}</DialogTitle><DialogDescription>{create ? 'Overrides the global rule for one product and/or warehouse. The most specific enabled rule applies.' : rule?.description}</DialogDescription></DialogHeader>
        <div className="flex flex-col gap-3">
          {create ? (
            <>
              <Select value={type} onValueChange={(x) => setType(x as AlertType)}>
                <SelectTrigger aria-label="Rule type"><SelectValue /></SelectTrigger>
                <SelectContent>{Object.entries(ALERT_TYPE_LABEL).map(([k, l]) => <SelectItem key={k} value={k}>{l}</SelectItem>)}</SelectContent>
              </Select>
              <div className="grid grid-cols-2 gap-2">
                <Select value={product} onValueChange={setProduct}>
                  <SelectTrigger aria-label="Product"><SelectValue /></SelectTrigger>
                  <SelectContent><SelectItem value={ANY}>All products</SelectItem>{(products.data ?? []).map((p) => <SelectItem key={p.id} value={p.id}>{p.name}</SelectItem>)}</SelectContent>
                </Select>
                <WarehouseFilter value={wh} onChange={setWh} />
              </div>
            </>
          ) : null}
          <div className="grid grid-cols-2 gap-2">
            {fields.map((k) => <div key={k} className="flex flex-col gap-1"><Label htmlFor={k}>{RULE_FIELD_LABEL[k]}</Label><Input id={k} inputMode="decimal" className="tabular" value={vals[k]} onChange={(e) => setVals((x) => ({ ...x, [k]: e.target.value }))} /></div>)}
            {fields.length === 0 ? <p className="col-span-2 text-xs text-muted-foreground">This rule has no threshold.</p> : null}
          </div>
          <div className="flex items-center justify-between gap-2">
            <Select value={severity} onValueChange={(x) => setSeverity(x as Severity)}>
              <SelectTrigger className="w-40" aria-label="Severity"><SelectValue /></SelectTrigger>
              <SelectContent>{SEVERITIES.map((s) => <SelectItem key={s} value={s}>{s.toLowerCase()}</SelectItem>)}</SelectContent>
            </Select>
            <label className="flex items-center gap-2 text-sm"><Switch checked={enabled} onCheckedChange={setEnabled} /> Enabled</label>
          </div>
          {err ? <p className="text-sm text-destructive" role="alert">{err}</p> : null}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={save.isPending}>Cancel</Button>
          <Button onClick={() => void submit()} disabled={save.isPending}>{save.isPending ? <Loader2 className="animate-spin" /> : null} Save</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export function AlertRulesPage() {
  const { can } = useAuth()
  const q = useQuery({ queryKey: ['/alert-rules'], queryFn: ({ signal }) => api.get<AlertRuleItem[]>('/alert-rules', undefined, signal), enabled: can('alerts.read') })
  const [editing, setEditing] = useState<AlertRuleItem | null>(null)
  const [creating, setCreating] = useState(false)
  const del = useWrite<string, void>((id, key) => api.delete(`/alert-rules/${id}`, key), INVALIDATE)
  const [confirm, setConfirm] = useState<ConfirmRequest | null>(null)
  if (!can('alerts.read')) return (<><PageHeader title="Alert rules" /><AccessDenied /></>)
  const mayEdit = can('alerts.configure')
  const thresholds = (r: AlertRuleItem) => r.fields.map((k) => `${RULE_FIELD_LABEL[k]}: ${r[k] ?? '—'}`).join(' · ') || 'No threshold'
  return (
    <>
      <PageHeader title="Alert rules" description="Thresholds are stored in the database and applied on every evaluation. Product / warehouse overrides take precedence over global rules."
        actions={<div className="flex gap-2"><Button variant="outline" asChild><Link to="/alerts"><ArrowLeft /> Alerts</Link></Button>{mayEdit ? <Button onClick={() => setCreating(true)}><Plus /> Override</Button> : null}</div>} />
      {!mayEdit ? <Banner tone="info">Read-only: configuring rules needs the alerts.configure permission.</Banner> : null}
      {q.error ? <ErrorState error={q.error} /> : !q.data ? <Skeleton className="h-96 w-full" /> : (
        <Card className="gap-0 overflow-hidden py-0">
          <Table>
            <TableHeader><TableRow className="hover:bg-transparent"><TableHead>Rule</TableHead><TableHead>Scope</TableHead><TableHead>Thresholds</TableHead><TableHead>Severity</TableHead><TableHead>Enabled</TableHead><TableHead className="hidden lg:table-cell">Updated</TableHead><TableHead /></TableRow></TableHeader>
            <TableBody>
              {q.data.map((r) => (
                <TableRow key={r.id} className="align-top">
                  <TableCell><div className="font-medium">{ALERT_TYPE_LABEL[r.rule_type]}</div><div className="max-w-xs text-xs text-muted-foreground">{r.description}</div></TableCell>
                  <TableCell className="text-xs">{r.product || r.warehouse ? [r.product?.name, r.warehouse?.code].filter(Boolean).join(' · ') : 'Global'}</TableCell>
                  <TableCell className="tabular text-xs">{thresholds(r)}</TableCell>
                  <TableCell><SeverityBadge severity={r.severity} /></TableCell>
                  <TableCell className="text-xs">{r.is_enabled ? 'Yes' : 'No'}</TableCell>
                  <TableCell className="hidden text-xs lg:table-cell">{formatDateTime(r.updated_at)}{r.updated_by ? ` · ${r.updated_by.full_name}` : ''}</TableCell>
                  <TableCell>
                    {mayEdit ? (
                      <div className="flex justify-end gap-1">
                        <Button size="sm" variant="outline" onClick={() => setEditing(r)}>Edit</Button>
                        {r.product || r.warehouse ? <Button size="icon" variant="ghost" aria-label="Delete override" onClick={() => setConfirm({ title: 'Delete this override?', description: 'The broader rule applies again from the next evaluation.', confirmLabel: 'Delete', destructive: true, onConfirm: async () => { try { await del.mutateAsync(r.id); toast.success('Override deleted') } catch (e) { toast.error(errorMessage(e)); throw e } } })}><Trash2 /></Button> : null}
                      </div>
                    ) : null}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Card>
      )}
      <Refreshed at={q.dataUpdatedAt ? new Date(q.dataUpdatedAt).toISOString() : null} />
      {editing ? <RuleDialog key={editing.id} rule={editing} create={false} onClose={() => setEditing(null)} /> : null}
      {creating ? <RuleDialog rule={null} create onClose={() => setCreating(false)} /> : null}
      <ConfirmDialog request={confirm} onClose={() => setConfirm(null)} />
    </>
  )
}
