import { useMemo, useState } from 'react'
import { api } from '../api'
import type { Question, RiskProfile } from '../api/types'
import { Badge, Card, ErrorNote, Spinner } from '../components/ui'
import { useAsync } from '../hooks/useAsync'
import { percent, titleCase } from '../lib/format'

type Answers = Record<string, string | string[]>

export function Profile() {
  const questions = useAsync(() => api.questionnaire(), [])
  const accounts = useAsync(() => api.accounts(), [])
  const [answers, setAnswers] = useState<Answers>({})
  const [created, setCreated] = useState<RiskProfile | null>(null)
  const [error, setError] = useState<string>('')
  const [busy, setBusy] = useState(false)

  const current = created ?? accounts.data?.[0]?.risk_profile ?? null
  const scoredKeys = useMemo(
    () => (questions.data ?? []).filter((q) => q.scored).map((q) => q.key),
    [questions.data],
  )
  const answeredAll = scoredKeys.every((key) => answers[key])

  if (questions.loading) return <Spinner label="Loading the questionnaire" />
  if (questions.error) return <ErrorNote error={questions.error} onRetry={questions.reload} />

  const submit = async () => {
    setBusy(true)
    setError('')
    try {
      setCreated(await api.createProfile(answers))
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="grid gap-6 lg:grid-cols-[1fr_380px]">
      <Card title="Risk questionnaire">
        <p className="mb-5 text-sm text-slate-400">
          Ten questions. The first four produce a risk score from 0 to 100 which picks a tier; the
          rest narrow the tier's defaults. The mapping is plain scoring code, not a model, so the
          same answers always give the same limits.
        </p>
        <div className="space-y-6">
          {(questions.data ?? []).map((question, index) => (
            <QuestionBlock
              key={question.key}
              index={index}
              question={question}
              value={answers[question.key]}
              onChange={(value) => setAnswers({ ...answers, [question.key]: value })}
            />
          ))}
        </div>
        <div className="mt-6 flex items-center gap-3">
          <button
            type="button"
            className="btn-primary"
            disabled={!answeredAll || busy}
            onClick={submit}
          >
            {busy ? 'Scoring…' : 'Generate my risk profile'}
          </button>
          {!answeredAll && (
            <span className="text-xs text-slate-500">
              Answer the four scored questions to continue.
            </span>
          )}
        </div>
        {error && <p className="mt-3 text-sm text-rose-300">{error}</p>}
      </Card>

      <div className="space-y-6">
        <Card title="Current limits">
          {current ? <ProfileSummary profile={current} /> : <p className="text-sm text-slate-400">No profile yet.</p>}
        </Card>
        <Card title="Why code, not prompts">
          <p className="text-sm text-slate-400">
            These limits are enforced in <code className="text-slate-300">apps/guardrails/checks.py</code>{' '}
            before any order reaches the simulator. The agent is told about them, but being told is
            not what keeps it inside them.
          </p>
        </Card>
      </div>
    </div>
  )
}

function QuestionBlock({
  question,
  value,
  index,
  onChange,
}: {
  question: Question
  value: string | string[] | undefined
  index: number
  onChange: (value: string | string[]) => void
}) {
  const selected = Array.isArray(value) ? value : value ? [value] : []

  const toggle = (choice: string) => {
    if (!question.multi) {
      onChange(choice)
      return
    }
    if (choice === 'no_preference') {
      onChange([])
      return
    }
    onChange(
      selected.includes(choice)
        ? selected.filter((item) => item !== choice)
        : [...selected, choice],
    )
  }

  return (
    <fieldset>
      <legend className="flex items-baseline gap-2 text-sm font-medium text-slate-200">
        <span className="tabular text-slate-600">{index + 1}.</span>
        {question.prompt}
        {question.scored && <Badge tone="info">scored</Badge>}
      </legend>
      {question.help_text && <p className="mt-1 text-xs text-slate-500">{question.help_text}</p>}
      <div className="mt-2 flex flex-wrap gap-2">
        {question.choices.map((choice) => {
          const active = question.multi
            ? choice.value === 'no_preference'
              ? selected.length === 0
              : selected.includes(choice.value)
            : selected[0] === choice.value
          return (
            <button
              key={choice.value}
              type="button"
              onClick={() => toggle(choice.value)}
              className={`btn-ghost text-xs ${active ? 'border-sky-500 bg-sky-500/10 text-sky-200' : ''}`}
            >
              {choice.label}
            </button>
          )
        })}
      </div>
    </fieldset>
  )
}

function ProfileSummary({ profile }: { profile: RiskProfile }) {
  const rows: Array<[string, string]> = [
    ['Risk score', String(profile.risk_score)],
    ['Max position', percent(profile.max_position_pct)],
    ['Max positions', String(profile.max_positions)],
    ['Minimum cash', percent(profile.min_cash_pct)],
    ['Instruments', titleCase(profile.instrument_policy)],
    ['Trades per run', String(profile.max_trades_per_run)],
    ['Daily turnover', percent(profile.max_daily_turnover_pct)],
    ['Circuit breaker', percent(profile.drawdown_stop_pct)],
  ]
  return (
    <>
      <div className="mb-4 flex items-center gap-2">
        <Badge tone="good">{profile.tier_display}</Badge>
        <span className="text-xs text-slate-500">version {profile.version}</span>
      </div>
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
          Excluded sectors: {profile.excluded_sectors.map(titleCase).join(', ')}
        </p>
      )}
      <p className="mt-4 text-xs text-slate-600">
        Editing any limit writes a new version; old runs keep the profile they were judged against.
      </p>
    </>
  )
}
