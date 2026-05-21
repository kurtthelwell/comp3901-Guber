# Guber — AI-Powered Waste Collection Management System

> COMP3901 Capstone Project · University of the West Indies  
> **Group:** Kurt · Nik · David · Nahiem

Guber digitises the entire garbage collection workflow for the **National Solid Waste Management Authority of Jamaica (NSWMA)**. Residents photograph their bins, an AI model classifies the fill level, and a priority-queue scheduling algorithm dispatches the nearest available truck — all without manual intervention. Admins retain full oversight and approval authority before any truck is dispatched.

---

## What it does

| Role | Core capability |
|---|---|
| **Resident** | Photograph bin → AI classifies fill level → auto-submit pickup request if full; view schedule, track truck, manage requests |
| **Driver** | View assigned route on an interactive map with bin-alert overlays; mark stops complete; report incidents in real time |
| **Admin** | Approve/reject pickup requests; manage fleet and drivers; monitor live truck positions on a map; run or trigger scheduling; view 5-tab analytics reports |

### Key technical features
- **MobileNetV2 CNN** — two-phase transfer learning (ImageNet → bin fill level); three output classes (`not_full`, `full`, `overflowing`)
- **Priority-queue scheduler** — max-heap ranks communities by pending approved requests; Haversine distance assigns nearest available truck in O(log n)
- **Human-in-the-loop dispatch** — admin must approve requests before the scheduler can dispatch a truck (emergency bypass available for disaster scenarios)
- **JWT authentication** — stateless, role-scoped; Google OAuth supported
- **Leaflet.js route map** — driver sees all stops, full/overflowing bin markers, and a Google Maps deep-link for turn-by-turn navigation
- **PostgreSQL on Supabase** — thread-safe connection pool, parameterised queries, database triggers for auto-request creation on full bin scans

---

## Tech stack

| Layer | Technology |
|---|---|
| Backend | Python 3.12 · Flask · psycopg2 |
| AI/ML | TensorFlow · Keras · MobileNetV2 |
| Database | PostgreSQL (Supabase) |
| Storage | Supabase Storage (bin scan images) |
| Frontend | Plain HTML / CSS / JavaScript (no framework) |
| Auth | PyJWT · Google Identity Services |

---

## Project structure

```
capstone-project/
├── app/
│   ├── routes.py        # 59 REST API endpoints
│   ├── scheduler.py     # Priority-queue + default zone scheduler
│   ├── auth.py          # JWT creation & decorators
│   ├── database.py      # psycopg2 connection pool
│   ├── storage.py       # Supabase Storage client
│   └── config.py        # Environment-driven configuration
├── model/
│   ├── bin_classifier.py  # MobileNetV2 architecture
│   ├── train.py           # Two-phase training script
│   └── predict.py         # BinPredictor singleton (inference)
├── frontend/
│   ├── login.html
│   ├── resident/app.html
│   ├── driver/app.html
│   └── admin/app.html
├── schema.sql             # Full PostgreSQL schema
├── schema_additions.sql   # Incremental additions (incidents table, etc.)
├── seed_users.py          # Seed mock users (admin / driver / resident)
├── seed_trips.py          # Seed live-looking demo data
└── run.py                 # Flask entry point
```

---

## Running locally

### 1. Prerequisites

