import { Link } from 'react-router'

import { PageHeader } from '@/components/PageHeader'

export function NotFoundPage() {
  return (
    <>
      <PageHeader title="Page not found" description="The page you requested does not exist." />
      <Link to="/" className="text-sm font-medium text-primary underline-offset-4 hover:underline">
        Back to dashboard
      </Link>
    </>
  )
}
