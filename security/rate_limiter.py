"""
security/rate_limiter.py
──────────────────────────
Additive in-process rate limiter — no existing code modified.

Provides a @rate_limit decorator that applies a sliding-window limit
to any Flask route.  Keyed on client IP address.

Usage (additive — apply to login route with APPROVAL or to new routes freely):
    from security.rate_limiter import rate_limit

    @app.route("/api/auth/login", methods=["POST"])
    @rate_limit(max_requests=10, window_seconds=60)
    def login(): ...

For high-throughput production use, replace the in-memory store with
a Redis-backed implementation (see security/redis_cache.py for the
Redis connection setup).
"""

import time
import threading
from functools import wraps
from collections import defaultdict, deque
from flask import request, jsonify


class SlidingWindowRateLimiter:
    """
    Thread-safe sliding-window rate limiter backed by an in-memory
    {key: deque-of-timestamps} store.  Safe for single-process deployments;
    for multi-worker setups replace with a Redis Lua-script implementation.
    """

    def __init__(self):
        self._store: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def is_allowed(self, key: str, max_requests: int, window_seconds: int) -> tuple[bool, int]:
        """
        Returns (allowed, retry_after_seconds).
        Prunes timestamps outside the window before checking.
        """
        now = time.monotonic()
        cutoff = now - window_seconds

        with self._lock:
            dq = self._store[key]
            # Remove timestamps outside the window
            while dq and dq[0] < cutoff:
                dq.popleft()

            if len(dq) >= max_requests:
                retry_after = int(window_seconds - (now - dq[0])) + 1
                return False, retry_after

            dq.append(now)
            return True, 0

    def clear(self, key: str):
        """Manually reset a key (e.g. on successful login)."""
        with self._lock:
            self._store.pop(key, None)


# Module-level singleton
_limiter = SlidingWindowRateLimiter()


def rate_limit(
    max_requests: int = 10,
    window_seconds: int = 60,
    key_func=None,
    error_message: str = "Too many requests. Please slow down.",
):
    """
    Decorator factory.  Wraps a Flask route with rate limiting.

    Args:
        max_requests:   Maximum allowed calls per window.
        window_seconds: Sliding window length in seconds.
        key_func:       Callable(request) → str.  Defaults to remote IP.
        error_message:  Message returned on 429.

    Example:
        @rate_limit(max_requests=5, window_seconds=60)
        def login(): ...
    """
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            key = key_func(request) if key_func else _get_remote_ip(request)
            allowed, retry_after = _limiter.is_allowed(key, max_requests, window_seconds)
            if not allowed:
                resp = jsonify({"error": error_message})
                resp.status_code = 429
                resp.headers["Retry-After"] = str(retry_after)
                resp.headers["X-RateLimit-Limit"] = str(max_requests)
                resp.headers["X-RateLimit-Window"] = str(window_seconds)
                return resp
            return f(*args, **kwargs)
        return wrapper
    return decorator


# ── Preconfigured limiters ────────────────────────────────────────────────────

login_limit = rate_limit(
    max_requests=10,
    window_seconds=60,
    error_message="Too many login attempts. Try again in a minute.",
)
"""
Apply to POST /api/auth/login to prevent brute-force credential stuffing.
Limit: 10 attempts / 60 s per IP.

⚠ Requires approval before applying to the existing login route in routes.py.
"""

bin_scan_limit = rate_limit(
    max_requests=20,
    window_seconds=60,
    error_message="Too many scan requests. Please wait.",
)
"""Apply to POST /api/bin-scan — ML inference is expensive."""

pickup_limit = rate_limit(
    max_requests=30,
    window_seconds=60,
    error_message="Too many pickup requests. Please wait.",
)
"""Apply to POST /api/request-pickup — prevents request flooding."""


# ── Helpers ───────────────────────────────────────────────────────────────────

def _get_remote_ip(req) -> str:
    """
    Extract real client IP, respecting X-Forwarded-For when behind a proxy.
    The nginx.conf in deploy/ is configured to set this header.
    """
    xff = req.headers.get("X-Forwarded-For", "")
    if xff:
        return xff.split(",")[0].strip()
    return req.remote_addr or "unknown"
