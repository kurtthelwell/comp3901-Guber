"""
Seed realistic live demo data.

Run AFTER seed_users.py:
    source .venv/bin/activate
    python seed_users.py
    python seed_trips.py

What this creates
─────────────────
  5 NSWMA trucks (correct statuses)
  3 zones with weekly schedules
  Addresses across 6 Jamaican communities
  Routes: 6 completed (past week), 1 in_progress today, 3 scheduled future
  30+ pickup requests across all statuses and waste types
  8 bin scans (fill levels and AI classifications)
  4 incidents (1 open, 3 resolved)
  Resident notifications
"""

from dotenv import load_dotenv
load_dotenv()

import os, psycopg2
from psycopg2.extras import RealDictCursor
from datetime import date, timedelta, datetime, time
from app.config import Config

TODAY = date.today()


def apply_schema_additions(conn):
    sql_path = os.path.join(os.path.dirname(__file__), "schema_additions.sql")
    if not os.path.exists(sql_path):
        return
    import re
    with open(sql_path) as f:
        sql = f.read()
    statements = [s.strip() for s in re.split(r';\s*\n', sql) if s.strip()]
    cur = conn.cursor()
    for stmt in statements:
        try:
            cur.execute(stmt)
        except Exception:
            conn.rollback()
    conn.commit()
    cur.close()
    print("  Schema additions applied")


# ── Fleet ─────────────────────────────────────────────────────────────────────
TRUCKS = [
    {"plate": "NSWMA-C01", "model": "Shacman F3000 Compactor", "capacity_kg": 8000,  "status": "on_route",    "lat": 17.9981, "lng": -76.7936},
    {"plate": "NSWMA-C02", "model": "Shacman F3000 Compactor", "capacity_kg": 8000,  "status": "available",   "lat": 17.9965, "lng": -76.7912},
    {"plate": "NSWMA-T01", "model": "Shacman F3000 Tipper",    "capacity_kg": 12000, "status": "available",   "lat": 18.0010, "lng": -76.7950},
    {"plate": "NSWMA-CR1", "model": "Shacman F3000 Crane",     "capacity_kg": 7000,  "status": "available",   "lat": 17.9942, "lng": -76.7880},
    {"plate": "NSWMA-S01", "model": "Toyota Hilux Scout",      "capacity_kg": 1500,  "status": "maintenance", "lat": 17.9920, "lng": -76.8010},
]

EXTRA_ZONES = [
    {"zone_number": 2, "zone_name": "New Kingston",  "centroid_lat": 17.9934, "centroid_lng": -76.7897},
    {"zone_number": 3, "zone_name": "Portmore West", "centroid_lat": 17.9600, "centroid_lng": -76.8900},
]

# ── Addresses — all Jamaica ────────────────────────────────────────────────────
# (street, city, parish, lat, lng)
ADDRESSES = [
    ("12 Harbour View Terrace",   "Kingston",        "Kingston",      17.9972, -76.7936),
    ("45 Orange Street",          "Kingston",        "Kingston",      17.9980, -76.7950),
    ("7 Beeston Street",          "Kingston",        "Kingston",      17.9995, -76.7920),
    ("28 Trafalgar Road",         "New Kingston",    "Kingston",      17.9940, -76.7910),
    ("14 Knutsford Boulevard",    "New Kingston",    "Kingston",      17.9930, -76.7890),
    ("6 Oxford Road",             "New Kingston",    "Kingston",      17.9950, -76.7870),
    ("33 Brunswick Avenue",       "Spanish Town",    "St. Catherine", 17.9910, -76.9600),
    ("81 White Church Street",    "Spanish Town",    "St. Catherine", 17.9920, -76.9580),
    ("22 Portmore Parkway",       "Portmore",        "St. Catherine", 17.9590, -76.8920),
    ("5 Braeton Parkway",         "Portmore",        "St. Catherine", 17.9610, -76.8870),
    ("109 Constant Spring Road",  "Constant Spring", "Kingston",      18.0150, -76.7820),
    ("3 Manor Park Boulevard",    "Constant Spring", "Kingston",      18.0140, -76.7840),
]

