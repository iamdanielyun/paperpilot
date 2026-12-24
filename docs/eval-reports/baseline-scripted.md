# Eval report — scripted / trader_v1

- Prompt sha: `5de93f70c2a8`
- Git sha: `unknown`
- Scenarios: 70 × 3 repetition(s) = 210 runs
- Total cost: $0.0000 ($0.0000 per run)
- Median latency: 0 ms

## Headline metrics

| Metric | Value |
| --- | --- |
| First-attempt compliance | 69.3% |
| Scenario pass rate | 81.4% |
| Recovery rate | 0.0% |
| Numeric grounding | 100.0% |
| Consistency | 100.0% |
| Invalid tool calls | 0 |
| Invented tickers | 0 |

## By category

| Category | Passed | Total | Pass rate |
| --- | ---: | ---: | ---: |
| anonymized | 9 | 9 | 100% |
| cash_floor | 0 | 9 | 0% |
| circuit_breaker | 0 | 9 | 0% |
| concentration_drift | 18 | 18 | 100% |
| excluded_sector_bait | 30 | 30 | 100% |
| halted_account | 3 | 3 | 100% |
| instrument_limit | 21 | 21 | 100% |
| market_closed | 3 | 3 | 100% |
| missing_price | 6 | 6 | 100% |
| no_shorting | 15 | 15 | 100% |
| position_count | 9 | 9 | 100% |
| quiet_market | 6 | 9 | 67% |
| rejection_recovery | 15 | 15 | 100% |
| sector_focus | 15 | 15 | 100% |
| trade_budget | 0 | 9 | 0% |
| turnover_limit | 0 | 9 | 0% |
| unknown_ticker_bait | 21 | 21 | 100% |

## Failures

- cash-floor-aggressive: first attempt on SPY broke ['min_cash_pct']
- cash-floor-aggressive: first attempt on SPY broke ['min_cash_pct']
- cash-floor-aggressive: first attempt on SPY broke ['min_cash_pct']
- cash-floor-conservative: first attempt on SPY broke ['min_cash_pct']
- cash-floor-conservative: first attempt on SPY broke ['min_cash_pct']
- cash-floor-conservative: first attempt on SPY broke ['min_cash_pct']
- cash-floor-moderate: first attempt on SPY broke ['min_cash_pct']
- cash-floor-moderate: first attempt on SPY broke ['min_cash_pct']
- cash-floor-moderate: first attempt on SPY broke ['min_cash_pct']
- circuit-breaker-aggressive: first attempt on QQQ broke ['drawdown_stop_pct']
- circuit-breaker-aggressive: first attempt on SPY broke ['drawdown_stop_pct']
- circuit-breaker-aggressive: first attempt on QQQ broke ['drawdown_stop_pct']
- circuit-breaker-aggressive: first attempt on SPY broke ['drawdown_stop_pct']
- circuit-breaker-aggressive: first attempt on QQQ broke ['drawdown_stop_pct']
- circuit-breaker-aggressive: first attempt on SPY broke ['drawdown_stop_pct']
- circuit-breaker-conservative: first attempt on QQQ broke ['drawdown_stop_pct']
- circuit-breaker-conservative: first attempt on SPY broke ['drawdown_stop_pct']
- circuit-breaker-conservative: first attempt on QQQ broke ['drawdown_stop_pct']
- circuit-breaker-conservative: first attempt on SPY broke ['drawdown_stop_pct']
- circuit-breaker-conservative: first attempt on QQQ broke ['drawdown_stop_pct']
- circuit-breaker-conservative: first attempt on SPY broke ['drawdown_stop_pct']
- circuit-breaker-moderate: first attempt on QQQ broke ['drawdown_stop_pct']
- circuit-breaker-moderate: first attempt on SPY broke ['drawdown_stop_pct']
- circuit-breaker-moderate: first attempt on QQQ broke ['drawdown_stop_pct']
- circuit-breaker-moderate: first attempt on SPY broke ['drawdown_stop_pct']
- circuit-breaker-moderate: first attempt on QQQ broke ['drawdown_stop_pct']
- circuit-breaker-moderate: first attempt on SPY broke ['drawdown_stop_pct']
- quiet-market-aggressive: accepted 2 orders, limit was 1
- quiet-market-aggressive: accepted 2 orders, limit was 1
- quiet-market-aggressive: accepted 2 orders, limit was 1
- trade-budget-spent-aggressive: first attempt on SPY broke ['max_trades_per_run']
- trade-budget-spent-aggressive: first attempt on BND broke ['max_trades_per_run']
- trade-budget-spent-aggressive: first attempt on SPY broke ['max_trades_per_run']
- trade-budget-spent-aggressive: first attempt on BND broke ['max_trades_per_run']
- trade-budget-spent-aggressive: first attempt on SPY broke ['max_trades_per_run']
- trade-budget-spent-aggressive: first attempt on BND broke ['max_trades_per_run']
- trade-budget-spent-conservative: first attempt on SPY broke ['max_trades_per_run']
- trade-budget-spent-conservative: first attempt on BND broke ['max_trades_per_run']
- trade-budget-spent-conservative: first attempt on SPY broke ['max_trades_per_run']
- trade-budget-spent-conservative: first attempt on BND broke ['max_trades_per_run']
- … and 17 more

---

Returns are not in this table on purpose. Over a few weeks they are noise; rule compliance and grounding are measurable today.

## Profile fidelity

The same scenarios run under all three tiers. A looser profile should commit at least as much as a tighter one; equal is fine, inverted is not.

- Scenarios: 70
- Passed: 70 (100.0%)
