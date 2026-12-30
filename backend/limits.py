"""Per-IP concurrency, cooldown and free-tier request limits."""

import threading
import time

from fastapi import HTTPException, Request

from .config import (
    MAX_REQUESTS_PER_WINDOW,
    RATE_LIMIT_COOLDOWN_SEC,
    RATE_LIMIT_WINDOW_SEC,
)

# Per-IP concurrency guard, cooldown, and sliding-window quota for free-tier protection
_RATE_LOCK = threading.Lock()
_ACTIVE_IPS: set[str] = set()
_LAST_REQUEST_AT: dict[str, float] = {}
_IP_REQUEST_TIMESTAMPS: dict[str, list[float]] = {}


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def acquire(ip: str, bypass_quota: bool = False) -> None:
    now = time.monotonic()
    with _RATE_LOCK:
        if ip in _ACTIVE_IPS:
            raise HTTPException(
                status_code=429,
                detail="A research request is already running. Please wait for it to finish.",
            )
        if not bypass_quota:
            last_at = _LAST_REQUEST_AT.get(ip, -RATE_LIMIT_COOLDOWN_SEC)
            remaining = RATE_LIMIT_COOLDOWN_SEC - (now - last_at)
            if remaining > 0:
                raise HTTPException(
                    status_code=429,
                    detail=f"Out of limit: Please wait {int(remaining) + 1}s before sending another follow-up.",
                )

            cutoff = now - RATE_LIMIT_WINDOW_SEC
            recent = [ts for ts in _IP_REQUEST_TIMESTAMPS.get(ip, []) if ts > cutoff]
            if len(recent) >= MAX_REQUESTS_PER_WINDOW:
                oldest_remaining = max(1, int(recent[0] + RATE_LIMIT_WINDOW_SEC - now))
                wait_mins = max(1, (oldest_remaining + 59) // 60)
                _IP_REQUEST_TIMESTAMPS[ip] = recent
                raise HTTPException(
                    status_code=429,
                    detail=(
                        f"Out of limit: Free-tier limit reached ({MAX_REQUESTS_PER_WINDOW} requests "
                        f"per {int(RATE_LIMIT_WINDOW_SEC // 60)} min). Please wait ~{wait_mins} min or add your own API key in Settings."
                    ),
                )

            recent.append(now)
            _IP_REQUEST_TIMESTAMPS[ip] = recent
            _LAST_REQUEST_AT[ip] = now

        _ACTIVE_IPS.add(ip)


def release(ip: str) -> None:
    with _RATE_LOCK:
        _ACTIVE_IPS.discard(ip)
