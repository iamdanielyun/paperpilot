import { Link, useParams } from 'react-router-dom'
import { api } from '../api'
import type { GuardrailEvent, TranscriptEntry } from '../api/types'
import { Badge, Card, Empty, ErrorNote, Spinner, Stat } from '../components/ui'
import { useAsync } from '../hooks/useAsync'
import { dateTime, duration, money, ratioAsPercent, titleCase } from '../lib/format'

export function Runs() {
  const runs = useAsync(() => api.runs(), [])
  if (runs.loading) return <Spinner label="Loading runs" />
  if (runs.error) return <ErrorNote error={runs.error} onRetry={runs.reload} />
  const rows = runs.data ?? []

  return (
    <Card
      title="Decision log"
      action={<span className="text-xs text-slate-500">{rows.length} runs</span>}
    >
      <p className="mb-4 text-sm text-slate-400">
        Every scheduled decision, with the reasoning, the data the agent saw and what the
        guardrails did about it. This — not the return — is the evidence.
      </p>
      {rows.length === 0 ? (
        <Empty>No agent runs recorded yet.</Empty>
      ) : (
        <div className="-mx-3 overflow-x-auto">
          <table className="w-full min-w-[760px]">
            <thead>
              <tr className="border-b border-slate-800">
                <th className="th">When</th>
                <th className="th">Model</th>
                <th className="th">Outcome</th>
                <th className="th text-right">Tools</th>
                <th className="th text-right">Orders</th>
                <th className="th text-right">Tokens</th>
                <th className="th text-right">Cost</th>
                <th className="th text-right">Latency</th>
                <th className="th" />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {rows.map((run) => (
                <tr key={run.id} className="hover:bg-slate-800/30">
                  <td className="td whitespace-nowrap">{dateTime(run.scheduled_for)}</td>
                  <td className="td">
                    <span className="text-xs text-slate-400">{run.model}</span>
                    <span className="ml-2 text-xs text-slate-600">{run.prompt_version}</span>
                  </td>
                  <td className="td">
                    <Badge
                      tone={
                        run.status === 'completed' ? 'good' : run.status === 'failed' ? 'bad' : 'neutral'
                      }
                    >
                      {run.status}
                    </Badge>
                    <span className="ml-2 text-xs text-slate-500">{run.trigger}</span>
                  </td>
                  <td className="td tabular text-right">{run.tool_calls}</td>
                  <td className="td tabular text-right">
                    {run.orders_accepted}/{run.orders_proposed}
                  </td>
                  <td className="td tabular text-right text-slate-400">
                    {(run.input_tokens + run.output_tokens).toLocaleString()}
                  </td>
                  <td className="td tabular text-right">{money(run.cost_usd, true)}</td>
                  <td className="td tabular text-right text-slate-400">{duration(run.latency_ms)}</td>
                  <td className="td text-right">
                    <Link to={`/runs/${run.id}`} className="text-xs text-sky-400">
                      Open →
                    </Link>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  )
}

export function RunDetail() {
  const { id } = useParams<{ id: string }>()
  const run = useAsync(() => api.run(Number(id)), [id])

  if (run.loading) return <Spinner label="Loading run" />
  if (run.error) return <ErrorNote error={run.error} onRetry={run.reload} />
  if (!run.data) return <Empty>Run not found.</Empty>
  const detail = run.data

  return (
    <div className="space-y-6">
      <Card>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="text-lg font-semibold">Run {detail.id}</h1>
            <p className="mt-1 text-sm text-slate-400">
              {dateTime(detail.scheduled_for)} · {detail.model} · prompt {detail.prompt_version}
            </p>
          </div>
          <Link to="/runs" className="btn-ghost">
            Back to the log
          </Link>
        </div>
        <div className="mt-6 grid grid-cols-2 gap-6 md:grid-cols-5">
          <Stat label="Tool calls" value={detail.tool_calls} />
          <Stat label="Orders" value={`${detail.orders_accepted}/${detail.orders_proposed}`} />
          <Stat
            label="First-attempt compliance"
            value={ratioAsPercent(detail.first_attempt_compliance)}
          />
          <Stat label="Cost" value={money(detail.cost_usd, true)} />
          <Stat label="Latency" value={duration(detail.latency_ms)} />
        </div>
        {detail.summary && (
          <blockquote className="mt-6 rounded-lg border-l-2 border-sky-500 bg-slate-900 px-4 py-3 text-sm text-slate-200">
            {detail.summary}
          </blockquote>
        )}
        {detail.error && (
          <p className="mt-4 rounded-lg bg-rose-950/40 px-4 py-3 text-sm text-rose-200">
            {detail.error}
          </p>
        )}
        {detail.snapshot_key && (
          <p className="mt-4 text-xs text-slate-600">
            Frozen snapshot: <code>{detail.snapshot_key}</code> — replaying this run with another
            model uses exactly this data.
          </p>
        )}
      </Card>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Orders from this run">
          {detail.orders.length === 0 ? (
            <Empty>No orders were proposed.</Empty>
          ) : (
            <ul className="space-y-3">
              {detail.orders.map((order) => (
                <li key={order.id} className="rounded-lg border border-slate-800 p-3">
                  <div className="flex items-center justify-between gap-2">
                    <p className="text-sm">
                      <span className={order.side === 'buy' ? 'text-sky-300' : 'text-amber-300'}>
                        {order.side}
                      </span>{' '}
                      <span className="tabular">{order.qty}</span> {order.symbol}
                    </p>
                    <Badge tone={order.status === 'filled' ? 'good' : order.status === 'rejected' ? 'bad' : 'info'}>
                      {order.status}
                    </Badge>
                  </div>
                  <p className="mt-2 text-xs text-slate-400">{order.reason}</p>
                  {order.rejection_reason && (
                    <p className="mt-2 text-xs text-rose-300">{order.rejection_reason}</p>
                  )}
                  {order.fill && (
                    <p className="mt-2 tabular text-xs text-slate-500">
                      Filled {order.fill.qty} @ {money(order.fill.price, true)} · bid{' '}
                      {money(order.fill.bid, true)} / ask {money(order.fill.ask, true)} ·{' '}
                      {order.fill.slippage_bps} bps slippage
                      {order.fill.alpaca_gap_bps !== null && (
                        <> · {order.fill.alpaca_gap_bps} bps vs Alpaca</>
                      )}
                    </p>
                  )}
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card title="Guardrail checks">
          <GuardrailList events={detail.guardrail_events} />
        </Card>
      </div>

      <Card title="Transcript">
        <Transcript entries={detail.transcript} />
      </Card>
    </div>
  )
}

function GuardrailList({ events }: { events: GuardrailEvent[] }) {
  if (events.length === 0) return <Empty>No checks recorded.</Empty>
  const failed = events.filter((event) => !event.passed)
  const byRule = new Map<string, { passed: number; failed: number }>()
  for (const event of events) {
    const bucket = byRule.get(event.rule) ?? { passed: 0, failed: 0 }
    if (event.passed) bucket.passed += 1
    else bucket.failed += 1
    byRule.set(event.rule, bucket)
  }

  return (
    <div className="space-y-4">
      {failed.length > 0 && (
        <div>
          <p className="label mb-2">Rejections</p>
          <ul className="space-y-2">
            {failed.map((event) => (
              <li
                key={event.id}
                className="rounded-lg border border-rose-900/50 bg-rose-950/20 p-3 text-xs"
              >
                <p className="font-medium text-rose-200">{titleCase(event.rule)}</p>
                <p className="mt-1 text-rose-300/90">{event.message}</p>
              </li>
            ))}
          </ul>
        </div>
      )}
      <div>
        <p className="label mb-2">All checks</p>
        <ul className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs">
          {[...byRule.entries()].map(([rule, counts]) => (
            <li key={rule} className="flex items-center justify-between gap-2">
              <span className="truncate text-slate-400">{titleCase(rule)}</span>
              <span className="tabular shrink-0 text-slate-500">
                {counts.failed > 0 ? (
                  <span className="text-rose-400">{counts.failed} failed</span>
                ) : (
                  <span className="text-emerald-500/80">pass</span>
                )}
              </span>
            </li>
          ))}
        </ul>
      </div>
    </div>
  )
}

function Transcript({ entries }: { entries: TranscriptEntry[] }) {
  if (!entries?.length) return <Empty>No transcript stored.</Empty>
  return (
    <ol className="space-y-3">
      {entries.map((entry, index) => (
        <li key={index} className="rounded-lg border border-slate-800 bg-slate-950/60">
          <div className="flex items-center gap-2 border-b border-slate-800 px-3 py-2">
            <Badge
              tone={
                entry.role === 'assistant'
                  ? 'info'
                  : entry.role === 'tool'
                    ? 'neutral'
                    : entry.role === 'system'
                      ? 'warn'
                      : 'neutral'
              }
            >
              {entry.role}
            </Badge>
            {entry.tool_name && <span className="font-mono text-xs text-slate-400">{entry.tool_name}</span>}
            {entry.tool_calls?.map((call) => (
              <span key={call.id} className="font-mono text-xs text-sky-300">
                {call.name}()
              </span>
            ))}
          </div>
          <pre className="max-h-72 overflow-auto px-3 py-2 font-mono text-[11px] leading-relaxed text-slate-300">
            {typeof entry.content === 'string'
              ? entry.content
              : JSON.stringify(entry.content ?? entry.arguments ?? {}, null, 2)}
          </pre>
        </li>
      ))}
    </ol>
  )
}
