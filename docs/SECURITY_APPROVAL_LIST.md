# Security Approval List
**Status:** Pending sign-off  
**Prepared:** 2026-04-11  
**Ground rule:** None of the changes below have been made. Each item modifies existing code and requires explicit approval before touching that file.

---

## How to use this document

Each item describes:
- **What** file and line(s) to change
- **Why** it matters (threat / NFR it addresses)
- **Exact diff** so you can review before approving
- **Risk** of the change breaking existing behaviour

Approve by writing `APPROVED` next to the item number, or reject / defer with a note.

---

## Item 1 — CRITICAL: Add bcrypt password verification in `routes.py`

**File:** `routes.py` lines 68–73  
**Severity:** Critical — authentication bypass  
**Threat:** Any user can log in with any password as long as the email exists in the database. The current code fetches the `password_hash` column but never checks it.

**Current code (lines 68–73):**
```python
if not user:
    return jsonify({"error": "Invalid credentials"}), 401

# In production: verify password_hash with bcrypt
# For now, accept if hash matches (demo mode)
token = create_token(user["user_id"], user["role"])
```

**Proposed replacement:**
```python
import bcrypt   # add to top-of-file imports

if not user:
    return jsonify({"error": "Invalid credentials"}), 401

# Constant-time bcrypt comparison prevents timing attacks
if not bcrypt.checkpw(password.encode("utf-8"), user["password_hash"].encode("utf-8")):
    return jsonify({"error": "Invalid credentials"}), 401

token = create_token(user["user_id"], user["role"])
```

**Dependency:** `pip install bcrypt` (add to requirements.txt).  
**Pre-condition:** Existing password_hash rows must already be bcrypt hashes (`$2b$...`). If they are plain-text or MD5, passwords must be re-hashed before this change goes live — or all users must reset their passwords.  
**Risk:** Low — the only change is adding a check that rejects wrong passwords (currently accepted). Existing valid bcrypt hashes will continue to work.

**Decision:** [ ] APPROVED  [ ] REJECTED  [ ] DEFERRED

---

## Item 2 — HIGH: Apply login rate limiter in `routes.py`

**File:** `routes.py` lines 53–54 (the `login` route decorator stack)  
**Severity:** High — brute-force / credential stuffing  
**Threat:** Without rate limiting on the login endpoint, an attacker can try millions of passwords. The `security/rate_limiter.py` file provides `login_limit` (10 req/60 s per IP) but it has not been wired to the route.

**Current code (lines 53–54):**
```python
@app.route("/api/auth/login", methods=["POST"])
def login():
```

**Proposed replacement:**
```python
from security.rate_limiter import login_limit   # add to imports at top of create_app or file

@app.route("/api/auth/login", methods=["POST"])
@login_limit
def login():
```

**Note:** nginx.conf already adds a coarse rate limit at the network layer (10 req/min per IP). This decorator adds a second, application-layer limit that works even without nginx (e.g., during local development or behind a different proxy).  
**Risk:** Very low — adds a 429 response for clients exceeding 10 req/60 s. Legitimate users never hit this limit.

**Decision:** [ ] APPROVED  [ ] REJECTED  [ ] DEFERRED

---

## Item 3 — HIGH: Apply bin-scan and pickup rate limiters in `routes.py`

**File:** `routes.py` — two routes  
**Severity:** High — resource exhaustion (MobileNetV2 inference is CPU-intensive)

**POST /api/bin-scan (line ~150):**
```python
# Current
@app.route("/api/bin-scan", methods=["POST"])
@auth_required

# Proposed
from security.rate_limiter import bin_scan_limit
@app.route("/api/bin-scan", methods=["POST"])
@auth_required
@bin_scan_limit   # 20 req / 60 s per IP
```

**POST /api/request-pickup (line ~84):**
```python
# Current
@app.route("/api/request-pickup", methods=["POST"])
@auth_required

# Proposed
from security.rate_limiter import pickup_limit
@app.route("/api/request-pickup", methods=["POST"])
@auth_required
@pickup_limit   # 30 req / 60 s per IP
```

**Risk:** Very low — legitimate residents submit a handful of requests per session.

**Decision (bin-scan):** [ ] APPROVED  [ ] REJECTED  [ ] DEFERRED  
**Decision (pickup):**   [ ] APPROVED  [ ] REJECTED  [ ] DEFERRED

---

## Item 4 — HIGH: Tighten role decorators on two routes in `routes.py`

