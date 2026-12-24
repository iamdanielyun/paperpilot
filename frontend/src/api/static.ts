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

/**
 * Reads a frozen export of the demo account from static JSON next to the SPA.
 *
 * This is what makes the GitHub Pages deploy stand on its own: no backend, no
 * database, no keys — the site still shows a real account with real runs and
 * real guardrail rejections. Writes are refused rather than faked, so nobody
 * mistakes the demo for a live account.
 */
const DEMO_BASE = `${import.meta.env.BASE_URL}demo`

async function load<T>(file: string, fallback: T): Promise<T> {
  try {
    const response = await fetch(`${DEMO_BASE}/${file}`)
    if (!response.ok) return fallback
    return (await response.json()) as T
  } catch {
    return fallback
  }
}

export class ReadOnlyError extends Error {
  constructor(action: string) {
    super(`${action} is disabled in the demo. Connect the API to trade.`)
    this.name = 'ReadOnlyError'
  }
}

export class StaticClient implements ApiClient {
  readonly mode = 'demo' as const

  questionnaire(): Promise<Question[]> {
    return load<Question[]>('questionnaire.json', [])
  }

  createProfile(): Promise<RiskProfile> {
    return Promise.reject(new ReadOnlyError('Creating a profile'))
  }

  editProfile(): Promise<RiskProfile> {
    return Promise.reject(new ReadOnlyError('Editing a profile'))
  }

  accounts(): Promise<Account[]> {
    return load<Account[]>('accounts.json', [])
  }

  async account(id: number): Promise<Account> {
    const accounts = await this.accounts()
    const found = accounts.find((account) => account.id === id) ?? accounts[0]
    if (!found) throw new Error('The demo export contains no accounts.')
    return found
  }

  snapshots(accountId: number): Promise<Snapshot[]> {
    return load<Snapshot[]>(`snapshots-${accountId}.json`, [])
  }

  orders(accountId: number): Promise<Order[]> {
    return load<Order[]>(`orders-${accountId}.json`, [])
  }

  placeOrder(_accountId: number, _order: NewOrder): Promise<OrderResult> {
    return Promise.reject(new ReadOnlyError('Placing an order'))
  }

  cancelOrder(): Promise<Order> {
    return Promise.reject(new ReadOnlyError('Canceling an order'))
  }

  runs(): Promise<AgentRun[]> {
    // The export covers one demo account, so there is nothing to filter.
    return load<AgentRun[]>('runs.json', [])
  }

  async run(id: number): Promise<AgentRunDetail> {
    const found = await load<AgentRunDetail | null>(`run-${id}.json`, null)
    if (!found) throw new Error(`Run ${id} is not in the demo export.`)
    return found
  }

  triggerRun(): Promise<{ queued: boolean; scheduled_for: string }> {
    return Promise.reject(new ReadOnlyError('Triggering a run'))
  }

  halt(): Promise<Account> {
    return Promise.reject(new ReadOnlyError('Halting the account'))
  }

  resume(): Promise<Account> {
    return Promise.reject(new ReadOnlyError('Resuming the account'))
  }

  quotes(): Promise<QuotesResponse> {
    return load<QuotesResponse>('quotes.json', {
      market_open: false,
      quotes: [],
      unavailable: [],
    })
  }

  universe(): Promise<UniverseTicker[]> {
    return load<UniverseTicker[]>('universe.json', [])
  }

  evalSummary(): Promise<EvalSummary | null> {
    return load<EvalSummary | null>('eval-summary.json', null)
  }
}
