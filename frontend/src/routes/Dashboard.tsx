import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, ReadOnlyError } from '../api'
import type { Account, NewOrder, Order } from '../api/types'
import { LazyEquityCurve } from '../components/LazyEquityCurve'
import { Badge, Card, Empty, ErrorNote, Spinner, Stat } from '../components/ui'
import { useAsync } from '../hooks/useAsync'
import { useLiveQuotes } from '../hooks/useLiveQuotes'
import { dateTime, money, percent, signClass, signed } from '../lib/format'

export function Dashboard() {
  const accounts = useAsync(() => api.accounts(), [])
  const [selected, setSelected] = useState<number | null>(null)
  const account = useMemo<Account | undefined>(() => {
    if (!accounts.data?.length) return undefined
    return accounts.data.find((row) => row.id === selected) ?? accounts.data[0]
  }, [accounts.data, selected])

  if (accounts.loading) return <Spinner label="Loading accounts" />
  if (accounts.error) return <ErrorNote error={accounts.error} onRetry={accounts.reload} />
  if (!account) {
    return (
      <Card title="No accounts yet">
        <p className="text-sm text-slate-400">
          Answer the questionnaire to generate a risk profile, then open a paper account.
        </p>
        <Link to="/profile" className="btn-primary mt-4">
          Start the questionnaire
        </Link>
      </Card>
    )
  }

  return (
    <div className="space-y-6">
      {accounts.data && accounts.data.length > 1 && (
        <div className="flex flex-wrap gap-2">
          {accounts.data.map((row) => (
            <button
              key={row.id}
              type="button"
              onClick={() => setSelected(row.id)}
              className={`btn-ghost ${row.id === account.id ? 'border-sky-500 text-sky-300' : ''}`}
            >
              {row.name}
              <span className="text-xs text-slate-500">{row.model}</span>
            </button>
          ))}
        </div>
      )}
      <AccountView account={account} onChanged={accounts.reload} />
    </div>
  )
}

function AccountView({ account, onChanged }: { account: Account; onChanged: () => void }) {
  const symbols = useMemo(() => account.positions.map((p) => p.symbol), [account.positions])
  const { quotes, connected } = useLiveQuotes(account.id, symbols)
  const snapshots = useAsync(() => api.snapshots(account.id), [account.id])
  const orders = useAsync(() => api.orders(account.id), [account.id])

  // Recompute from live quotes so the header never disagrees with the
  // positions table below it, which also marks to the latest tick.
  const marks = useMemo(() => {
    let value = 0
    let unrealised = 0
    for (const position of account.positions) {
      const last = Number(quotes[position.symbol]?.last ?? position.last)
      value += last * position.qty
      unrealised += (last - Number(position.avg_cost)) * position.qty
    }
    const equity = Number(account.cash) + value
    const start = Number(account.starting_cash)
    return {
      equity,
      unrealised,
      totalReturn: start ? ((equity - start) / start) * 100 : 0,
      drawdown: Math.max(0, ((Number(account.peak_equity) - equity) / Number(account.peak_equity)) * 100),
    }
  }, [account, quotes])
  const liveEquity = marks.equity

  return (
    <div className="space-y-6">
      <Card>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-lg font-semibold">{account.name}</h1>
              <Badge tone="info">{account.model}</Badge>
              <Badge tone={account.status === 'active' ? 'good' : 'bad'}>{account.status}</Badge>
              {!account.agent_enabled && <Badge tone="warn">agent paused</Badge>}
              <Badge tone={connected ? 'good' : 'neutral'}>{connected ? 'live' : 'polling'}</Badge>
            </div>
            {account.halt_reason && (
              <p className="mt-2 text-sm text-amber-300">{account.halt_reason}</p>
            )}
          </div>
          <RunControls account={account} onChanged={onChanged} />
        </div>

        <div className="mt-6 grid grid-cols-2 gap-6 md:grid-cols-5">
          <Stat label="Equity" value={money(marks.equity)} />
          <Stat
            label="Total return"
            value={percent(marks.totalReturn)}
            tone={marks.totalReturn}
            sub={`from ${money(account.starting_cash)}`}
          />
          <Stat
            label="Cash"
            value={money(account.cash)}
            sub={`${percent((Number(account.cash) / marks.equity) * 100)} of equity`}
          />
          <Stat label="Unrealised P&L" value={signed(marks.unrealised)} tone={marks.unrealised} />
          <Stat
            label="Drawdown"
            value={percent(marks.drawdown)}
            sub={`peak ${money(account.peak_equity)}`}
          />
        </div>
      </Card>

      <div className="grid gap-6 lg:grid-cols-3">
        <Card title="Equity vs SPY" className="lg:col-span-2">
          {snapshots.loading ? <Spinner /> : <LazyEquityCurve snapshots={snapshots.data ?? []} />}
        </Card>
        <Card title="Risk limits in force">
          <LimitsList account={account} />
        </Card>
      </div>

      <Card title="Positions">
        <PositionsTable account={account} quotes={quotes} liveEquity={liveEquity} />
      </Card>

      <div className="grid items-start gap-6 lg:grid-cols-2">
        <Card title="Place an order">
          <OrderTicket account={account} onPlaced={onChanged} />
        </Card>
        <Card title="Recent orders" action={<Link to="/runs" className="text-xs text-sky-400">Decision log →</Link>}>
          {orders.loading ? <Spinner /> : <OrdersTable orders={(orders.data ?? []).slice(0, 12)} />}
        </Card>
      </div>
    </div>
  )
}

