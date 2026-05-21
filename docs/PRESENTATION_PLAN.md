# Guber — COMP3901 Final Presentation Execution Plan
**University of the West Indies | Department of Computing**
**Group: Kurt · Nik · David · Nahiem**

---

## Overview

| Component | Weight | Target |
|---|---|---|
| Presentation quality | 10% | Clarity + timing + smooth delivery |
| Technology | 5% | Scalability, SE practices, efficiency |
| Functionality (demo) | 10% | All core flows demonstrated live |
| Usability (demo) | 5% | Role-appropriate UI, minimal friction |
| **Total** | **30%** | |

**Target difficulty rating: 3** — AI/ML integration, cloud infrastructure, three-role access system, and a custom scheduling algorithm put this well above undergraduate par.

---

## Run-of-Show — 20 Minutes Total

| # | Segment | Speaker | Duration | Cumulative |
|---|---|---|---|---|
| 1 | Title + team intro | Kurt | 1 min | 1:00 |
| 2 | Problem statement & motivation | Nahiem | 2 min | 3:00 |
| 3 | System architecture & tech stack | David | 3 min | 6:00 |
| 4 | AI bin classification | Nik | 2 min | 8:00 |
| 5 | Scheduling algorithm | David | 2 min | 10:00 |
| 6 | Software engineering highlights | Kurt | 1 min | 11:00 |
| 7 | **LIVE DEMO** | Kurt (driver) + Nahiem (narrator) | 7 min | 18:00 |
| 8 | Conclusion + difficulty justification | Nik | 1 min | 19:00 |
| 9 | Q&A buffer | All | 1 min | 20:00 |

> **Hard rule:** Kurt watches a timer on his phone. At 11:00 the demo begins regardless of where the slides are.

---

## Segment Scripts

---

### 1. Title & Team Intro (Kurt, 1 min)

> "Good [morning/afternoon]. We are Group [X], and our project is **Guber** — an AI-powered garbage collection management system built for the National Solid Waste Management Authority of Jamaica.
>
> I'm Kurt, with me are Nik, David, and Nahiem. We'll each be covering a different part of the system today."

**Slide content:** Project name, tagline *"The Future of Waste Management, Powered by AI"*, group member names, UWI logo.

---

### 2. Problem Statement & Motivation (Nahiem, 2 min)

**Key points to hit:**
- NSWMA manages waste collection across Jamaica — scheduling is currently manual and reactive
- Residents have no visibility into when their collection happens or whether their truck is nearby
- No mechanism for residents to flag overflowing bins without calling in
- Drivers have no digital route sheet — paper-based
- Admins have no real-time dashboard to reprioritise when demand spikes

**Transition line:** *"So we set out to build a system that digitises the entire collection workflow — from a resident scanning their bin, all the way to a truck being dispatched."*

**Slide content:** Two-column — "Before Guber" (pain points list) vs "After Guber" (solution list). Include one real photo of an overflowing bin.

---

### 3. System Architecture & Tech Stack (David, 3 min)

**Key points to hit:**

**Three-tier architecture:**
- Frontend: Plain HTML/CSS/JS — three role-specific interfaces (resident mobile, driver mobile, admin desktop). No framework dependency = easy to maintain and deploy anywhere.
- Backend: Python Flask REST API — 35+ endpoints, JWT authentication, Google OAuth
- Data: PostgreSQL on Supabase (cloud) + Supabase Storage for bin images

**Why these choices:**
- Flask: lightweight, easy to reason about, no magic — every endpoint is visible in one file
- Supabase: managed PostgreSQL with a free tier = zero infrastructure cost for a pilot, scales to paid tiers without code changes
- Three separate frontends by role: residents never see admin controls, drivers never see billing — enforced at both the UI and the API level

**Slide content:** Architecture diagram (use `docs/architecture-current.svg` if available). Annotate each layer. Show the tech stack as logos with one-line purpose for each.

---

### 4. AI Bin Classification (Nik, 2 min)

**Key points to hit:**

**The model:**
- MobileNetV2 pre-trained on ImageNet — 3.4M parameters, runs on CPU
- Two-phase transfer learning: Phase 1 freezes the base (trains only the dense head), Phase 2 unfreezes the last 30 layers for fine-tuning
- Three output classes: `not_full`, `full`, `overflowing`
- Training augmentations: flips, rotations ±30°, zoom, brightness/contrast variation — built into the Keras pipeline so no disk overhead
back propoation* other ai terms* Used transfer learning, removed the final layer and put in my own fianl layer with 3 output classes 

