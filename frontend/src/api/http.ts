import type {
  Account,
  AgentRun,
  AgentRunDetail,
  ApiClient,
  EvalSummary,
  NewOrder,
  Order,
  OrderResult,
  Question,
  QuotesResponse,
  RiskProfile,
  Snapshot,
  UniverseTicker,
} from './types'

const BASE = (import.meta.env.VITE_API_URL ?? '').replace(/\/$/, '')

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly body: unknown,
    message: string,
  ) {
    super(message)
    this.name = 'ApiError'
  }
}

function csrfToken(): string {
  const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/)
  return match ? decodeURIComponent(match[1]) : ''
}

/** Pulls a human-readable message out of a DRF error body. */
function describe(body: unknown): string | undefined {
  if (!body || typeof body !== 'object') return undefined
  const record = body as Record<string, unknown>
  for (const key of ['detail', 'message', 'error']) {
    if (typeof record[key] === 'string') return record[key]
  }
  // DRF field errors: {"qty": ["A valid integer is required."]}
  const parts: string[] = []
  for (const [field, value] of Object.entries(record)) {
    if (Array.isArray(value) && value.every((item) => typeof item === 'string')) {
      parts.push(`${field}: ${value.join(' ')}`)
    }
  }
  return parts.length ? parts.join('\n') : undefined
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method ?? 'GET').toUpperCase()
  const headers = new Headers(init.headers)
  if (init.body) headers.set('Content-Type', 'application/json')
  // Django rejects unsafe cross-origin requests without the CSRF token, and
  // the SPA is on a different origin from the API in production.
  if (method !== 'GET' && method !== 'HEAD') headers.set('X-CSRFToken', csrfToken())

  const response = await fetch(`${BASE}/api/v1${path}`, {
    ...init,
    headers,
    credentials: 'include',
  })

  if (response.status === 204) return undefined as T
  const text = await response.text()
  const body: unknown = text ? JSON.parse(text) : null
  if (!response.ok) {
    throw new ApiError(
      response.status,
      body,
      describe(body) ?? `${method} ${path} failed with ${response.status}`,
    )
  }
  return body as T
}

/** Talks to the Django API. Used whenever VITE_API_URL is configured. */
export class HttpClient implements ApiClient {
  readonly mode = 'live' as const

  questionnaire(): Promise<Question[]> {
    return request<{ questions: Question[] }>('/questionnaire').then((r) => r.questions)
  }

  createProfile(answers: Record<string, unknown>): Promise<RiskProfile> {
    return request<RiskProfile>('/profiles', {
      method: 'POST',
      body: JSON.stringify({ answers }),
    })
  }

  editProfile(id: number, changes: Partial<RiskProfile>): Promise<RiskProfile> {
    return request<RiskProfile>(`/profiles/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(changes),
    })
  }

  accounts(): Promise<Account[]> {
    return request<Account[] | { results: Account[] }>('/accounts').then((body) =>
      Array.isArray(body) ? body : body.results,
    )
  }

  account(id: number): Promise<Account> {
    return request<Account>(`/accounts/${id}`)
  }

  snapshots(accountId: number): Promise<Snapshot[]> {
    return request<Snapshot[]>(`/accounts/${accountId}/snapshots`)
  }

  orders(accountId: number): Promise<Order[]> {
    return request<Order[]>(`/accounts/${accountId}/orders`)
  }

  placeOrder(accountId: number, order: NewOrder): Promise<OrderResult> {
    return request<OrderResult>(`/accounts/${accountId}/orders`, {
      method: 'POST',
      body: JSON.stringify(order),
    })
  }

  cancelOrder(orderId: number): Promise<Order> {
    return request<Order>(`/orders/${orderId}`, { method: 'DELETE' })
  }

  runs(accountId?: number): Promise<AgentRun[]> {
    const query = accountId ? `?account=${accountId}` : ''
    return request<AgentRun[] | { results: AgentRun[] }>(`/runs${query}`).then((body) =>
      Array.isArray(body) ? body : body.results,
    )
  }

  run(id: number): Promise<AgentRunDetail> {
    return request<AgentRunDetail>(`/runs/${id}`)
  }

  triggerRun(accountId: number): Promise<{ queued: boolean; scheduled_for: string }> {
    return request<{ queued: boolean; scheduled_for: string }>(`/runs/trigger/${accountId}`, {
      method: 'POST',
      body: JSON.stringify({}),
    })
  }

  halt(accountId: number, reason: string): Promise<Account> {
    return request<Account>(`/accounts/${accountId}/halt`, {
      method: 'POST',
      body: JSON.stringify({ reason }),
    })
  }

  resume(accountId: number): Promise<Account> {
    return request<Account>(`/accounts/${accountId}/resume`, {
      method: 'POST',
      body: JSON.stringify({}),
    })
  }

  quotes(symbols?: string[]): Promise<QuotesResponse> {
    const query = symbols?.length ? `?symbols=${symbols.join(',')}` : ''
    return request<QuotesResponse>(`/market/quotes${query}`)
  }

  universe(): Promise<UniverseTicker[]> {
    return request<{ tickers: UniverseTicker[] }>('/market/universe').then((r) => r.tickers)
  }

  async evalSummary(): Promise<EvalSummary | null> {
    const body = await request<{ results?: Array<{ summary: EvalSummary }> } | Array<{ summary: EvalSummary }>>(
      '/evals/runs',
    )
    const rows = Array.isArray(body) ? body : (body.results ?? [])
    return rows.length ? rows[0].summary : null
  }
}
