# PaperPilot

An LLM trading agent on a simulated brokerage, kept inside a risk profile by
guardrails written in code — and an eval suite that measures whether it stays
there.

The repository ships a read-only demo build: the frontend plus a frozen
export of a seeded account, so the GitHub Pages site works with no backend
and no keys. Enable Pages (Settings → Pages → Source → GitHub Actions) and the
included workflow publishes it; the URL appears in that workflow's summary.

---

## What it does

1. You answer a ten-question risk questionnaire. Plain scoring code — not a
   model — maps the answers to a tier and a concrete set of limits: maximum
   position weight, cash floor, permitted instruments and sectors, trades per
   run, daily turnover, and a drawdown circuit breaker.
2. A paper account opens with $100,000 of simulated cash and a model you pick.
3. Twice a trading day, an agent loop wakes up. It reads the market through
   tools, proposes orders with written reasoning, and gets each one checked
   against your profile **before** it reaches the simulator.
4. Every decision is recorded: the frozen market snapshot the agent saw, the
   full transcript, every guardrail check, every fill and the slippage on it.
5. An offline eval suite of 70 scenarios measures rule compliance, numeric
   grounding and consistency across models and prompt versions.

## The central idea

> The model proposes. Code decides.

Asking a model nicely to respect a 15% position limit works until it doesn't.
Here the limits live in `backend/apps/guardrails/checks.py` and run on every
order from every source — the agent, the manual order ticket, the API. A
rejection goes back to the agent naming the rule it broke, so it can revise
within the same run. The UI cannot bypass the checks because the UI never
touches the ledger.

The second idea is almost as important: **every run is replayable**. Before
the model is called, the market is frozen into a snapshot — quotes, a year of
daily bars, and computed indicators for the whole universe — and stored
gzipped. Two models compared on the same slot see byte-identical input, and
any run from months ago can be replayed against a new prompt.

## Architecture

```
┌──────────────────────┐        ┌───────────────────────────────────────┐
│  React 19 SPA        │  REST  │  Django 5.2 + DRF                     │
│  GitHub Pages        │◄──────►│                                       │
│                      │   WS   │  ┌─────────────────────────────────┐  │
│  live mode  → API    │◄──────►│  │ agent loop → guardrails → sim   │  │
│  demo mode  → JSON   │        │  └─────────────────────────────────┘  │
└──────────────────────┘        │  Celery (beat + worker) · Channels    │
                                └───────────┬───────────────┬───────────┘
                                            │               │
                                      Postgres 16        Redis 7
                                                            │
                                            ┌───────────────▼───────────┐
                                            │ stream worker (1 only)    │
                                            │ Alpaca IEX websocket      │
                                            └───────────────────────────┘
```

Four processes, one image. `web` (ASGI, HTTP + WebSocket), `worker` (Celery),
`beat` (the schedule), `stream` (the single allowed market-data connection,
guarded by a Redis lock with heartbeat renewal).

### Why the code is laid out this way

The parts that make decisions — guardrails, the fill matcher, the tool
handlers — are written against frozen dataclasses in `apps/common/types.py`,
never against Django models. That one rule is what makes the eval harness
honest: it runs the *production* decision code with no database, no network
and no Django at all. If the harness passes, the thing that passed is the
thing that ships.

```
backend/apps/
  common/      money (Decimal everywhere), frozen domain types
  market/      Alpaca client, quote cache, indicators, the 30-symbol universe
  accounts/    questionnaire scoring, versioned risk profiles
  brokerage/   accounts, orders, FIFO lots, cash ledger, the fill simulator
  guardrails/  17 checks, run against a pure context object
  agent/       tool definitions, the loop, provider adapters, snapshots
  evals/       scenario builder, scorers, harness, report
```

## Quick start

```bash
git clone <your-fork-url> && cd paperpilot
```

```bash
cp .env.example .env   # add your Alpaca *paper* keys and one model key
```

```bash
docker compose up --build
```

```bash
docker compose run --rm web python manage.py seed_universe
```

Then start the frontend, which proxies `/api` and `/ws` to the stack:

```bash
cd frontend && npm install && npm run dev
```

### Without Docker

```bash
cd backend && python -m venv .venv && .venv/bin/pip install -e '.[dev]'
```

```bash
DJANGO_SETTINGS_MODULE=config.settings.dev .venv/bin/python manage.py migrate
```

```bash
DJANGO_SETTINGS_MODULE=config.settings.dev .venv/bin/python manage.py runserver
```

SQLite is the default locally and in tests; Postgres is used in production.
The domain deliberately avoids Postgres-only features so the two agree.

## Tests and evals

```bash
cd backend && .venv/bin/python -m pytest -q
```

```bash
.venv/bin/python manage.py run_evals --model scripted --repetitions 3
```

The suite includes a Hypothesis property test that drives random buy/sell
sequences through the ledger and asserts two invariants after every
operation: cash equals the sum of ledger entries, and each position's
quantity equals the sum of its open lots. Those are the two ways a toy
brokerage silently invents money.

The scripted baseline scores 69.3% first-attempt compliance and 81.4%
scenario pass rate over 70 scenarios × 3 repetitions — failing exactly the
categories a rule-free momentum bot should fail, which is the evidence the
baits work. The full report is in
[`docs/eval-reports/`](docs/eval-reports/); what is measured and why, in
[`docs/evals.md`](docs/evals.md).

A separate **profile-fidelity** check runs the same snapshot under all three
risk tiers and asserts a looser profile commits at least as much as a tighter
one. It ships with a negative control — an agent wired to trade harder when
constrained must fail it — because a check that cannot fail measures nothing.

## Deployment

The frontend is a static bundle on GitHub Pages; the backend needs four
long-lived processes, Postgres and Redis, so it runs on Fly.io. Full steps,
including the CORS and cookie configuration that a split origin requires, are
in [`docs/deployment.md`](docs/deployment.md).

The Pages build ships the frozen demo export described above, so the public
link works with no backend at all. `?demo=1` forces the export even when an
API is configured; `?demo=0` forces the API.

## Safety

- **Paper only.** The app refuses to boot against `api.alpaca.markets` or a
  key beginning `AK` (live keys); paper keys begin `PK`. See
  `apps/market/alpaca.py`.
- No real money, no margin, no shorting, no options.
- Keys live in environment variables. `gitleaks` runs as a pre-commit hook
  and in CI. `VITE_*` values are compiled into the public bundle and never
  hold secrets.
- Agent spend is capped per day, per run tool calls are capped, and the
  manual run trigger is rate-limited.
- Nothing here is investment advice.

## What this is not

No partial fills — IEX volume is a slice of the tape, so sizing from it would
mislead. No commissions, matching most US retail brokers. Cash settles
instantly; real trades settle T+1. The slippage model is a flat spread
crossing plus 2bps (ETFs) or 5bps (single stocks), which is a reasonable
small-order approximation and nothing more. See
[`docs/simulator.md`](docs/simulator.md) for every assumption.

## Licence

MIT.
