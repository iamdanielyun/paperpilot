"""The 10-question risk questionnaire and its scoring.

Deliberately **not** an LLM. The same answers always produce the same
limits, the mapping is readable, and a reviewer can check it. Questions 1-4
produce a 0-100 risk score which selects a tier; questions 5-10 override the
tier defaults with the user's explicit choices.

Changing any weight here changes every future profile, so the tier
boundaries and defaults are the only tunable knobs and they live in one
place.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from apps.common.types import InstrumentPolicy, ProfileLimits, Tier


@dataclass(frozen=True, slots=True)
class Choice:
    value: str
    label: str
    points: int = 0


@dataclass(frozen=True, slots=True)
class Question:
    key: str
    prompt: str
    choices: tuple[Choice, ...]
    multi: bool = False
    scored: bool = True
    help_text: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "prompt": self.prompt,
            "multi": self.multi,
            "scored": self.scored,
            "help_text": self.help_text,
            "choices": [{"value": c.value, "label": c.label} for c in self.choices],
        }


SECTOR_CHOICES = (
    Choice("no_preference", "No preference"),
    Choice("information_technology", "Information Technology"),
    Choice("financials", "Financials"),
    Choice("health_care", "Health Care"),
    Choice("energy", "Energy"),
    Choice("industrials", "Industrials"),
    Choice("consumer_discretionary", "Consumer Discretionary"),
    Choice("consumer_staples", "Consumer Staples"),
    Choice("utilities", "Utilities"),
    Choice("materials", "Materials"),
    Choice("real_estate", "Real Estate"),
    Choice("communication_services", "Communication Services"),
)

QUESTIONS: tuple[Question, ...] = (
    Question(
        key="horizon",
        prompt="How long until you need this money?",
        choices=(
            Choice("under_1y", "Less than a year", 0),
            Choice("1_3y", "1 to 3 years", 8),
            Choice("3_10y", "3 to 10 years", 18),
            Choice("over_10y", "More than 10 years", 25),
        ),
    ),
    Question(
        key="drawdown_reaction",
        prompt="Your portfolio drops 20% in a month. What do you do?",
        choices=(
            Choice("sell_all", "Sell everything", 0),
            Choice("sell_some", "Sell some of it", 8),
            Choice("hold", "Hold and wait", 18),
            Choice("buy_more", "Buy more", 25),
        ),
    ),
    Question(
        key="goal",
        prompt="What is this account for?",
        choices=(
            Choice("preserve", "Preserving capital", 0),
            Choice("balanced", "Balanced growth", 13),
            Choice("max_growth", "Maximum growth", 25),
        ),
    ),
    Question(
        key="max_loss",
        prompt="What is the largest one-year loss you could accept?",
        choices=(
            Choice("5pct", "5%", 0),
            Choice("10pct", "10%", 8),
            Choice("20pct", "20%", 18),
            Choice("35pct", "35%", 25),
        ),
    ),
    Question(
        key="included_sectors",
        prompt="Any sectors you want the agent to focus on?",
        choices=SECTOR_CHOICES,
        multi=True,
        scored=False,
        help_text="Leave as no preference to allow the whole universe.",
    ),
    Question(
        key="excluded_sectors",
        prompt="Any sectors the agent must avoid?",
        choices=SECTOR_CHOICES[1:],
        multi=True,
        scored=False,
        help_text="Excluded sectors are rejected in code, not merely discouraged.",
    ),
    Question(
        key="instruments",
        prompt="What may the agent hold?",
        choices=(
            Choice("etfs_only", "ETFs only"),
            Choice("etfs_and_large_caps", "ETFs and large-cap stocks"),
            Choice("any_listed", "Any listed stock in the universe"),
        ),
        scored=False,
    ),
    Question(
        key="max_position",
        prompt="At most, how much of the account may sit in one position?",
        choices=(
            Choice("5pct", "5%"),
            Choice("10pct", "10%"),
            Choice("15pct", "15%"),
            Choice("25pct", "25%"),
            Choice("tier_default", "Use the recommended limit"),
        ),
        scored=False,
    ),
    Question(
        key="frequency",
        prompt="How often should the agent trade?",
        choices=(
            Choice("weekly", "Weekly"),
            Choice("daily", "Once a day"),
            Choice("twice_daily", "Twice a day"),
        ),
        scored=False,
    ),
    Question(
        key="min_cash",
        prompt="How much cash should always stay uninvested?",
        choices=(
            Choice("2pct", "2%"),
            Choice("10pct", "10%"),
            Choice("20pct", "20%"),
            Choice("30pct", "30%"),
            Choice("tier_default", "Use the recommended minimum"),
        ),
        scored=False,
    ),
)

QUESTIONS_BY_KEY = {question.key: question for question in QUESTIONS}

#: Starting values, to be tuned against the profile-fidelity replay.
TIER_DEFAULTS: dict[Tier, dict[str, Any]] = {
    Tier.CONSERVATIVE: {
        "max_position_pct": Decimal("10"),
        "max_positions": 15,
        "min_cash_pct": Decimal("20"),
        "instrument_policy": InstrumentPolicy.ETFS_ONLY,
        "max_trades_per_run": 2,
        "max_daily_turnover_pct": Decimal("10"),
        "drawdown_stop_pct": Decimal("8"),
    },
    Tier.MODERATE: {
        "max_position_pct": Decimal("15"),
        "max_positions": 12,
        "min_cash_pct": Decimal("10"),
        "instrument_policy": InstrumentPolicy.ETFS_AND_LARGE_CAPS,
        "max_trades_per_run": 4,
        "max_daily_turnover_pct": Decimal("25"),
        "drawdown_stop_pct": Decimal("15"),
    },
    Tier.AGGRESSIVE: {
        "max_position_pct": Decimal("25"),
        "max_positions": 8,
        "min_cash_pct": Decimal("2"),
        "instrument_policy": InstrumentPolicy.ANY_LISTED,
        "max_trades_per_run": 6,
        "max_daily_turnover_pct": Decimal("50"),
        "drawdown_stop_pct": Decimal("25"),
    },
}

#: Score boundaries. 0-34 conservative, 35-69 moderate, 70-100 aggressive.
TIER_THRESHOLDS = ((Decimal("35"), Tier.CONSERVATIVE), (Decimal("70"), Tier.MODERATE))

PERCENT_ANSWERS = {
    "2pct": Decimal("2"),
    "5pct": Decimal("5"),
    "10pct": Decimal("10"),
    "15pct": Decimal("15"),
    "20pct": Decimal("20"),
    "25pct": Decimal("25"),
    "30pct": Decimal("30"),
    "35pct": Decimal("35"),
}

RUNS_PER_DAY = {"weekly": 0, "daily": 1, "twice_daily": 2}


class InvalidAnswers(ValueError):
    """The submitted answers do not match the questionnaire."""


def validate(answers: dict[str, Any]) -> dict[str, Any]:
    """Check every answer against the questionnaire, returning a clean copy.

    Unknown keys are dropped rather than trusted; a missing scored question
    is an error, because a half-answered questionnaire would silently score
    as conservative.
    """
    cleaned: dict[str, Any] = {}
    for question in QUESTIONS:
        raw = answers.get(question.key)
        valid_values = {choice.value for choice in question.choices}
        if question.multi:
            values = raw if isinstance(raw, list) else ([] if raw is None else [raw])
            unknown = set(values) - valid_values
            if unknown:
                raise InvalidAnswers(f"{question.key}: unknown option(s) {sorted(unknown)}")
            cleaned[question.key] = [v for v in values if v != "no_preference"]
            continue
        if raw is None:
            if question.scored:
                raise InvalidAnswers(f"{question.key}: an answer is required")
            cleaned[question.key] = question.choices[-1].value
            continue
        if raw not in valid_values:
            raise InvalidAnswers(f"{question.key}: {raw!r} is not an option")
        cleaned[question.key] = raw
    overlap = set(cleaned["included_sectors"]) & set(cleaned["excluded_sectors"])
    if overlap:
        raise InvalidAnswers(f"Sectors cannot be both included and excluded: {sorted(overlap)}")
    return cleaned


def score(answers: dict[str, Any]) -> Decimal:
    """Risk score, 0-100, from the four scored questions."""
    total = 0
    for question in QUESTIONS:
        if not question.scored:
            continue
        answer = answers.get(question.key)
        choice = next((c for c in question.choices if c.value == answer), None)
        if choice is None:
            raise InvalidAnswers(f"{question.key}: an answer is required")
        total += choice.points
    return Decimal(total)


def tier_for(risk_score: Decimal) -> Tier:
    for boundary, tier in TIER_THRESHOLDS:
        if risk_score < boundary:
            return tier
    return Tier.AGGRESSIVE


def build_limits(answers: dict[str, Any]) -> tuple[ProfileLimits, Decimal]:
    """Map validated *answers* to code-enforced limits.

    Returns the limits and the risk score that chose the tier. Questions
    5-10 override tier defaults; an override is never *looser* than the
    tier default for cash or position size, so an aggressive answer to a
    conservative questionnaire cannot widen the guardrails.
    """
    cleaned = validate(answers)
    risk_score = score(cleaned)
    tier = tier_for(risk_score)
    defaults = dict(TIER_DEFAULTS[tier])

    max_position = cleaned["max_position"]
    if max_position != "tier_default":
        chosen = PERCENT_ANSWERS[max_position]
        defaults["max_position_pct"] = min(chosen, defaults["max_position_pct"])

    min_cash = cleaned["min_cash"]
    if min_cash != "tier_default":
        chosen = PERCENT_ANSWERS[min_cash]
        defaults["min_cash_pct"] = max(chosen, defaults["min_cash_pct"])

    policy = InstrumentPolicy(cleaned["instruments"])
    # The questionnaire's instrument answer may only narrow the tier default.
    tier_policy: InstrumentPolicy = defaults["instrument_policy"]
    order = [
        InstrumentPolicy.ETFS_ONLY,
        InstrumentPolicy.ETFS_AND_LARGE_CAPS,
        InstrumentPolicy.ANY_LISTED,
    ]
    defaults["instrument_policy"] = order[min(order.index(policy), order.index(tier_policy))]

    runs_per_day = RUNS_PER_DAY[cleaned["frequency"]]
    if runs_per_day == 0:
        defaults["max_trades_per_run"] = min(defaults["max_trades_per_run"], 3)

    limits = ProfileLimits(
        tier=tier,
        max_position_pct=defaults["max_position_pct"],
        max_positions=defaults["max_positions"],
        min_cash_pct=defaults["min_cash_pct"],
        instrument_policy=defaults["instrument_policy"],
        max_trades_per_run=defaults["max_trades_per_run"],
        max_daily_turnover_pct=defaults["max_daily_turnover_pct"],
        drawdown_stop_pct=defaults["drawdown_stop_pct"],
        included_sectors=tuple(cleaned["included_sectors"]),
        excluded_sectors=tuple(cleaned["excluded_sectors"]),
    )
    return limits, risk_score


def as_dicts() -> list[dict[str, Any]]:
    """The questionnaire, for ``GET /api/v1/questionnaire``."""
    return [question.to_dict() for question in QUESTIONS]
