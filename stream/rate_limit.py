from __future__ import annotations

import os
import threading
from collections import defaultdict, deque
from time import monotonic

_DEFAULT_MAX_ATTEMPTS = 10
_DEFAULT_WINDOW_SECONDS = 60 * 15

_LOGIN_ATTEMPTS: defaultdict[str, deque[float]] = defaultdict(deque)
_LOCK = threading.Lock()


def _env_int(name: str, default: int) -> int:
    try:
        value = int(os.environ.get(name, "") or default)
    except ValueError:
        return default
    return max(1, value)


def login_rate_limit() -> tuple[int, int]:
    """Return configured login limit as (max_attempts, window_seconds)."""
    return (
        _env_int("STREAM_LOGIN_RATE_LIMIT_ATTEMPTS", _DEFAULT_MAX_ATTEMPTS),
        _env_int("STREAM_LOGIN_RATE_LIMIT_WINDOW_SECONDS", _DEFAULT_WINDOW_SECONDS),
    )


def is_login_limited(ip_address: str) -> bool:
    """Record a login attempt and return True when the IP is over limit."""
    max_attempts, window_seconds = login_rate_limit()
    now = monotonic()
    key = ip_address or "unknown"

    with _LOCK:
        attempts = _LOGIN_ATTEMPTS[key]
        cutoff = now - window_seconds
        while attempts and attempts[0] <= cutoff:
            attempts.popleft()
        if len(attempts) >= max_attempts:
            return True
        attempts.append(now)
        return False