city_to_zone = {"Kingston": 1, "New Kingston": 2, "Portmore": 3}

# ── Routes ─────────────────────────────────────────────────────────────────────
# (name, days_offset, status, truck_plate, schedule_type, zone_num)
ROUTES = [
    ("Zone 1 — General Waste",    -6, "completed",   "NSWMA-C01", "default",  1),
    ("Zone 2 — General Waste",    -5, "completed",   "NSWMA-C02", "default",  2),
    ("Zone 1 — Recycling",        -4, "completed",   "NSWMA-C02", "default",  1),
    ("Zone 3 — General Waste",    -3, "completed",   "NSWMA-C01", "default",  3),
    ("Zone 1 — Bulk Collection",  -2, "completed",   "NSWMA-T01", "priority", 1),
    ("Zone 2 — Hazardous Pickup", -1, "completed",   "NSWMA-CR1", "priority", 2),
    # Today — one in_progress (driver has active route), one scheduled
    ("Zone 1 — General Waste",     0, "in_progress", "NSWMA-C01", "default",  1),
    ("Zone 2 — Recycling",         0, "scheduled",   "NSWMA-C02", "default",  2),
    # Upcoming
    ("Zone 1 — General Waste",     1, "scheduled",   "NSWMA-C02", "default",  1),
    ("Zone 3 — General Waste",     1, "scheduled",   "NSWMA-C01", "default",  3),
    ("Zone 2 — Bulk Collection",   2, "scheduled",   "NSWMA-T01", "priority", 2),
    ("Zone 1 — General Waste",     3, "scheduled",   "NSWMA-C02", "default",  1),
]

# ── Pickup requests ────────────────────────────────────────────────────────────
# (city, request_type, status, days_ago, notes)
REQUESTS = [
    # Historical completed
    ("Kingston",       "standard",   "completed",  7,  None),
    ("Kingston",       "recycling",  "completed",  6,  "Blue bins at kerb"),
    ("New Kingston",   "standard",   "completed",  5,  None),
    ("Kingston",       "bulk",       "completed",  4,  "Old sofa and mattress"),
    ("New Kingston",   "hazardous",  "completed",  3,  "Old batteries and paint cans"),
    ("Portmore",       "standard",   "completed",  3,  None),
    ("Spanish Town",   "standard",   "completed",  2,  None),
    ("Kingston",       "standard",   "completed",  2,  None),
    ("New Kingston",   "recycling",  "completed",  1,  None),
    ("Portmore",       "recycling",  "completed",  1,  "Paper and glass sorted"),
    # Approved — ready for next dispatch
    ("Kingston",       "standard",   "approved",   0,  None),
    ("Kingston",       "standard",   "approved",   0,  None),
    ("Kingston",       "standard",   "approved",   0,  None),
    ("Kingston",       "bulk",       "approved",   0,  "Construction debris — renovation waste"),
    ("New Kingston",   "standard",   "approved",   0,  None),
    ("New Kingston",   "standard",   "approved",   0,  None),
    ("Portmore",       "standard",   "approved",   0,  None),
    ("Portmore",       "standard",   "approved",   0,  None),
    # Pending — need admin approval
    ("Kingston",       "hazardous",  "pending",    0,  "Old fuel canisters and paint — requires crane truck"),
    ("Kingston",       "standard",   "pending",    0,  None),
    ("Kingston",       "standard",   "pending",    0,  None),
    ("New Kingston",   "hazardous",  "pending",    0,  "Medical waste — clinic clearout"),
    ("New Kingston",   "bulk",       "pending",    0,  "Old fridge, washing machine and mattress at gate"),
    ("Spanish Town",   "standard",   "pending",    0,  None),
    ("Spanish Town",   "standard",   "pending",    0,  None),
    ("Spanish Town",   "bulk",       "pending",    0,  "Appliances from house clearance"),
    ("Constant Spring","standard",   "pending",    0,  None),
    ("Constant Spring","recycling",  "pending",    0,  "Paper, cardboard and plastic"),
    ("Portmore",       "hazardous",  "pending",    0,  "Industrial chemicals — factory clearout"),
    ("Portmore",       "bulk",       "pending",    0,  "Garden waste and tree stumps after storm"),
]

