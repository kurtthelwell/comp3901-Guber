# Guber — System Deep-Dive Reference
**COMP3901 Capstone | Group: Kurt · Nik · David · Nahiem**

This document is a complete technical explanation of every core part of the Guber system. Read it end-to-end to understand not just *what* each component does but *why* it was built that way. Use it to answer any question in Q&A.

---

## Table of Contents

1. [What Guber Is](#1-what-guber-is)
2. [Three-Tier Architecture](#2-three-tier-architecture)
3. [Database Schema](#3-database-schema)
4. [Authentication & Authorisation](#4-authentication--authorisation)
5. [AI Bin Classification](#5-ai-bin-classification)
6. [Scheduling Engine](#6-scheduling-engine)
7. [The API Layer](#7-the-api-layer)
8. [Connection Pool & Data Layer](#8-connection-pool--data-layer)
9. [Cloud Storage](#9-cloud-storage)
10. [Frontend — Three Role UIs](#10-frontend--three-role-uis)
11. [Key Engineering Quality Decisions](#11-key-engineering-quality-decisions)
12. [End-to-End Request Flows](#12-end-to-end-request-flows)
13. [Q&A Cheat Sheet](#13-qa-cheat-sheet)

---

## 1. What Guber Is

Guber is a full-stack garbage collection management system built for the **National Solid Waste Management Authority of Jamaica (NSWMA)**. Before Guber, scheduling was manual, drivers worked from paper route sheets, residents had no visibility into their collection schedule, and overflowing bins had to be reported by phone call.

Guber digitises the entire workflow:

- A **resident** photographs their bin → the AI classifies the fill level → if full, a pickup request is automatically created.
- The **scheduling engine** watches pending request counts across communities and dispatches trucks automatically when demand builds.
- A **driver** sees their route on a mobile screen, marks stops as complete, and reports incidents in real time.
- An **admin** has a dashboard with community demand, live truck positions, route overrides, reporting, and runtime configuration.

---

## 2. Three-Tier Architecture

```
┌─────────────────────────────────────────────────────────┐
│  FRONTEND  (Plain HTML / CSS / JavaScript)              │
│  frontend/resident/   frontend/driver/   frontend/admin/│
│  Served directly by Flask as static files               │
└──────────────────────────┬──────────────────────────────┘
                           │  HTTP + JSON  (Bearer JWT)
┌──────────────────────────▼──────────────────────────────┐
│  BACKEND  (Python 3.12 · Flask)                         │
│  app/routes.py   — 35+ REST endpoints                   │
│  app/auth.py     — JWT creation & decorators            │
│  app/scheduler.py— scheduling algorithm                 │
│  app/database.py — psycopg2 connection pool             │
│  app/storage.py  — Supabase Storage client              │
│  app/config.py   — environment-driven config            │
│  model/predict.py— BinPredictor singleton               │
│  model/bin_classifier.py — CNN architecture             │
└──────────────────────────┬──────────────────────────────┘
                           │  psycopg2 (PostgreSQL wire protocol)
┌──────────────────────────▼──────────────────────────────┐
│  DATA  (PostgreSQL on Supabase)                         │
│  10 relational tables · 15 indexes · triggers           │
│  Supabase Storage — bin scan images (object store)      │
└─────────────────────────────────────────────────────────┘
```

**Why Flask over Django?**
Flask is a micro-framework. Every route, database call, and piece of logic is explicit. Django's ORM would hide the SQL from view, which makes it harder to reason about the scheduling algorithm's complex queries. Flask let us keep full control over transaction boundaries, which is critical in the scheduler.

**Why Supabase over a self-hosted database?**
Supabase is managed PostgreSQL. Zero infrastructure to maintain for a pilot. If NSWMA wanted to self-host, the migration is a single connection string change — no code changes — because psycopg2 speaks the standard PostgreSQL wire protocol.

**Why plain HTML/CSS/JS over React/Vue?**
Any phone browser can run it. No build step, no framework dependency, no risk of breaking changes from an NPM ecosystem update. Three separate role-specific directories mean the resident UI, driver UI, and admin UI are physically separated at the file level — not just behind route guards.

---

## 3. Database Schema

The schema lives in `schema.sql`. Ten tables, connected by foreign keys.

### Table Map

```
users  ←──── addresses  ←──── pickup_requests ─────→ routes
  │               │                 │                    │
  │               └──── bin_scans   └─── notifications   └──── route_stops
  │
trucks ────────────────────────────────────────────→ routes
zones ──── zone_schedule
           waste_categories (standalone lookup)
```

### Core Tables Explained

**`users`**
Stores residents, drivers, and admins in one table. The `role` column has a PostgreSQL CHECK constraint enforcing only `'resident'`, `'admin'`, `'driver'`. `password_hash` uses PBKDF2-SHA256 (Werkzeug). Google OAuth users have an empty `password_hash` — the system detects this and redirects them to OAuth login. The `is_active` flag soft-deletes users without breaking foreign key references.

**`zones`**
Zones are geographic collection areas for NSWMA. Each zone has a centroid (`centroid_lat`, `centroid_lng`) — the geographic midpoint used by the Haversine routing to find the nearest truck. `is_active` lets NSWMA retire zones without data loss.

**`zone_schedule`**
A weekly template. Each row says: "Zone X collects on day Y in areas Z". `day_of_week` uses ISO numbering (1=Monday, 7=Sunday). The `areas` column is JSONB — a PostgreSQL JSON binary type — so areas can be a variable-length array without a separate table. A UNIQUE constraint on `(zone_id, day_of_week)` prevents duplicate schedule entries.

**`addresses`**
Every resident can have multiple addresses (e.g., home and business). `is_primary` flags the default. The `zone_id` FK links an address to a collection zone, which is how the scheduler knows which zone template to use. `latitude` and `longitude` are stored as `DECIMAL(10,8)` — enough precision for street-level GPS accuracy.

**`trucks`**
Fleet management. `status` is constrained to `available | on_route | maintenance | inactive`. `driver_id` FK links to the user account of the assigned driver. `latitude` and `longitude` store the truck's last known GPS position, updated via the tracking endpoint. `last_gps_update` timestamps the last position update.

**`pickup_requests`**
The core work item. A request has a `status` lifecycle:
```
pending → approved → assigned → completed
                              → cancelled
```
`request_type` is one of `standard | bulk | hazardous | recycling`. When the scheduler assigns a request to a route, it sets `route_id` and flips `status` to `'assigned'`. When the driver marks a stop complete, it flips to `'completed'`.

**`routes`**
A route is a truck's work order for a day. `schedule_type` distinguishes `'default'` (zone template) from `'priority'` (event-driven overflow). The `status` lifecycle: `scheduled → in_progress → completed | cancelled`. `total_distance_km` can be populated by post-processing but is optional.

**`route_stops`**
Individual stops within a route, ordered by `stop_order`. Each stop points to an `address_id`. The driver taps "Done" on a stop, which calls `POST /api/driver/stops/<id>/complete`. When all stops flip to `'completed'`, the route status automatically flips to `'completed'` and the truck status flips back to `'available'` — in a single atomic transaction.

**`bin_scans`**
A record of every AI scan. Stores the raw results: `is_full` (bool), `fill_level` (0-100 integer), `predicted_class` (string). The image itself lives in Supabase Storage (not in the database). `image_url` is populated after the upload succeeds.

**`notifications`**
In-app notification inbox for all three roles. `type` controls display: `confirmation` (request received), `truck_dispatched` (scheduler sent a truck), `general` (admin broadcasts, incident alerts). `is_read` is set via `PATCH /api/notifications/read`.

**`waste_categories`**
Lookup table for waste types. Seeded with standard/bulk/hazardous/recycling. Admins can add or deactivate categories via API without touching code — a direct demonstration of the "robustness to change" rubric criterion.

### Database Triggers

Two triggers are defined in the schema:

**`trg_updated_at` (on all mutable tables)**
A `BEFORE UPDATE` trigger that sets `updated_at = NOW()` automatically. This removes the risk of forgetting to set `updated_at` in application code. One PostgreSQL function (`set_updated_at()`) is reused across all tables via five triggers.

**`trg_bin_scan_create_request` (on `bin_scans`)**
An `AFTER INSERT` trigger that fires when a bin scan is inserted with `is_full = TRUE`. It looks up the `user_id` from the address, checks whether a pending request already exists for that address (to prevent duplicates), and if not, inserts a new `pickup_request` automatically. This means the pickup request can be created at the database level as a safety net, even if the application layer fails between the `INSERT` and the explicit request creation code.

### Indexes

Fifteen indexes are defined, covering the most common query patterns:
- `idx_pickup_status` — the scheduler queries `WHERE status IN ('pending', 'approved')` on every run.
- `idx_routes_date` — schedule queries always filter by `scheduled_date`.
- `idx_trucks_status` — the nearest-truck query filters by `status = 'available'`.
- `idx_notif_user` — each user's notification panel loads `WHERE user_id = ?`.

---

## 4. Authentication & Authorisation

File: `app/auth.py` and `auth.py` (root, used by the frontend login flow).

### JWT (JSON Web Token)

When a user logs in, the server creates a signed JWT:

```python
payload = {
    "sub": str(user_id),   # subject — who this token is for
    "role": role,          # "resident" | "driver" | "admin"
    "iat": now,            # issued at
    "exp": now + timedelta(hours=24),  # expires in 24 hours
}
token = jwt.encode(payload, JWT_SECRET, algorithm="HS256")
```

The token is signed with HMAC-SHA256. The server never stores the token — it verifies the signature on every request. This is **stateless authentication**: add ten Flask servers tomorrow and none need to share session state.

The token is sent in the `Authorization: Bearer <token>` header on every API request.

### Decorator Pattern

Two Python decorators wrap endpoint functions:

**`@auth_required`** — verifies the Bearer token. On success, it writes `g.user_id` and `g.user_role` into Flask's `g` object (a request-scoped context). Downstream code reads `g.user_id` to know who is making the request.

**`@admin_required`** — calls `@auth_required` first (stacked decorators), then checks `g.user_role == 'admin'`. Returns HTTP 403 if the user is not an admin. This means even a valid JWT for a resident cannot access admin endpoints.

```python
# From auth.py — shows stacking:
def admin_required(f):
    @wraps(f)
    @auth_required          # ← runs first
    def wrapper(*args, **kwargs):
        if g.user_role != "admin":
            return jsonify({"error": "Admin access required"}), 403
        return f(*args, **kwargs)
    return wrapper
```

This pattern means role enforcement lives in one place — not scattered across endpoint logic.

### Google OAuth

When a user clicks "Sign in with Google", the browser receives a Google ID token (a signed JWT from Google). The frontend sends this token to `POST /api/auth/google`. The server calls `id_token.verify_oauth2_token()` using Google's public keys. If the token is valid, the server extracts the email and name. If the email already exists in the `users` table, the existing account is used. If not, a new resident account is created automatically. The server then returns its own JWT — from this point, the flow is identical to email/password login.

Critically: **no password is stored for Google users** (`password_hash = ''`). The login endpoint detects this and returns a helpful error message redirecting them back to Google.

### What's Protected at the API Level

Every endpoint except `/api/health`, `/api/auth/login`, `/api/auth/register`, and `/api/auth/google` requires a valid JWT. Admin-only endpoints have `@admin_required`. All database queries use `g.user_id` or `g.user_role` to scope what the user can see — a resident can only see their own addresses, their own pickup requests, their own scans.

---

## 5. AI Bin Classification

Files: `model/bin_classifier.py`, `model/train.py`, `model/predict.py`

### The Problem

The system needs to automatically decide whether a resident's bin is full enough to justify dispatching a truck. Manual reporting is error-prone. A trained image classifier gives an objective, consistent answer.

### Architecture: MobileNetV2

The model is built on **MobileNetV2**, a convolutional neural network (CNN) pre-trained on ImageNet (1.4 million images, 1000 classes). MobileNetV2 was designed specifically for mobile and edge inference — it uses **depthwise separable convolutions** to achieve competitive accuracy with far fewer computations than a standard CNN like ResNet.

The architecture after our modification:

```
Input image (224 × 224 × 3 pixels)
         ↓
MobileNetV2 base (frozen in Phase 1)
  — 154 layers of learned image features
  — Pre-trained weights from ImageNet
         ↓
GlobalAveragePooling2D
  — Collapses (7,7,1280) feature maps → 1280 values
  — Removes spatial dimensions, retains feature channels
         ↓
Dense(256, ReLU) → BatchNorm → Dropout(0.4)
         ↓
Dense(128, ReLU) → BatchNorm → Dropout(0.3)
         ↓
Dense(3, Softmax)
  — Output: [P(not_full), P(full), P(overflowing)]
```

The custom "head" (the Dense layers we added) is what we trained on our bin photos. The MobileNetV2 base provides general visual feature extraction that transfers well to any image classification task.

### Two-Phase Transfer Learning

**Why two phases?**

If you immediately unfreeze all 154 layers and train on a small dataset, gradient updates will destroy the carefully learned ImageNet representations — this is called **catastrophic forgetting**. Two-phase training avoids this.

---

**Phase 1 — Feature Extraction (10 epochs, Adam lr=1e-3)**

The MobileNetV2 base is fully **frozen** (`base.trainable = False`). Only our Dense head is trained. The base acts as a fixed feature extractor — it converts any image into a rich 1280-dimensional feature vector, and our head learns to classify those features into three bin states.

This converges quickly because we are only updating ~330K parameters (the head), not the full 3.4M. EarlyStopping with patience=3 halts if `val_accuracy` stops improving.

---

**Phase 2 — Fine-Tuning (20 epochs, Adam lr=1e-5)**

The last 30 layers of MobileNetV2 are **unfrozen**. Earlier layers (which detect basic features like edges and colours) stay frozen. Later layers (which detect higher-level patterns) are allowed to adapt slightly to the specific visual patterns of garbage bins — textures, materials, fill states.

The learning rate drops from 1e-3 to **1e-5** (100× smaller). This is the most critical hyperparameter decision: if the learning rate is too large, the fine-tuning gradients will overwrite the ImageNet representations. At 1e-5, updates are small enough to nudge the features toward bins without forgetting everything learned from ImageNet.

`EarlyStopping(patience=5)` + `ModelCheckpoint(save_best_only=True)` ensure the best checkpoint is saved even if accuracy degrades in late epochs.

---

### Data Augmentation

Augmentation is applied **only during training**, not validation. It is implemented as a Keras Sequential layer pipeline applied in the `tf.data` pipeline, which means it runs on the GPU/CPU alongside training — no disk I/O overhead for augmented copies.

```
RandomFlip("horizontal")   — bins can be shot from either side
RandomRotation(0.15)       — ±15° tilt, simulates unstable phone grip
RandomZoom(0.15)           — ±15% zoom, simulates varying shooting distance
RandomBrightness(0.2)      — simulates different lighting conditions
RandomContrast(0.2)        — simulates shadows and harsh sunlight
```

This artificially multiplies the effective size of the training set and prevents the model from memorising specific photo conditions.

### Class Weights

Real-world datasets have many more `not_full` bins than `overflowing` bins. If we trained without correction, the model would bias toward `not_full` (the majority class) and miss overflowing bins. Class weights balance this:

```
weight_i = total_samples / (num_classes × count_i)
```

A class with half as many samples gets twice the weight during loss computation. This makes the model pay more attention to rare classes during backpropagation.

### Inference Pipeline (BinPredictor)

`BinPredictor` is a **singleton** — loaded once when the Flask app starts, shared across all requests.

```
Upload arrives (JPEG/PNG/WEBP, ≤10 MB)
        ↓
PIL.Image.open().verify() — catch corrupt files immediately
        ↓
BinClassifier.preprocess_image()
  — Open with PIL → convert to RGB → resize to (224,224)
  — np.array → expand dims to (1,224,224,3)
  — preprocess_input() → scale pixels from [0,255] to [-1,1]
        ↓
model.predict(tensor)  → probabilities shape (3,)
        ↓
argmax → predicted_class, confidence
        ↓
_compute_fill_level() → integer 0-100
        ↓
is_full = (class ∈ {full, overflowing}) AND (confidence ≥ 0.65)
```

The 0.65 confidence threshold is configurable in `config.py` via the `BIN_CONFIDENCE_THRESHOLD` environment variable. It prevents the model from triggering pickups on borderline or ambiguous photos.

### Fill Level Computation

Rather than a hard step function (not_full=0, full=75, overflowing=100), the fill level uses the full probability distribution for a smoother estimate:

```
not_full (class 0):    level = P(full)×65 + P(overflowing)×100    → 0–65
full (class 1):        level = 65 + P(full)×25                    → 65–90
overflowing (class 2): level = 90 + P(overflowing)×10             → 90–100
```

This means a photo that is predicted `not_full` but has some `full` probability will show a higher fill level than one that is clearly empty — giving the resident a more informative reading.

### Graceful Degradation

If `model/bin_classifier.keras` doesn't exist (not yet trained), `init_predictor()` logs a warning and returns the unloaded singleton. The `/api/bin-scan` endpoint checks `predictor.is_loaded()` and returns **HTTP 503** with a clear message. Manual pickup requests still work — the system degrades gracefully.

---

## 6. Scheduling Engine

File: `app/scheduler.py`

The scheduler has two completely independent modes. They are not alternatives — they run alongside each other. The default schedule handles daily planned routes; the priority scheduler handles overflow demand.

### Mode 1: Default Zone Schedule (`generate_default_routes`)

**When it runs:** Admin clicks "Generate default schedule" in the dashboard, or an automated daily job calls `POST /api/admin/generate-default-schedule`.

**What it does:**

1. Gets today's day of week (ISO: 1=Monday, 7=Sunday).
2. Queries `zone_schedule` for all zones that have a schedule entry for today's day.
3. For each zone:
   - Checks idempotency: if a `'default'` route already exists for this zone today, skip it. (Safe to call multiple times.)
   - Calls `_find_nearest_truck()` to find the closest available truck within 50 km of the zone centroid.
   - Inserts a `routes` row (`schedule_type='default'`, `status='scheduled'`, `start_time='06:00'`).
   - Attaches any `pending` or `approved` pickup requests from that zone as `route_stops`.
   - Marks attached requests as `'assigned'` and the truck as `'on_route'`.
   - Sends a `truck_dispatched` notification to every resident in the zone.

**Complexity:** O(Z × T) where Z = number of zones scheduled today, T = number of available trucks. For typical values (tens of zones, tens of trucks) this runs in milliseconds.

### Mode 2: Priority Queue Scheduler (`run_scheduler` + `check_and_schedule_community`)

**When it runs:** Automatically after every pickup request (`POST /api/request-pickup`) and every bin scan that returns `is_full=True` (`POST /api/bin-scan`). Admin can also trigger it manually.

**The Problem It Solves:** If Kingston city centre suddenly has 30 pending requests but today isn't its scheduled zone day, waiting until tomorrow is unacceptable. The priority scheduler dispatches a truck immediately when demand crosses a threshold.

#### Max-Heap Priority Queue

Communities are ranked by pending request count. Python's `heapq` module is a **min-heap** by default, so we negate the count to simulate a max-heap:

```python
@dataclass(order=True)
class CommunityPriority:
    neg_count: int      # -30 sorts higher than -5 → more demand = higher priority
    city: str           # not compared (compare=False)
    request_ids: list
    address_ids: list
    centroid_lat: float
    centroid_lng: float
```

The build step queries all communities with pending requests, groups them by city, counts requests, and pushes each into the heap:

```sql
SELECT a.city, COUNT(*) AS cnt,
       STRING_AGG(pr.request_id::TEXT, ',') AS req_ids,
       STRING_AGG(DISTINCT a.address_id::TEXT, ',') AS addr_ids,
       AVG(a.latitude) AS clat, AVG(a.longitude) AS clng
FROM pickup_requests pr
JOIN addresses a ON a.address_id = pr.address_id
WHERE pr.status IN ('pending', 'approved')
GROUP BY a.city
ORDER BY cnt DESC
```

`AVG(latitude)` and `AVG(longitude)` compute the **community centroid** — the geographic centre of all pending pickup locations. This is used as the target for Haversine routing.

**Heap build complexity:** O(n log n) where n = number of distinct communities with pending requests.
**Each extraction:** O(log n).

#### The Scheduling Loop (`run_scheduler`)

```python
used_trucks = set()
while heap:
    community = heapq.heappop(heap)      # highest demand first
    if -community.neg_count < THRESHOLD: # below threshold → skip
        continue
    truck = _find_nearest_truck(cur, community.centroid_lat, community.centroid_lng, used_trucks)
    if truck is None:
        continue                         # no available trucks left
    route_id = _create_route(cur, truck, community, scheduled_date)
    used_trucks.add(truck["truck_id"])   # prevent double-booking
    _notify_community(cur, community, truck, route_id)
```

The `used_trucks` set prevents the same truck from being double-booked. Each iteration pops the highest-demand community and finds the nearest truck not already assigned.

#### Lightweight Single-Community Check (`check_and_schedule_community`)

Running the full scheduler after every request would be expensive. Instead, `check_and_schedule_community(city)` is a targeted check:

1. Count pending requests in `city`.
2. If count < `COMMUNITY_PRIORITY_THRESHOLD`, return `None` immediately (fast path).
3. If count ≥ threshold: find nearest truck, create route, notify residents, commit.

This is called outside the database transaction for the pickup request itself — scheduler failure cannot roll back the request insertion.

### Haversine Distance

```python
def haversine(lat1, lon1, lat2, lon2) -> float:
    R = 6371.0  # Earth radius in km
    rlat1, rlat2 = math.radians(lat1), math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat/2)**2 + math.cos(rlat1)*math.cos(rlat2)*math.sin(dlon/2)**2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1-a))
```

The Haversine formula computes the **great-circle distance** (straight-line distance over the Earth's surface) between two GPS coordinates. It accounts for the Earth's curvature — Euclidean distance would give wrong answers at large scales.

`_find_nearest_truck()` iterates all available trucks, computes the Haversine distance to the community centroid for each, and returns the truck with minimum distance that is also within `SCHEDULING_RADIUS_KM` (50 km by default). The 50 km limit prevents a Kingston truck being assigned to a community in Montego Bay.

### Configurable Threshold

`COMMUNITY_PRIORITY_THRESHOLD` starts at 10 but can be changed at runtime via `POST /api/admin/threshold`. The new value is written directly to `Config.COMMUNITY_PRIORITY_THRESHOLD` — since Config is a module-level class, the change is immediately visible to every subsequent scheduler call in the same process. No redeploy required.

---

## 7. The API Layer

File: `app/routes.py` — 35+ endpoints organised by role and resource.

### App Factory Pattern

The Flask app is created by `create_app(config_class=Config)`. This function:
1. Creates the Flask instance.
2. Enables CORS (all origins).
3. In the app context: initialises the DB pool, loads the AI model, and connects Supabase Storage.
4. Registers all route handlers.
5. Returns the app.

The app factory pattern means the app can be created multiple times with different configs (e.g., test config). `run.py` calls `create_app()` once.

### Key Endpoint Groups

**Auth (no token required)**
- `POST /api/auth/login` — email/password → JWT
- `POST /api/auth/register` — create account → JWT
- `POST /api/auth/google` — Google ID token → JWT

**Resident**
- `GET /api/schedule` — upcoming routes for the user's area
- `POST /api/request-pickup` — submit manual pickup request → triggers scheduler
- `POST /api/bin-scan` — upload bin photo → AI inference → auto-request if full
- `GET /api/bin-scans` — list recent scans
- `DELETE /api/bin-scans/<id>` — delete scan + remove from Supabase Storage
- `PUT /api/bin-scans/<id>/image` — replace image, re-run AI, update record
- `GET /api/trucks/<id>/location` — truck GPS position
- `GET/POST /api/user/addresses` — manage addresses
- `GET /api/notifications` — notification inbox

**Driver**
- `GET /api/driver/route` — today's assigned route + stops
- `POST /api/driver/stops/<id>/complete` — mark stop done (auto-completes route if last stop)
- `POST /api/driver/incident` — report incident → sends notification to all admins
- `GET /api/driver/history` — last 30 completed routes

**Admin** (all require `@admin_required`)
- `POST /api/admin/generate-default-schedule` — create zone routes for a date
- `POST /api/admin/run-scheduler` — trigger priority-queue scheduler
- `POST /api/admin/override` — `assign_truck | cancel_route | reschedule`
- `POST /api/admin/threshold` — change `COMMUNITY_PRIORITY_THRESHOLD` at runtime
- `POST /api/admin/truck-capacity` — update a truck's capacity
- `GET /api/admin/trucks` — list all trucks with driver names and GPS
- `GET /api/admin/routes/<id>/stops` — expand a route to see its stops
- `GET/POST/PUT/DELETE /api/admin/waste-categories` — CRUD for waste types
- `GET /api/reports/collection-frequency` — route completion statistics
- `GET /api/reports/clearance-time` — average hours from request to completion

**System**
- `GET /api/health` — health check, no auth
- `GET /api/communities/status` — community demand summary (admin dashboard)
- `GET /api/zones` — zone list with weekly schedule

### Transaction Safety

All write operations use `with get_connection() as conn` / `with get_cursor() as cur`. The `get_connection()` context manager commits on success and rolls back on any exception. This prevents partial writes — for example, if inserting a route succeeds but inserting the route stops fails, the entire operation is rolled back.

### Parameterised Queries

Every SQL query uses `%s` placeholders and passes values as a separate tuple — never string interpolation. This is the standard defence against SQL injection. Example:

```python
cur.execute(
    "SELECT * FROM users WHERE email = %s AND is_active = TRUE",
    (email,)   # psycopg2 escapes this
)
```

---

## 8. Connection Pool & Data Layer

File: `app/database.py`

### Why a Connection Pool?

Opening a PostgreSQL connection takes ~50–100ms (TCP handshake, authentication, SSL negotiation). For a web server handling concurrent requests, creating a new connection per request would be too slow and would hit PostgreSQL's connection limit quickly.

A **ThreadedConnectionPool** maintains a pool of pre-opened connections. On each request, a connection is borrowed from the pool; after the request, it is returned. `minconn=1` keeps one connection alive at all times. `maxconn=10` caps the total, protecting Supabase's connection limit.

`ThreadedConnectionPool` (from psycopg2's `pool` module) is thread-safe — multiple Flask worker threads can call `getconn()` and `putconn()` concurrently without race conditions.

### Context Manager Pattern

```python
@contextmanager
def get_connection():
    conn = _pool.getconn()
    try:
        yield conn
        conn.commit()           # commit on clean exit
    except Exception:
        conn.rollback()         # rollback on any error
        raise
    finally:
        _pool.putconn(conn)     # always return to pool

@contextmanager
def get_cursor(dictionary=True):
    with get_connection() as conn:
        factory = RealDictCursor if dictionary else None
        cur = conn.cursor(cursor_factory=factory)
        try:
            yield cur
        finally:
            cur.close()
```

`RealDictCursor` returns query results as Python dictionaries keyed by column name (e.g., `row["user_id"]`) rather than tuples (e.g., `row[0]`). This is safer and more readable.

The `with get_cursor() as cur:` pattern appears throughout `routes.py`. Each `with` block is a complete, safe database transaction — it cannot leak connections or leave transactions open.

---

## 9. Cloud Storage

File: `app/storage.py`

Bin scan images are stored in **Supabase Storage** (an S3-compatible object store) rather than in the PostgreSQL database. Storing binary image data directly in a relational database wastes DB storage, slows backups, and is expensive to query around.

The upload flow:
1. Image bytes arrive in the multipart upload.
2. PIL validates the image format.
3. The `bin_scans` row is inserted first (gets a `scan_id`).
4. `upload_bin_image(image_bytes, address_id, scan_id)` uploads to Supabase Storage at path `bins/<address_id>/<scan_id>.jpg`.
5. The returned public URL is written back to `bin_scans.image_url`.

On delete (`DELETE /api/bin-scans/<id>`), `delete_bin_image()` removes the file from Supabase Storage before deleting the database row. This prevents orphaned objects in storage.

---

## 10. Frontend — Three Role UIs

Directory: `frontend/`

```
frontend/
├── login.html          ← Landing page, serves all three roles
├── resident/
│   └── app.html        ← Resident mobile UI
├── driver/
│   └── app.html        ← Driver mobile UI
└── admin/
    └── app.html        ← Admin desktop UI
```

Flask serves all frontend files as static assets. The root route `/` serves `login.html`. Any other path is passed to `send_from_directory(FRONTEND_DIR, path)`. This means the API and the frontend are served from the same Python process — no separate web server needed.

**Role separation at the UI level:** The three `app.html` files are physically separate. The resident UI never loads admin controls. The driver UI never shows billing. Role enforcement at the API level (JWT + decorators) is the security boundary; role separation at the UI level is the UX boundary.

**Mobile-first:** The resident and driver UIs are designed for iPhone/Android browser screens (390px wide). No framework dependency means they load fast on slow mobile connections.

After login, the JWT is stored in `localStorage`. Every fetch call attaches it as `Authorization: Bearer <token>`. When the token expires (24 hours), the API returns 401 and the frontend redirects to login.

---

## 11. Key Engineering Quality Decisions

These map directly to the Technology rubric criteria.

### Scalability

| What | How |
|---|---|
| **Concurrent DB access** | `ThreadedConnectionPool` (1–10 connections), thread-safe |
| **Stateless auth** | JWTs mean adding Flask app servers requires no session synchronisation |
| **Cloud DB** | Supabase PostgreSQL scales horizontally; moving to a larger tier is a config change |
| **Heap scheduler** | O(n log n) build, O(log n) per extraction — handles hundreds of communities |

### Robustness to Change

| Change | Mechanism |
|---|---|
| Add a new zone | One `INSERT` into `zones` + one `INSERT` into `zone_schedule` — no code change |
| Change scheduler aggressiveness | `POST /api/admin/threshold` — runtime, no redeploy |
| Add a new waste type | `POST /api/admin/waste-categories` — runtime CRUD |
| Add a new app server | Stateless JWT — just point it at the same DB |
| Move from Supabase to self-hosted PostgreSQL | Change `DATABASE_URL` env var — zero code changes |

### SE Practices

- **Layered architecture:** database → auth → scheduler → storage → routes. Each layer is independently testable and replaceable.
- **Context manager pattern:** `get_connection()` and `get_cursor()` guarantee transactions are always committed or rolled back, and connections always return to the pool.
- **Decorator pattern:** `@auth_required` and `@admin_required` keep authentication logic out of business logic.
- **Singleton pattern:** `BinPredictor.get_instance()` ensures the 3.4M-parameter model is loaded once and shared.
- **App factory pattern:** `create_app()` keeps the Flask app testable and configurable.
- **Parameterised queries:** All SQL uses `%s` placeholders — no SQL injection surface.

### Efficiency

- **MobileNetV2:** Designed for mobile inference. Uses depthwise separable convolutions: far fewer multiply-accumulate operations per layer compared to a standard CNN.
- **Priority queue:** Heap-based scheduler ensures highest-demand communities are always served first, in O(log n) time per dequeue.
- **Haversine routing:** Pure-Python, no external routing API call. Sub-millisecond computation.
- **Client-side image compression:** Before upload, the resident UI compresses the image in the browser to reduce upload size and server-side processing time.
- **DB indexes:** 15 indexes on the most-queried columns ensure common queries (by status, by date, by user_id) use index scans, not table scans.

---

## 12. End-to-End Request Flows

### Flow A: Resident scans a full bin

```
[Browser] Selects photo → compresses → multipart POST /api/bin-scan
                                          Authorization: Bearer <jwt>
[Flask] auth_required decorator
  → decode JWT → g.user_id = 42
[Flask] BinPredictor.get_instance().is_loaded() → True
[Flask] PIL.Image.verify() → valid image
[Flask] Resolve address_id → look up in addresses table, confirm user_id = 42
[Flask] predictor.predict(image_bytes)
  → preprocess: resize to 224×224, scale to [-1,1]
  → model.predict() → [0.05, 0.82, 0.13]  (probs for not_full, full, overflowing)
  → predicted_class = "full", confidence = 0.82, fill_level = 85
  → is_full = True (class=1, confidence ≥ 0.65)
[Flask] INSERT bin_scans(address_id=5, is_full=True, fill_level=85, ...)
  → trg_bin_scan_create_request fires → INSERT pickup_requests if no open request
[Flask] upload_bin_image() → Supabase Storage → image_url returned
[Flask] UPDATE bin_scans SET image_url = ...
[Flask] INSERT notifications('Bin Scan — Full Bin Detected')
[Flask] conn.commit()
[Flask] check_and_schedule_community("Kingston")  (outside transaction)
  → SELECT COUNT(*) pending in Kingston → 12 ≥ threshold(10)
  → build CommunityPriority for Kingston (req_ids, addr_ids, centroid)
  → _find_nearest_truck() → GCB-001 (2.3 km away)
  → INSERT routes(truck_id=1, route_name="Auto-Kingston-2026-05-10", ...)
  → INSERT route_stops for each address
  → UPDATE pickup_requests SET status='assigned'
  → UPDATE trucks SET status='on_route'
  → INSERT notifications for all Kingston users: "Truck dispatched"
  → conn.commit()
  → return {route_id: 17, truck_id: 1, community: "Kingston", request_count: 12}
[Flask] Return HTTP 201 with scan result + schedule info
[Browser] Shows fill-level ring (85%) + "Pickup request submitted"
```

### Flow B: Admin cancels a route

```
[Browser] Admin clicks Cancel on Route #17
POST /api/admin/override  { "action": "cancel_route", "route_id": 17 }
  Authorization: Bearer <admin_jwt>
[Flask] admin_required → auth_required (valid) → role check → "admin" ✓
[Flask] UPDATE trucks SET status='available' WHERE truck_id = (route 17's truck)
[Flask] UPDATE routes SET status='cancelled' WHERE route_id=17
[Flask] UPDATE pickup_requests SET status='pending', route_id=NULL WHERE route_id=17
[Flask] conn.commit()
[Flask] Return 200 { "message": "Route 17 cancelled" }
[Browser] Route disappears from schedule list; truck shows as available
```

### Flow C: Driver completes last stop

```
[Driver Browser] Taps "Done" on stop #5
POST /api/driver/stops/23/complete
  Authorization: Bearer <driver_jwt>
[Flask] auth_required → g.user_id = 7 (driver Davis)
[Flask] Verify stop 23 belongs to a truck where driver_id = 7 → ✓
[Flask] UPDATE route_stops SET status='completed', arrived_at=NOW(), completed_at=NOW()
[Flask] UPDATE pickup_requests SET status='completed' (for that stop's address)
[Flask] SELECT COUNT(*) remaining stops WHERE route_id=? AND status != 'completed'
  → remaining = 0
[Flask] UPDATE routes SET status='completed', end_time=NOW()
[Flask] UPDATE trucks SET status='available'
[Flask] conn.commit()
[Flask] Return { "message": "Stop marked complete", "route_complete": true }
[Driver Browser] Progress bar hits 100%, route shown as complete
```

---

## 13. Q&A Cheat Sheet

**Q: Why not Django?**
Flask is a micro-framework — every route and query is explicit. Django's ORM would abstract away the SQL, making it harder to reason about transaction boundaries in the scheduler and harder to write the complex aggregate queries needed for priority queue construction.

**Q: Why PostgreSQL and not MySQL or MongoDB?**
The data is highly relational — routes reference trucks, stops reference addresses, requests reference routes. A relational database with foreign key constraints and triggers is the right tool. PostgreSQL specifically was chosen because Supabase uses it natively, and its `JSONB` type let us store the flexible `areas` array in `zone_schedule` without a separate table.

**Q: What is catastrophic forgetting?**
In transfer learning, if you unfreeze a pre-trained network and train it with a large learning rate on a small dataset, the gradient updates will overwrite the learned weights — destroying what the model learned from millions of training images. Phase 2 uses lr=1e-5 (100× smaller than Phase 1) to make updates small enough to adapt the model to bins without forgetting ImageNet features.

**Q: How does the scheduler prevent double-booking?**
The `used_trucks` set in `run_scheduler()` tracks truck IDs assigned in the current run. `_find_nearest_truck()` skips trucks in `exclude_ids`. Additionally, the DB query filters `WHERE status = 'available'` — trucks marked `on_route` by a previous commit are excluded even in edge cases.

**Q: How does the system handle a 503 from the AI model?**
The `/api/bin-scan` endpoint checks `predictor.is_loaded()` first. If the model file doesn't exist, it returns HTTP 503 with a clear message: "Run `python model/train.py`". Manual pickup requests (`POST /api/request-pickup`) still work — the AI feature degrades gracefully without taking down the rest of the system.

**Q: How does Google OAuth work server-side?**
The client (browser) receives a Google-signed JWT called an ID token. The server passes it to `google.oauth2.id_token.verify_oauth2_token()`, which fetches Google's public keys and verifies the signature. If valid, Google guarantees the email in the token is authentic. The server then issues its own application JWT, so from that point the auth flow is identical to email/password.

**Q: What prevents a resident from accessing admin routes?**
Three layers: (1) The resident UI never renders admin controls. (2) The `@admin_required` decorator checks `g.user_role == 'admin'` and returns HTTP 403 if not. (3) `g.user_role` comes from the JWT's `role` claim, which is set at login and cannot be modified by the client without knowing the `JWT_SECRET`.

**Q: What does `DECIMAL(10,8)` mean for GPS coordinates?**
DECIMAL(10,8) stores up to 10 total digits with 8 after the decimal point. For latitude (-90 to +90), this gives 6 decimal places of precision after the integer part — that's approximately 11 centimetres of accuracy, far more than GPS can deliver in practice (typically 3-5 metres). It was chosen to match the precision used by most GPS systems and the Google Maps API.

**Q: How is the fill level calculated?**
It is computed from the model's probability vector, not just the predicted class. A photo predicted as `not_full` with some `full` probability will show a moderate fill level, not zero. This gives residents a more useful signal than a binary answer. The ranges are: 0–65 for `not_full`, 65–90 for `full`, 90–100 for `overflowing`.

**Q: Can the threshold be set to 1 to test immediately?**
Yes. `POST /api/admin/threshold {"threshold": 1}` sets it to 1. The next `POST /api/request-pickup` will trigger a truck dispatch immediately. This is one of the live demo control points.

**Q: How do zones and communities relate?**
A zone is the official NSWMA geographic boundary (Leighton Calder Zone 1, etc.). A community in the priority scheduler is simply the `city` field from the `addresses` table — a coarser grouping used by the event-driven scheduler. A zone can contain multiple community names. The default schedule works at zone level (using the `zone_schedule` template); the priority scheduler works at community/city level (grouping pending requests by `a.city`).