**File:** `routes.py`  
**Severity:** High — privilege escalation (drivers or admins can submit resident-only operations)

**POST /api/request-pickup (line ~84):**
```python
# Current — any authenticated user (driver, admin, resident)
@auth_required
def request_pickup():

# Proposed — residents only
from security.middleware import resident_required
@resident_required
def request_pickup():
```

**POST /api/bin-scan (line ~150):**
```python
# Current — any authenticated user
@auth_required
def bin_scan():

# Proposed — residents only
@resident_required
def bin_scan():
```

**Risk:** Low for `bin_scan` (drivers have no reason to scan bins). Medium for `request_pickup` — verify no admin tooling currently calls this endpoint before approving. The admin override endpoint (`/api/admin/override`) is the correct path for admin-initiated dispatch.

**Decision (request_pickup):** [ ] APPROVED  [ ] REJECTED  [ ] DEFERRED  
**Decision (bin-scan):**       [ ] APPROVED  [ ] REJECTED  [ ] DEFERRED

---

## Item 5 — HIGH: Harden secrets in `config.py`

**File:** `config.py` lines 5–6  
**Severity:** High — predictable secrets allow JWT forgery and session hijacking  
**Current code:**
```python
SECRET_KEY = os.environ.get("SECRET_KEY", "change-me-in-production")
JWT_SECRET = os.environ.get("JWT_SECRET",  "jwt-secret-change-me")
```

**Proposed replacement:**
```python
import secrets as _secrets

SECRET_KEY = os.environ.get("SECRET_KEY") or (_ := None, (_ := _secrets.token_hex(32)) if os.environ.get("FLASK_ENV") == "development" else (_ := None, exec("raise RuntimeError('SECRET_KEY env var must be set in production')")))

# Cleaner version — raise at startup if unset in production:
_env = os.environ.get("FLASK_ENV", "production")

_SECRET_KEY_raw = os.environ.get("SECRET_KEY", "")
if not _SECRET_KEY_raw and _env != "development":
    raise RuntimeError("SECRET_KEY environment variable must be set in production")
SECRET_KEY = _SECRET_KEY_raw or "dev-only-secret-do-not-use-in-prod"

_JWT_SECRET_raw = os.environ.get("JWT_SECRET", "")
if not _JWT_SECRET_raw and _env != "development":
    raise RuntimeError("JWT_SECRET environment variable must be set in production")
JWT_SECRET = _JWT_SECRET_raw or "dev-only-jwt-secret-do-not-use-in-prod"
```

**Risk:** Low functionally — existing tokens remain valid as long as the secret doesn't change. **Risk is adding a hard startup failure in production if the env var is missing.** Coordinate with deployment pipeline to set `SECRET_KEY` and `JWT_SECRET` before applying.

**Decision:** [ ] APPROVED  [ ] REJECTED  [ ] DEFERRED

---

## Item 6 — MEDIUM: Disable debug mode and add production guard in `run.py`

**File:** `run.py`  
**Severity:** Medium — `debug=True` in production exposes interactive debugger (remote code execution if Werkzeug PIN is guessed)  
**Current code:**
```python
app.run(host="0.0.0.0", port=5000, debug=True)
```

**Proposed replacement:**
```python
import os
env = os.environ.get("FLASK_ENV", "production")
app.run(
    host="0.0.0.0",
    port=int(os.environ.get("PORT", 5000)),
    debug=(env == "development"),
)
```

**Note:** In production, `run.py` should not be the entry point — Gunicorn should be used instead (see `deploy/gunicorn.conf.py`). This change only affects `python run.py` invocations (local dev + CI).  
**Risk:** Negligible — `debug=False` is the correct production behaviour.

**Decision:** [ ] APPROVED  [ ] REJECTED  [ ] DEFERRED

---

## Item 7 — MEDIUM: Increase DB connection pool size in `database.py`

**File:** `database.py` line 14  
**Severity:** Medium — NFR requires 1,000,000 concurrent users; pool_size=10 means only 10 simultaneous DB queries  
**Current code:**
```python
def init_pool(pool_size: int = 10):
```

**Proposed replacement:**
```python
def init_pool(pool_size: int = None):
    import os
    if pool_size is None:
        pool_size = int(os.environ.get("DB_POOL_SIZE", "32"))
```