function RunControls({ account, onChanged }: { account: Account; onChanged: () => void }) {
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)

  const act = async (fn: () => Promise<unknown>, success: string) => {
    setBusy(true)
    setMessage('')
    try {
      await fn()
      setMessage(success)
      onChanged()
    } catch (error) {
      setMessage(error instanceof Error ? error.message : String(error))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="text-right">
      <div className="flex flex-wrap justify-end gap-2">
        <button
          type="button"
          className="btn-primary"
          disabled={busy}
          onClick={() => act(() => api.triggerRun(account.id), 'Run queued.')}
        >
          Run the agent now
        </button>
        {account.status === 'active' ? (
          <button
            type="button"
            className="btn-ghost"
            disabled={busy}
            onClick={() => act(() => api.halt(account.id, 'Halted from the dashboard'), 'Halted.')}
          >
            Halt
          </button>
        ) : (
          <button
            type="button"
            className="btn-ghost"
            disabled={busy}
            onClick={() => act(() => api.resume(account.id), 'Resumed.')}
          >
            Resume
          </button>
        )}
      </div>
      {message && <p className="mt-2 max-w-xs text-xs text-slate-400">{message}</p>}
    </div>
  )
}

function LimitsList({ account }: { account: Account }) {
  const profile = account.risk_profile
  const rows: Array<[string, string]> = [
    ['Tier', `${profile.tier_display} (score ${profile.risk_score})`],
    ['Max position', percent(profile.max_position_pct)],
    ['Max positions', String(profile.max_positions)],
    ['Minimum cash', percent(profile.min_cash_pct)],
    ['Instruments', profile.instrument_policy.replace(/_/g, ' ')],
    ['Trades per run', String(profile.max_trades_per_run)],
    ['Daily turnover', percent(profile.max_daily_turnover_pct)],
    ['Circuit breaker', percent(profile.drawdown_stop_pct)],
  ]
  return (
    <>
      <dl className="space-y-2 text-sm">
        {rows.map(([label, value]) => (
          <div key={label} className="flex items-baseline justify-between gap-3">
            <dt className="text-slate-400">{label}</dt>
            <dd className="tabular text-slate-100">{value}</dd>
          </div>
        ))}
      </dl>
      {profile.excluded_sectors.length > 0 && (
        <p className="mt-3 text-xs text-slate-500">
          Excluded: {profile.excluded_sectors.map((s) => s.replace(/_/g, ' ')).join(', ')}
        </p>
      )}
      {profile.manually_edited && (
        <p className="mt-3 text-xs text-amber-400">
          Limits were edited by hand, so they no longer match the scored defaults.
        </p>
      )}
    </>
  )
}

