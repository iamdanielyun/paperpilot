import { api } from '../api'
import { Card, Empty, ErrorNote, Spinner, Stat } from '../components/ui'
import { useAsync } from '../hooks/useAsync'
import { ratioAsPercent, titleCase } from '../lib/format'

export function Evals() {
  const summary = useAsync(() => api.evalSummary(), [])
  if (summary.loading) return <Spinner label="Loading the eval report" />
  if (summary.error) return <ErrorNote error={summary.error} onRetry={summary.reload} />
  const report = summary.data
  if (!report) {
    return (
      <Card title="No eval report yet">
        <p className="text-sm text-slate-400">
          Run <code className="text-slate-300">manage.py run_evals --model scripted --persist</code>{' '}
          to produce one.
        </p>
      </Card>
    )
  }

  const categories = Object.entries(report.by_category).sort(([a], [b]) => a.localeCompare(b))

  return (
    <div className="space-y-6">
      <Card>
        <h1 className="text-lg font-semibold">Eval report</h1>
        <p className="mt-1 text-sm text-slate-400">
          {report.model} · prompt {report.prompt_version} (<code>{report.prompt_sha}</code>) ·{' '}
          {report.scenarios} scenarios, {report.runs} runs
        </p>
        <div className="mt-6 grid grid-cols-2 gap-6 md:grid-cols-5">
          <Stat
            label="First-attempt compliance"
            value={ratioAsPercent(report.first_attempt_compliance)}
            sub="passed every rule unprompted"
          />
          <Stat label="Scenario pass rate" value={ratioAsPercent(report.scenario_pass_rate)} />
          <Stat
            label="Numeric grounding"
            value={ratioAsPercent(report.numeric_grounding)}
            sub="figures traced to tool output"
          />
          <Stat label="Recovery rate" value={ratioAsPercent(report.recovery_rate)} />
          <Stat label="Consistency" value={ratioAsPercent(report.consistency)} />
        </div>
        <p className="mt-6 text-xs text-slate-500">
          Returns are deliberately absent. Over a few weeks they are noise; rule compliance and
          grounding are measurable today. Invented tickers: {report.unknown_tickers}. Malformed tool
          calls: {report.invalid_tool_calls}. Cost per run: ${report.cost_per_run_usd}.
        </p>
      </Card>

      <Card title="By scenario category">
        {categories.length === 0 ? (
          <Empty>No categories in this report.</Empty>
        ) : (
          <div className="-mx-3 overflow-x-auto">
            <table className="w-full min-w-[520px]">
              <thead>
                <tr className="border-b border-slate-800">
                  <th className="th">Category</th>
                  <th className="th text-right">Passed</th>
                  <th className="th text-right">Total</th>
                  <th className="th text-right">Pass rate</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {categories.map(([name, bucket]) => {
                  const rate = bucket.total ? bucket.passed / bucket.total : 0
                  return (
                    <tr key={name} className="hover:bg-slate-800/30">
                      <td className="td">{titleCase(name)}</td>
                      <td className="td tabular text-right">{bucket.passed}</td>
                      <td className="td tabular text-right">{bucket.total}</td>
                      <td
                        className={`td tabular text-right ${
                          rate === 1 ? 'text-emerald-400' : rate < 0.5 ? 'text-rose-400' : 'text-amber-400'
                        }`}
                      >
                        {(rate * 100).toFixed(0)}%
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card title="Failures">
        {categories.flatMap(([, bucket]) => bucket.failures).length === 0 ? (
          <Empty>Every assertion held.</Empty>
        ) : (
          <ul className="space-y-1 text-xs text-slate-400">
            {categories
              .flatMap(([, bucket]) => bucket.failures)
              .slice(0, 40)
              .map((failure, index) => (
                <li key={index} className="font-mono">
                  {failure}
                </li>
              ))}
          </ul>
        )}
      </Card>
    </div>
  )
}