- Python 3.12+
- PostgreSQL database (local or [Supabase](https://supabase.com) free tier)

### 2. Clone and set up the environment

```bash
git clone https://github.com/kurtthelwell/capstone-project.git
cd capstone-project

python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 3. Configure environment variables

Create a `.env` file in the project root:

```env
DATABASE_URL=postgresql://user:password@host:port/dbname
JWT_SECRET=your-secret-key-here
SECRET_KEY=your-flask-secret-here

# Supabase Storage (optional — bin images stored locally if omitted)
SUPABASE_URL=https://your-project.supabase.co
SUPABASE_SERVICE_KEY=your-service-role-key
SUPABASE_BUCKET=bin-scans

# Google OAuth (optional — email/password login works without it)
GOOGLE_CLIENT_ID=your-google-client-id
```

### 4. Apply the database schema

```bash
psql $DATABASE_URL -f schema.sql
psql $DATABASE_URL -f schema_additions.sql
```

### 5. Seed demo data

```bash
python seed_users.py    # Creates admin / driver / resident accounts
python seed_trips.py    # Seeds trucks, routes, requests, incidents
```

### 6. (Optional) Train the AI model

Requires a labelled dataset at `data/bins/train/` and `data/bins/val/` with subdirectories `not_full/`, `full/`, `overflowing/`.

```bash
python model/train.py
# Options:
# --data_dir ./data/bins --output model/bin_classifier.keras
# --epochs_phase1 10 --epochs_phase2 20 --batch_size 32
```

If no trained model is present, the `/api/bin-scan` endpoint returns HTTP 503 and all other features continue to work normally.

### 7. Start the server

```bash
python run.py
```

Open **http://localhost:5000** in your browser.

Use the **Demo quick access** buttons on the login screen to sign in as any role instantly:

| Role | Email | Password |
|---|---|---|
| Admin | `admin@gcms.dev` | `Admin123!` |
| Driver | `driver@gcms.dev` | `Driver123!` |
| Resident | `resident@gcms.dev` | `Resident123!` |

---

## API overview

All endpoints are prefixed `/api`. Protected endpoints require `Authorization: Bearer <token>`.

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/api/auth/login` | — | Email/password → JWT |
| `POST` | `/api/auth/google` | — | Google ID token → JWT |
| `POST` | `/api/bin-scan` | User | Upload bin photo → AI inference → auto-request |
| `POST` | `/api/request-pickup` | User | Manual pickup request |
| `GET` | `/api/schedule` | User | Upcoming routes |
| `GET` | `/api/driver/route` | Driver | Today's route + stops |
| `POST` | `/api/driver/stops/<id>/complete` | Driver | Mark stop done |
| `POST` | `/api/driver/incident` | Driver | Report incident |
| `PUT` | `/api/driver/truck/location` | Driver | Push GPS position |
| `GET` | `/api/driver/route/map-data` | Driver | Stops + bin alert overlays |
| `GET` | `/api/admin/pickup-requests` | Admin | Approval queue |
| `PATCH` | `/api/admin/pickup-requests/<id>/approve` | Admin | Approve request |
| `POST` | `/api/admin/emergency-dispatch` | Admin | Bypass threshold, dispatch immediately |
| `POST` | `/api/admin/generate-default-schedule` | Admin | Create zone routes for a date |
| `POST` | `/api/admin/run-scheduler` | Admin | Run priority-queue scheduler |
| `GET` | `/api/admin/fleet/live` | Admin | All trucks with GPS + active route |
| `GET` | `/api/admin/trucks` | Admin | Fleet roster |
| `POST` | `/api/admin/trucks` | Admin | Add truck |
| `GET` | `/api/admin/drivers` | Admin | Driver roster |
| `POST` | `/api/admin/drivers` | Admin | Create driver account |
| `GET` | `/api/reports/waste-type-summary` | Admin | Requests by waste type |
| `GET` | `/api/reports/backlog-alerts` | Admin | Communities exceeding threshold |
| `GET` | `/api/reports/driver-alerts` | Admin | Incident log |

Full endpoint list: see `app/routes.py`.

---

## Scheduling algorithm

Two independent modes run alongside each other:

**Default zone schedule** (`generate_default_routes`)
Each zone has a weekly template in `zone_schedule`. Every morning an admin triggers route generation — one route per active zone for that day's template, truck assigned by Haversine distance to zone centroid.

**Priority-queue scheduler** (`run_scheduler` / `check_and_schedule_community`)
Fires automatically after every approved pickup request. Builds a max-heap of communities ranked by pending approved request count. Pops highest-demand community, finds nearest available truck within 50 km (Haversine), creates route. Complexity: O(n log n) build + O(log n) per dispatch.

**Emergency dispatch** (`emergency_dispatch_community`)
Bypasses approval status and threshold — dispatches immediately. Used for disaster response, broken-down truck coverage, or event backlogs.

---

## Waste type handling

| Type | Priority | Requires admin approval |
|---|---|---|
| Standard | 1 | No |
| Recycling | 2 | No |
| Bulk | 3 | Yes |
| Hazardous | 4 | Yes |

Bulk and hazardous requests are flagged in the admin approval queue. The scheduler only dispatches approved requests — pending requests accumulate until an admin approves them.
