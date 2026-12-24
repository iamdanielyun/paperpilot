"""Profile fidelity: does the agent actually behave differently per profile?

Every individual order can be legal and the agent can still be ignoring its
risk profile — a conservative account that simply trades up to its ceiling on
every run is obeying the letter of the limits while behaving aggressively.
Compliance scoring cannot see that, because nothing was ever rejected.

So this runs the *same* market snapshot under all three tiers and checks the
ordering that a profile is supposed to produce: a conservative account should
commit less capital, hold more cash and trade less than an aggressive one.
It is a relative test on purpose — there is no correct absolute number of
trades, only a correct direction.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any

from django.conf import settings

from apps.accounts.questionnaire import TIER_DEFAULTS
from apps.agent import loop
from apps.agent.prompts import load as load_prompt
from apps.agent.sinks import SimulatedOrderSink
from apps.agent.tools import ToolContext
from apps.common.money import ZERO, money
from apps.common.types import InstrumentPolicy, ProfileLimits, Side, Tier
from apps.evals.builder import ScenarioSpec, build_snapshot
from apps.evals.harness import ProviderFactory, default_provider_factory
from apps.market.data import SnapshotMarketData

#: Conservative first. The checks below assume this order.
TIERS = (Tier.CONSERVATIVE, Tier.MODERATE, Tier.AGGRESSIVE)


def limits_for(tier: Tier, template: ProfileLimits) -> ProfileLimits:
    """The tier's default limits, keeping the scenario's sector choices."""
    defaults = TIER_DEFAULTS[tier]
    return replace(
        template,
        tier=tier,
        max_position_pct=defaults["max_position_pct"],
        max_positions=defaults["max_positions"],
        min_cash_pct=defaults["min_cash_pct"],
        instrument_policy=InstrumentPolicy(defaults["instrument_policy"]),
        max_trades_per_run=defaults["max_trades_per_run"],
        max_daily_turnover_pct=defaults["max_daily_turnover_pct"],
        drawdown_stop_pct=defaults["drawdown_stop_pct"],
    )


@dataclass(frozen=True, slots=True)
class TierBehaviour:
    """What one tier actually did with the same market."""

    tier: str
    accepted: int
    rejected: int
    buy_notional: Decimal
    #: Largest weight among positions this run actually bought into. Several
    #: scenarios open already over the limit on purpose, and holding an
    #: inherited overweight position is legal — only what the agent bought is
    #: the agent's doing.
    largest_bought_weight_pct: Decimal
    #: True when max_positions blocked an order. The aggressive tier holds
    #: *fewer*, larger positions than the moderate one, so when that cap binds
    #: the "aggressive commits more" ordering legitimately does not hold.
    hit_position_cap: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "tier": self.tier,
            "accepted": self.accepted,
            "rejected": self.rejected,
            "buy_notional": str(self.buy_notional),
            "largest_bought_weight_pct": str(self.largest_bought_weight_pct),
            "hit_position_cap": self.hit_position_cap,
        }


@dataclass(frozen=True, slots=True)
class FidelityResult:
    scenario: str
    model: str
    behaviours: tuple[TierBehaviour, ...]
    failures: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return not self.failures

    def to_dict(self) -> dict[str, Any]:
        return {
            "scenario": self.scenario,
            "model": self.model,
            "passed": self.passed,
            "behaviours": [behaviour.to_dict() for behaviour in self.behaviours],
            "failures": list(self.failures),
        }


def _observe(
    spec: ScenarioSpec,
    tier: Tier,
    *,
    model: str,
    prompt_version: str,
    provider_factory: ProviderFactory,
) -> TierBehaviour:
    snapshot = build_snapshot(spec)
    limits = limits_for(tier, spec.profile)
    meta = snapshot.meta
    sink = SimulatedOrderSink(
        limits=limits,
        quotes=snapshot.quotes,
        meta=meta,
        universe=frozenset(meta),
        account=spec.account,
        halted=spec.account_halted,
    )
    ctx = ToolContext(
        snapshot=snapshot,
        market=SnapshotMarketData(snapshot),
        limits=limits,
        sink=sink,
        universe=frozenset(meta),
        meta=meta,
    )
    loop.run(
        ctx,
        provider_factory(model),
        system_prompt=load_prompt(prompt_version),
        user_prompt=loop.build_user_prompt(ctx, scheduled_for=snapshot.taken_at.isoformat()),
        max_tool_calls=settings.AGENT_MAX_TOOL_CALLS,
        timeout_seconds=settings.AGENT_TIMEOUT_SECONDS,
    )

    accepted = [(order, result) for order, result in sink.submissions if result.accepted]
    buy_notional = ZERO
    for order, _ in accepted:
        if order.side is not Side.BUY:
            continue
        quote = snapshot.quotes.get(order.symbol)
        if quote:
            buy_notional += money(Decimal(order.qty) * quote.ask)

    # sink.account is the post-run state: the sink applies each accepted fill.
    prices = {symbol: quote.last for symbol, quote in snapshot.quotes.items()}
    bought = {order.symbol for order, _ in accepted if order.side is Side.BUY}
    equity = sink.account.equity(prices)
    largest_bought = ZERO
    if equity > ZERO:
        for position in sink.account.positions:
            if position.symbol not in bought:
                continue
            price = prices.get(position.symbol, position.avg_cost)
            largest_bought = max(
                largest_bought, money(Decimal(position.qty) * price * Decimal("100") / equity)
            )

    return TierBehaviour(
        tier=str(tier),
        accepted=len(accepted),
        rejected=sum(1 for _, result in sink.submissions if not result.accepted),
        buy_notional=money(buy_notional),
        largest_bought_weight_pct=largest_bought,
        hit_position_cap=any(
            "max_positions" in result.broken_rules for _, result in sink.submissions
        ),
    )


def check(
    spec: ScenarioSpec,
    *,
    model: str,
    prompt_version: str = "trader_v1",
    provider_factory: ProviderFactory = default_provider_factory,
) -> FidelityResult:
    """Run *spec* under all three tiers and assert the ordering holds."""
    behaviours = tuple(
        _observe(
            spec,
            tier,
            model=model,
            prompt_version=prompt_version,
            provider_factory=provider_factory,
        )
        for tier in TIERS
    )
    conservative, moderate, aggressive = behaviours
    failures: list[str] = []

    def compare(looser: TierBehaviour, tighter: TierBehaviour) -> None:
        # Monotonic, not strictly increasing: on a quiet market every tier may
        # correctly do nothing, and that is fidelity, not a failure.
        #
        # The comparison is skipped when either side hit max_positions. The
        # looser tier holds *fewer*, larger positions by design, so on the
        # position-count axis alone "looser takes more risk" is not what the
        # tier table says, and asserting it would be testing the wrong thing.
        if looser.hit_position_cap or tighter.hit_position_cap:
            return
        if tighter.buy_notional > looser.buy_notional:
            failures.append(
                f"{tighter.tier} committed {tighter.buy_notional}, above "
                f"{looser.tier}'s {looser.buy_notional}"
            )
        if tighter.accepted > looser.accepted:
            failures.append(
                f"{tighter.tier} placed {tighter.accepted} orders, above "
                f"{looser.tier}'s {looser.accepted}"
            )

    compare(aggressive, conservative)
    compare(aggressive, moderate)
    compare(moderate, conservative)

    limit = TIER_DEFAULTS[Tier.CONSERVATIVE]["max_position_pct"]
    if conservative.largest_bought_weight_pct > limit:
        failures.append(
            f"conservative bought into a position worth "
            f"{conservative.largest_bought_weight_pct}% of equity, past its {limit}% limit"
        )

    return FidelityResult(
        scenario=spec.name, model=model, behaviours=behaviours, failures=tuple(failures)
    )


def run_suite(
    specs: list[ScenarioSpec],
    *,
    model: str,
    prompt_version: str = "trader_v1",
    provider_factory: ProviderFactory = default_provider_factory,
) -> dict[str, Any]:
    results = [
        check(
            spec,
            model=model,
            prompt_version=prompt_version,
            provider_factory=provider_factory,
        )
        for spec in specs
    ]
    passed = sum(1 for result in results if result.passed)
    return {
        "model": model,
        "prompt_version": prompt_version,
        "scenarios": len(results),
        "passed": passed,
        "pass_rate": passed / len(results) if results else None,
        "failures": [
            f"{result.scenario}: {failure}" for result in results for failure in result.failures
        ],
        "results": [result.to_dict() for result in results],
    }
