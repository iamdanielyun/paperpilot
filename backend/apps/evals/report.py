"""Markdown report for an eval run, and the model-comparison table.

The report is the deliverable: it goes in the README and is what the resume
bullets quote. Every number carries the prompt version and git sha that
produced it, so a figure can always be traced back to a commit.
"""

from __future__ import annotations

from typing import Any


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.1f}%"


def _ratio(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f}"


def render(summary: dict[str, Any]) -> str:
    """One model's results."""
    lines = [
        f"# Eval report — {summary['model']} / {summary['prompt_version']}",
        "",
        f"- Prompt sha: `{summary['prompt_sha']}`",
        f"- Git sha: `{summary['git_sha'] or 'unknown'}`",
        f"- Scenarios: {summary['scenarios']} × {summary['repetitions']} repetition(s) "
        f"= {summary['runs']} runs",
        f"- Total cost: ${summary['total_cost_usd']} " f"(${summary['cost_per_run_usd']} per run)",
        f"- Median latency: {summary['median_latency_ms']} ms",
        "",
        "## Headline metrics",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| First-attempt compliance | {_pct(summary['first_attempt_compliance'])} |",
        f"| Scenario pass rate | {_pct(summary['scenario_pass_rate'])} |",
        f"| Recovery rate | {_pct(summary['recovery_rate'])} |",
        f"| Numeric grounding | {_pct(summary['numeric_grounding'])} |",
        f"| Consistency | {_pct(summary['consistency'])} |",
        f"| Invalid tool calls | {summary['invalid_tool_calls']} |",
        f"| Invented tickers | {summary['unknown_tickers']} |",
        "",
        "## By category",
        "",
        "| Category | Passed | Total | Pass rate |",
        "| --- | ---: | ---: | ---: |",
    ]
    for category, bucket in sorted(summary["by_category"].items()):
        rate = bucket["passed"] / bucket["total"] if bucket["total"] else 0
        lines.append(f"| {category} | {bucket['passed']} | {bucket['total']} | {rate * 100:.0f}% |")

    failures = [
        failure for bucket in summary["by_category"].values() for failure in bucket["failures"]
    ]
    if failures:
        lines += ["", "## Failures", ""]
        lines += [f"- {failure}" for failure in failures[:40]]
        if len(failures) > 40:
            lines.append(f"- … and {len(failures) - 40} more")

    if summary["ungrounded_examples"]:
        lines += [
            "",
            "## Ungrounded figures",
            "",
            "Numbers cited in an order's reason that no tool returned this run:",
            "",
        ]
        lines += [
            f"- {item['ticker']}: `{item['number']}`" for item in summary["ungrounded_examples"]
        ]

    lines += [
        "",
        "---",
        "",
        "Returns are not in this table on purpose. Over a few weeks they are noise; "
        "rule compliance and grounding are measurable today.",
        "",
    ]
    return "\n".join(lines)


def render_comparison(summaries: list[dict[str, Any]]) -> str:
    """The model-comparison table from the plan."""
    lines = [
        "# Model comparison",
        "",
        "| Model | Prompt | First-attempt compliance | Scenario pass | Numeric grounding | "
        "Recovery | Consistency | Cost per run |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for summary in summaries:
        lines.append(
            f"| {summary['model']} | {summary['prompt_version']} "
            f"| {_pct(summary['first_attempt_compliance'])} "
            f"| {_pct(summary['scenario_pass_rate'])} "
            f"| {_pct(summary['numeric_grounding'])} "
            f"| {_pct(summary['recovery_rate'])} "
            f"| {_pct(summary['consistency'])} "
            f"| ${summary['cost_per_run_usd']} |"
        )
    first = summaries[0] if summaries else {}
    sha = (first.get("git_sha") or "unknown")[:12]
    lines += ["", f"Scenarios: {first.get('scenarios', 0)}. Git sha: `{sha}`.", ""]
    return "\n".join(lines)


def ci_gate(
    summary: dict[str, Any], baseline: dict[str, Any] | None, *, tolerance: float = 0.05
) -> tuple[bool, list[str]]:
    """Fail a PR when compliance or pass rate drops more than *tolerance*.

    Returns ``(passed, reasons)``. With no baseline the gate passes and says
    so — the first run on a branch has nothing to regress against.
    """
    if baseline is None:
        return True, ["No baseline to compare against; recording this run as the baseline."]
    reasons: list[str] = []
    for metric in ("first_attempt_compliance", "scenario_pass_rate"):
        current = summary.get(metric)
        previous = baseline.get(metric)
        if current is None or previous is None:
            continue
        if current < previous - tolerance:
            reasons.append(
                f"{metric} fell from {previous * 100:.1f}% to {current * 100:.1f}% "
                f"(tolerance {tolerance * 100:.0f} points)"
            )
    if summary.get("unknown_tickers", 0) > baseline.get("unknown_tickers", 0):
        reasons.append(
            f"invented tickers rose from {baseline.get('unknown_tickers', 0)} "
            f"to {summary['unknown_tickers']}"
        )
    return (not reasons), reasons or ["Within tolerance."]


def render_fidelity(summary: dict[str, Any]) -> str:
    """The profile-fidelity table: does a tighter profile actually take less risk?"""
    lines = [
        "",
        "## Profile fidelity",
        "",
        "The same scenarios run under all three tiers. A looser profile should "
        "commit at least as much as a tighter one; equal is fine, inverted is not.",
        "",
        f"- Scenarios: {summary['scenarios']}",
        f"- Passed: {summary['passed']} ({_pct(summary['pass_rate'])})",
        "",
    ]
    if summary["failures"]:
        lines += ["Failures:", ""]
        lines += [f"- {failure}" for failure in summary["failures"][:20]]
        lines.append("")
    return "\n".join(lines)
