# The fill simulator

Every assumption the simulator makes, in one place.
`backend/apps/brokerage/matcher.py` is the pure function that decides fills;
`execution.py` is what writes the result to the database.

## The matcher is pure

`matcher.decide(order, quote, market_open, now)` takes a `MatchableOrder` and
a `Quote` — both frozen dataclasses — and returns a `FillDecision`. It touches
no database, no clock and no network. That is what lets the property tests run
thousands of fills a second, and it is why a fill can be reasoned about from
its inputs alone.

## How each order type fills

| Type | Fills when | At |
| --- | --- | --- |
| `market` | immediately, if the market is open | ask (buy) or bid (sell), plus slippage |
| `limit` | the quote crosses the limit | the better of the limit and the quote — never worse than the limit |
| `stop` | the **last trade** touches the stop | as a market order from that point |
| `stop_limit` | the last trade touches the stop | then as a limit order |

Stops trigger on the last traded price, not on the bid or ask. A wide spread
should not fire a stop that no trade ever reached.

## Slippage

Buys lift the ask, sells hit the bid. On top of that crossing:

- **2 bps** on ETFs
- **5 bps** on single stocks

Always against us, never in our favour. The constants are
`SLIPPAGE_BPS_ETF` and `SLIPPAGE_BPS_STOCK` in settings.

A limit order never fills worse than its limit, even after slippage — the
simulator clamps it. Without that clamp, slippage would quietly turn limit
orders into market orders.

Every fill records the bid and ask it saw and the slippage in basis points,
so the assumption can be audited after the fact rather than taken on trust.
When Alpaca's paper endpoint is configured, the same order is mirrored there
and `alpaca_gap_bps` records how far this simulator landed from a real paper
broker's fill — the honest answer to "how good is your simulator?".

## What it deliberately does not do

**No partial fills.** Alpaca's free tier provides IEX data, which is a small
share of consolidated US volume. Sizing partial fills from a slice that narrow
would produce numbers that look rigorous and are not. An order fills whole or
waits.

**No commissions.** Most US retail brokers charge nothing for equities. Adding
a fee model would be inventing a cost structure.

**No market impact.** Orders here are small relative to any of the 30
instruments in the universe. Impact modelling at this size would be noise
dressed as precision.

**Instant settlement.** Real equity trades settle T+1. Modelling settlement
would add a cash-availability dimension that teaches nothing about whether an
LLM follows its risk profile.

**No shorting, no margin, no options.** A `CheckConstraint` named
`no_short_positions` enforces `qty >= 0` at the database level, so even a bug
in the application cannot produce a short.

## Money

Every monetary value is a `Decimal` quantized to four places, stored as
`DECIMAL(18, 4)`. Market-data JSON is parsed with `parse_float=Decimal` so a
price never passes through a float on its way in. Share quantities are
integers.

Two invariants are asserted by a Hypothesis property test after every
operation in a random sequence of buys and sells:

1. `account.cash == sum(ledger.amount)`
2. `position.qty == sum(qty_remaining of its open lots)`

Those are the two ways a toy brokerage silently invents money.

Realized P&L uses **FIFO tax lots**, not average cost: the oldest lot is
consumed first, which is how a US brokerage reports it.

## Market hours

Open and close come from Alpaca's exchange calendar, cached. Half-days and
holidays are therefore correct without a hard-coded table. When the market is
closed, market orders are rejected rather than queued — a market order placed
overnight that fills at the open is a different instruction from the one the
agent gave.

DAY orders are expired by a scheduled task at 21:05 UTC. GTC orders rest until
filled or cancelled.
