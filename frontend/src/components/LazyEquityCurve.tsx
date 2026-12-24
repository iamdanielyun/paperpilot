import { lazy, Suspense } from 'react'
import type { Snapshot } from '../api/types'
import { Spinner } from './ui'

// lightweight-charts is ~160 kB of the bundle and only this one panel needs
// it, so it loads after the first paint rather than blocking it.
const EquityCurve = lazy(() => import('./EquityCurve'))

export function LazyEquityCurve({ snapshots }: { snapshots: Snapshot[] }) {
  return (
    <Suspense fallback={<Spinner label="Loading the chart" />}>
      <EquityCurve snapshots={snapshots} />
    </Suspense>
  )
}