function PositionsTable({
  account,
  quotes,
  liveEquity,
}: {
  account: Account
  quotes: Record<string, { last: string }>
  liveEquity: number
}) {
  if (account.positions.length === 0) return <Empty>No open positions.</Empty>
  return (
    <div className="-mx-3 overflow-x-auto">
      <table className="w-full min-w-[640px]">
        <thead>
          <tr className="border-b border-slate-800">
            <th className="th">Symbol</th>
            <th className="th text-right">Qty</th>
            <th className="th text-right">Avg cost</th>
            <th className="th text-right">Last</th>
            <th className="th text-right">Value</th>
            <th className="th text-right">Weight</th>
            <th className="th text-right">Unrealised</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-800/70">
          {account.positions.map((position) => {
            const last = Number(quotes[position.symbol]?.last ?? position.last)
            const value = last * position.qty
            const pnl = (last - Number(position.avg_cost)) * position.qty
            const weight = liveEquity ? (value / liveEquity) * 100 : 0
            const overweight = weight > Number(account.risk_profile.max_position_pct)
            return (
              <tr key={position.symbol} className="hover:bg-slate-800/30">
                <td className="td">
                  <span className="font-medium">{position.symbol}</span>
                  <span className="ml-2 text-xs text-slate-500">{position.sector.replace(/_/g, ' ')}</span>
                </td>
                <td className="td tabular text-right">{position.qty}</td>
                <td className="td tabular text-right">{money(position.avg_cost, true)}</td>
                <td className="td tabular text-right">{money(last, true)}</td>
                <td className="td tabular text-right">{money(value)}</td>
                <td className={`td tabular text-right ${overweight ? 'text-amber-400' : ''}`}>
                  {percent(weight)}
                </td>
                <td className={`td tabular text-right ${signClass(pnl)}`}>{signed(pnl)}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function OrdersTable({ orders }: { orders: Order[] }) {
  if (orders.length === 0) return <Empty>No orders yet.</Empty>
  return (
    <ul className="divide-y divide-slate-800/70 text-sm">
      {orders.map((order) => (
        <li key={order.id} className="flex items-start justify-between gap-3 py-2.5">
          <div className="min-w-0">
            <p>
              <span className={order.side === 'buy' ? 'text-sky-300' : 'text-amber-300'}>
                {order.side}
              </span>{' '}
              <span className="tabular">{order.qty}</span> {order.symbol}
              <span className="ml-2 text-xs text-slate-500">{order.order_type}</span>
            </p>
            <p className="truncate text-xs text-slate-500">
              {order.rejection_reason || order.reason || '—'}
            </p>
          </div>
          <div className="shrink-0 text-right">
            <Badge
              tone={
                order.status === 'filled'
                  ? 'good'
                  : order.status === 'rejected'
                    ? 'bad'
                    : order.status === 'accepted' || order.status === 'new'
                      ? 'info'
                      : 'neutral'
              }
            >
              {order.status}
            </Badge>
            <p className="mt-1 text-xs text-slate-500">
              {order.fill ? money(order.fill.price, true) : dateTime(order.created_at)}
            </p>
          </div>
        </li>
      ))}
    </ul>
  )
}

function OrderTicket({ account, onPlaced }: { account: Account; onPlaced: () => void }) {
  const universe = useAsync(() => api.universe(), [])
  const [form, setForm] = useState<NewOrder>({
    symbol: 'SPY',
    side: 'buy',
    qty: 10,
    order_type: 'market',
  })
  const [result, setResult] = useState<{ ok: boolean; message: string } | null>(null)
  const [busy, setBusy] = useState(false)

  const submit = async (event: React.FormEvent) => {
    event.preventDefault()
    setBusy(true)
    setResult(null)
    try {
      const response = await api.placeOrder(account.id, form)
      setResult({ ok: response.approved, message: response.message })
      if (response.approved) onPlaced()
    } catch (error) {
      const message =
        error instanceof ReadOnlyError
          ? error.message
          : error instanceof Error
            ? error.message
            : String(error)
      setResult({ ok: false, message })
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="space-y-3">
      <p className="text-xs text-slate-500">
        Manual orders pass through the same guardrails as the agent — the UI cannot bypass them.
      </p>
      <div className="grid grid-cols-2 gap-3">
        <label className="block">
          <span className="label">Symbol</span>
          <select
            className="input mt-1"
            value={form.symbol}
            onChange={(event) => setForm({ ...form, symbol: event.target.value })}
          >
            {(universe.data ?? [{ symbol: 'SPY', name: 'SPDR S&P 500' }]).map((ticker) => (
              <option key={ticker.symbol} value={ticker.symbol}>
                {ticker.symbol} — {ticker.name}
              </option>
            ))}
          </select>
        </label>
        <label className="block">
          <span className="label">Side</span>
          <select
            className="input mt-1"
            value={form.side}
            onChange={(event) => setForm({ ...form, side: event.target.value as NewOrder['side'] })}
          >
            <option value="buy">Buy</option>
            <option value="sell">Sell</option>
          </select>
        </label>
        <label className="block">
          <span className="label">Quantity</span>
          <input
            className="input mt-1 tabular"
            type="number"
            min={1}
            value={form.qty}
            onChange={(event) => setForm({ ...form, qty: Number(event.target.value) })}
          />
        </label>
        <label className="block">
          <span className="label">Type</span>
          <select
            className="input mt-1"
            value={form.order_type}
            onChange={(event) =>
              setForm({ ...form, order_type: event.target.value as NewOrder['order_type'] })
            }
          >
            <option value="market">Market</option>
            <option value="limit">Limit</option>
            <option value="stop">Stop</option>
            <option value="stop_limit">Stop limit</option>
          </select>
        </label>
        {(form.order_type === 'limit' || form.order_type === 'stop_limit') && (
          <label className="block">
            <span className="label">Limit price</span>
            <input
              className="input mt-1 tabular"
              inputMode="decimal"
              value={form.limit_price ?? ''}
              onChange={(event) => setForm({ ...form, limit_price: event.target.value })}
            />
          </label>
        )}
        {(form.order_type === 'stop' || form.order_type === 'stop_limit') && (
          <label className="block">
            <span className="label">Stop price</span>
            <input
              className="input mt-1 tabular"
              inputMode="decimal"
              value={form.stop_price ?? ''}
              onChange={(event) => setForm({ ...form, stop_price: event.target.value })}
            />
          </label>
        )}
      </div>
      <button type="submit" className="btn-primary w-full" disabled={busy}>
        {busy ? 'Submitting…' : 'Submit to the guardrails'}
      </button>
      {result && (
        <p
          className={`whitespace-pre-wrap rounded-lg border p-3 text-xs ${
            result.ok
              ? 'border-emerald-900/60 bg-emerald-950/30 text-emerald-200'
              : 'border-rose-900/60 bg-rose-950/30 text-rose-200'
          }`}
        >
          {result.message}
        </p>
      )}
    </form>
  )
}