**Why it matters:**
- `full` and `overflowing` automatically trigger a pickup request + community scheduler
- Images are uploaded to Supabase Storage with the scan record, so every real-world scan grows the training dataset — the model improves over time
- Running inference on the server means the mobile client never needs ML libraries — any phone browser works

**One honest caveat to state:** *"We trained on a small seed dataset — the model improves as real users upload photos. This is by design: the storage pipeline was built specifically to enable continuous retraining."*

**Slide content:** Diagram of the two-phase training pipeline. Show the three class examples (bin photos). Show the fill-level ring UI that residents see after a scan.

---

### 5. Scheduling Algorithm (David, 2 min)

**Key points to hit:**

**Two scheduling modes — explain both:**

**Mode 1 — Default zone schedule:**
- Each zone has a weekly template stored in `zone_schedule`
- Every morning, `generate_default_routes()` creates one route per active zone, assigns the nearest available truck using Haversine distance
- O(n log n) for n zones — runs in milliseconds even for hundreds of zones

**Mode 2 — Priority queue (event-driven):**
- Every new pickup request or bin scan triggers `check_and_schedule_community(city)`
- If pending requests in a community cross a configurable threshold (default: 10), a truck is dispatched immediately — no waiting for the next day
- Implemented as a **max-heap** (`heapq`) so the highest-demand community always gets the next available truck
- Complexity: O(n log n) build + O(log n) per extraction

**Haversine routing:**
- Used to find the nearest available truck to a community centroid
- Pure Python, no external routing API needed
- Radius constraint (50 km by default) prevents cross-island misassignments

**Slide content:** Side-by-side: Default schedule flowchart vs Priority queue flowchart. Show the heap data structure briefly. One line: *"Configurable threshold means NSWMA can tune responsiveness vs. cost."*

---

### 6. Software Engineering Highlights (Kurt, 1 min)

> "Before we demo, a quick note on how the code is structured — because this maps directly to the Technology rubric."

**Hit these four rubric points fast:**

| Rubric criterion | What we did |
|---|---|
| **Scalability** | Psycopg2 thread-safe connection pool (10 connections). Supabase PostgreSQL scales horizontally. Stateless JWT — add more app servers with no session sharing needed. |
| **Robustness to change** | Scheduler threshold is runtime-configurable via API — no redeploy needed. Adding a new zone is a single DB row. Adding a new waste type is one DB row in `waste_categories`. |
| **SE practices** | Layered architecture: `database.py` (pool), `auth.py` (JWT decorators), `storage.py` (Supabase), `scheduler.py` (algorithm), `routes.py` (HTTP layer). Each can be swapped independently. Context manager pattern for safe DB transactions. |
| **Efficiency** | Priority queue scheduler, Haversine routing, MobileNetV2 (optimised for mobile inference), client-side image compression before upload. |

**Slide content:** A single "Architecture layers" diagram with each Python module as a box. Brief bullet list of the four rubric points.

---

### 7. Live Demo (Kurt drives, Nahiem narrates, 7 min)

