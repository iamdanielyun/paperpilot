"""Storage for frozen market snapshots.

A snapshot is the evidence behind a decision, so it is written once and
never updated. Locally they land in ``AGENT_SNAPSHOT_DIR``; in production
point that at a mounted volume, or swap ``save``/``load`` for S3/R2 — the
rest of the system only ever handles the key.
"""

from __future__ import annotations

import gzip
import logging
from pathlib import Path

from django.conf import settings

from apps.common.money import decimal_json_loads, dumps
from apps.common.types import Snapshot

logger = logging.getLogger(__name__)


def key_for(account_id: int, scheduled_for) -> str:
    return f"account-{account_id}/{scheduled_for:%Y%m%dT%H%M%SZ}.json.gz"


def _path(key: str) -> Path:
    base = Path(settings.AGENT_SNAPSHOT_DIR)
    path = base / key
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def save(key: str, snapshot: Snapshot) -> str:
    """Persist *snapshot* under *key*. Gzipped: a 30-symbol snapshot with a
    year of bars is a few hundred KB raw, and runs accumulate."""
    path = _path(key)
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write(dumps(snapshot.to_dict()))
    logger.info("Snapshot written to %s (%d bytes)", path, path.stat().st_size)
    return key


def load(key: str) -> Snapshot:
    path = _path(key)
    if not path.exists():
        raise FileNotFoundError(f"No snapshot at {path}")
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return Snapshot.from_dict(decimal_json_loads(handle.read()))


def exists(key: str) -> bool:
    return _path(key).exists()
