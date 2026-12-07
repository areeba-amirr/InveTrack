import { zodResolver } from '@hookform/resolvers/zod'
import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { type DefaultValues, type FieldValues, type Resolver, useForm } from 'react-hook-form'
import { toast } from 'sonner'

import { FormDialog } from '@/components/forms/FormDialog'
import { type ResourceConfig, runAfterSave } from '@/components/resource/ResourcePage'
import { api } from '@/lib/api/client'
import { useWrite } from '@/lib/api/hooks'
import { applyServerErrors } from '@/lib/forms'

/**
 * Edit one record with the same form, validation and save rules as its ResourcePage list.
 * Mount it only while open so each opening starts from the record's current values.
 */
export function EditRecordDialog<T extends { id: string; version: number }, F extends FieldValues>({
  config,
  row,
  onClose,
}: {
  config: ResourceConfig<T & { is_active: boolean }, F>
  row: T & { is_active: boolean }
  onClose: () => void
}) {
  const [formError, setFormError] = useState<string | null>(null)
  const qc = useQueryClient()
  const form = useForm<F>({
    resolver: zodResolver(config.schema as never) as unknown as Resolver<F>,
    defaultValues: config.toForm(row) as DefaultValues<F>,
  })
  const save = useWrite<F, T>((values, key) => api.patch<T>(`${config.path}/${row.id}`, { ...config.toUpdate(values, row), version: row.version }, key), [config.path])

  const onSubmit = form.handleSubmit(async (values) => {
    setFormError(null)
    try {
      const saved = await save.mutateAsync(values)
      await runAfterSave(config, saved as T & { is_active: boolean }, values, () => qc.invalidateQueries({ queryKey: [config.path] }))
      toast.success(`Saved ${config.noun}`, { description: config.rowLabel(saved as T & { is_active: boolean }) })
      onClose()
    } catch (err) {
      setFormError(applyServerErrors(err, form.setError, config.fieldNames))
    }
  })

  return (
    <FormDialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={`Edit ${config.noun}`}
      description={config.rowLabel(row)}
      onSubmit={onSubmit}
      submitting={save.isPending || form.formState.isSubmitting}
      submitLabel="Save changes"
      formError={formError}
      wide={config.wideForm}
    >
      {config.renderFields(form, 'edit', row)}
    </FormDialog>
  )
}