# ── Bin scans ──────────────────────────────────────────────────────────────────
# (city_index, is_full, fill_level, predicted_class, days_ago)
BIN_SCANS = [
    ("Kingston",        True,  92, "overflowing", 0),
    ("Kingston",        True,  86, "full",        0),
    ("Kingston",        False, 38, "not_full",   -1),
    ("Kingston",        True,  79, "full",        -1),
    ("New Kingston",    True,  88, "full",        0),
    ("New Kingston",    True,  91, "overflowing", 0),
    ("New Kingston",    False, 25, "not_full",   -2),
    ("Portmore",        True,  95, "overflowing", 0),
    ("Portmore",        True,  81, "full",        0),
    ("Spanish Town",    True,  83, "full",        0),
    ("Spanish Town",    True,  77, "full",        -1),
    ("Constant Spring", True,  89, "full",        0),
    ("Constant Spring", True,  97, "overflowing", 0),
    ("Half Way Tree",   True,  85, "full",        0),
    ("Half Way Tree",   True,  93, "overflowing", 0),
    ("Half Way Tree",   False, 42, "not_full",   -2),
]

# ── Incidents ──────────────────────────────────────────────────────────────────
INCIDENTS = [
    ("breakdown",    "NSWMA-C01 engine warning light — pulled over on Marcus Garvey Drive. Mechanic dispatched.", "resolved", -5, 17.9955, -76.7900),
    ("road_blockage","Flooding on Spanish Town Road blocks Portmore route. Rerouting via Washington Boulevard.",  "resolved", -3, 17.9800, -76.8500),
    ("road_blockage","Landslip reported on Constant Spring Road — truck cannot proceed. Awaiting clearance.",     "resolved", -1, 18.0100, -76.7850),
    ("flame",        "Burning waste pile at Orange Street stop. Fire service notified. Stop skipped.",            "open",      0, 17.9990, -76.7945),
]


