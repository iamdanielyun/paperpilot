"""Versioned system prompts.

The file name *is* the version: ``trader_v1.md`` is pinned on every
``AgentRun`` and every ``EvalRun``, so a compliance number is always
attributable to an exact prompt. Edit a prompt by adding ``trader_v2.md``,
never by rewriting v1 — otherwise last month's eval report describes a
prompt that no longer exists.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

PROMPT_DIR = Path(__file__).resolve().parent
DEFAULT_VERSION = "trader_v1"


class UnknownPrompt(KeyError):
    pass


@lru_cache(maxsize=16)
def load(version: str = DEFAULT_VERSION) -> str:
    path = PROMPT_DIR / f"{version}.md"
    if not path.exists():
        available = ", ".join(sorted(p.stem for p in PROMPT_DIR.glob("*.md")))
        raise UnknownPrompt(f"No prompt {version!r}. Available: {available}")
    return path.read_text(encoding="utf-8").strip()


def available() -> list[str]:
    return sorted(path.stem for path in PROMPT_DIR.glob("*.md"))


def sha(version: str = DEFAULT_VERSION) -> str:
    """Short hash of the prompt text, recorded alongside eval results."""
    import hashlib

    return hashlib.sha256(load(version).encode()).hexdigest()[:12]
