"""
security/redis_cache.py
────────────────────────
Additive Redis caching layer — no existing code modified.

Provides:
  • cached_route(ttl)  — decorator for GET endpoints (schedule, zones, reports)
  • invalidate(pattern) — called after writes to bust stale entries
  • RedisCache class    — low-level helper used by both

Requirements:
    pip install redis

Environment variables (add to .env / config.py):
    REDIS_URL=redis://127.0.0.1:6379/0
    CACHE_ENABLED=true
    CACHE_TTL_SECONDS=30

Wiring example (additive, no existing code changed):
    from security.redis_cache import cached_route, invalidate

    # Cache schedule reads for 30 s
    @app.route("/api/schedule")
    @auth_required
    @cached_route(ttl=30, key_prefix="schedule")
    def get_schedule(): ...

    # Bust cache when a new route is created (in scheduler.py, after conn.commit())
    from security.redis_cache import invalidate
    invalidate("schedule:*")
    invalidate("communities:*")
"""

import os
import json
import hashlib
import logging
from functools import wraps
from flask import request, jsonify, g

logger = logging.getLogger(__name__)

# ── Redis connection ───────────────────────────────────────────────────────────

try:
    import redis as _redis_lib
    _REDIS_AVAILABLE = True
except ImportError:
    _REDIS_AVAILABLE = False
    logger.warning("redis package not installed. Caching is disabled. Run: pip install redis")

_client = None


def _get_client():
    global _client
    if not _REDIS_AVAILABLE:
        return None
    if _client is None:
        url = os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0")
        enabled = os.environ.get("CACHE_ENABLED", "true").lower() == "true"
        if not enabled:
            return None
        try:
            _client = _redis_lib.Redis.from_url(url, decode_responses=True, socket_connect_timeout=2)
            _client.ping()
        except Exception as e:
            logger.warning("Redis connection failed (%s). Caching disabled.", e)
            _client = None
    return _client


# ── Low-level cache ────────────────────────────────────────────────────────────

class RedisCache:
    """Thin wrapper around redis.Redis with JSON serialisation and prefix namespacing."""

    PREFIX = "guber:"

    @classmethod
    def get(cls, key: str):
        """Return deserialized value or None on miss/error."""
        c = _get_client()
        if c is None:
            return None
        try:
            raw = c.get(cls.PREFIX + key)
            return json.loads(raw) if raw else None
        except Exception as e:
            logger.debug("Cache GET error: %s", e)
            return None

    @classmethod
    def set(cls, key: str, value, ttl: int):
        """Serialize and store value with TTL (seconds)."""
        c = _get_client()
        if c is None:
            return
        try:
            c.setex(cls.PREFIX + key, ttl, json.dumps(value, default=str))
        except Exception as e:
            logger.debug("Cache SET error: %s", e)

    @classmethod
    def delete(cls, key: str):
        c = _get_client()
        if c:
            try:
                c.delete(cls.PREFIX + key)
            except Exception:
                pass

    @classmethod
    def scan_delete(cls, pattern: str):
        """Delete all keys matching a glob pattern (e.g. 'schedule:*')."""
        c = _get_client()
        if c is None:
            return
        try:
            full_pattern = cls.PREFIX + pattern
            for key in c.scan_iter(full_pattern):
                c.delete(key)
        except Exception as e:
            logger.debug("Cache SCAN_DELETE error: %s", e)


# ── Decorator ─────────────────────────────────────────────────────────────────

def cached_route(ttl: int = 30, key_prefix: str = ""):
    """
    Cache a Flask GET endpoint's JSON response in Redis.

    Cache key = sha256( prefix + user_role + full_url ).
    Role is included so admin and resident get separate cached results
    (important for /api/communities/status which is role-agnostic but
    may be filtered in future).

    Falls through transparently when Redis is unavailable.
    """
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            # Only cache GET requests
            if request.method != "GET":
                return f(*args, **kwargs)

            role = getattr(g, "user_role", "anon")
            raw_key = f"{key_prefix}:{role}:{request.full_path}"
            cache_key = hashlib.sha256(raw_key.encode()).hexdigest()[:32]

            cached = RedisCache.get(cache_key)
            if cached is not None:
                resp = jsonify(cached)
                resp.headers["X-Cache"] = "HIT"
                return resp

            # Cache miss — call the real view
            result = f(*args, **kwargs)

            # Try to store the JSON payload (result may be a tuple with status code)
            try:
                response_obj = result if not isinstance(result, tuple) else result[0]
                if hasattr(response_obj, "get_json"):
                    payload = response_obj.get_json(silent=True)
                    if payload is not None:
                        RedisCache.set(cache_key, payload, ttl)
            except Exception:
                pass

            return result
        return wrapper
    return decorator


def invalidate(pattern: str):
    """
    Bust cache entries matching a glob pattern.
    Call after any write that would make cached reads stale.

    Examples:
        invalidate("schedule:*")       # after new route created
        invalidate("communities:*")    # after pending requests change
        invalidate("zones:*")          # after zone update
    """
    RedisCache.scan_delete(pattern)


# ── Recommended TTL values ────────────────────────────────────────────────────
#
# Endpoint                       | TTL  | Rationale
# ──────────────────────────────────────────────────────────────────────────────
# GET /api/schedule              |  30s | Updates infrequently; 30 s is safe
# GET /api/zones                 | 300s | Very static data; 5-min TTL fine
# GET /api/communities/status    |  15s | Changes when requests are submitted
# GET /api/notifications         |   0  | Per-user, real-time — do NOT cache
# GET /api/reports/*             | 120s | Expensive queries; 2-min TTL
# ──────────────────────────────────────────────────────────────────────────────
#
# NOTE: /api/notifications should NOT be cached (user-specific, near-real-time).
# NOTE: Apply @cached_route after @auth_required so g.user_role is populated.
