import { HttpClient } from './http'
import { StaticClient } from './static'
import type { ApiClient } from './types'

/**
 * Picks the data source once, at startup.
 *
 * - `?demo=1` in the URL, or no `VITE_API_URL` at build time → static demo.
 * - otherwise → the live API.
 *
 * The GitHub Pages build ships both: it points at the API, and falls back to
 * the frozen export when the API cannot be reached, so the public link is
 * never a blank page.
 */
function chooseClient(): ApiClient {
  const params = new URLSearchParams(window.location.search)
  const forced = params.get('demo')
  if (forced === '1') return new StaticClient()
  if (forced === '0') return new HttpClient()
  if (!import.meta.env.VITE_API_URL) return new StaticClient()
  return new HttpClient()
}

export const api: ApiClient = chooseClient()
export const demoFallback: ApiClient = new StaticClient()
export { ApiError } from './http'
export { ReadOnlyError } from './static'
export type * from './types'
