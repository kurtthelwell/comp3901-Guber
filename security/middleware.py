"""
security/middleware.py
──────────────────────
Additive RBAC decorators — no existing code modified.

Drop-in companions to auth.py's @auth_required / @admin_required.
Apply to new routes or (with approval) to existing routes that need
tighter role enforcement.

Usage in routes.py:
    from security.middleware import driver_required, resident_required, require_roles

    @app.route("/api/driver/route")
    @driver_required
    def get_driver_route(): ...

    @app.route("/api/report-pileup")
    @resident_required
    def report_pileup(): ...

    @app.route("/api/data")
    @require_roles("admin", "driver")
    def shared_endpoint(): ...
"""

from functools import wraps
from flask import jsonify, g

# Re-use the existing auth_required decorator to avoid duplicating token logic.
# We import lazily to avoid circular imports.
def _get_auth_required():
    from app.auth import auth_required
    return auth_required


def driver_required(f):
    """Decorator: valid JWT + role must be 'driver'."""
    @wraps(f)
    def wrapper(*args, **kwargs):
        # Delegate token validation to existing auth_required
        auth_check = _get_auth_required()(lambda *a, **k: None)
        result = auth_check(*args, **kwargs)
        # If auth_required returned a Response (error), propagate it
        if result is not None:
            return result
        if g.get('user_role') != 'driver':
            return jsonify({"error": "Driver access required"}), 403
        return f(*args, **kwargs)
    return wrapper


def resident_required(f):
    """Decorator: valid JWT + role must be 'resident'."""
    @wraps(f)
    def wrapper(*args, **kwargs):
        auth_check = _get_auth_required()(lambda *a, **k: None)
        result = auth_check(*args, **kwargs)
        if result is not None:
            return result
        if g.get('user_role') != 'resident':
            return jsonify({"error": "Resident access required"}), 403
        return f(*args, **kwargs)
    return wrapper


def require_roles(*roles):
    """
    Decorator factory: valid JWT + role must be one of the given roles.

    Example:
        @require_roles("admin", "driver")
        def my_view(): ...
    """
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            auth_check = _get_auth_required()(lambda *a, **k: None)
            result = auth_check(*args, **kwargs)
            if result is not None:
                return result
            if g.get('user_role') not in roles:
                return jsonify({"error": f"Access restricted to: {', '.join(roles)}"}), 403
            return f(*args, **kwargs)
        return wrapper
    return decorator


# ── Permission matrix reference ────────────────────────────────────────────────
#
# Feature                        | RESIDENT | DRIVER | ADMIN
# ─────────────────────────────────────────────────────────────
# POST /api/request-pickup        |    ✓     |   —    |   —
# POST /api/bin-scan              |    ✓     |   —    |   —
# GET  /api/schedule              |    ✓     |   ✓    |   ✓
# GET  /api/notifications         |    ✓     |   ✓    |   ✓
# GET  /api/zones                 |    ✓     |   ✓    |   ✓
# POST /api/admin/override        |    —     |   —    |   ✓
# POST /api/admin/threshold       |    —     |   —    |   ✓
# POST /api/admin/truck-capacity  |    —     |   —    |   ✓
# POST /api/admin/run-scheduler   |    —     |   —    |   ✓
# GET  /api/admin/waste-categories|    —     |   —    |   ✓
# GET  /api/reports/*             |    —     |   —    |   ✓
# POST /api/driver/stops/*/complete|   —     |   ✓    |   —  ← NOT YET IMPLEMENTED
# POST /api/driver/incident       |    —     |   ✓    |   —  ← NOT YET IMPLEMENTED
#
# ── Routes currently under-protected (require approval to modify) ─────────────
#
# The following routes use @auth_required (any role) but should be
# restricted to a specific role. Before modifying them, get sign-off.
#
# POST /api/request-pickup  →  should be @resident_required (not driver/admin)
# POST /api/bin-scan        →  should be @resident_required
# GET  /api/communities/status  →  @auth_required is fine (all roles need it)
#
# No route is currently completely unprotected except /api/health and
# POST /api/auth/login — both are intentionally public.
