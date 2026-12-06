export type StatusFilter = 'active' | 'inactive' | 'all'

/** Map the status filter to the API's `is_active` query parameter. */
export function statusParam(s: StatusFilter): boolean | undefined {
  return s === 'all' ? undefined : s === 'active'
}
