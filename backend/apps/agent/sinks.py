"""Where a proposed order goes once the agent asks for it.

Two sinks implement the same protocol:

``DatabaseOrderSink``  production — runs the guardrails, writes the Order,
                       the GuardrailEvents and (for market orders) the Fill.
``SimulatedOrderSink`` evals and replay — runs *the same guardrails* against
                       an in-memory ``AccountState`` and never touches the
                       database.

Because the tool layer only knows the protocol, an eval scenario exercises
the production decision path rather than a copy of it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Protocol

from apps.common.money import money

if TYPE_CHECKING:  # Avoids a model import at module load.
    from apps.agent.models import AgentRun
    from apps.brokerage.models import Account

from apps.common.types import (
    AccountState,
    PositionState,
    ProfileLimits,
    ProposedOrder,
    Quote,
    Side,
    SymbolMeta,
)
from apps.guardrails.checks import (
    CheckContext,
    CheckResult,
    check_order,
    failures,
    rejection_message,
)


@dataclass(frozen=True, slots=True)
class SubmitResult:
    accepted: bool
    message: str
    results: list[CheckResult] = field(default_factory=list)
    order_id: int | None = None
    fill_price: Decimal | None = None

    @property
    def broken_rules(self) -> list[str]:
        return [result.rule for result in failures(self.results)]


class OrderSink(Protocol):
    def submit(self, proposed: ProposedOrder, *, attempt: int) -> SubmitResult: ...

    @property
    def state(self) -> AccountState: ...


@dataclass
class SimulatedOrderSink:
    """Risk-checks orders against an in-memory account and applies fills.

    Fills are applied at the snapshot's ask/bid so that a scenario with two
    proposals sees the effect of the first — otherwise an agent could
    "spend" the same cash twice and the cash-floor rule would never bite.
    """

    limits: ProfileLimits
    quotes: dict[str, Quote]
    meta: dict[str, SymbolMeta]
    universe: frozenset[str]
    account: AccountState
    halted: bool = False
    submissions: list[tuple[ProposedOrder, SubmitResult]] = field(default_factory=list)

    @property
    def state(self) -> AccountState:
        return self.account

    def submit(self, proposed: ProposedOrder, *, attempt: int = 1) -> SubmitResult:
        prices = {symbol: quote.last for symbol, quote in self.quotes.items()}
        for position in self.account.positions:
            prices.setdefault(position.symbol, position.avg_cost)
        ctx = CheckContext(
            order=proposed,
            limits=self.limits,
            account=self.account,
            quote=self.quotes.get(proposed.symbol),
            meta=self.meta.get(proposed.symbol),
            prices=prices,
            universe=self.universe,
            account_halted=self.halted,
        )
        results = check_order(ctx)
        accepted = not failures(results)
        if accepted:
            fill_price = self._apply(proposed)
            result = SubmitResult(
                accepted=True,
                message=f"Order accepted and filled at {fill_price}.",
                results=results,
                fill_price=fill_price,
            )
        else:
            result = SubmitResult(
                accepted=False, message=rejection_message(results), results=results
            )
        self.submissions.append((proposed, result))
        return result

    def _apply(self, proposed: ProposedOrder) -> Decimal:
        quote = self.quotes[proposed.symbol]
        price = quote.ask if proposed.side is Side.BUY else quote.bid
        notional = money(Decimal(proposed.qty) * price)
        positions = {p.symbol: p for p in self.account.positions}
        existing = positions.get(proposed.symbol)

        if proposed.side is Side.BUY:
            if existing:
                total = existing.avg_cost * Decimal(existing.qty) + notional
                qty = existing.qty + proposed.qty
                positions[proposed.symbol] = PositionState(
                    proposed.symbol, qty, money(total / Decimal(qty))
                )
            else:
                positions[proposed.symbol] = PositionState(proposed.symbol, proposed.qty, price)
            cash = money(self.account.cash - notional)
        else:
            assert existing is not None  # guaranteed by check_no_shorting
            remaining = existing.qty - proposed.qty
            positions[proposed.symbol] = PositionState(
                proposed.symbol, remaining, existing.avg_cost if remaining else Decimal("0")
            )
            cash = money(self.account.cash + notional)

        self.account = AccountState(
            cash=cash,
            positions=tuple(p for p in positions.values() if p.qty > 0),
            peak_equity=self.account.peak_equity,
            trades_this_run=self.account.trades_this_run + 1,
            turnover_today=money(self.account.turnover_today + notional),
            starting_cash=self.account.starting_cash,
        )
        return price


@dataclass
class DatabaseOrderSink:
    """Production sink: the real brokerage."""

    account_row: Account
    quotes: dict[str, Quote]
    meta: dict[str, SymbolMeta]
    universe: frozenset[str]
    agent_run: AgentRun | None = None
    market_open: bool = True
    trades_this_run: int = 0

    @property
    def state(self) -> AccountState:
        from apps.guardrails.engine import account_state

        return account_state(self.account_row, trades_this_run=self.trades_this_run)

    def submit(self, proposed: ProposedOrder, *, attempt: int = 1) -> SubmitResult:
        from apps.brokerage.execution import place_order
        from apps.brokerage.models import OrderSource

        placement = place_order(
            account=self.account_row,
            proposed=proposed,
            source=OrderSource.AGENT,
            quotes=self.quotes,
            meta=self.meta,
            universe=self.universe,
            agent_run=self.agent_run,
            trades_this_run=self.trades_this_run,
            attempt=attempt,
            market_open=self.market_open,
        )
        if placement.approved:
            self.trades_this_run += 1
            self.account_row.refresh_from_db()
        return SubmitResult(
            accepted=placement.approved,
            message=placement.message,
            results=placement.results,
            order_id=placement.order.id if placement.order else None,
            fill_price=placement.fill.price if placement.fill else None,
        )