**Note on true scalability:** mysql-connector-python's `MySQLConnectionPool` is capped at 32 connections per process. For genuine million-user scale you need:
1. Multiple Gunicorn workers (each with its own pool) — already covered by `gunicorn.conf.py`
2. A connection proxy / PgBouncer-equivalent (ProxySQL for MySQL) in front of the DB
3. Read replicas for `GET /api/schedule` and report endpoints

This item only raises the default from 10 → 32, which is the right first step.  
**Risk:** Low — more open connections consume more DB memory (~8 MB/connection). Verify MySQL `max_connections` is configured appropriately on the DB server (recommend `max_connections = workers × pool_size + headroom`).

**Decision:** [ ] APPROVED  [ ] REJECTED  [ ] DEFERRED

---

## Item 8 — MEDIUM: Add refresh token rotation in `auth.py`

**File:** `auth.py` + `routes.py` + `garbage_collection_db.sql`  
**Severity:** Medium — 24-hour JWT expiry with no rotation means a stolen token is valid for up to 24 hours with no revocation path  
**Scope:** This is a multi-file change:

**a) New DB table (garbage_collection_db.sql):**
```sql
CREATE TABLE refresh_tokens (
    token_id     INT UNSIGNED      AUTO_INCREMENT PRIMARY KEY,
    user_id      INT UNSIGNED      NOT NULL,
    token_hash   VARCHAR(64)       NOT NULL UNIQUE,   -- SHA-256 of the raw token
    expires_at   DATETIME          NOT NULL,
    revoked      BOOLEAN           NOT NULL DEFAULT FALSE,
    created_at   DATETIME          NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
    INDEX idx_token_hash (token_hash),
    INDEX idx_user_expires (user_id, expires_at)
);
```

**b) New function in auth.py:**
```python
import hashlib, secrets as _secrets

REFRESH_TTL_DAYS = 30

def create_refresh_token(user_id: int) -> str:
    raw = _secrets.token_urlsafe(48)
    token_hash = hashlib.sha256(raw.encode()).hexdigest()
    with get_cursor() as cur:
        cur.execute("""
            INSERT INTO refresh_tokens (user_id, token_hash, expires_at)
            VALUES (%s, %s, DATE_ADD(NOW(), INTERVAL %s DAY))
        """, (user_id, token_hash, REFRESH_TTL_DAYS))
    return raw

def rotate_refresh_token(old_raw: str) -> tuple[str, str]:
    """Revoke old token, issue new access + refresh tokens. Raises on invalid/expired."""
    old_hash = hashlib.sha256(old_raw.encode()).hexdigest()
    with get_connection() as conn:
        cur = conn.cursor(dictionary=True)
        cur.execute("""
            SELECT rt.token_id, rt.user_id, rt.expires_at, rt.revoked, u.role
            FROM refresh_tokens rt JOIN users u ON u.user_id = rt.user_id
            WHERE rt.token_hash = %s
        """, (old_hash,))
        row = cur.fetchone()
        if not row or row["revoked"] or row["expires_at"] < datetime.datetime.utcnow():
            raise ValueError("Invalid or expired refresh token")
        cur.execute("UPDATE refresh_tokens SET revoked=TRUE WHERE token_id=%s", (row["token_id"],))
        conn.commit()
    new_access  = create_token(row["user_id"], row["role"])
    new_refresh = create_refresh_token(row["user_id"])
    return new_access, new_refresh
```

**c) Updated login() in routes.py — return refresh_token alongside access token:**
```python
token         = create_token(user["user_id"], user["role"])
refresh_token = create_refresh_token(user["user_id"])   # NEW
return jsonify({
    "token":         token,
    "refresh_token": refresh_token,   # NEW
    "user_id":       user["user_id"],
    "name":          user["full_name"],
    "role":          user["role"],
})
```

**d) New route in routes.py:**
```python
@app.route("/api/auth/refresh", methods=["POST"])
def refresh():
    data = request.get_json(force=True)
    old_rt = data.get("refresh_token", "")
    if not old_rt:
        return jsonify({"error": "refresh_token required"}), 400
    try:
        new_access, new_refresh = rotate_refresh_token(old_rt)
        return jsonify({"token": new_access, "refresh_token": new_refresh})
    except ValueError:
        return jsonify({"error": "Invalid or expired refresh token"}), 401
```

**Risk:** Medium — additive to the DB, but changes the login response shape (adds `refresh_token` field). Frontend `api.js` needs to be updated to store and use it. Any existing clients that only use the `token` field are unaffected.

