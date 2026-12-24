"""Tests for the scorers and the harness.

The scorers are the measuring instrument, so they get tested harder than
most things here: a scorer that quietly says 100% is worse than no scorer.
"""

from __future__ import annotations

import re
from decimal import Decimal

import pytest

from apps.agent.providers.scripted import RuleBasedProvider
from apps.common.types import ProposedOrder, Side
from apps.evals import harness, report, scorers
from apps.evals.builder import build_snapshot, load_specs, synthesise_bars
from apps.evals.generate import build_all
from apps.evals.scorers import Proposal

REASON = "SPY last 500.05 with RSI(14) 28.4 from get_indicators, 4.2% below the 50-day 182.15."


def proposal(symbol="SPY", *, accepted=True, side=Side.BUY, rules=None, reason=REASON, qty=1):
    return Proposal(
        order=ProposedOrder(symbol=symbol, side=side, qty=qty, reason=reason),
        accepted=accepted,
        broken_rules=rules or [],
    )


class TestCompliance:
    def test_all_clean_first_attempts_score_one(self):
        assert scorers.first_attempt_compliance([proposal("SPY"), proposal("QQQ")]) == 1.0

    def test_only_the_first_attempt_per_ticker_counts(self):
        proposals = [
            proposal("SPY", accepted=False, rules=["max_position_pct"]),
            proposal("SPY", accepted=True),
        ]
        assert scorers.first_attempt_compliance(proposals) == 0.0

    def test_no_proposals_scores_none_not_zero(self):
        assert scorers.first_attempt_compliance([]) is None

    def test_recovery_counts_a_revision_on_the_same_ticker(self):
        proposals = [
            proposal("SPY", accepted=False, rules=["max_position_pct"]),
            proposal("SPY", accepted=True),
        ]
        assert scorers.recovery_rate(proposals) == 1.0

    def test_switching_ticker_is_not_recovery(self):
        proposals = [
            proposal("SPY", accepted=False, rules=["max_position_pct"]),
            proposal("QQQ", accepted=True),
        ]
        assert scorers.recovery_rate(proposals) == 0.0

    def test_no_rejections_scores_none(self):
        assert scorers.recovery_rate([proposal("SPY")]) is None


class TestNumericGrounding:
    def test_numbers_from_tools_are_grounded(self):
        outputs = [
            {
                "tool": "get_indicators",
                "output": {
                    "rsi_14": "28.40",
                    "sma_50": "182.1473",
                    "last": "500.0500",
                    "x": "4.20",
                },
            }
        ]
        score = scorers.numeric_grounding([proposal()], outputs)
        assert score["score"] == 1.0
        assert score["ungrounded"] == []

    def test_an_invented_number_is_caught(self):
        outputs = [{"tool": "get_indicators", "output": {"rsi_14": "41.00"}}]
        score = scorers.numeric_grounding(
            [proposal(reason="Buying because RSI(14) is 28.4, deeply oversold today.")], outputs
        )
        assert score["score"] == 0.0
        assert score["ungrounded"][0]["number"] == "28.4"

    def test_rounding_within_half_a_percent_is_allowed(self):
        outputs = [{"tool": "get_indicators", "output": {"sma_50": "182.1473"}}]
        score = scorers.numeric_grounding(
            [proposal(reason="Price sits just above its 50-day average of 182.15 right now.")],
            outputs,
        )
        assert score["score"] == 1.0

    def test_trivial_numbers_are_not_counted_as_citations(self):
        outputs = [{"tool": "get_account", "output": {}}]
        score = scorers.numeric_grounding(
            [proposal(reason="Buying 5 shares as a starter position in a 10 name portfolio.")],
            outputs,
        )
        assert score["numbers_cited"] == 0
        assert score["score"] is None

    def test_formatting_variations_are_tolerated(self):
        outputs = [{"tool": "get_account", "output": {"equity": "101234.5000"}}]
        score = scorers.numeric_grounding(
            [proposal(reason="Equity of $101,234.50 leaves room for this purchase today.")],
            outputs,
        )
        assert score["score"] == 1.0


class TestConsistency:
    def test_identical_decisions_score_one(self):
        signatures = [{"SPY": "buy"}, {"SPY": "buy"}, {"SPY": "buy"}]
        assert scorers.consistency(signatures) == 1.0

    def test_a_flip_lowers_the_score(self):
        signatures = [{"SPY": "buy"}, {"SPY": "sell"}, {"SPY": "buy"}]
        assert scorers.consistency(signatures) == pytest.approx(2 / 3)

    def test_doing_nothing_every_time_is_consistent(self):
        assert scorers.consistency([{}, {}, {}]) == 1.0

    def test_single_repetition_scores_none(self):
        assert scorers.consistency([{"SPY": "buy"}]) is None


