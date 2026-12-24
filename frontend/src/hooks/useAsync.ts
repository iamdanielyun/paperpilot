import { useCallback, useEffect, useRef, useState } from 'react'

export interface AsyncState<T> {
  data: T | undefined
  error: Error | undefined
  loading: boolean
  reload: () => void
}

/**
 * Runs an async function on mount and whenever `deps` change.
 *
 * Deliberately small — this app has a handful of screens and no mutations
 * worth a cache library. A stale response from a superseded request is
 * dropped rather than written over fresher data.
 */
export function useAsync<T>(factory: () => Promise<T>, deps: unknown[] = []): AsyncState<T> {
  const [data, setData] = useState<T>()
  const [error, setError] = useState<Error>()
  const [loading, setLoading] = useState(true)
  const [nonce, setNonce] = useState(0)
  const generation = useRef(0)

  // eslint-disable-next-line react-hooks/exhaustive-deps
  const run = useCallback(factory, deps)

  useEffect(() => {
    const current = ++generation.current
    setLoading(true)
    run()
      .then((value) => {
        if (generation.current !== current) return
        setData(value)
        setError(undefined)
      })
      .catch((reason: unknown) => {
        if (generation.current !== current) return
        setError(reason instanceof Error ? reason : new Error(String(reason)))
      })
      .finally(() => {
        if (generation.current === current) setLoading(false)
      })
  }, [run, nonce])

  const reload = useCallback(() => setNonce((value) => value + 1), [])
  return { data, error, loading, reload }
}
