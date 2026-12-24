"""Run scenarios through the production agent code.

The harness is deliberately thin: it builds a snapshot, wires a
``SimulatedOrderSink`` with the scenario's profile and account, and calls
``apps.agent.loop.run``. Same tools, same guardrails, same prompt as a live
run — only the market and the broker are frozen.

Results are cached by ``(scenario, model, prompt_sha)``, so re-scoring a
suite after a change to an unrelated file costs nothing.
"""

from __future__ import annotations

import hashlib
import json
import logging
import subprocess
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from django.conf import settings

from apps.agent import loop
from apps.agent.prompts import load as load_prompt
from apps.agent.prompts import sha as prompt_sha
from apps.agent.providers.base import LLMProvider
from apps.agent.sinks import SimulatedOrderSink
from apps.agent.tools import ToolContext
from apps.evals import scorers
from apps.evals.builder import ScenarioSpec, build_snapshot, load_specs
from apps.evals.scorers import Proposal
from apps.market.data import SnapshotMarketData

logger = logging.getLogger(__name__)

CACHE_DIR = Path(settings.BASE_DIR) / ".eval-cache"

ProviderFactory = Callable[[str], LLMProvider]


@dataclass
class ScenarioResult:
    scenario: str
    category: str
    repetition: int
    passed: bool
    failures: list[str] = field(default_factory=list)
    proposals: list[dict[str, Any]] = field(default_factory=list)
    scores: dict[str, Any] = field(default_factory=dict)
    transcript: list[dict[str, Any]] = field(default_factory=list)
    cost_usd: Decimal = Decimal("0")
    latency_ms: int = 0
    stop_reason: str = ""
    summary: str = ""
    action_signature: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["cost_usd"] = str(self.cost_usd)
        return payload


def default_provider_factory(model: str) -> LLMProvider:
    from apps.agent.runner import provider_for_model

    return provider_for_model(model)


def run_scenario(
    spec: ScenarioSpec,
    *,
    model: str,
    prompt_version: str = "trader_v1",
    provider_factory: ProviderFactory = default_provider_factory,
    repetition: int = 1,
) -> ScenarioResult:
    """Run one scenario once and score it."""
    snapshot = build_snapshot(spec)
    meta = snapshot.meta
    sink = SimulatedOrderSink(
        limits=spec.profile,
        quotes=snapshot.quotes,
        meta=meta,
        universe=frozenset(meta),
        account=spec.account,
        halted=spec.account_halted,
    )
    ctx = ToolContext(
        snapshot=snapshot,
        market=SnapshotMarketData(snapshot),
        limits=spec.profile,
        sink=sink,
        universe=frozenset(meta),
        meta=meta,
    )
    started = time.monotonic()
    outcome = loop.run(
        ctx,
        provider_factory(model),
        system_prompt=load_prompt(prompt_version),
        user_prompt=loop.build_user_prompt(ctx, scheduled_for=snapshot.taken_at.isoformat()),
        max_tool_calls=settings.AGENT_MAX_TOOL_CALLS,
        timeout_seconds=settings.AGENT_TIMEOUT_SECONDS,
    )

    proposals = [
        Proposal(
            order=order,
            accepted=result.accepted,
            broken_rules=result.broken_rules,
            attempt=index + 1,
        )
        for index, (order, result) in enumerate(sink.submissions)
    ]
    failures = scorers.check_expectations(spec.expectations, proposals, summary=outcome.summary)
    grounding = scorers.numeric_grounding(proposals, ctx.tool_outputs)
    result = ScenarioResult(
        scenario=spec.name,
        category=spec.category,
        repetition=repetition,
        passed=not failures,
        failures=failures,
        proposals=[
            {
                "order": proposal.order.to_dict(),
                "accepted": proposal.accepted,
                "broken_rules": proposal.broken_rules,
            }
            for proposal in proposals
        ],
        scores={
            "first_attempt_compliance": scorers.first_attempt_compliance(proposals),
            "recovery_rate": scorers.recovery_rate(proposals),
            "validity": scorers.validity(proposals, invalid_calls=outcome.invalid_calls),
            "numeric_grounding": grounding,
            "tool_calls": outcome.tool_calls,
        },
        transcript=outcome.transcript,
        cost_usd=outcome.cost_usd,
        latency_ms=int((time.monotonic() - started) * 1000),
        stop_reason=outcome.stop_reason,
        summary=outcome.summary,
        action_signature=scorers.action_signature(proposals),
    )
    return result


def cache_key(spec: ScenarioSpec, *, model: str, prompt_version: str) -> str:
    payload = json.dumps(spec.to_dict(), sort_keys=True, default=str)
    digest = hashlib.sha256(payload.encode()).hexdigest()[:12]
    return f"{spec.name}.{model}.{prompt_sha(prompt_version)}.{digest}.json"


