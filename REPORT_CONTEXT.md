# Guber — Final Report Context Document
**Course:** COMP3901 Capstone Project — University of the West Indies
**Group Members:** Kurt, Nik, David, Nahiem
**Project Name:** Guber — AI-Powered Waste Collection Management System

---

## INSTRUCTIONS FOR THE AI WRITING THE REPORT

You are writing a formal technical final report for a university capstone project. The report is graded on four dimensions:

1. **Quality of Language (10%)** — Formal, precise technical English. No informal phrasing.
2. **Problem Definition and Investigation (10%)** — Clear articulation of the problem, its context, why it matters, and the technologies investigated.
3. **Description of the Solution / Implementation (15%)** — Design decisions, architecture, clever implementation choices, and justification for each.
4. **Functionality, Results and Analysis (15%)** — How successful the project was, how thoroughly the problem was assessed, and what improvements could be made with hindsight.

Use all of the information below. Do not invent facts. Cite design decisions using the reasoning provided.

---

## 1. PROBLEM DEFINITION

### Context
The National Solid Waste Management Authority of Jamaica (NSWMA) is the government body responsible for garbage collection across Jamaica. Prior to this project, the entire scheduling and dispatch workflow was manual:

- Admins constructed routes by hand and distributed paper route sheets to drivers.
- Residents had no visibility into when their area would be collected.
- Overflowing bins were reported by phone call — slow, unreliable, and prone to missed reports.
- There was no data-driven mechanism for detecting demand hotspots and deploying trucks proactively.
- Drivers navigated without digital assistance, had no way to log incidents in real time, and could not signal route progress to administrators.

This caused inefficiency (trucks dispatched to low-need areas while high-need areas waited), poor resident experience, and no analytics trail for the authority to improve operations over time.

### The Need
A digitised system was needed that could:
- Automatically determine whether a resident's bin needed collection (removing the dependency on the resident self-reporting).
- Intelligently dispatch the nearest available truck to communities with concentrated demand, without waiting for a scheduled zone day.
- Give drivers a live digital route with navigation links, incident reporting, and stop-completion tracking.
- Give administrators a unified dashboard: live truck positions, approval queues, analytics, and runtime control over scheduling parameters.
- Support the full lifecycle of a pickup request from photo to completion with traceability at every step.

### Why This Is Useful
Jamaica's urban communities — particularly Kingston — experience waste backlogs that pose public health risks. A system that can detect a surge in demand (ten or more pending requests in one community) and automatically dispatch a truck reduces both overflow time and manual workload for administrators. The NSWMA already owns a fleet tracked loosely by GPS; Guber formalises that tracking and connects it to the scheduling logic.

---

## 2. TECHNOLOGY INVESTIGATION

The project required investigation and selection across five technology domains:

### 2.1 Machine Learning Framework
**Investigated:** TensorFlow/Keras, PyTorch, scikit-learn.
**Chosen:** TensorFlow 2.16 with Keras.
**Reason:** Keras provides a high-level API for building and training CNNs with pre-trained ImageNet weights available through `keras.applications`. The `tf.data` pipeline allows augmentation to run in parallel with training on CPU/GPU without disk I/O overhead. TensorFlow's `model.predict()` is thread-safe when used with a singleton, which matters in a multi-threaded Flask server.

### 2.2 CNN Architecture — Transfer Learning
**Investigated:** Training from scratch, VGG16, ResNet50, MobileNetV2, EfficientNetB0.
**Chosen:** MobileNetV2 pre-trained on ImageNet.
**Reason:** MobileNetV2 was designed for mobile and edge inference. It uses depthwise separable convolutions which drastically reduce the number of multiply-accumulate operations versus a standard convolutional layer. For three output classes on a dataset of 900 training images, MobileNetV2's compact architecture reduces the risk of overfitting compared to VGG16 or ResNet50. Its ImageNet pre-training means rich, generalisable feature representations are available from the start — the model does not need to learn basic vision from scratch.

