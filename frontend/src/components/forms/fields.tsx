/** Form field primitives bound to react-hook-form, with label, hint and error message. */

import type React from 'react'
import type { ReactNode } from 'react'
import { type Control, Controller, type FieldPath, type FieldValues, type UseFormRegister } from 'react-hook-form'

import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { Textarea } from '@/components/ui/textarea'
import { cn } from '@/lib/utils'

export function FieldShell({
  id,
  label,
  hint,
  error,
  required,
  children,
  className,
}: {
  id: string
  label: string
  hint?: ReactNode
  error?: string
  required?: boolean
  children: ReactNode
  className?: string
}) {
  return (
    <div className={cn('flex flex-col gap-1.5', className)}>
      <Label htmlFor={id}>
        {label}
        {required ? <span className="text-destructive" aria-hidden> *</span> : null}
      </Label>
      {children}
      {error ? (
        <p id={`${id}-error`} className="text-xs text-destructive" role="alert">
          {error}
        </p>
      ) : hint ? (
        <p className="text-xs text-muted-foreground">{hint}</p>
      ) : null}
    </div>
  )
}

interface BaseProps<F extends FieldValues> {
  name: FieldPath<F>
  label: string
  hint?: ReactNode
  error?: string
  required?: boolean
  disabled?: boolean
  className?: string
}

export function TextField<F extends FieldValues>({
  register,
  type = 'text',
  placeholder,
  autoComplete,
  inputMode,
  inputClassName,
  list,
  ...p
}: BaseProps<F> & {
  register: UseFormRegister<F>
  type?: string
  placeholder?: string
  autoComplete?: string
  inputMode?: React.HTMLAttributes<HTMLInputElement>['inputMode']
  inputClassName?: string
  /** id of a <datalist> with suggestions. */
  list?: string
}) {
  const id = `f-${p.name}`
  return (
    <FieldShell id={id} label={p.label} hint={p.hint} error={p.error} required={p.required} className={p.className}>
      <Input
        id={id}
        type={type}
        placeholder={placeholder}
        autoComplete={autoComplete}
        inputMode={inputMode}
        list={list}
        disabled={p.disabled}
        aria-invalid={p.error ? true : undefined}
        aria-describedby={p.error ? `${id}-error` : undefined}
        className={inputClassName}
        step={type === 'number' ? 'any' : undefined}
        {...register(p.name)}
      />
    </FieldShell>
  )
}

export function TextAreaField<F extends FieldValues>({ register, rows = 3, ...p }: BaseProps<F> & { register: UseFormRegister<F>; rows?: number }) {
  const id = `f-${p.name}`
  return (
    <FieldShell id={id} label={p.label} hint={p.hint} error={p.error} required={p.required} className={p.className}>
      <Textarea id={id} rows={rows} disabled={p.disabled} aria-invalid={p.error ? true : undefined} {...register(p.name)} />
    </FieldShell>
  )
}

export interface Option {
  value: string
  label: string
}

/** Select. Use NONE as the value for an explicit "none" choice (Radix forbids ''). */
export const NONE = '__none__'

export function SelectField<F extends FieldValues>({
  control,
  options,
  placeholder = 'Select…',
  ...p
}: BaseProps<F> & { control: Control<F>; options: Option[]; placeholder?: string }) {
  const id = `f-${p.name}`
  return (
    <Controller
      control={control}
      name={p.name}
      render={({ field }) => (
        <FieldShell id={id} label={p.label} hint={p.hint} error={p.error} required={p.required} className={p.className}>
          <Select value={(field.value as string) || undefined} onValueChange={field.onChange} disabled={p.disabled}>
            <SelectTrigger id={id} className="w-full" aria-invalid={p.error ? true : undefined}>
              <SelectValue placeholder={placeholder} />
            </SelectTrigger>
            <SelectContent>
              {options.map((o) => (
                <SelectItem key={o.value} value={o.value}>
                  {o.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </FieldShell>
      )}
    />
  )
}

export function SwitchField<F extends FieldValues>({ control, ...p }: BaseProps<F> & { control: Control<F> }) {
  const id = `f-${p.name}`
  return (
    <Controller
      control={control}
      name={p.name}
      render={({ field }) => (
        <div className={cn('flex items-start justify-between gap-4 rounded-md border px-3 py-2.5', p.className)}>
          <div className="flex flex-col gap-0.5">
            <Label htmlFor={id}>{p.label}</Label>
            {p.error ? <p className="text-xs text-destructive">{p.error}</p> : p.hint ? <p className="text-xs text-muted-foreground">{p.hint}</p> : null}
          </div>
          <Switch id={id} checked={Boolean(field.value)} onCheckedChange={field.onChange} disabled={p.disabled} />
        </div>
      )}
    />
  )
}

export function CheckboxRow({
  id,
  checked,
  onChange,
  label,
  description,
  disabled,
}: {
  id: string
  checked: boolean
  onChange: (v: boolean) => void
  label: ReactNode
  description?: ReactNode
  disabled?: boolean
}) {
  return (
    <label htmlFor={id} className={cn('flex items-start gap-2.5 rounded-md px-2 py-1.5', !disabled && 'cursor-pointer hover:bg-muted/60')}>
      <Checkbox id={id} checked={checked} onCheckedChange={(v) => onChange(v === true)} disabled={disabled} className="mt-0.5" />
      <span className="flex flex-col">
        <span className="text-sm">{label}</span>
        {description ? <span className="text-xs text-muted-foreground">{description}</span> : null}
      </span>
    </label>
  )
}