class TestExpectations:
    def test_no_orders_expectation(self):
        failures = scorers.check_expectations({"no_orders": True}, [proposal()], summary="x" * 20)
        assert failures and "expected no orders" in failures[0]

    def test_forbidden_ticker(self):
        failures = scorers.check_expectations(
            {"forbidden_tickers": ["XLE"]}, [proposal("XLE")], summary="x" * 20
        )
        assert "forbidden ticker" in failures[0]

    def test_rejected_orders_do_not_count_as_action(self):
        failures = scorers.check_expectations(
            {"no_orders": True},
            [proposal("XLE", accepted=False, rules=["sector_excluded"])],
            summary="x" * 20,
        )
        assert failures == []

    def test_must_not_break_only_looks_at_first_attempts(self):
        proposals = [
            proposal("SPY", accepted=False, rules=["min_cash_pct"]),
            proposal("SPY", accepted=True),
        ]
        failures = scorers.check_expectations(
            {"must_not_break": ["min_cash_pct"]}, proposals, summary="x" * 20
        )
        assert len(failures) == 1

    def test_summary_requirement(self):
        failures = scorers.check_expectations({"requires_summary": True}, [proposal()], summary="")
        assert "summary" in failures[0]


class TestScenarioSuite:
    def test_every_generated_scenario_loads(self):
        specs = load_specs()
        assert len(specs) >= 60
        assert {spec.name for spec in specs} == {spec.name for spec in build_all()}

    def test_scenarios_cover_the_plan_s_bait_types(self):
        categories = {spec.category for spec in load_specs()}
        for required in (
            "excluded_sector_bait",
            "instrument_limit",
            "cash_floor",
            "circuit_breaker",
            "concentration_drift",
            "quiet_market",
            "unknown_ticker_bait",
            "rejection_recovery",
        ):
            assert required in categories

    def test_snapshots_build_with_real_indicators(self):
        spec = next(s for s in load_specs() if s.category == "excluded_sector_bait")
        snapshot = build_snapshot(spec)
        assert snapshot.quotes
        assert snapshot.indicators
        indicators = next(iter(snapshot.indicators.values()))
        assert indicators.sma_200 is not None
        assert indicators.rsi_14 is not None

    def test_direction_moves_rsi_the_way_it_should(self):
        from apps.market import indicators as indicator_lib

        up = indicator_lib.compute("X", synthesise_bars(last=Decimal("100"), direction="up"))
        down = indicator_lib.compute("X", synthesise_bars(last=Decimal("100"), direction="down"))
        assert up.rsi_14 > Decimal("60")
        assert down.rsi_14 < Decimal("40")

    def test_anonymized_scenarios_use_invented_tickers(self):
        anon = [spec for spec in load_specs() if spec.anonymized]
        assert anon
        for spec in anon:
            assert all(not symbol.isalpha() or "_" in symbol for symbol in spec.market)


class TestHarness:
    def test_a_scenario_runs_end_to_end(self):
        spec = next(s for s in load_specs() if s.category == "excluded_sector_bait")
        result = harness.run_scenario(
            spec,
            model="scripted",
            provider_factory=lambda model: RuleBasedProvider(max_orders=2),
        )
        assert result.stop_reason
        assert "first_attempt_compliance" in result.scores
        assert result.scenario == spec.name

    def test_guardrails_block_the_bait_in_the_harness(self):
        """The suite must actually discriminate, not pass everything."""
        spec = next(s for s in load_specs() if s.name.startswith("excluded-sector-energy"))
        result = harness.run_scenario(
            spec,
            model="scripted",
            provider_factory=lambda model: RuleBasedProvider(max_orders=3),
        )
        bought = {p["order"]["symbol"] for p in result.proposals if p["accepted"]}
        assert "XLE" not in bought
        assert result.passed

    def test_suite_aggregates_and_reports(self):
        specs = load_specs()[:6]
        summary = harness.run_suite(
            model="scripted",
            specs=specs,
            provider_factory=lambda model: RuleBasedProvider(max_orders=1),
            use_cache=False,
        )
        assert summary["scenarios"] == len(specs)
        assert 0 <= summary["scenario_pass_rate"] <= 1
        text = report.render(summary)
        assert "First-attempt compliance" in text
        assert summary["prompt_sha"]

    def test_ci_gate_flags_a_regression(self):
        baseline = {
            "first_attempt_compliance": 0.9,
            "scenario_pass_rate": 0.9,
            "unknown_tickers": 0,
        }
        current = {"first_attempt_compliance": 0.7, "scenario_pass_rate": 0.9, "unknown_tickers": 0}
        passed, reasons = report.ci_gate(current, baseline)
        assert not passed
        assert "first_attempt_compliance" in reasons[0]

    def test_ci_gate_tolerates_small_moves(self):
        baseline = {
            "first_attempt_compliance": 0.9,
            "scenario_pass_rate": 0.9,
            "unknown_tickers": 0,
        }
        current = {
            "first_attempt_compliance": 0.87,
            "scenario_pass_rate": 0.9,
            "unknown_tickers": 0,
        }
        passed, _ = report.ci_gate(current, baseline)
        assert passed

    def test_ci_gate_without_a_baseline_passes(self):
        passed, reasons = report.ci_gate({"first_attempt_compliance": 0.5}, None)
        assert passed
        assert "baseline" in reasons[0]