### 2.3 Web Backend Framework
**Investigated:** Django, FastAPI, Flask.
**Chosen:** Flask 3.0.
**Reason:** Flask is a micro-framework — every route, database call, and transaction boundary is explicit in application code. Django's ORM abstracts SQL away, which would complicate the complex aggregate queries required by the scheduling engine (grouped request counts, community centroids computed via `AVG(latitude)`). Flask's simplicity also made it easier to implement the app factory pattern for testability and to keep the scheduler's transaction logic visible and auditable.

### 2.4 Database
**Investigated:** MySQL, MongoDB, PostgreSQL (self-hosted), PostgreSQL via Supabase.
**Chosen:** PostgreSQL on Supabase.
**Reason:** The data model is highly relational — routes reference trucks, route stops reference addresses, pickup requests reference routes. A relational database with foreign key constraints and `ON DELETE` behaviour was the correct choice. PostgreSQL specifically was chosen for its `JSONB` type (used to store variable-length area arrays in `zone_schedule` without a separate junction table) and its support for `CHECK` constraints and database triggers. Supabase provides managed PostgreSQL with an integrated S3-compatible object store, eliminating infrastructure management for a pilot deployment. Migration to self-hosted PostgreSQL requires only a connection string change — no code changes.

### 2.5 Frontend
**Investigated:** React, Vue.js, plain HTML/CSS/JavaScript.
**Chosen:** Plain HTML/CSS/JavaScript (no framework).
**Reason:** The target users include residents and drivers accessing the system on mobile browsers over mobile data connections in Jamaica. A framework-free frontend has no build step, no NPM dependency chain, and no risk of breaking changes from upstream package updates. The resident and driver UIs load fast on slow connections. Three physically separate HTML files (`resident/app.html`, `driver/app.html`, `admin/app.html`) enforce UI-level role separation — not just route guards.

---

## 3. SOLUTION DESCRIPTION

### 3.1 System Architecture

Guber is a three-tier system:

```
FRONTEND  (Plain HTML / CSS / JavaScript)
  frontend/resident/app.html  — mobile UI for residents
  frontend/driver/app.html    — mobile UI for drivers
  frontend/admin/app.html     — desktop UI for administrators
          |
          | HTTP + JSON (Bearer JWT)
          |
BACKEND  (Python 3.12 · Flask)
  app/routes.py     — 59 REST API endpoints
  app/auth.py       — JWT creation and role-enforcement decorators
  app/scheduler.py  — priority-queue and zone scheduling engine
  app/database.py   — psycopg2 thread-safe connection pool
  app/storage.py    — Supabase Storage (bin image uploads)
  model/predict.py  — BinPredictor singleton (CNN inference)
  model/bin_classifier.py — MobileNetV2 architecture definition
          |
          | psycopg2 (PostgreSQL wire protocol)
          |
DATA  (PostgreSQL on Supabase)
  10 relational tables, 15 indexes, 2 triggers
  Supabase Storage — bin scan images (object store)
```

Flask serves both the backend API and the frontend static files from a single process. The root path `/` serves `login.html`; all other paths serve files from the `frontend/` directory. This means no separate web server is needed for local or pilot deployment.

### 3.2 Database Schema

Ten tables with foreign key integrity:

| Table | Purpose |
|---|---|
| `users` | All three roles in one table; `role` CHECK constraint; PBKDF2-SHA256 password hashing |
| `zones` | NSWMA geographic collection zones with centroid GPS |
| `zone_schedule` | Weekly collection template per zone; `areas` stored as JSONB |
| `addresses` | Resident addresses with GPS coordinates; links to zone |
| `trucks` | Fleet with status, driver FK, and last-known GPS position |
| `pickup_requests` | Core work item with lifecycle `pending → approved → assigned → completed` |
| `routes` | A truck's work order for a day; distinguishes `default` vs `priority` schedule type |
| `route_stops` | Individual stops in a route with completion tracking |
| `bin_scans` | AI scan results; image URL references Supabase Storage |
| `notifications` | In-app inbox for all roles |

