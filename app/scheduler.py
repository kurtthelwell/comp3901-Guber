"""
Two scheduling modes run in parallel:

  generate_default_routes  — daily zone-based plan driven by zone_schedule template
  run_scheduler            — event-driven overflow via max-heap priority queue

The priority scheduler fires automatically on every approved request or full bin scan.
The default schedule runs once a day on admin trigger (or cron in prod).
"""

from __future__ import annotations

import heapq
import json
import math
from datetime import date, datetime, time
from dataclasses import dataclass, field
from typing import Optional

from psycopg2.extras import RealDictCursor

from app.database import get_cursor, get_connection
from app.config import Config


# ──────────────────────────────────────────────
# Data classes
# ──────────────────────────────────────────────

@dataclass(order=True)
class CommunityPriority:
    """Max-heap item (negate count so heapq gives highest first)."""
    neg_count: int
    city: str = field(compare=False)
    request_ids: list[int] = field(compare=False, default_factory=list)
    address_ids: list[int] = field(compare=False, default_factory=list)
    centroid_lat: float = field(compare=False, default=0.0)
    centroid_lng: float = field(compare=False, default=0.0)


# ──────────────────────────────────────────────
# Haversine distance (km)
# ──────────────────────────────────────────────

def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    R = 6371.0
    rlat1, rlat2 = math.radians(lat1), math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(rlat1) * math.cos(rlat2) * math.sin(dlon / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


# ──────────────────────────────────────────────
# Build priority queue
# ──────────────────────────────────────────────

def _build_priority_queue(cursor) -> list[CommunityPriority]:
    """Group approved requests by city and return a max-heap ranked by demand."""
    cursor.execute("""
        SELECT
            a.city                                          AS community,
            STRING_AGG(pr.request_id::TEXT, ',')            AS req_ids,
            STRING_AGG(DISTINCT a.address_id::TEXT, ',')    AS addr_ids,
            COUNT(*)                                        AS cnt,
            AVG(a.latitude)                                 AS clat,
            AVG(a.longitude)                                AS clng
        FROM pickup_requests pr
        JOIN addresses a ON a.address_id = pr.address_id
        WHERE pr.status = 'approved'
        GROUP BY a.city
        ORDER BY cnt DESC
    """)
    rows = cursor.fetchall()

    heap: list[CommunityPriority] = []
    for r in rows:
        item = CommunityPriority(
            neg_count=-r["cnt"],
            city=r["community"],
            request_ids=[int(x) for x in r["req_ids"].split(",")],
            address_ids=[int(x) for x in str(r["addr_ids"]).split(",")],
            centroid_lat=float(r["clat"] or 0),
            centroid_lng=float(r["clng"] or 0),
        )
        heapq.heappush(heap, item)
    return heap


# ──────────────────────────────────────────────
# Find nearest available truck
# ──────────────────────────────────────────────

def _find_nearest_truck(cursor, lat: float, lng: float, exclude_ids: set[int]) -> Optional[dict]:
    """Return the closest available truck not in exclude_ids, including driver name."""
    cursor.execute("""
        SELECT t.truck_id, t.plate_number, t.capacity_kg, t.latitude, t.longitude, t.model,
               u.full_name AS driver_name
        FROM trucks t
        LEFT JOIN users u ON u.user_id = t.driver_id
        WHERE t.status = 'available'
          AND t.latitude IS NOT NULL
          AND t.longitude IS NOT NULL
    """)
    best, best_dist = None, float("inf")
    for t in cursor.fetchall():
        if t["truck_id"] in exclude_ids:
            continue
        d = haversine(lat, lng, float(t["latitude"]), float(t["longitude"]))
        if d < best_dist and d <= Config.SCHEDULING_RADIUS_KM:
            best, best_dist = t, d
    return best


# ──────────────────────────────────────────────
# Create route + stops
# ──────────────────────────────────────────────

def _create_route(cursor, truck: dict, community: CommunityPriority, scheduled: date) -> int:
    """
    Insert a route row + route_stops, update pickup_requests to 'assigned',
    and set truck status to 'on_route'. Returns route_id.
    """
    cursor.execute("""
        INSERT INTO routes (truck_id, route_name, scheduled_date, start_time, status)
        VALUES (%s, %s, %s, %s, 'scheduled')
        RETURNING route_id
    """, (truck["truck_id"], f"Auto-{community.city}-{scheduled}", scheduled, time(6, 0)))
    route_id = cursor.fetchone()["route_id"]

    for idx, addr_id in enumerate(community.address_ids[:Config.MAX_STOPS_PER_ROUTE], start=1):
        cursor.execute("""
            INSERT INTO route_stops (route_id, address_id, stop_order, status)
            VALUES (%s, %s, %s, 'pending')
        """, (route_id, addr_id, idx))

    fmt = ",".join(["%s"] * len(community.request_ids))
    cursor.execute(f"""
        UPDATE pickup_requests
        SET route_id = %s, status = 'assigned', updated_at = NOW()
        WHERE request_id IN ({fmt})
    """, [route_id] + community.request_ids)

    cursor.execute("""
        UPDATE trucks SET status = 'on_route', updated_at = NOW()
        WHERE truck_id = %s
    """, (truck["truck_id"],))

    return route_id


# ──────────────────────────────────────────────
# Notify community users
# ──────────────────────────────────────────────

def _notify_community(cursor, community: CommunityPriority, truck: dict, route_id: int):
    """Insert notification rows for every user with an address in this community."""
    cursor.execute("""
        SELECT DISTINCT a.user_id
        FROM addresses a
        WHERE a.city = %s
    """, (community.city,))
    user_ids = [r["user_id"] for r in cursor.fetchall()]

    for uid in user_ids:
        cursor.execute("""
            INSERT INTO notifications (user_id, type, title, message)
            VALUES (%s, 'truck_dispatched', %s, %s)
        """, (
            uid,
            f"Truck dispatched to {community.city}",
            f"Truck {truck['plate_number']} is scheduled to collect garbage in "
            f"{community.city}. Route #{route_id}.",
        ))


# ──────────────────────────────────────────────
# Main scheduler entry point
# ──────────────────────────────────────────────

def run_scheduler(scheduled_date: Optional[date] = None) -> list[dict]:
    """
    Full priority-queue dispatch cycle. Pops communities by demand,
    assigns nearest available truck, notifies residents.
    Returns list of created route dicts.
    """
    scheduled_date = scheduled_date or date.today()
    created: list[dict] = []
    used_trucks: set[int] = set()

    with get_connection() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        try:
            heap = _build_priority_queue(cur)

            while heap:
                community = heapq.heappop(heap)
                request_count = -community.neg_count

                if request_count < Config.COMMUNITY_PRIORITY_THRESHOLD:
                    continue

                truck = _find_nearest_truck(
                    cur, community.centroid_lat, community.centroid_lng, used_trucks
                )
                if truck is None:
                    continue  # fleet exhausted

                route_id = _create_route(cur, truck, community, scheduled_date)
                used_trucks.add(truck["truck_id"])
                _notify_community(cur, community, truck, route_id)

                created.append({
                    "route_id": route_id,
                    "truck_id": truck["truck_id"],
                    "plate_number": truck["plate_number"],
                    "community": community.city,
                    "request_count": request_count,
                    "address_count": len(community.address_ids[:Config.MAX_STOPS_PER_ROUTE]),
                })

            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()

    return created


# ──────────────────────────────────────────────
# Threshold alert — notify admins when pending
# requests in a community reach the threshold
# ──────────────────────────────────────────────

def check_and_notify_admin_threshold(city: str) -> bool:
    """
    Ping admins when a community's pending count hits the threshold.
    Deduped to once per 2 hours per city — returns True if a notification was sent.
    """
    with get_connection() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        try:
            cur.execute("""
                SELECT COUNT(*) AS cnt
                FROM pickup_requests pr
                JOIN addresses a ON a.address_id = pr.address_id
                WHERE a.city = %s AND pr.status IN ('pending', 'approved')
            """, (city,))
            count = cur.fetchone()["cnt"]

            if count < Config.COMMUNITY_PRIORITY_THRESHOLD:
                return False

            # already pinged admins recently, don't spam
            cur.execute("""
                SELECT notification_id FROM notifications
                WHERE type = 'threshold_alert'
                  AND message LIKE %s
                  AND sent_at >= NOW() - INTERVAL '2 hours'
                LIMIT 1
            """, (f"%{city}%",))
            if cur.fetchone():
                return False

            cur.execute(
                "SELECT user_id FROM users WHERE role = 'admin' AND is_active = TRUE"
            )
            admins = cur.fetchall()
            if not admins:
                return False

            title   = f"Dispatch threshold reached — {city}"
            message = (
                f"{count} pending pickup request{'s' if count != 1 else ''} in {city} "
                f"have reached the threshold of {Config.COMMUNITY_PRIORITY_THRESHOLD}. "
                f"Review and approve requests in the Requests panel to dispatch a truck."
            )
            for admin in admins:
                cur.execute("""
                    INSERT INTO notifications (user_id, type, title, message)
                    VALUES (%s, 'threshold_alert', %s, %s)
                """, (admin["user_id"], title, message))

            conn.commit()
            return True
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()


# ──────────────────────────────────────────────
# Check single community after new request
# ──────────────────────────────────────────────

def check_and_schedule_community(city: str) -> Optional[dict]:
    """Fast single-community check after each new request. Dispatches immediately if threshold is met."""
    with get_connection() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        try:
            cur.execute("""
                SELECT COUNT(*) AS cnt
                FROM pickup_requests pr
                JOIN addresses a ON a.address_id = pr.address_id
                WHERE a.city = %s AND pr.status = 'approved'
            """, (city,))
            row = cur.fetchone()
            if row["cnt"] < Config.COMMUNITY_PRIORITY_THRESHOLD:
                return None

            cur.execute("""
                SELECT
                    STRING_AGG(pr.request_id::TEXT, ',')            AS req_ids,
                    STRING_AGG(DISTINCT a.address_id::TEXT, ',')    AS addr_ids,
                    AVG(a.latitude)                                 AS clat,
                    AVG(a.longitude)                                AS clng
                FROM pickup_requests pr
                JOIN addresses a ON a.address_id = pr.address_id
                WHERE a.city = %s AND pr.status = 'approved'
            """, (city,))
            r = cur.fetchone()
            if not r or not r["req_ids"]:
                return None

            community = CommunityPriority(
                neg_count=-row["cnt"],
                city=city,
                request_ids=[int(x) for x in r["req_ids"].split(",")],
                address_ids=[int(x) for x in str(r["addr_ids"]).split(",")],
                centroid_lat=float(r["clat"] or 0),
                centroid_lng=float(r["clng"] or 0),
            )

            truck = _find_nearest_truck(cur, community.centroid_lat, community.centroid_lng, set())
            if truck is None:
                return None

            route_id = _create_route(cur, truck, community, date.today())
            _notify_community(cur, community, truck, route_id)

            conn.commit()
            return {
                "route_id":    route_id,
                "truck_id":    truck["truck_id"],
                "plate_number": truck["plate_number"],
                "driver_name":  truck.get("driver_name") or "Unassigned",
                "community":   city,
                "request_count": row["cnt"],
            }
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()


# ──────────────────────────────────────────────
# Zone resident notifications
# ──────────────────────────────────────────────

def _notify_zone(cursor, zone_id: int, zone_name: str, truck: dict, route_id: int, areas: list):
    """Notify every user whose address is assigned to this zone."""
    cursor.execute("""
        SELECT DISTINCT a.user_id
        FROM addresses a
        WHERE a.zone_id = %s
    """, (zone_id,))
    user_ids = [r["user_id"] for r in cursor.fetchall()]

    areas_str = ", ".join(areas) if areas else "scheduled areas"
    for uid in user_ids:
        cursor.execute("""
            INSERT INTO notifications (user_id, type, title, message)
            VALUES (%s, 'truck_dispatched', %s, %s)
        """, (
            uid,
            f"Scheduled collection — {zone_name}",
            f"Truck {truck['plate_number']} is collecting today in {zone_name}. "
            f"Areas: {areas_str}. Route #{route_id}.",
        ))


# ──────────────────────────────────────────────
# Default zone-based schedule
# ──────────────────────────────────────────────

_DAY_NAMES = {1: "Mon", 2: "Tue", 3: "Wed", 4: "Thu", 5: "Fri", 6: "Sat", 7: "Sun"}


def generate_default_routes(scheduled_date: Optional[date] = None) -> list[dict]:
    """
    Build today's zone routes from the weekly zone_schedule template.
    Idempotent — safe to call multiple times for the same date.
    Pending requests in each zone are automatically attached as stops.
    """
    scheduled_date = scheduled_date or date.today()
    day_of_week = scheduled_date.isoweekday()   # 1=Mon … 7=Sun
    created: list[dict] = []

    with get_connection() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        try:
            cur.execute("""
                SELECT zs.entry_id, zs.zone_id, zs.areas,
                       z.zone_number, z.zone_name,
                       z.centroid_lat, z.centroid_lng
                FROM zone_schedule zs
                JOIN zones z ON z.zone_id = zs.zone_id
                WHERE zs.day_of_week = %s AND z.is_active = TRUE
                ORDER BY z.zone_number
            """, (day_of_week,))
            schedules = cur.fetchall()

            for sched in schedules:
                # don't double-create routes if this is called more than once today
                cur.execute("""
                    SELECT route_id FROM routes
                    WHERE zone_id = %s
                      AND scheduled_date = %s
                      AND schedule_type = 'default'
                    LIMIT 1
                """, (sched["zone_id"], scheduled_date))
                if cur.fetchone():
                    continue

                # psycopg2 returns JSONB as a dict, but may come back as str in some setups
                areas = sched["areas"]
                if isinstance(areas, str):
                    areas = json.loads(areas)

                truck = _find_nearest_truck(
                    cur,
                    float(sched["centroid_lat"] or 0),
                    float(sched["centroid_lng"] or 0),
                    set(),
                )
                if truck is None:
                    continue  # no truck in range today, skip this zone

                route_name = (
                    f"Zone{sched['zone_number']}-"
                    f"{_DAY_NAMES.get(day_of_week, str(day_of_week))}-"
                    f"{scheduled_date}"
                )
                cur.execute("""
                    INSERT INTO routes
                        (zone_id, truck_id, route_name, scheduled_date,
                         start_time, status, schedule_type)
                    VALUES (%s, %s, %s, %s, '06:00:00', 'scheduled', 'default')
                    RETURNING route_id
                """, (sched["zone_id"], truck["truck_id"], route_name, scheduled_date))
                route_id = cur.fetchone()["route_id"]

                # pull any pending requests for this zone and attach as stops
                cur.execute("""
                    SELECT pr.request_id, a.address_id
                    FROM pickup_requests pr
                    JOIN addresses a ON a.address_id = pr.address_id
                    WHERE a.zone_id = %s AND pr.status IN ('pending', 'approved')
                    LIMIT %s
                """, (sched["zone_id"], Config.MAX_STOPS_PER_ROUTE))
                pending = cur.fetchall()

                for idx, req in enumerate(pending, start=1):
                    cur.execute("""
                        INSERT INTO route_stops (route_id, address_id, stop_order, status)
                        VALUES (%s, %s, %s, 'pending')
                    """, (route_id, req["address_id"], idx))
                    cur.execute("""
                        UPDATE pickup_requests
                        SET route_id = %s, status = 'assigned', updated_at = NOW()
                        WHERE request_id = %s
                    """, (route_id, req["request_id"]))

                cur.execute("""
                    UPDATE trucks SET status = 'on_route', updated_at = NOW()
                    WHERE truck_id = %s
                """, (truck["truck_id"],))

                _notify_zone(cur, sched["zone_id"], sched["zone_name"], truck, route_id, areas)

                created.append({
                    "route_id":    route_id,
                    "zone_id":     sched["zone_id"],
                    "zone_name":   sched["zone_name"],
                    "truck_id":    truck["truck_id"],
                    "plate_number": truck["plate_number"],
                    "driver_name":  truck.get("driver_name") or "Unassigned",
                    "model":        truck.get("model") or "",
                    "areas": areas,
                    "pending_requests_attached": len(pending),
                })

            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()

    return created


# ──────────────────────────────────────────────
# Emergency dispatch (bypasses approval + threshold)
# ──────────────────────────────────────────────

def emergency_dispatch_community(city: str, reason: str = "Emergency") -> Optional[dict]:
    """
    Disaster-mode dispatch — ignores approval status and threshold entirely.
    Force-approves pending requests and sends the nearest truck immediately.
    """
    with get_connection() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        try:
            cur.execute("""
                SELECT
                    STRING_AGG(pr.request_id::TEXT, ',')            AS req_ids,
                    STRING_AGG(DISTINCT a.address_id::TEXT, ',')    AS addr_ids,
                    AVG(a.latitude)                                 AS clat,
                    AVG(a.longitude)                                AS clng,
                    COUNT(*)                                        AS cnt
                FROM pickup_requests pr
                JOIN addresses a ON a.address_id = pr.address_id
                WHERE a.city = %s AND pr.status IN ('pending', 'approved')
            """, (city,))
            r = cur.fetchone()

            if not r or not r["req_ids"]:
                return None

            community = CommunityPriority(
                neg_count=-int(r["cnt"]),
                city=city,
                request_ids=[int(x) for x in r["req_ids"].split(",")],
                address_ids=[int(x) for x in str(r["addr_ids"]).split(",")],
                centroid_lat=float(r["clat"] or 0),
                centroid_lng=float(r["clng"] or 0),
            )

            truck = _find_nearest_truck(cur, community.centroid_lat, community.centroid_lng, set())
            if truck is None:
                return None

            # force-approve anything still pending so route assignment doesn't skip them
            fmt = ",".join(["%s"] * len(community.request_ids))
            cur.execute(f"""
                UPDATE pickup_requests SET status = 'approved', updated_at = NOW()
                WHERE request_id IN ({fmt}) AND status = 'pending'
            """, community.request_ids)

            route_id = _create_route(cur, truck, community, date.today())
            _notify_community(cur, community, truck, route_id)

            conn.commit()
            return {
                "route_id":      route_id,
                "truck_id":      truck["truck_id"],
                "plate_number":  truck["plate_number"],
                "driver_name":   truck.get("driver_name") or "Unassigned",
                "community":     city,
                "request_count": int(r["cnt"]),
                "reason":        reason,
            }
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()