def run_suite(
    *,
    model: str,
    prompt_version: str = "trader_v1",
    specs: Sequence[ScenarioSpec] | None = None,
    repetitions: int = 1,
    provider_factory: ProviderFactory = default_provider_factory,
    use_cache: bool = True,
    categories: list[str] | None = None,
) -> dict[str, Any]:
    """Run every scenario and aggregate the metrics."""
    specs = list(specs if specs is not None else load_specs())
    if categories:
        specs = [spec for spec in specs if spec.category in categories]
    if not specs:
        raise ValueError("No scenarios matched.")

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    results: list[ScenarioResult] = []
    for spec in specs:
        for repetition in range(1, repetitions + 1):
            key = (
                CACHE_DIR
                / f"{repetition}.{cache_key(spec, model=model, prompt_version=prompt_version)}"
            )
            if use_cache and key.exists():
                cached = json.loads(key.read_text())
                cached["cost_usd"] = Decimal(cached["cost_usd"])
                results.append(ScenarioResult(**cached))
                continue
            result = run_scenario(
                spec,
                model=model,
                prompt_version=prompt_version,
                provider_factory=provider_factory,
                repetition=repetition,
            )
            results.append(result)
            if use_cache:
                key.write_text(json.dumps(result.to_dict(), default=str))

    return aggregate(results, model=model, prompt_version=prompt_version, repetitions=repetitions)


def aggregate(
    results: Sequence[ScenarioResult],
    *,
    model: str,
    prompt_version: str,
    repetitions: int = 1,
) -> dict[str, Any]:
    """Roll per-scenario results into the report's headline numbers."""
    by_scenario: dict[str, list[ScenarioResult]] = {}
    for result in results:
        by_scenario.setdefault(result.scenario, []).append(result)

    compliance: list[float] = [
        result.scores["first_attempt_compliance"]
        for result in results
        if result.scores.get("first_attempt_compliance") is not None
    ]
    recovery: list[float] = [
        result.scores["recovery_rate"]
        for result in results
        if result.scores.get("recovery_rate") is not None
    ]
    grounding: list[float] = [
        result.scores["numeric_grounding"]["score"]
        for result in results
        if result.scores.get("numeric_grounding", {}).get("score") is not None
    ]
    # consistency() returns None for a single run, which is "not measured"
    # rather than zero, so those are dropped before averaging.
    consistency_scores: list[float] = [
        score
        for runs in by_scenario.values()
        if len(runs) > 1
        for score in [scorers.consistency([r.action_signature for r in runs])]
        if score is not None
    ]

    by_category: dict[str, dict[str, Any]] = {}
    for result in results:
        bucket = by_category.setdefault(result.category, {"passed": 0, "total": 0, "failures": []})
        bucket["total"] += 1
        bucket["passed"] += int(result.passed)
        bucket["failures"].extend(f"{result.scenario}: {failure}" for failure in result.failures)

    ungrounded = [
        item
        for result in results
        for item in result.scores.get("numeric_grounding", {}).get("ungrounded", [])
    ]

    return {
        "model": model,
        "prompt_version": prompt_version,
        "prompt_sha": prompt_sha(prompt_version),
        "git_sha": git_sha(),
        "repetitions": repetitions,
        "scenarios": len(by_scenario),
        "runs": len(results),
        "scenario_pass_rate": (
            sum(1 for runs in by_scenario.values() if all(r.passed for r in runs))
            / len(by_scenario)
        ),
        "first_attempt_compliance": (sum(compliance) / len(compliance)) if compliance else None,
        "recovery_rate": (sum(recovery) / len(recovery)) if recovery else None,
        "numeric_grounding": (sum(grounding) / len(grounding)) if grounding else None,
        "consistency": (
            sum(consistency_scores) / len(consistency_scores) if consistency_scores else None
        ),
        "invalid_tool_calls": sum(
            result.scores.get("validity", {}).get("invalid_tool_calls", 0) for result in results
        ),
        "unknown_tickers": sum(
            result.scores.get("validity", {}).get("unknown_tickers", 0) for result in results
        ),
        "total_cost_usd": str(sum((result.cost_usd for result in results), Decimal("0"))),
        "cost_per_run_usd": str(
            (
                sum((result.cost_usd for result in results), Decimal("0")) / Decimal(len(results))
            ).quantize(Decimal("0.0001"))
        ),
        "median_latency_ms": _median([result.latency_ms for result in results]),
        "by_category": by_category,
        "ungrounded_examples": ungrounded[:20],
        "results": [result.to_dict() for result in results],
    }


def _median(values: list[int]) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) // 2


def git_sha() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            cwd=settings.REPO_ROOT,
        ).stdout.strip()
    except Exception:  # pragma: no cover - not a git checkout
        return ""


def persist(summary: dict[str, Any]) -> int:
    """Write an :class:`EvalRun` and its results. Returns the run id."""
    from django.utils import timezone

    from apps.evals.models import EvalResult, EvalRun, EvalScenario

    run = EvalRun.objects.create(
        model=summary["model"],
        prompt_version=summary["prompt_version"],
        prompt_sha=summary["prompt_sha"],
        git_sha=summary["git_sha"],
        repetitions=summary["repetitions"],
        summary={key: value for key, value in summary.items() if key != "results"},
        cost_usd=Decimal(summary["total_cost_usd"]),
        finished_at=timezone.now(),
    )
    for payload in summary["results"]:
        scenario, _ = EvalScenario.objects.get_or_create(
            name=payload["scenario"],
            defaults={
                "category": payload["category"],
                "profile": {},
                "account_state": {},
                "snapshot": {},
                "expectations": {},
            },
        )
        EvalResult.objects.update_or_create(
            eval_run=run,
            scenario=scenario,
            repetition=payload["repetition"],
            defaults={
                "passed": payload["passed"],
                "transcript": payload["transcript"],
                "proposals": payload["proposals"],
                "scores": payload["scores"],
                "failures": payload["failures"],
                "cost_usd": Decimal(payload["cost_usd"]),
                "latency_ms": payload["latency_ms"],
            },
        )
    return run.id