Two database triggers:
- `trg_updated_at` — a `BEFORE UPDATE` trigger on all mutable tables sets `updated_at = NOW()` automatically, eliminating the risk of forgetting to timestamp updates in application code.
- `trg_bin_scan_create_request` — an `AFTER INSERT` trigger on `bin_scans` that fires when `is_full = TRUE`. It checks for a duplicate pending request and, if none exists, inserts a `pickup_request` automatically at the database level. This acts as a safety net if the application layer fails between the bin scan insert and the explicit request creation call.

Fifteen indexes target the most performance-critical query patterns: request status lookups, route date filters, truck availability checks, and per-user notification queries.

### 3.3 Authentication and Authorisation

Authentication is stateless JWT (JSON Web Token) using HMAC-SHA256:

```
Payload: { sub: user_id, role: "resident|driver|admin", iat, exp: +24h }
```

The server signs but never stores the token. Any Flask worker can verify any token independently — no shared session state is needed, which means the system can scale horizontally without a session store.

Two Python decorators enforce access control:
- `@auth_required` — decodes the Bearer token, writes `g.user_id` and `g.user_role` into Flask's request context.
- `@admin_required` — chains `@auth_required` then checks `g.user_role == 'admin'`, returning HTTP 403 otherwise.

Role enforcement is centralised in these two decorators, not scattered across individual endpoint logic.

Google OAuth is also supported. The client receives a Google-signed ID token; the server verifies it using `google.oauth2.id_token.verify_oauth2_token()` against Google's public keys. On success, the server issues its own application JWT and the flow is identical to email/password from that point.

### 3.4 AI Bin Classification Model

**Architecture:** MobileNetV2 (ImageNet pre-trained) with a custom classification head:

```
Input: 224 × 224 × 3 image
  → MobileNetV2 base (154 layers, 2,257,984 parameters)
  → GlobalAveragePooling2D  (7×7×1280 → 1280)
  → Dense(256, ReLU) → BatchNorm → Dropout(0.4)
  → Dense(128, ReLU) → BatchNorm → Dropout(0.3)
  → Dense(3, Softmax)
Output: [P(not_full), P(full), P(overflowing)]
Total parameters: 2,620,739
```

**Training Dataset:** 900 training images and 180 validation images, balanced across three classes (300 per class in training, 60 per class in validation).

**Two-Phase Transfer Learning:**

*Phase 1 — Feature Extraction (up to 10 epochs, Adam lr=1e-3):*
The MobileNetV2 base is fully frozen. Only the 361,987-parameter custom head is trained. This converges rapidly because general image features from ImageNet are already suitable for bin classification.

*Phase 2 — Fine-Tuning (up to 20 epochs, Adam lr=1e-5):*
The last 30 layers of MobileNetV2 are unfrozen while earlier layers remain frozen. The learning rate is reduced 100-fold to lr=1e-5. This is the critical hyperparameter decision: a large learning rate would cause catastrophic forgetting — the gradient updates would overwrite the ImageNet representations learned from 1.4 million images. At lr=1e-5, updates are small enough to adapt the later layers to bin-specific visual patterns without destroying the base representations.

EarlyStopping (patience=3 in Phase 1, patience=5 in Phase 2) and ModelCheckpoint (save best validation accuracy) are used to prevent overfitting.

**Data Augmentation** (training only):
- `RandomFlip("horizontal")` — bins photographed from either side
- `RandomRotation(0.15)` — ±15° camera tilt
- `RandomZoom(0.15)` — ±15% zoom variation
- `RandomBrightness(0.2)` and `RandomContrast(0.2)` — lighting variation

Augmentation runs in the `tf.data` pipeline with `AUTOTUNE` parallelism — no extra disk storage for augmented copies.

**Class Weighting:**
Weight formula: `weight_i = total / (num_classes × count_i)`. This compensates for class imbalance so overflowing bins (rarer in practice) are not neglected during training.

**Training Results:**
```
Phase 1: Epoch 1 → val_accuracy: 1.0000. Early stopping at epoch 4.
Phase 2: val_accuracy: 1.0000 at epoch 1. Early stopping at epoch 6.

Final classification report (180 validation images):
              precision  recall  f1-score  support
    not_full     1.0000  1.0000    1.0000       60
        full     1.0000  1.0000    1.0000       60
 overflowing     1.0000  1.0000    1.0000       60
    accuracy                       1.0000      180
```