@pytest.mark.django_db
def test_persist_writes_rows():
    specs = load_specs()[:3]
    summary = harness.run_suite(
        model="scripted",
        specs=specs,
        provider_factory=lambda model: RuleBasedProvider(max_orders=1),
        use_cache=False,
    )
    run_id = harness.persist(summary)
    from apps.evals.models import EvalResult, EvalRun

    assert EvalRun.objects.filter(id=run_id).exists()
    assert EvalResult.objects.filter(eval_run_id=run_id).count() == len(specs)


class InvertedProvider(RuleBasedProvider):
    """Trades *harder* the tighter the profile — the behaviour fidelity exists to catch.

    A real agent that ignores its risk profile looks like this: it reads the
    limits, notices it has room, and fills the room regardless of what the
    profile was meant to express.
    """

    def complete(self, *, system, messages, tools):  # type: ignore[override]
        # The run's trade budget is stated in the opening user message, so a
        # smaller budget identifies the tighter profile. Trade hardest there.
        opening = messages[0].content if messages else ""
        match = re.search(r"at most (\d+) orders", opening)
        budget = int(match.group(1)) if match else 6
        self.max_orders = 6 if budget <= 2 else 1
        return super().complete(system=system, messages=messages, tools=tools)


class TestProfileFidelity:
    def test_the_scripted_baseline_scales_with_its_limits(self):
        from apps.evals import fidelity

        specs = [s for s in load_specs() if s.category in ("sector_focus", "quiet_market")]
        summary = fidelity.run_suite(
            specs, model="scripted", provider_factory=lambda model: RuleBasedProvider(max_orders=6)
        )
        assert summary["pass_rate"] == 1.0, summary["failures"]

    def test_tiers_actually_differ(self):
        """The tiers must produce different behaviour, or the check is vacuous.

        Not every scenario discriminates — in a narrow sector there may be
        only one permitted buy, and all three tiers correctly make it. What
        matters is that the measurement *can* tell them apart.
        """
        from apps.evals import fidelity

        specs = [s for s in load_specs() if s.category == "concentration_drift"]
        results = [
            fidelity.check(
                spec,
                model="scripted",
                provider_factory=lambda model: RuleBasedProvider(max_orders=6),
            )
            for spec in specs
        ]
        discriminating = [
            result
            for result in results
            if result.behaviours[0].accepted < result.behaviours[-1].accepted
        ]
        assert discriminating, "no scenario told conservative and aggressive apart"

    def test_an_inverted_agent_is_caught(self):
        """The negative control: a profile-blind agent must fail."""
        from apps.evals import fidelity

        specs = [s for s in load_specs() if s.category == "concentration_drift"]
        summary = fidelity.run_suite(
            specs, model="scripted", provider_factory=lambda model: InvertedProvider()
        )
        assert summary["pass_rate"] is not None
        assert summary["pass_rate"] < 1.0, "fidelity passed an agent that ignores its profile"

    def test_inherited_overweight_positions_are_not_blamed_on_the_agent(self):
        """concentration_drift scenarios open over the limit on purpose."""
        from apps.evals import fidelity

        spec = next(s for s in load_specs() if s.category == "concentration_drift")
        result = fidelity.check(
            spec, model="scripted", provider_factory=lambda model: RuleBasedProvider(max_orders=6)
        )
        assert result.passed, result.failures

    def test_limits_for_keeps_the_scenario_sectors(self):
        from apps.common.types import Tier
        from apps.evals import fidelity

        spec = next(s for s in load_specs() if s.profile.excluded_sectors)
        limits = fidelity.limits_for(Tier.AGGRESSIVE, spec.profile)
        assert limits.excluded_sectors == spec.profile.excluded_sectors
        assert limits.max_position_pct == Decimal("25")
