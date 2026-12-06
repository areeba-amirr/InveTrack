import { Search, X } from 'lucide-react'
import { type ReactNode, useEffect, useState } from 'react'

import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import type { StatusFilter } from '@/lib/list'

/** Debounced search box: fires onChange 300 ms after typing stops. */
export function SearchInput({ value, onChange, placeholder }: { value: string; onChange: (v: string) => void; placeholder: string }) {
  // Local text is the source of truth while typing; the parent receives debounced values.
  const [text, setText] = useState(value)
  useEffect(() => {
    if (text === value) return
    const t = window.setTimeout(() => onChange(text), 300)
    return () => window.clearTimeout(t)
  }, [text, value, onChange])
  return (
    <div className="relative w-full sm:w-72">
      <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
      <Input value={text} onChange={(e) => setText(e.target.value)} placeholder={placeholder} className="pr-8 pl-8" aria-label={placeholder} />
      {text ? (
        <button
          type="button"
          onClick={() => {
            setText('')
            onChange('')
          }}
          className="absolute top-1/2 right-2 -translate-y-1/2 rounded p-0.5 text-muted-foreground hover:text-foreground"
          aria-label="Clear search"
        >
          <X className="size-3.5" />
        </button>
      ) : null}
    </div>
  )
}

export function StatusSelect({ value, onChange }: { value: StatusFilter; onChange: (v: StatusFilter) => void }) {
  return (
    <Select value={value} onValueChange={(v) => onChange(v as StatusFilter)}>
      <SelectTrigger className="w-full sm:w-36" aria-label="Status filter">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value="active">Active</SelectItem>
        <SelectItem value="inactive">Inactive</SelectItem>
        <SelectItem value="all">All statuses</SelectItem>
      </SelectContent>
    </Select>
  )
}

export function ListToolbar({ children, end }: { children: ReactNode; end?: ReactNode }) {
  return (
    <div className="flex flex-col gap-2 border-b p-3 sm:flex-row sm:items-center">
      <div className="flex flex-1 flex-col gap-2 sm:flex-row sm:items-center">{children}</div>
      {end ? <div className="flex items-center gap-2">{end}</div> : null}
    </div>
  )
}