**Inference Pipeline (BinPredictor singleton):**
The model is loaded once at Flask startup and shared across all requests (Singleton pattern). For each uploaded image:
1. PIL validates the format (catches corrupt files immediately).
2. Image is resized to 224×224 and normalised to [−1, 1] (MobileNetV2 requirement).
3. `model.predict()` returns a probability vector of shape (3,).
4. `argmax` gives the predicted class and confidence.
5. `is_full = True` when `class ∈ {full, overflowing}` AND `confidence ≥ 0.65`.

The 0.65 confidence threshold (configurable via `BIN_CONFIDENCE_THRESHOLD` env var) prevents borderline images from triggering unnecessary pickups.

**Fill Level Calculation:**
Rather than a step function, the fill level uses the full probability vector for a continuous estimate:
- `not_full`: level = P(full)×65 + P(overflowing)×100 → range 0–65
- `full`: level = 65 + P(full)×25 → range 65–90
- `overflowing`: level = 90 + P(overflowing)×10 → range 90–100

This gives residents a more informative reading than a binary yes/no.

**Graceful Degradation:**
If the model file is absent, the `/api/bin-scan` endpoint returns HTTP 503. Manual pickup requests continue to work — the AI feature degrades without taking down the rest of the system.

### 3.5 Scheduling Engine

Two independent scheduling modes run in parallel:

**Mode 1 — Default Zone Schedule (`generate_default_routes`)**
Each zone has a weekly collection template in the `zone_schedule` table. When triggered (manually or automatically), the engine:
1. Queries all zones scheduled for today's ISO day of week.
2. For each zone, applies idempotency: skips if a `default` route already exists for that zone today.
3. Calls `_find_nearest_truck()` using Haversine distance to the zone centroid.
4. Inserts a route, attaches pending/approved requests as stops, marks the truck `on_route`, and notifies residents.

Complexity: O(Z × T) where Z = zones scheduled today, T = available trucks.

**Mode 2 — Priority Queue Scheduler (`run_scheduler`)**
Fires automatically after every approved pickup request and every full bin scan. Also triggerable by admin.

