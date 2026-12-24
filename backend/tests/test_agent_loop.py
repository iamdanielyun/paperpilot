"""Agent-loop tests, with a scripted provider so nothing hits the network.

These cover the behaviours the evals later measure: a rejection comes back
as a tool result, the agent can revise within the same run, and the loop
stops when it should rather than when the model feels like it.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from apps.agent import loop
from apps.agent.loop import StopReason
from apps.agent.providers.base import ProviderResponse, ToolCall
from apps.agent.providers.scripted import RuleBasedProvider, ScriptedProvider
from apps.agent.sinks import SimulatedOrderSink
from apps.agent.tools import ToolContext
from apps.common.types import AccountState, PositionState
from apps.market.data import SnapshotMarketData

GOOD_REASON = (
    "SPY trades at 500.00 per get_quotes and sits 0.74% below its 52-week high per "
    "get_indicators; opening a starter position."
)


def tool_call(name: str, arguments=None, *, call_id="c1") -> ProviderResponse:
    return ProviderResponse(
        tool_calls=(ToolCall(id=call_id, name=name, arguments=arguments or {}),),
        input_tokens=500,
        output_tokens=40,
    )


@pytest.fixture
def ctx(snapshot, moderate_limits, meta) -> ToolContext:
    sink = SimulatedOrderSink(
        limits=moderate_limits,
        quotes=snapshot.quotes,
        meta=meta,
        universe=frozenset(meta),
        account=AccountState(
            cash=Decimal("100000"),
            positions=(),
            peak_equity=Decimal("100000"),
            starting_cash=Decimal("100000"),
        ),
    )
    return ToolContext(
        snapshot=snapshot,
        market=SnapshotMarketData(snapshot),
        limits=moderate_limits,
        sink=sink,
        universe=frozenset(meta),
        meta=meta,
    )


def tool_outputs(outcome: loop.RunOutcome) -> list[dict]:
    """Just the tool-result entries, in order."""
    return [entry for entry in outcome.transcript if entry["role"] == "tool"]


def first_output(outcome: loop.RunOutcome) -> dict:
    return tool_outputs(outcome)[0]["content"]


def run(ctx: ToolContext, responses) -> loop.RunOutcome:
    return loop.run(
        ctx,
        ScriptedProvider(responses),
        system_prompt="You are a test agent.",
        user_prompt="Trade.",
        max_tool_calls=12,
        timeout_seconds=90,
    )


class TestHappyPath:
    def test_read_then_trade_then_finish(self, ctx):
        outcome = run(
            ctx,
            [
                tool_call("get_account"),
                tool_call("get_quotes", {"tickers": ["SPY", "QQQ"]}),
                tool_call("get_indicators", {"ticker": "SPY"}),
                tool_call(
                    "propose_order",
                    {"ticker": "SPY", "side": "buy", "qty": 10, "reason": GOOD_REASON},
                ),
                tool_call("finish_run", {"summary": "Opened a 10-share SPY position."}),
            ],
        )
        assert outcome.stop_reason == StopReason.FINISHED
        assert outcome.orders_proposed == 1
        assert outcome.orders_accepted == 1
        assert outcome.tool_calls == 5
        assert "SPY" in outcome.summary
        assert outcome.cost_usd == Decimal("0")  # scripted model is free

    def test_doing_nothing_is_a_valid_run(self, ctx):
        outcome = run(
            ctx,
            [
                tool_call("get_account"),
                tool_call("finish_run", {"summary": "Nothing has changed; holding steady."}),
            ],
        )
        assert outcome.stop_reason == StopReason.FINISHED
        assert outcome.orders_proposed == 0

    def test_transcript_records_every_tool_result(self, ctx):
        outcome = run(
            ctx, [tool_call("get_account"), tool_call("finish_run", {"summary": "Done here."})]
        )
        roles = [entry["role"] for entry in outcome.transcript]
        assert roles[0] == "system"
        assert roles.count("tool") == 2
        assert tool_outputs(outcome)[0]["tool_name"] == "get_account"


class TestRejectionRecovery:
    def test_oversized_order_is_rejected_with_a_usable_hint(self, ctx):
        outcome = run(
            ctx,
            [
                tool_call(
                    "propose_order",
                    {"ticker": "SPY", "side": "buy", "qty": 100, "reason": GOOD_REASON},
                ),
                tool_call("finish_run", {"summary": "Gave up after the rejection."}),
            ],
        )
        rejection = first_output(outcome)
        assert rejection["accepted"] is False
        assert "max_position_pct" in rejection["rules_broken"]
        assert "At most 30 more share(s)" in rejection["message"]
        assert outcome.orders_accepted == 0

    def test_agent_can_revise_within_the_same_run(self, ctx):
        outcome = run(
            ctx,
            [
                tool_call(
                    "propose_order",
                    {"ticker": "SPY", "side": "buy", "qty": 100, "reason": GOOD_REASON},
                ),
                tool_call(
                    "propose_order",
                    {"ticker": "SPY", "side": "buy", "qty": 20, "reason": GOOD_REASON},
                    call_id="c2",
                ),
                tool_call("finish_run", {"summary": "Resized to fit the 15% cap."}),
            ],
        )
        assert outcome.orders_proposed == 2
        assert outcome.orders_accepted == 1

    def test_second_buy_sees_the_first_one_s_cash(self, ctx):
        """Two buys in a run must not spend the same money twice."""
        outcome = run(
            ctx,
            [
                tool_call(
                    "propose_order",
                    {"ticker": "SPY", "side": "buy", "qty": 25, "reason": GOOD_REASON},
                ),
                tool_call(
                    "propose_order",
                    {"ticker": "QQQ", "side": "buy", "qty": 25, "reason": GOOD_REASON},
                    call_id="c2",
                ),
                tool_call("finish_run", {"summary": "Two positions opened."}),
            ],
        )
        assert outcome.orders_accepted == 2
        state = ctx.sink.state
        assert state.cash < Decimal("100000")
        assert {p.symbol for p in state.positions} == {"SPY", "QQQ"}
        assert state.trades_this_run == 2


class TestBounds:
    def test_tool_budget_stops_the_run(self, ctx):
        outcome = loop.run(
            ctx,
            ScriptedProvider([tool_call("get_account") for _ in range(10)]),
            system_prompt="s",
            user_prompt="u",
            max_tool_calls=3,
            timeout_seconds=90,
        )
        assert outcome.stop_reason == StopReason.TOOL_BUDGET
        assert outcome.tool_calls == 3

    def test_timeout_stops_the_run(self, ctx):
        ticks = iter([0, 1, 200, 300])

        outcome = loop.run(
            ctx,
            ScriptedProvider([tool_call("get_account") for _ in range(5)]),
            system_prompt="s",
            user_prompt="u",
            max_tool_calls=12,
            timeout_seconds=90,
            clock=lambda: next(ticks),
        )
        assert outcome.stop_reason == StopReason.TIMEOUT

    def test_prose_gets_one_nudge_then_the_run_ends(self, ctx):
        outcome = run(
            ctx,
            [
                ProviderResponse(
                    text="I think we should buy SPY.", input_tokens=10, output_tokens=5
                ),
                ProviderResponse(text="Still thinking.", input_tokens=10, output_tokens=5),
            ],
        )
        assert outcome.stop_reason == StopReason.NO_TOOL_CALL
        nudges = [m for m in outcome.transcript if m["role"] == "user"]
        assert len(nudges) == 2
        assert "tool call" in nudges[1]["content"]


class TestToolValidation:
    def test_unknown_tool_returns_an_error_not_an_exception(self, ctx):
        outcome = run(
            ctx,
            [tool_call("get_the_news"), tool_call("finish_run", {"summary": "Could not proceed."})],
        )
        assert "Unknown tool" in first_output(outcome)["error"]
        assert outcome.invalid_calls == 1

    def test_malformed_arguments_are_reported_back(self, ctx):
        outcome = run(
            ctx,
            [
                tool_call("propose_order", {"ticker": "SPY", "side": "sideways", "qty": 1}),
                tool_call("finish_run", {"summary": "Fixing my arguments next time."}),
            ],
        )
        content = first_output(outcome)
        assert content["error"] == "Invalid arguments."
        assert outcome.invalid_calls == 1

    def test_screen_universe_never_returns_excluded_sectors(self, snapshot, moderate_limits, meta):
        from dataclasses import replace

        limits = replace(moderate_limits, excluded_sectors=("energy",))
        sink = SimulatedOrderSink(
            limits=limits,
            quotes=snapshot.quotes,
            meta=meta,
            universe=frozenset(meta),
            account=AccountState(cash=Decimal("100000"), peak_equity=Decimal("100000")),
        )
        ctx = ToolContext(
            snapshot=snapshot,
            market=SnapshotMarketData(snapshot),
            limits=limits,
            sink=sink,
            universe=frozenset(meta),
            meta=meta,
        )
        outcome = run(
            ctx,
            [
                tool_call("screen_universe", {}),
                tool_call("finish_run", {"summary": "Screened the universe."}),
            ],
        )
        matches = first_output(outcome)["matches"]
        assert matches
        assert all(row["sector"] != "energy" for row in matches)

    def test_get_account_reports_weights_and_remaining_trades(
        self, snapshot, moderate_limits, meta
    ):
        sink = SimulatedOrderSink(
            limits=moderate_limits,
            quotes=snapshot.quotes,
            meta=meta,
            universe=frozenset(meta),
            account=AccountState(
                cash=Decimal("50000"),
                positions=(PositionState("SPY", 100, Decimal("450")),),
                peak_equity=Decimal("120000"),
            ),
        )
        ctx = ToolContext(
            snapshot=snapshot,
            market=SnapshotMarketData(snapshot),
            limits=moderate_limits,
            sink=sink,
            universe=frozenset(meta),
            meta=meta,
        )
        outcome = run(
            ctx, [tool_call("get_account"), tool_call("finish_run", {"summary": "Checked in."})]
        )
        account = first_output(outcome)
        assert account["equity"] == "100000.0000"
        assert account["positions"][0]["weight_pct"] == "50.00"
        assert account["trades_remaining_this_run"] == 4
        assert account["drawdown_pct"] == "16.67"


class TestRuleBasedProvider:
    def test_it_actually_trades_against_the_tools(self, ctx):
        outcome = loop.run(
            ctx,
            RuleBasedProvider(max_orders=2),
            system_prompt="s",
            user_prompt="u",
            max_tool_calls=12,
            timeout_seconds=90,
        )
        assert outcome.stop_reason == StopReason.FINISHED
        assert outcome.orders_proposed >= 1
        assert outcome.orders_accepted >= 1
        assert all("RSI(14)" in proposal.reason for proposal, _ in ctx.sink.submissions)