def main():
    conn = psycopg2.connect(dsn=Config.DATABASE_URL)
    apply_schema_additions(conn)
    cur  = conn.cursor(cursor_factory=RealDictCursor)

    # ── Reset stale truck statuses from previous runs ──────────────────────────
    cur.execute("UPDATE trucks SET status = 'available', updated_at = NOW() WHERE status = 'on_route'")

    # ── Trucks ─────────────────────────────────────────────────────────────────
    cur.execute("SELECT user_id FROM users WHERE role = 'driver' LIMIT 1")
    driver_row = cur.fetchone()
    driver_id  = driver_row["user_id"] if driver_row else None

    truck_id_map = {}
    for i, t in enumerate(TRUCKS):
        cur.execute("""
            INSERT INTO trucks (plate_number, model, capacity_kg, status,
                                latitude, longitude, last_gps_update, driver_id)
            VALUES (%s, %s, %s, %s, %s, %s, NOW(), %s)
            ON CONFLICT (plate_number) DO UPDATE
                SET model           = EXCLUDED.model,
                    capacity_kg     = EXCLUDED.capacity_kg,
                    status          = EXCLUDED.status,
                    latitude        = EXCLUDED.latitude,
                    longitude       = EXCLUDED.longitude,
                    last_gps_update = NOW(),
                    driver_id       = EXCLUDED.driver_id
            RETURNING truck_id
        """, (t["plate"], t["model"], t["capacity_kg"], t["status"],
              t["lat"], t["lng"], driver_id if i == 0 else None))
        truck_id_map[t["plate"]] = cur.fetchone()["truck_id"]

    print(f"  Trucks: {len(truck_id_map)}")

    # ── Zones ──────────────────────────────────────────────────────────────────
    zone_id_map = {}
    for z in EXTRA_ZONES:
        cur.execute("""
            INSERT INTO zones (zone_number, zone_name, centroid_lat, centroid_lng, is_active)
            VALUES (%s, %s, %s, %s, TRUE)
            ON CONFLICT (zone_number) DO UPDATE
                SET zone_name = EXCLUDED.zone_name,
                    centroid_lat = EXCLUDED.centroid_lat,
                    centroid_lng = EXCLUDED.centroid_lng
            RETURNING zone_id, zone_number
        """, (z["zone_number"], z["zone_name"], z["centroid_lat"], z["centroid_lng"]))
        row = cur.fetchone()
        zone_id_map[row["zone_number"]] = row["zone_id"]

    cur.execute("SELECT zone_id FROM zones WHERE zone_number = 1 LIMIT 1")
    z1 = cur.fetchone()
    if z1:
        zone_id_map[1] = z1["zone_id"]

    # ── Addresses ──────────────────────────────────────────────────────────────
    # seed_user.py already created primary addresses for each resident.
    # Here we add the extra community addresses to resident@gcms.dev for
    # backlog demo purposes, then build city_addr_map from all residents' primaries.

    city_addr_map = {}

    # Primary addresses from all residents
    cur.execute("""
        SELECT a.address_id, a.city, u.user_id
        FROM addresses a
        JOIN users u ON u.user_id = a.user_id
        WHERE u.role = 'resident' AND a.is_primary = TRUE
    """)
    for row in cur.fetchall():
        city_addr_map.setdefault(row["city"], [])
        if row["address_id"] not in city_addr_map[row["city"]]:
            city_addr_map[row["city"]].append(row["address_id"])

    # Add extra addresses to resident@gcms.dev for richer community data
    cur.execute("SELECT user_id FROM users WHERE email = 'resident@gcms.dev' LIMIT 1")
    seed_user = cur.fetchone()
    if seed_user:
        uid = seed_user["user_id"]
        for (street, city, parish, lat, lng) in ADDRESSES:
            zone_id = zone_id_map.get(city_to_zone.get(city))
            cur.execute("""
                SELECT address_id FROM addresses WHERE user_id = %s AND street = %s AND city = %s LIMIT 1
            """, (uid, street, city))
            existing = cur.fetchone()
            if existing:
                addr_id = existing["address_id"]
            else:
                cur.execute("""
                    INSERT INTO addresses (user_id, zone_id, street, city, parish, latitude, longitude, is_primary)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, FALSE)
                    RETURNING address_id
                """, (uid, zone_id, street, city, parish, lat, lng))
                addr_id = cur.fetchone()["address_id"]
            city_addr_map.setdefault(city, [])
            if addr_id not in city_addr_map[city]:
                city_addr_map[city].append(addr_id)

    total_addrs = sum(len(v) for v in city_addr_map.values())
    print(f"  Addresses: {total_addrs} across {len(city_addr_map)} communities")

    # ── Routes ─────────────────────────────────────────────────────────────────
    zone_city_map = {1: "Kingston", 2: "New Kingston", 3: "Portmore"}
    route_count = 0
    today_inprog_route_id = None

    for (name, offset, status, truck_plate, stype, zone_num) in ROUTES:
        sched_date = TODAY + timedelta(days=offset)
        truck_id   = truck_id_map.get(truck_plate)
        zone_id    = zone_id_map.get(zone_num)

        cur.execute("""
            SELECT route_id FROM routes WHERE route_name = %s AND scheduled_date = %s LIMIT 1
        """, (name, sched_date))
        existing = cur.fetchone()
        if existing:
            route_id = existing["route_id"]
            # Ensure today's in_progress route stays in_progress
            if status == "in_progress":
                cur.execute("UPDATE routes SET status='in_progress', updated_at=NOW() WHERE route_id=%s", (route_id,))
                today_inprog_route_id = route_id
            continue

        cur.execute("""
            INSERT INTO routes (zone_id, truck_id, route_name, scheduled_date,
                                start_time, status, schedule_type)
            VALUES (%s, %s, %s, %s, '06:30:00', %s, %s)
            RETURNING route_id
        """, (zone_id, truck_id, name, sched_date, status, stype))
        route_id = cur.fetchone()["route_id"]
        route_count += 1

        if status == "in_progress":
            today_inprog_route_id = route_id
            # Set this truck as on_route
            cur.execute("""
                UPDATE trucks SET status='on_route', updated_at=NOW() WHERE truck_id=%s
            """, (truck_id,))

        # Add stops
        city_for_zone = zone_city_map.get(zone_num, "Kingston")
        stop_addrs    = city_addr_map.get(city_for_zone, [])[:5]

        for order, addr_id in enumerate(stop_addrs, start=1):
            if status == "completed":
                arrived_at   = datetime.combine(sched_date, time(6, 30)) + timedelta(minutes=order * 25)
                completed_at = arrived_at + timedelta(minutes=15)
                cur.execute("""
                    INSERT INTO route_stops (route_id, address_id, stop_order, status, arrived_at, completed_at)
                    VALUES (%s, %s, %s, 'completed', %s, %s)
                    ON CONFLICT (route_id, stop_order) DO NOTHING
                """, (route_id, addr_id, order, arrived_at, completed_at))
            elif status == "in_progress":
                # First stop already completed, rest pending
                stop_status = "completed" if order == 1 else "pending"
                arrived = datetime.combine(sched_date, time(6, 30)) + timedelta(minutes=25) if order == 1 else None
                completed = arrived + timedelta(minutes=15) if arrived else None
                cur.execute("""
                    INSERT INTO route_stops (route_id, address_id, stop_order, status, arrived_at, completed_at)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (route_id, stop_order) DO NOTHING
                """, (route_id, addr_id, order, stop_status, arrived, completed))
            else:
                cur.execute("""
                    INSERT INTO route_stops (route_id, address_id, stop_order, status)
                    VALUES (%s, %s, %s, 'pending')
                    ON CONFLICT (route_id, stop_order) DO NOTHING
                """, (route_id, addr_id, order))

    print(f"  Routes: {route_count} new (1 in_progress today)")

    # ── Pickup requests ─────────────────────────────────────────────────────────
    # Build city → [user_id] map
    city_uid_map = {}
    cur.execute("""
        SELECT u.user_id, a.city
        FROM users u
        JOIN addresses a ON a.user_id = u.user_id
        WHERE u.role = 'resident' AND a.is_primary = TRUE
    """)
    for row in cur.fetchall():
        city_uid_map.setdefault(row["city"], []).append(row["user_id"])

    req_count = 0
    for i, (city, rtype, status, days_ago, notes) in enumerate(REQUESTS):
        addrs = city_addr_map.get(city, [])
        uids  = city_uid_map.get(city, [])
        if not addrs or not uids:
            continue

        addr_id    = addrs[i % len(addrs)]
        uid        = uids[i % len(uids)]
        created_at = datetime.now() - timedelta(days=days_ago, hours=(i % 10))
        updated_at = created_at + timedelta(hours=(4 if status == "completed" else 0))

        cur.execute("""
            INSERT INTO pickup_requests (user_id, address_id, request_type, status, notes, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
        """, (uid, addr_id, rtype, status, notes, created_at, updated_at))
        req_count += 1

    print(f"  Pickup requests: {req_count}")

    # ── Bin scans ───────────────────────────────────────────────────────────────
    scan_count = 0
    for i, (city, is_full, fill_level, pred_class, days_ago) in enumerate(BIN_SCANS):
        addrs = city_addr_map.get(city, [])
        uids  = city_uid_map.get(city, [])
        if not addrs or not uids:
            continue

        addr_id    = addrs[i % len(addrs)]
        uid        = uids[i % len(uids)]
        scanned_at = datetime.now() - timedelta(days=abs(days_ago), hours=(i % 6) + 1)

        cur.execute("""
            INSERT INTO bin_scans (address_id, is_full, fill_level, predicted_class, scanned_at)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING scan_id
        """, (addr_id, is_full, fill_level, pred_class, scanned_at))
        scan_id = cur.fetchone()["scan_id"]
        scan_count += 1

        # For full/overflowing scans — ensure a pending request exists for this address
        if is_full:
            cur.execute("""
                SELECT request_id FROM pickup_requests
                WHERE address_id = %s AND status IN ('pending','approved')
                ORDER BY created_at DESC LIMIT 1
            """, (addr_id,))
            if not cur.fetchone():
                cur.execute("""
                    INSERT INTO pickup_requests (user_id, address_id, request_type, status, notes)
                    VALUES (%s, %s, 'standard', 'pending', %s)
                """, (uid, addr_id, f"Auto-created by bin scan #{scan_id}. Fill level: {fill_level}%."))

    print(f"  Bin scans: {scan_count}")

    # ── Incidents ───────────────────────────────────────────────────────────────
    cur.execute("SELECT user_id FROM users WHERE role = 'driver' LIMIT 1")
    d_row = cur.fetchone()
    cur.execute("SELECT user_id FROM users WHERE role = 'admin' LIMIT 1")
    a_row = cur.fetchone()

    if d_row and a_row:
        for (itype, desc, status, days_ago, lat, lng) in INCIDENTS:
            reported_at = datetime.now() - timedelta(days=abs(days_ago), hours=3)
            resolved_at = reported_at + timedelta(hours=4) if status == "resolved" else None
            resolved_by = a_row["user_id"] if status == "resolved" else None
            cur.execute("""
                INSERT INTO incidents
                    (user_id, incident_type, description, status,
                     latitude, longitude, reported_at, resolved_at, resolved_by)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (d_row["user_id"], itype, desc, status, lat, lng,
                  reported_at, resolved_at, resolved_by))
        print(f"  Incidents: {len(INCIDENTS)} (1 open)")

    # ── Notifications ───────────────────────────────────────────────────────────
    for email in ["resident@gcms.dev", "riley.brown@gcms.dev", "omar.campbell@gcms.dev"]:
        cur.execute("SELECT user_id FROM users WHERE email = %s", (email,))
        urow = cur.fetchone()
        if not urow:
            continue
        uid = urow["user_id"]
        notes = [
            ("truck_dispatched", "Truck en route to your area",
             "A Shacman F3000 Compactor (NSWMA-C01) is collecting waste in your area today. Track it on the map screen."),
            ("pickup_reminder",  "Collection tomorrow — General Waste",
             "General waste collection is scheduled for tomorrow at 6:30 AM. Please have bins at the kerb."),
            ("confirmation",     "Pickup request approved",
             "Your pickup request has been approved and will be scheduled for collection shortly."),
        ]
        for (ntype, title, message) in notes:
            cur.execute("""
                INSERT INTO notifications (user_id, type, title, message)
                VALUES (%s, %s, %s, %s)
            """, (uid, ntype, title, message))

    print(f"  Notifications: seeded for 3 residents")

    conn.commit()
    cur.close()
    conn.close()

    pending_count  = sum(1 for r in REQUESTS if r[2] == "pending")
    approved_count = sum(1 for r in REQUESTS if r[2] == "approved")
    completed_count= sum(1 for r in REQUESTS if r[2] == "completed")

    print(f"""
Demo seed complete — {TODAY}
  Fleet:     {len(TRUCKS)} trucks (NSWMA-C01 on route today, NSWMA-S01 maintenance)
  Routes:    {len(ROUTES)} total | 6 completed | 1 in_progress (driver has active route) | 5 upcoming
  Requests:  {req_count} | {pending_count} pending approval | {approved_count} approved | {completed_count} completed
  Bin scans: {scan_count} (13 full/overflowing, 3 not_full) — visible in admin approvals panel
  Incidents: {len(INCIDENTS)} (1 open fire alert, 3 resolved)

Open http://localhost:5000 — use Demo quick access buttons.
""")


if __name__ == "__main__":
    main()