**Decision:** [ ] APPROVED  [ ] REJECTED  [ ] DEFERRED

---

## Item 9 — LOW: AES-256 column encryption for GPS and phone data in DB

**File:** `garbage_collection_db.sql` (schema change) + `routes.py` (read/write paths)  
**Severity:** Low operational risk, High compliance value — NFR states "encrypt all user data"  
**Columns affected:**
- `addresses.latitude` (DECIMAL → encrypted VARBINARY)
- `addresses.longitude` (DECIMAL → encrypted VARBINARY)
- `users.phone` (VARCHAR → encrypted VARBINARY)

**Approach options:**
1. **MySQL native AES:** `AES_ENCRYPT(val, UNHEX(SHA2(key,512)))` / `AES_DECRYPT(...)` — stays in DB, no app change needed for raw SQL, but key management is hard.
2. **App-layer encryption (recommended):** Use Python `cryptography` library (`Fernet` / AES-256-GCM) in a helper, encrypt before INSERT, decrypt after SELECT.
3. **Full-disk / tablespace encryption:** MySQL InnoDB transparent encryption — zero app changes, weakest protection (doesn't protect against DB dump with key in same system).

**Recommended minimal implementation (app-layer):**
```python
# security/encryption.py (new file — already additive)
from cryptography.fernet import Fernet
import os, base64

_key = os.environ.get("COLUMN_ENCRYPTION_KEY", "")   # 32-byte URL-safe base64
_f   = Fernet(_key.encode()) if _key else None

def encrypt(value: str) -> str:
    if _f is None: return value   # graceful degradation if key not set
    return _f.encrypt(value.encode()).decode()

def decrypt(value: str) -> str:
    if _f is None: return value
    return _f.decrypt(value.encode()).decode()
```

**Risk:** HIGH operational risk on migration — existing rows are plain-text; they must be encrypted in a one-time migration before the app-layer decryption is active, or queries will fail. Requires:
1. A migration script that reads every row, encrypts, writes back
2. Coordinate deploy so migration completes before new app version goes live
3. Securely store `COLUMN_ENCRYPTION_KEY` (never in source control)

This item is marked LOW priority only because the existing data is in a development/demo state. For production deployment with real user data, this becomes HIGH priority.

**Decision:** [ ] APPROVED  [ ] REJECTED  [ ] DEFERRED

---

## Item 10 — LOW: Add Redis / cache configuration keys to `config.py`

**File:** `config.py`  
**Severity:** Low — `security/redis_cache.py` already reads from env vars directly; this item adds them to the central Config class for consistency  
**Addition (no existing lines changed):**
```python
# Caching
REDIS_URL     = os.environ.get("REDIS_URL",      "redis://127.0.0.1:6379/0")
CACHE_ENABLED = os.environ.get("CACHE_ENABLED",  "true").lower() == "true"
CACHE_TTL_DEFAULT = int(os.environ.get("CACHE_TTL_SECONDS", "30"))

# Rate limiting
RATE_LIMIT_ENABLED = os.environ.get("RATE_LIMIT_ENABLED", "true").lower() == "true"
```

**Risk:** None — pure addition, no existing key overwritten.

**Decision:** [ ] APPROVED  [ ] REJECTED  [ ] DEFERRED

---

## Summary table

| # | File | Severity | Change |
|---|------|----------|--------|
| 1 | `routes.py:68-73` | **CRITICAL** | Add bcrypt password verification |
| 2 | `routes.py:53-54` | **HIGH** | Apply `@login_limit` decorator |
| 3 | `routes.py:~84,~150` | **HIGH** | Apply bin-scan + pickup rate limiters |
| 4 | `routes.py:~84,~150` | **HIGH** | Tighten `@auth_required` → `@resident_required` |
| 5 | `config.py:5-6` | **HIGH** | Raise on missing secrets in production |
| 6 | `run.py` | **MEDIUM** | Disable debug=True in production |
| 7 | `database.py:14` | **MEDIUM** | Increase default pool_size 10 → 32 |
| 8 | `auth.py` + `routes.py` + SQL | **MEDIUM** | Refresh token rotation |
| 9 | `routes.py` + SQL | **LOW*** | AES-256 column encryption (GPS, phone) |
| 10 | `config.py` | **LOW** | Add Redis/cache keys to Config class |

*Item 9 is LOW operational risk in demo state; becomes HIGH with real user data.

**No items have been applied. All existing files are unmodified.**