> **Setup before presentation:**
> - Server running: `python run.py` in terminal, minimised
> - Browser open to `http://localhost:5000` — incognito window, zoomed to 110%
> - Chrome DevTools open, device set to **iPhone 14 Pro** (390×844), landscape off
> - Three tabs pre-loaded: login, admin/app.html, driver/app.html
> - Credentials on paper beside keyboard (don't trust memory under pressure)

---

#### Demo Script — Step by Step

**[0:00–0:40] Login & role routing**

> *Nahiem:* "The system has three roles. Let's start as a resident."

1. Navigate to `http://localhost:5000` — show the login screen
2. Type `resident@gcms.dev` / `Resident123!` → click **Sign in**
3. Dashboard loads — point out: *"Name at top, greeting, upcoming pickup card showing today's route"*
4. Point to the **"Kingston Zone 1 — General Waste"** card with **in_progress** badge

---

**[0:40–1:30] Resident — schedule & truck tracking**

> *Nahiem:* "Residents can see their full week of collections and track their truck."

5. Tap **View Schedule** quick action → show the schedule list with status badges
6. Tap back → tap **Track Truck** quick action
7. Show the truck card auto-loading **GCB-001** coordinates — *"No manual entry needed — we pull the truck from the resident's active route automatically"*
8. Tap **Refresh location** button

---

**[1:30–2:30] Resident — AI bin scan**

> *Nahiem:* "The core AI feature — a resident photographs their bin and the system decides automatically whether to raise a pickup request."

9. Tap the bottom nav **Request** tab
10. Tap the upload area → select a bin photo from phone/files
11. Show the *"Compressing image…"* status, then *"Analysing with AI classifier…"*
12. Show the fill-level ring result
13. Point to the result message: either *"✓ Pickup request submitted automatically"* or *"Bin not full — no request raised"*

> *Nahiem:* "If the bin is full, a pickup request is automatically created and the community threshold check runs. If not, the resident is told clearly — no ghost requests."

14. Scroll down to **Recent scans** — show the thumbnail, badge, and the Replace/Delete buttons

---

**[2:30–3:15] Resident — manual pickup request**

> *Nahiem:* "Residents can also manually submit special requests — bulk waste, hazardous materials, recycling."

15. Scroll to **Manual pickup request** section
16. Select **Bulk** waste type
17. Select the address from the card list (not typing an ID)
18. Add a note → tap **Submit pickup request**
19. Show the success toast: *"Request #X submitted successfully."*

---

**[3:15–4:00] Driver dashboard**

> *Nahiem:* "Switch to the driver. Driver Davis is assigned to truck GCB-001, which is on today's in-progress route."

20. Open the driver tab in browser (already pre-loaded at `localhost:5000/driver/app.html`)
    - If not pre-logged-in: log in as `driver@gcms.dev` / `Driver123!`
21. Show the **Active route** screen — progress bar, route name, stop cards
22. Tap **Done** on the first stop → show the stop card fade to completed, progress bar advance
23. Tap **Incident** tab — show the incident type grid (accident, breakdown, etc.)
24. Select **Breakdown** → type a short note → tap **Report incident**
25. Show success toast — *"Incident reported to all admins instantly"*

---

**[4:00–5:30] Admin dashboard**

> *Nahiem:* "Finally, the admin view — full oversight and control."

26. Open the admin tab (pre-loaded at `localhost:5000/admin/app.html`)
    - Log in as `admin@gcms.dev` / `Admin123!` if needed
27. Show the **Dashboard** — community status cards with pending request counts and priority badges
28. Navigate to **Schedule** panel:
    - Show the route list with today's in-progress route
    - Show the **Generate default schedule** button — *"One click creates all zone routes for today"*
    - Expand the override section — show assign truck / cancel / reschedule controls
29. Navigate to **Reports** panel:
    - Set a date range covering today
    - Show collection frequency table (communities, total routes, completed, cancelled)
    - Show clearance time table (waste types, avg hours to clear)
30. Navigate to **Categories** panel — show CRUD: add a new category *"E-Waste"* → show it appear in the list → delete it

---

**[5:30–6:15] Admin — settings & scalability callout**

31. Navigate to **Settings** panel
32. Show the **Threshold slider** — *"Admin changes the community threshold from 10 to 5 — no redeploy, takes effect immediately"*
33. Show the **Truck capacity** form
34. *Quick callout:* "Every configuration that would typically require a code change is exposed as an API — this is intentional for NSWMA operators who aren't developers."

---

**[6:15–7:00] Wrap demo + Google OAuth bonus**

35. Log out from admin
36. On the login screen, show the **Google Sign-In** button — *"We integrated Google OAuth so users can sign in with their existing Google account. The backend verifies the ID token server-side using Google's public keys — no password stored for OAuth users."*
37. *Don't actually click it unless internet is confirmed stable* — just point to it

---

### 8. Conclusion & Difficulty Justification (Nik, 1 min)

> "To summarise: Guber is a full-stack, cloud-deployed application integrating a trained convolutional neural network, a priority-queue scheduling algorithm, real-time role-based access control, and a mobile-first UI — all built from scratch in eight weeks.
>
> We'd argue this warrants a difficulty rating of 3. The combination of ML model training, cloud infrastructure, three distinct user roles with different API access levels, and a custom scheduling algorithm represents a scope and depth that goes beyond a standard undergraduate project.
>
> Thank you — we're happy to take questions."

**Slide content:** Summary bullet list of what was built. One-line "Why difficulty 3" statement. Thank you + GitHub/live URL if deploying.

---

### 9. Q&A Prep (All, 1 min buffer)

| Likely question | Who answers | Talking point |
|---|---|---|
| Why Flask over Django? | David | Django's ORM would hide the SQL — we wanted explicit control over queries and transactions for the scheduling algorithm |
| How accurate is the AI model? | Nik | Seed data is small — we're honest about that. The storage pipeline is built specifically to grow the dataset with real scans. Accuracy improves continuously. |
| What happens if the model isn't trained? | Nik | `/api/bin-scan` returns HTTP 503 with a clear error. The app degrades gracefully — manual requests still work. |
| How does the scheduler prevent double-booking? | David | `used_trucks` set in the heap loop. Each truck is flagged `on_route` in the DB after assignment, and the `_find_nearest_truck` query filters by `status = 'available'`. |
| Does it work on real phones? | Kurt | Yes — the frontend is served directly by Flask, any browser works. Tested on Chrome for Android and Safari iOS. |
| Is data secure? | Kurt | JWT with 24h expiry, bcrypt passwords, CORS configured, role-based endpoint guards (`@admin_required`), parameterised queries (no SQL injection). |
| Why Supabase and not a local DB? | David | Cloud DB means no infrastructure to manage for a pilot. Supabase is PostgreSQL — migration to self-hosted Postgres is zero code changes, just a connection string swap. |

Ensure there is full clarity in our presentation. Remove continous training. 
---

## Pre-Presentation Checklist

### Night before
- [ ] `python run.py` — confirm server starts clean
- [ ] `python seed_users.py` + `python seed_trips.py` — fresh seed data
- [ ] Log in as all three roles, navigate every screen, verify no 500 errors
- [ ] Export slides as PDF backup (in case PowerPoint fails)
- [ ] Confirm presenter laptop has Chrome installed
- [ ] Note the presenter's WiFi/hotspot details if demoing live Supabase

### Day of (30 min before)
- [ ] Server running, terminal minimised
- [ ] Browser at `http://localhost:5000` in incognito
- [ ] DevTools open, device = iPhone 14 Pro, no network throttle
- [ ] Three tabs open: resident (logged in), driver (logged in), admin (logged in)
- [ ] Credentials printed on paper beside laptop
- [ ] Slide deck on second display or printed notes
- [ ] Phone on silent

### Contingency
| Problem | Recovery |
|---|---|
| Server crashes mid-demo | `nohup python run.py &` in terminal — 15 seconds to restart |
| DB connection lost | Show screenshots of each screen pre-captured at 1080p |
| AI model not loaded (503) | Skip bin scan, do manual pickup request instead, explain "model requires training data — see slide 4" |
| Google OAuth fails | Skip it — say "OAuth requires network connectivity, we'll skip to save time" |
| Slides won't open | PDF backup on USB + Google Drive |

---

## Slide Deck Structure (8 slides)

| # | Title | Key visual | Speaker |
|---|---|---|---|
| 1 | Guber — AI Waste Management | Logo + tagline + team | Kurt |
| 2 | The Problem | Before/After two-column + bin photo | Nahiem |
| 3 | System Architecture | Three-tier architecture diagram | David |
| 4 | AI Bin Classification | Training pipeline + three class photos + fill ring UI | Nik |
| 5 | Scheduling Algorithm | Heap flowchart + Haversine diagram + Distance + | David |
| 6 | Engineering Quality | Module layer diagram + 4-row rubric table | Kurt |
| 7 | Live Demo | "DEMO" title slide — stays on screen during demo | Kurt |
| 8 | Thank You + Q&A | Summary bullets + difficulty justification | Nik |

> Keep slides minimal — one visual per slide, bullet text only as speaker cues. The demo carries the functionality marks, not the slides.

---

## Rubric Self-Assessment

| Criterion | Evidence to explicitly mention |
|---|---|
| **Clarity** | State the problem in slide 2 in one sentence before going technical |
| **Timing** | Hard stop for demo at 11:00 regardless of slide position |
| **Smooth delivery** | Practise the demo flow 3x. Kurt narrates nothing — Nahiem narrates, Kurt clicks |
| **Scalability** | Connection pool, stateless JWT, Supabase horizontal scaling, heap O(n log n) |
| **Robustness to change** | Runtime-configurable threshold, zone added via DB row, waste type added via API |
| **SE practices** | Layered modules, context manager transactions, role decorators, `BinPredictor` singleton |
| **Efficiency** | Heap scheduler, Haversine routing, MobileNetV2 (optimised for edge), client-side compression |
| **Functionality** | Hit every demo step — resident scan, driver complete stop, admin override |
| **Usability** | Role-appropriate UIs, auto-detect truck for resident, no manual ID entry, auto-compress on upload |
| **Difficulty = 3** | CNN + transfer learning + cloud infra + 3-role RBAC + custom algorithm = nigh impossible for high school |
