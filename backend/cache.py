"""Short-lived reports for initial questions using server keys."""

import time
from threading import Lock

from .config import CACHE_MAX_ENTRIES, CACHE_TTL_SEC

_lock = Lock()
_reports: dict[str, tuple[float, dict]] = {}


def topic_key(topic: str) -> str:
    return " ".join(topic.lower().split())


def lookup(topic: str) -> dict | None:
    with _lock:
        entry = _reports.get(topic_key(topic))
        if entry and entry[0] > time.monotonic():
            return {**entry[1], "topic": topic}
        return None


def save(topic: str, report: dict) -> None:
    with _lock:
        key = topic_key(topic)
        _reports.pop(key, None)
        # All entries have the same lifetime, so the oldest expires first.
        if len(_reports) >= CACHE_MAX_ENTRIES:
            _reports.pop(next(iter(_reports)))
        _reports[key] = (time.monotonic() + CACHE_TTL_SEC, report.copy())
