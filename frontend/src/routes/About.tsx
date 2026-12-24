import { Card } from '../components/ui'

const SECTIONS = [
  {
    title: 'The model proposes, code decides',
    body: `The agent reads market data through tools and proposes orders with written
      reasoning. Every order then passes through risk checks written in Python —
      position weight, cash floor, trades per run, daily turnover, permitted sectors
      and instruments, no shorting, a limit-price sanity check and a drawdown circuit
      breaker. A rejection goes back to the agent naming the rule, so it can revise
      inside the same run. Prompts are guidance; guardrails are guarantees.`,
  },
  {
    title: 'Every run is replayable',
    body: `Before the model is called, the market is frozen into a snapshot: quotes, a
      year of bars and computed indicators for the whole universe. The run reads only
      that snapshot, so two models compared on the same slot see byte-identical
      inputs, and any past run can be replayed months later against a different model
      or prompt.`,
  },
  {
    title: 'The simulator is the engineering',
    body: `Orders fill against live quotes the way a retail broker would: buys lift the
      ask, sells hit the bid, plus 2bps of slippage on ETFs and 5bps on single stocks.
      Market, limit, stop and stop-limit orders, DAY and GTC, real market hours from
      the exchange calendar. Fills are written in one transaction — order, fill, FIFO
      lots, position and cash ledger — and the books are checked by property tests
      after every operation.`,
  },
  {
    title: 'Why returns are not the headline',
    body: `Over a few weeks, returns are noise, and backtests flatter LLMs because a
      model may already know how historical prices moved. So the suite measures
      first-attempt rule compliance, numeric grounding (every figure in a reason must
      appear in that run's tool output), recovery from rejection, decision consistency
      across repeated runs, and profile fidelity — does a conservative profile
      actually take less risk than an aggressive one. A subset of scenarios uses
      invented tickers and rescaled prices: if decisions change sharply, the model is
      recalling rather than reasoning.`,
  },
  {
    title: 'What this is not',
    body: `No real money, no margin, no shorting, no options. No partial fills — IEX
      volume is a slice of the tape, so sizing from it would mislead. No commissions,
      matching most US retail brokers. Cash settles instantly; real trades settle T+1.
      Nothing here is investment advice, and nothing claims to beat the market.`,
  },
]

export function About() {
  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <Card>
        <h1 className="text-xl font-semibold">How PaperPilot works</h1>
        <p className="mt-2 text-sm text-slate-400">
          A questionnaire sets a risk profile. An LLM agent you pick trades a simulated account
          against live US equity prices. Code-enforced guardrails keep it inside the profile, and an
          eval suite measures whether it follows the rules it was given.
        </p>
      </Card>
      {SECTIONS.map((section) => (
        <Card key={section.title} title={section.title}>
          <p className="text-sm leading-relaxed text-slate-400">{section.body}</p>
        </Card>
      ))}
    </div>
  )
}