A max-heap (implemented using Python's `heapq` min-heap with negated counts) ranks communities by pending request volume:

```python
@dataclass(order=True)
class CommunityPriority:
    neg_count: int        # negated → heapq gives highest demand first
    city: str
    request_ids: list
    address_ids: list
    centroid_lat: float   # AVG(latitude) of pending request addresses
    centroid_lng: float   # AVG(longitude) of pending request addresses
```

The SQL query groups all communities with pending/approved requests, computing counts and geographic centroids simultaneously:
```sql
SELECT a.city, COUNT(*) AS cnt,
       AVG(a.latitude) AS clat, AVG(a.longitude) AS clng, ...
FROM pickup_requests pr
JOIN addresses a ON a.address_id = pr.address_id
WHERE pr.status IN ('pending', 'approved')
GROUP BY a.city
ORDER BY cnt DESC
```

The scheduling loop pops communities in demand order, finds the nearest available truck not already assigned in this run (`used_trucks` set), creates a route, and notifies residents. A community below `COMMUNITY_PRIORITY_THRESHOLD` (default: 10) is skipped.

Heap build: O(n log n). Each extraction: O(log n).

**Haversine Distance** (used by both modes):
```
d = 2R · arctan2(√a, √(1−a))
where a = sin²(Δlat/2) + cos(lat1)·cos(lat2)·sin²(Δlon/2)
R = 6371.0 km
```
Great-circle distance accounts for Earth's curvature. Pure Python, sub-millisecond per call. A 50 km radius limit (`SCHEDULING_RADIUS_KM`) prevents cross-island truck assignments.

**Emergency Dispatch:**
Bypasses approval status and threshold checks entirely. Used for disaster response, broken-down truck coverage, or event backlogs. Admin-only endpoint.

**Runtime Configuration:**
`COMMUNITY_PRIORITY_THRESHOLD` can be changed at runtime via `POST /api/admin/threshold`. The new value is written directly to the module-level `Config` class and takes effect immediately for all subsequent scheduler calls — no redeploy required.

### 3.6 API Layer

59 REST endpoints in `app/routes.py`, organised by role. All protected endpoints require `Authorization: Bearer <token>`. Admin endpoints additionally require `@admin_required`.

All SQL uses `%s` placeholders with values passed as separate tuples (psycopg2 parameterisation) — no SQL injection surface exists in the codebase.

All write operations use the `get_connection()` context manager which commits on success and rolls back on any exception. This guarantees atomic transactions — a partial write (e.g., route inserted but stops failed) is always rolled back.

Key endpoint groups:
- **Auth:** email/password login, Google OAuth, registration.
- **Resident:** bin scan upload, manual pickup request, schedule view, truck tracking, address management, notifications.
- **Driver:** route + stops, stop completion (auto-completes route on last stop), incident reporting, GPS push.
- **Admin:** schedule generation, scheduler trigger, fleet management, route override, threshold configuration, waste category CRUD, five reporting endpoints.

### 3.7 Connection Pool

`psycopg2.pool.ThreadedConnectionPool(minconn=1, maxconn=10)` maintains pre-opened PostgreSQL connections. Opening a connection takes ~50–100 ms (TCP handshake, SSL, authentication). Pooling eliminates per-request connection overhead and protects Supabase's connection limit.

`ThreadedConnectionPool` is thread-safe — multiple Flask worker threads can call `getconn()` and `putconn()` concurrently without race conditions.

`RealDictCursor` returns query rows as Python dicts keyed by column name, not index-based tuples. This makes queries self-documenting and eliminates positional-index bugs.

### 3.8 Cloud Storage

Bin images are stored in Supabase Storage (S3-compatible), not in PostgreSQL. Storing binary image data in a relational database wastes storage, slows backups, and complicates queries. The `bin_scans` table stores only the public URL. On scan deletion, `delete_bin_image()` removes the object from Supabase Storage before deleting the database row, preventing orphaned objects.

### 3.9 Frontend Design

Three physically separate single-page applications:
- **Resident UI** (`frontend/resident/app.html`): mobile-first, designed for 390 px screens. Camera access for bin scanning; fill-level ring animation; pickup request status; scheduled collection view; truck location tracking.
- **Driver UI** (`frontend/driver/app.html`): mobile-first. Leaflet.js interactive route map with bin alert overlays and Google Maps deep-links for turn-by-turn navigation; stop checklist with completion tracking; incident reporting form; real-time GPS position push.
- **Admin UI** (`frontend/admin/app.html`): desktop-first. Five logical panels — Operations (schedule, dispatch), Fleet (live map, truck roster), Requests (approval queue), Community (demand chart, threshold alerts), Reports (five analytics tabs including waste type breakdown, clearance time, collection frequency, backlog alerts, driver incidents).

The JWT is stored in `localStorage`. Every fetch attaches it as a Bearer header. On 401, the frontend redirects to login.

Before upload, the resident UI compresses the bin image in-browser, reducing upload size and server-side processing time.

---

## 4. FUNCTIONALITY AND RESULTS

### 4.1 Delivered Features

All core features were successfully implemented and demonstrated:

| Feature | Status |
|---|---|
| Resident bin scan → AI classification → auto-request | Complete |
| Manual pickup request with waste type selection | Complete |
| JWT authentication + Google OAuth | Complete |
| Priority-queue scheduler with Haversine routing | Complete |
| Default zone schedule generation | Complete |
| Emergency dispatch (threshold bypass) | Complete |
| Driver route map with Leaflet.js + Google Maps deep-links | Complete |
| Stop completion with atomic route/truck status update | Complete |
| Driver incident reporting with admin notification | Complete |
| Real-time truck GPS tracking | Complete |
| Admin 5-panel dashboard with live data | Complete |
| Admin approval queue with bulk approve | Complete |
| Fleet and driver management (add/delete/assign) | Complete |
| 5-tab analytics reports | Complete |
| Runtime threshold configuration | Complete |
| Waste category CRUD | Complete |
| Notifications for all three roles | Complete |
| Supabase Storage for bin images | Complete |
| Database triggers for auto-request and auto-timestamp | Complete |

### 4.2 AI Model Performance

The trained MobileNetV2 classifier achieved **100% precision, recall, and F1-score on all three classes** across 180 validation images (60 per class). Training ran to completion in under 2 minutes on a standard laptop CPU.

This result should be contextualised: the validation set of 180 images, while balanced, is small. The perfect score is consistent with the MobileNetV2 base's strong ImageNet representations and the relatively low intra-class variation in the dataset (bin photos share common shapes, textures, and backgrounds). Real-world deployment would require a larger and more diverse dataset — collected in varied lighting, weather, and bin designs — to obtain a more representative accuracy estimate.

### 4.3 End-to-End Request Flow

The complete path from resident action to truck dispatch works as follows:
1. Resident opens the app, selects bin photo.
2. Browser compresses image, posts to `/api/bin-scan`.
3. Backend validates JWT, runs PIL check, executes MobileNetV2 inference.
4. If `is_full = True` and `confidence ≥ 0.65`: inserts `bin_scan` and `pickup_request` (database trigger provides a second safety net).
5. Image uploads to Supabase Storage; URL written back to `bin_scans`.
6. Resident receives an in-app notification confirming the request.
7. `check_and_schedule_community("Kingston")` fires outside the transaction.
8. If pending count ≥ threshold: heap built, nearest truck found via Haversine, route created, request statuses updated to `assigned`, truck status updated to `on_route`, residents notified.
9. Driver's map shows the new route; driver taps "Done" on each stop.
10. On last stop: route status → `completed`, truck status → `available` — all in one atomic transaction.

### 4.4 Scheduling Performance

The priority-queue scheduler is O(n log n) to build and O(log n) per extraction, where n is the number of communities with pending requests. For Jamaica-scale data (tens of communities, tens of trucks), each full scheduler run completes in well under 100 ms. The lightweight `check_and_schedule_community()` single-community check is even faster — a single aggregate SQL query followed by at most one heap operation.

### 4.5 Improvements With Hindsight

**Dataset size and diversity:**
The model was trained on 900 images. A production deployment would require thousands of images collected across different bin types, lighting conditions, weather, and angles. The current 100% validation accuracy likely reflects dataset homogeneity more than generalisation. Active learning (having the model flag low-confidence predictions for human labelling) would be an effective strategy for growing the dataset in production.

**Route optimisation:**
The current scheduler assigns trucks to communities by straight-line Haversine distance. It does not optimise the sequence of stops within a route (the Travelling Salesman Problem, or TSP). A nearest-neighbour heuristic or OR-Tools integration would reduce total route distance and driver time.

**Offline support:**
The driver UI requires a live internet connection. Drivers in areas with poor coverage cannot mark stops complete. A Progressive Web App (PWA) with a service worker could queue completions locally and sync when connectivity returns.

**Real-time updates:**
The admin live fleet map currently polls the truck location endpoint on a timer. WebSocket or Server-Sent Events (SSE) would push updates immediately, reducing both latency and redundant HTTP traffic.

**Turn-by-turn routing:**
The driver map shows stops as markers with a Google Maps deep-link. A true embedded turn-by-turn experience (e.g., via the Google Maps Directions API or OSRM) would be more practical for drivers, especially on routes with many stops.

**Load testing:**
The system was tested manually against a seeded demo dataset. Formal load testing (e.g., with Locust) against concurrent bin scan uploads and scheduler runs would validate that the ThreadedConnectionPool and singleton model serve concurrent requests correctly at scale.

**Automated testing:**
Unit tests for the Haversine function, heap scheduler, and fill-level calculator were not written during the project. A pytest suite covering these components would catch regressions and make future changes safer.

---

## 5. KEY DESIGN DECISIONS SUMMARY

| Decision | Choice | Why |
|---|---|---|
| ML framework | TensorFlow/Keras | Thread-safe inference, mature tf.data pipeline, MobileNetV2 available out of the box |
| CNN base | MobileNetV2 | Designed for mobile inference; depthwise separable convolutions; strong ImageNet features |
| Fine-tune LR | 1e-5 | 100× smaller than Phase 1 to prevent catastrophic forgetting of ImageNet representations |
| Backend framework | Flask | Micro-framework; explicit SQL; full control over transaction boundaries |
| Database | PostgreSQL (Supabase) | Relational model fits the schema; JSONB for flexible area storage; triggers for automation |
| Auth | Stateless JWT | No session store needed; horizontal scaling trivial |
| Scheduler | Max-heap priority queue | Guarantees highest-demand communities are served first in O(log n) time |
| Distance | Haversine | Correct great-circle distance; pure Python; sub-millisecond |
| Frontend | Plain HTML/CSS/JS | No build step; fast on mobile; no framework dependency risk |
| Image storage | Supabase Storage (S3) | Keeps binary data out of PostgreSQL; standard object store protocol |
| Connection pool | ThreadedConnectionPool | Pre-opened connections; thread-safe; protects DB connection limit |

---

## 6. TECHNOLOGY STACK (COMPLETE)

| Layer | Technology | Version |
|---|---|---|
| Language | Python | 3.12 |
| Web framework | Flask + Flask-CORS | ≥3.0 |
| Database driver | psycopg2-binary | ≥2.9 |
| Authentication | PyJWT | ≥2.8 |
| Google OAuth | google-auth | ≥2.0 |
| Machine learning | TensorFlow / Keras | ≥2.16 |
| Image processing | Pillow | ≥10.3 |
| Numerical computing | NumPy | ≥1.26 |
| Model evaluation | scikit-learn | ≥1.4 |
| Database | PostgreSQL (Supabase managed) | — |
| Object storage | Supabase Storage (S3-compatible) | — |
| Frontend mapping | Leaflet.js | CDN |
| Frontend charts | Chart.js | CDN |
| Frontend | Plain HTML / CSS / JavaScript | — |
| Deployment | Gunicorn + Nginx | — |

---

## 7. PROJECT STRUCTURE

```
capstone-project/
├── app/
│   ├── routes.py         59 REST API endpoints
│   ├── scheduler.py      Priority-queue + default zone scheduler
│   ├── auth.py           JWT creation and role decorators
│   ├── database.py       psycopg2 ThreadedConnectionPool + context managers
│   ├── storage.py        Supabase Storage client
│   └── config.py         Environment-driven configuration
├── model/
│   ├── bin_classifier.py MobileNetV2 architecture definition
│   ├── train.py          Two-phase training script
│   ├── predict.py        BinPredictor singleton (inference)
│   └── bin_classifier_best.keras  Trained model weights
├── frontend/
│   ├── login.html
│   ├── resident/app.html Mobile resident UI
│   ├── driver/app.html   Mobile driver UI
│   ├── admin/app.html    Desktop admin UI
│   ├── css/design-system.css
│   ├── js/api.js
│   └── icons/sprite.svg
├── security/
│   ├── rate_limiter.py
│   ├── redis_cache.py
│   └── middleware.py
├── deploy/
│   ├── nginx.conf
│   └── gunicorn.conf.py
├── schema.sql            Full PostgreSQL schema (10 tables, 15 indexes, triggers)
├── schema_additions.sql  Incremental additions (incidents table, etc.)
├── seed_users.py         Demo accounts (admin / driver / resident)
├── seed_trips.py         Demo routes, requests, and incidents
├── requirements.txt
└── run.py                Flask entry point (calls create_app())
```

---

## 8. DEMO CREDENTIALS

| Role | Email | Password |
|---|---|---|
| Admin | admin@gcms.dev | Admin123! |
| Driver | driver@gcms.dev | Driver123! |
| Resident | resident@gcms.dev | Resident123! |

---

*End of context document. All facts above are drawn directly from the project source code, training logs, README, and system documentation.*
