"""
Flask API — all routes for residents, drivers, and admins.
Auth endpoints are open; everything else needs a Bearer token.
Admin endpoints additionally need role='admin' in the JWT.
"""

from flask import Flask, request, jsonify, g, send_from_directory
from flask_cors import CORS
from datetime import date
from io import BytesIO
import os

FRONTEND_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'frontend')

from PIL import Image as PilImage
from google.oauth2 import id_token
from google.auth.transport import requests as google_requests
from werkzeug.security import generate_password_hash, check_password_hash
from psycopg2.extras import RealDictCursor

from app.database import init_pool, get_cursor, get_connection
from app.auth import auth_required, admin_required, create_token
from app.scheduler import (run_scheduler, check_and_schedule_community,
                           generate_default_routes, check_and_notify_admin_threshold)
from app.config import Config
from app.storage import init_storage, upload_bin_image, delete_bin_image, upload_request_image
from model.predict import BinPredictor, init_predictor


def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)
    CORS(app)

    with app.app_context():
        try:
            init_pool()
        except Exception as e:
            import logging
            logging.error(f"DB pool init failed: {e} — app won't survive requests until DB is reachable")
        try:
            init_predictor(Config)
        except Exception:
            pass  # untrained model is fine; bin-scan returns 503 until it exists
        try:
            init_storage()
        except Exception as e:
            import logging
            logging.warning(f"Supabase Storage unavailable: {e} — images won't be persisted")

    # ──────────────────────────────────────
    # Health check
    # ──────────────────────────────────────
    @app.route("/api/health", methods=["GET"])
    def health():
        return jsonify({"status": "ok", "service": "waste-collection-api"})

    # ──────────────────────────────────────
    # Auth - Login
    # ──────────────────────────────────────
    @app.route("/api/auth/login", methods=["POST"])
    def login():
        data = request.get_json(force=True)
        email = data.get("email", "")
        password = data.get("password", "")
        if not email or not password:
            return jsonify({"error": "Email and password required"}), 400

        with get_cursor() as cur:
            cur.execute("""
                SELECT user_id, full_name, role, password_hash
                FROM users WHERE email = %s AND is_active = TRUE
            """, (email,))
            user = cur.fetchone()

        if not user:
            return jsonify({"error": "Invalid credentials"}), 401

        if not user["password_hash"]:
            return jsonify({"error": "This account uses Google Sign-In. Please continue with Google."}), 401

        try:
            if not check_password_hash(user["password_hash"], password):
                return jsonify({"error": "Invalid credentials"}), 401
        except Exception:
            return jsonify({"error": "Invalid credentials"}), 401

        token = create_token(user["user_id"], user["role"])
        return jsonify({
            "token": token,
            "user_id": user["user_id"],
            "name": user["full_name"],
            "role": user["role"],
        })

    # ──────────────────────────────────────
    # Auth - Google OAuth
    # ──────────────────────────────────────
    @app.route("/api/auth/google", methods=["POST"])
    def google_auth():
        data = request.get_json(force=True)
        credential = data.get("credential")
        if not credential:
            return jsonify({"error": "credential is required"}), 400

        try:
            id_info = id_token.verify_oauth2_token(
                credential,
                google_requests.Request(),
                Config.GOOGLE_CLIENT_ID,
            )
        except ValueError as e:
            return jsonify({"error": f"Invalid Google token: {e}"}), 401

        email = id_info["email"]
        name = id_info.get("name", email.split("@")[0])

        with get_connection() as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            try:
                cur.execute(
                    "SELECT user_id, full_name, role FROM users WHERE email = %s",
                    (email,)
                )
                user = cur.fetchone()

                if not user:
                    cur.execute("""
                        INSERT INTO users (full_name, email, password_hash, role, is_active)
                        VALUES (%s, %s, '', 'resident', TRUE)
                        RETURNING user_id
                    """, (name, email))
                    user_id = cur.fetchone()["user_id"]
                    role = "resident"
                    full_name = name
                else:
                    user_id = user["user_id"]
                    role = user["role"]
                    full_name = user["full_name"]

                token = create_token(user_id, role)
                return jsonify({
                    "token": token,
                    "user_id": user_id,
                    "name": full_name,
                    "role": role,
                })
            finally:
                cur.close()

    # ──────────────────────────────────────
    # POST /api/request-pickup
    # ──────────────────────────────────────
    @app.route("/api/request-pickup", methods=["POST"])
    @auth_required
    def request_pickup():
        """
        Insert a new pickup request and trigger community-level scheduling
        if the pending count exceeds the threshold.

        JSON body:
          address_id     (int, required)
          request_type   (str, optional: standard|bulk|hazardous|recycling)
          preferred_date (str, optional: YYYY-MM-DD)
          notes          (str, optional)
        """
        data = request.get_json(force=True)
        address_id = data.get("address_id")
        if not address_id:
            return jsonify({"error": "address_id is required"}), 400

        req_type = data.get("request_type", "standard")
        pref_date = data.get("preferred_date")
        notes = data.get("notes")

        with get_connection() as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            try:
                cur.execute("""
                    SELECT address_id, city FROM addresses
                    WHERE address_id = %s AND user_id = %s
                """, (address_id, g.user_id))
                addr = cur.fetchone()
                if not addr:
                    return jsonify({"error": "Address not found or not yours"}), 404

                cur.execute("""
                    INSERT INTO pickup_requests
                        (user_id, address_id, request_type, status, preferred_date, notes)
                    VALUES (%s, %s, %s, 'pending', %s, %s)
                    RETURNING request_id
                """, (g.user_id, address_id, req_type, pref_date, notes))
                request_id = cur.fetchone()["request_id"]

                cur.execute("""
                    INSERT INTO notifications (user_id, request_id, type, title, message)
                    VALUES (%s, %s, 'confirmation', 'Pickup Request Received',
                            'Your pickup request has been submitted and is pending scheduling.')
                """, (g.user_id, request_id))

                conn.commit()

                check_and_notify_admin_threshold(addr["city"])
                # only fires if approved count in this community hits the threshold
                schedule_result = check_and_schedule_community(addr["city"])

                return jsonify({
                    "request_id": request_id,
                    "status": "pending",
                    "scheduling_triggered": schedule_result is not None,
                    "schedule": schedule_result,
                }), 201

            except Exception as e:
                conn.rollback()
                return jsonify({"error": str(e)}), 500
            finally:
                cur.close()

    # ──────────────────────────────────────
    # POST /api/special-request
    # For bulk, hazardous, or recycling waste.
    # Requires an image and a description.
    # ──────────────────────────────────────
    @app.route("/api/special-request", methods=["POST"])
    @auth_required
    def special_request():
        """
        Submit a special pickup request (bulk / hazardous / recycling).

        Multipart form fields:
          image        (file, required)
          request_type (str, required: bulk | hazardous | recycling)
          description  (str, required)
          address_id   (int, optional — defaults to primary address)
          preferred_date (str, optional: YYYY-MM-DD)
        """
        image_file   = request.files.get("image")
        request_type = request.form.get("request_type", "").strip().lower()
        description  = request.form.get("description", "").strip()
        address_id   = request.form.get("address_id", type=int)
        pref_date    = request.form.get("preferred_date") or None

        if not image_file:
            return jsonify({"error": "A photo of the waste is required"}), 400
        if request_type not in ("bulk", "hazardous", "recycling"):
            return jsonify({"error": "request_type must be bulk, hazardous, or recycling"}), 400
        if not description:
            return jsonify({"error": "A description of the waste is required"}), 400

        image_bytes = image_file.read()
        if len(image_bytes) > Config.MAX_IMAGE_BYTES:
            return jsonify({"error": "Image exceeds 10 MB limit"}), 413
        try:
            PilImage.open(BytesIO(image_bytes)).verify()
        except Exception:
            return jsonify({"error": "Could not decode image — file may be corrupt"}), 422

        with get_connection() as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            try:
                if address_id:
                    cur.execute("""
                        SELECT address_id, city FROM addresses
                        WHERE address_id = %s AND user_id = %s
                    """, (address_id, g.user_id))
                    addr = cur.fetchone()
                    if not addr:
                        return jsonify({"error": "Address not found or not yours"}), 403
                else:
                    cur.execute("""
                        SELECT address_id, city FROM addresses
                        WHERE user_id = %s AND is_primary = TRUE LIMIT 1
                    """, (g.user_id,))
                    addr = cur.fetchone()
                    if not addr:
                        return jsonify({"error": "No primary address found"}), 404
                    address_id = addr["address_id"]

                city = addr["city"]

                cur.execute("""
                    INSERT INTO pickup_requests
                        (user_id, address_id, request_type, status, notes, preferred_date)
                    VALUES (%s, %s, %s, 'pending', %s, %s)
                    RETURNING request_id
                """, (g.user_id, address_id, request_type, description, pref_date))
                request_id = cur.fetchone()["request_id"]

                image_url = upload_request_image(image_bytes, request_id)
                if image_url:
                    cur.execute(
                        "UPDATE pickup_requests SET image_url = %s WHERE request_id = %s",
                        (image_url, request_id)
                    )

                cur.execute("""
                    INSERT INTO notifications (user_id, request_id, type, title, message)
                    VALUES (%s, %s, 'confirmation', 'Special Request Received', %s)
                """, (
                    g.user_id, request_id,
                    f"Your {request_type} pickup request has been received and is pending admin approval."
                ))

                conn.commit()

                check_and_notify_admin_threshold(city)
                schedule_result = check_and_schedule_community(city)

                return jsonify({
                    "request_id":          request_id,
                    "status":              "pending",
                    "request_type":        request_type,
                    "image_url":           image_url,
                    "scheduling_triggered": schedule_result is not None,
                }), 201

            except Exception as e:
                conn.rollback()
                return jsonify({"error": str(e)}), 500
            finally:
                cur.close()

    # ──────────────────────────────────────
    # POST /api/bin-scan
    # ──────────────────────────────────────
    @app.route("/api/bin-scan", methods=["POST"])
    @auth_required
    def bin_scan():
        """
        Analyse a garbage bin photo and, if the bin is full/overflowing,
        submit an automatic pickup request and trigger community scheduling.

        Multipart form fields:
          image       (file, required)  — JPEG / PNG / WEBP bin photo
          address_id  (int, optional)   — defaults to user's primary address
          latitude    (float, optional) — client GPS latitude  (metadata only)
          longitude   (float, optional) — client GPS longitude (metadata only)

        Response 200: bin not full (no ping sent)
        Response 201: bin full — bin_scan + pickup_request created, scheduler called
        Response 503: model not yet trained
        """
        predictor = BinPredictor.get_instance()
        if not predictor.is_loaded():
            return jsonify({
                "error": "Bin analysis model is not available. "
                         "Run `python model/train.py` to train the model first."
            }), 503

        image_file = request.files.get("image")
        if not image_file:
            return jsonify({"error": "image file is required"}), 400

        ext = image_file.filename.rsplit(".", 1)[-1].lower() if "." in image_file.filename else ""
        if ext not in Config.ALLOWED_IMAGE_EXTENSIONS:
            return jsonify({
                "error": f"Unsupported image format '{ext}'. Use JPG, PNG, or WEBP."
            }), 415

        image_bytes = image_file.read()
        if len(image_bytes) > Config.MAX_IMAGE_BYTES:
            return jsonify({"error": "Image exceeds the 10 MB size limit"}), 413

        try:
            PilImage.open(BytesIO(image_bytes)).verify()
        except Exception:
            return jsonify({"error": "Could not decode image. File may be corrupt."}), 422

        address_id = request.form.get("address_id", type=int)

        with get_connection() as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            try:
                if address_id:
                    cur.execute("""
                        SELECT address_id, city FROM addresses
                        WHERE address_id = %s AND user_id = %s
                    """, (address_id, g.user_id))
                    addr = cur.fetchone()
                    if not addr:
                        return jsonify({"error": "Address not found or not yours"}), 403
                else:
                    cur.execute("""
                        SELECT address_id, city FROM addresses
                        WHERE user_id = %s AND is_primary = TRUE
                        LIMIT 1
                    """, (g.user_id,))
                    addr = cur.fetchone()
                    if not addr:
                        return jsonify({
                            "error": "No primary address found. "
                                     "Provide address_id or set a primary address."
                        }), 404
                    address_id = addr["address_id"]

                city = addr["city"]

                try:
                    result = predictor.predict(image_bytes)
                except Exception as exc:
                    return jsonify({"error": f"Inference failed: {str(exc)}"}), 500

                scan_id = None
                request_id = None
                ping_sent = False

                cur.execute("""
                    INSERT INTO bin_scans (address_id, is_full, fill_level, predicted_class)
                    VALUES (%s, %s, %s, %s)
                    RETURNING scan_id
                """, (address_id, result["is_full"], result["fill_level"], result["predicted_class"]))
                scan_id = cur.fetchone()["scan_id"]

                image_url = upload_bin_image(image_bytes, address_id, scan_id)
                if image_url:
                    cur.execute(
                        "UPDATE bin_scans SET image_url = %s WHERE scan_id = %s",
                        (image_url, scan_id)
                    )

                if result["is_full"]:
                    # DB trigger may have already created the request on bin_scan insert
                    cur.execute("""
                        SELECT request_id FROM pickup_requests
                        WHERE address_id = %s
                          AND status IN ('pending', 'approved')
                        ORDER BY created_at DESC
                        LIMIT 1
                    """, (address_id,))
                    existing = cur.fetchone()

                    if existing:
                        request_id = existing["request_id"]
                    else:
                        # trigger's duplicate-guard blocked it — create explicitly as fallback
                        cur.execute("""
                            INSERT INTO pickup_requests
                                (user_id, address_id, request_type, status, notes)
                            VALUES (%s, %s, 'standard', 'pending', %s)
                            RETURNING request_id
                        """, (
                            g.user_id,
                            address_id,
                            f"Auto-created by bin scan #{scan_id}. "
                            f"Fill level: {result['fill_level']}%.",
                        ))
                        request_id = cur.fetchone()["request_id"]

                    cur.execute("""
                        INSERT INTO notifications
                            (user_id, request_id, type, title, message)
                        VALUES (%s, %s, 'confirmation',
                                'Bin Scan — Full Bin Detected', %s)
                    """, (
                        g.user_id,
                        request_id,
                        f"Your bin has been detected as {result['predicted_class']} "
                        f"({result['fill_level']}% full). "
                        "A pickup request has been submitted.",
                    ))

                    ping_sent = True

                conn.commit()

            except Exception as exc:
                conn.rollback()
                return jsonify({"error": str(exc)}), 500
            finally:
                cur.close()

        # run outside the transaction so a scheduler failure can't roll back the scan
        schedule_result = None
        if ping_sent:
            try:
                check_and_notify_admin_threshold(city)
                schedule_result = check_and_schedule_community(city)
            except Exception:
                pass

        status_code = 201 if ping_sent else 200
        return jsonify({
            "scan_id": scan_id,
            "is_full": result["is_full"],
            "fill_level": result["fill_level"],
            "confidence": round(result["confidence"], 4),
            "predicted_class": result["predicted_class"],
            "bin_type_detected": result["bin_type_detected"],
            "ping_sent": ping_sent,
            "request_id": request_id,
            "scheduling_triggered": schedule_result is not None,
            "schedule": schedule_result,
        }), status_code

    # ──────────────────────────────────────
    # GET /api/schedule
    # ──────────────────────────────────────
    @app.route("/api/schedule", methods=["GET"])
    @auth_required
    def get_schedule():
        """
        Return current and upcoming schedules.
        Query params: date (YYYY-MM-DD), status, community
        """
        sched_date = request.args.get("date", str(date.today()))
        status_filter = request.args.get("status")
        community = request.args.get("community")

        query = """
            SELECT r.route_id, r.truck_id, r.route_name, r.scheduled_date,
                   r.start_time, r.status, r.total_distance_km,
                   t.plate_number, t.capacity_kg,
                   COUNT(rs.stop_id) AS stop_count
            FROM routes r
            LEFT JOIN trucks t ON t.truck_id = r.truck_id
            LEFT JOIN route_stops rs ON rs.route_id = r.route_id
            WHERE r.scheduled_date >= %s
        """
        params: list = [sched_date]

        if status_filter:
            query += " AND r.status = %s"
            params.append(status_filter)
        if community:
            query += " AND r.route_name LIKE %s"
            params.append(f"%{community}%")

        query += """
            GROUP BY r.route_id, r.truck_id, r.route_name, r.scheduled_date,
                     r.start_time, r.status, r.total_distance_km,
                     t.plate_number, t.capacity_kg
            ORDER BY r.scheduled_date, r.start_time
        """

        with get_cursor() as cur:
            cur.execute(query, params)
            rows = cur.fetchall()

        for r in rows:
            r["scheduled_date"] = str(r["scheduled_date"])
            r["start_time"] = str(r["start_time"]) if r["start_time"] else None
            if r["total_distance_km"]:
                r["total_distance_km"] = float(r["total_distance_km"])
            if r["capacity_kg"]:
                r["capacity_kg"] = float(r["capacity_kg"])

        return jsonify({"schedules": rows})

    # ──────────────────────────────────────
    # GET /api/zones
    # ──────────────────────────────────────
    @app.route("/api/zones", methods=["GET"])
    @auth_required
    def get_zones():
        """
        Return all active zones with their weekly collection schedule.
        day_of_week: 1=Monday … 7=Sunday.
        """
        with get_cursor() as cur:
            cur.execute("""
                SELECT zone_id, zone_number, zone_name, contact_phone,
                       boundary_description
                FROM zones
                WHERE is_active = TRUE
                ORDER BY zone_number
            """)
            zones = cur.fetchall()

            cur.execute("""
                SELECT zone_id, day_of_week, areas
                FROM zone_schedule
                ORDER BY zone_id, day_of_week
            """)
            schedule_rows = cur.fetchall()

        day_names = {
            1: "Monday", 2: "Tuesday", 3: "Wednesday", 4: "Thursday",
            5: "Friday", 6: "Saturday", 7: "Sunday",
        }
        sched_by_zone: dict = {}
        for s in schedule_rows:
            sched_by_zone.setdefault(s["zone_id"], []).append({
                "day": day_names.get(s["day_of_week"], str(s["day_of_week"])),
                "day_of_week": s["day_of_week"],
                "areas": s["areas"],
            })

        for z in zones:
            z["weekly_schedule"] = sched_by_zone.get(z["zone_id"], [])

        return jsonify({"zones": zones})

    # ──────────────────────────────────────
    # POST /api/admin/override
    # ──────────────────────────────────────
    @app.route("/api/admin/override", methods=["POST"])
    @admin_required
    def admin_override():
        """
        Admin override: manually assign a truck to a route, cancel a route,
        or reassign requests.

        JSON body:
          action        (str: assign_truck | cancel_route | reschedule)
          route_id      (int, for cancel/reassign)
          truck_id      (int, for assign)
          community     (str, for new schedule)
          scheduled_date (str, for reschedule)
        """
        data = request.get_json(force=True)
        action = data.get("action")

        if action == "assign_truck":
            truck_id = data.get("truck_id")
            route_id = data.get("route_id")
            if not truck_id or not route_id:
                return jsonify({"error": "truck_id and route_id required"}), 400

            with get_connection() as conn:
                cur = conn.cursor(cursor_factory=RealDictCursor)
                try:
                    cur.execute("UPDATE routes SET truck_id = %s, updated_at = NOW() WHERE route_id = %s",
                                (truck_id, route_id))
                    cur.execute("UPDATE trucks SET status = 'on_route', updated_at = NOW() WHERE truck_id = %s",
                                (truck_id,))
                    return jsonify({"message": f"Truck {truck_id} assigned to route {route_id}"})
                finally:
                    cur.close()

        elif action == "cancel_route":
            route_id = data.get("route_id")
            if not route_id:
                return jsonify({"error": "route_id required"}), 400

            with get_connection() as conn:
                cur = conn.cursor(cursor_factory=RealDictCursor)
                try:
                    # UPDATE FROM lets us join trucks→routes in one shot
                    cur.execute("""
                        UPDATE trucks
                        SET status = 'available', updated_at = NOW()
                        FROM routes
                        WHERE routes.truck_id = trucks.truck_id
                          AND routes.route_id = %s
                    """, (route_id,))
                    cur.execute("""
                        UPDATE routes SET status = 'cancelled', updated_at = NOW()
                        WHERE route_id = %s
                    """, (route_id,))
                    cur.execute("""
                        UPDATE pickup_requests
                        SET status = 'pending', route_id = NULL, updated_at = NOW()
                        WHERE route_id = %s
                    """, (route_id,))
                    return jsonify({"message": f"Route {route_id} cancelled"})
                finally:
                    cur.close()

        elif action == "reschedule":
            route_id = data.get("route_id")
            new_date = data.get("scheduled_date")
            if not route_id or not new_date:
                return jsonify({"error": "route_id and scheduled_date required"}), 400

            with get_cursor() as cur:
                cur.execute("""
                    UPDATE routes SET scheduled_date = %s, status = 'scheduled', updated_at = NOW()
                    WHERE route_id = %s
                """, (new_date, route_id))
            return jsonify({"message": f"Route {route_id} rescheduled to {new_date}"})

        else:
            return jsonify({"error": "Unknown action. Use: assign_truck, cancel_route, reschedule"}), 400

    # ──────────────────────────────────────
    # POST /api/admin/threshold
    # ──────────────────────────────────────
    @app.route("/api/admin/threshold", methods=["POST"])
    @admin_required
    def set_threshold():
        """Adjust the community priority threshold at runtime."""
        data = request.get_json(force=True)
        new_val = data.get("threshold")
        if not isinstance(new_val, int) or new_val < 1:
            return jsonify({"error": "threshold must be a positive integer"}), 400
        Config.COMMUNITY_PRIORITY_THRESHOLD = new_val
        return jsonify({"message": f"Threshold set to {new_val}"})

    # ──────────────────────────────────────
    # POST /api/admin/truck-capacity
    # ──────────────────────────────────────
    @app.route("/api/admin/truck-capacity", methods=["POST"])
    @admin_required
    def set_truck_capacity():
        """Modify a truck's capacity."""
        data = request.get_json(force=True)
        truck_id = data.get("truck_id")
        capacity = data.get("capacity_kg")
        if not truck_id or not capacity:
            return jsonify({"error": "truck_id and capacity_kg required"}), 400

        with get_cursor() as cur:
            cur.execute("""
                UPDATE trucks SET capacity_kg = %s, updated_at = NOW()
                WHERE truck_id = %s
            """, (capacity, truck_id))
        return jsonify({"message": f"Truck {truck_id} capacity set to {capacity} kg"})

    # ──────────────────────────────────────
    # POST /api/admin/generate-default-schedule
    # ──────────────────────────────────────
    @app.route("/api/admin/generate-default-schedule", methods=["POST"])
    @admin_required
    def trigger_default_schedule():
        """
        Generate the default zone-based routes for a given date.
        This is normal day-to-day operations — one route per active zone
        based on the weekly zone_schedule template.

        JSON body:
          date  (str, optional: YYYY-MM-DD, defaults to today)
        """
        data = request.get_json(silent=True) or {}
        sched_date = data.get("date", str(date.today()))
        results = generate_default_routes(date.fromisoformat(sched_date))
        return jsonify({"date": sched_date, "created_routes": results})

    # ──────────────────────────────────────
    # POST /api/admin/run-scheduler
    # ──────────────────────────────────────
    @app.route("/api/admin/run-scheduler", methods=["POST"])
    @admin_required
    def trigger_scheduler():
        """
        Manually trigger the priority-queue scheduler.
        Only creates routes for communities whose pending request count
        meets or exceeds COMMUNITY_PRIORITY_THRESHOLD.
        Use /api/admin/generate-default-schedule for normal daily operations.

        JSON body:
          date  (str, optional: YYYY-MM-DD, defaults to today)
        """
        data = request.get_json(silent=True) or {}
        sched_date = data.get("date", str(date.today()))
        results = run_scheduler(date.fromisoformat(sched_date))
        return jsonify({"created_routes": results})

    # ──────────────────────────────────────
    # GET /api/notifications
    # ──────────────────────────────────────
    @app.route("/api/notifications", methods=["GET"])
    @auth_required
    def get_notifications():
        """Return notifications for the authenticated user."""
        with get_cursor() as cur:
            cur.execute("""
                SELECT notification_id, type, title, message, is_read, sent_at
                FROM notifications
                WHERE user_id = %s
                ORDER BY sent_at DESC
                LIMIT 50
            """, (g.user_id,))
            rows = cur.fetchall()

        for r in rows:
            r["sent_at"] = r["sent_at"].isoformat() if r["sent_at"] else None
            r["is_read"] = bool(r["is_read"])

        return jsonify({"notifications": rows})

    # ──────────────────────────────────────
    # GET /api/communities/status
    # ──────────────────────────────────────
    @app.route("/api/communities/status", methods=["GET"])
    @auth_required
    def community_status():
        """Show pending request counts per community for dashboard."""
        with get_cursor() as cur:
            cur.execute("""
                SELECT a.city AS community,
                       COUNT(*) AS pending_requests,
                       CASE WHEN COUNT(*) >= %s THEN 'HIGH' ELSE 'NORMAL' END AS priority
                FROM pickup_requests pr
                JOIN addresses a ON a.address_id = pr.address_id
                WHERE pr.status IN ('pending', 'approved')
                GROUP BY a.city
                ORDER BY pending_requests DESC
            """, (Config.COMMUNITY_PRIORITY_THRESHOLD,))
            rows = cur.fetchall()
        return jsonify({"communities": rows})

    # ──────────────────────────────────────
    # POST /api/auth/register
    # ──────────────────────────────────────
    @app.route("/api/auth/register", methods=["POST"])
    def register():
        data = request.get_json(force=True)
        email     = data.get("email", "").strip().lower()
        password  = data.get("password", "")
        full_name = data.get("full_name", "").strip()
        role      = data.get("role", "resident")
        phone     = data.get("phone")

        if not email or not password or not full_name:
            return jsonify({"error": "email, password, and full_name are required"}), 400
        if role not in ("resident", "driver", "admin"):
            return jsonify({"error": "Invalid role"}), 400
        if len(password) < 8:
            return jsonify({"error": "Password must be at least 8 characters"}), 400

        pw_hash = generate_password_hash(password, method="pbkdf2:sha256")

        with get_connection() as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            try:
                cur.execute("SELECT user_id FROM users WHERE email = %s", (email,))
                if cur.fetchone():
                    return jsonify({"error": "An account with this email already exists"}), 409

                cur.execute("""
                    INSERT INTO users (full_name, email, phone, password_hash, role, is_active)
                    VALUES (%s, %s, %s, %s, %s, TRUE)
                    RETURNING user_id
                """, (full_name, email, phone, pw_hash, role))
                user_id = cur.fetchone()["user_id"]

                # wire up a primary address if they passed location on signup
                street = data.get("street")
                city   = data.get("city")
                if street and city:
                    cur.execute("""
                        INSERT INTO addresses
                            (user_id, street, city, parish, latitude, longitude, is_primary)
                        VALUES (%s, %s, %s, %s, %s, %s, TRUE)
                    """, (
                        user_id, street, city, data.get("parish"),
                        data.get("latitude"), data.get("longitude"),
                    ))

                token = create_token(user_id, role)
                return jsonify({
                    "token":   token,
                    "user_id": user_id,
                    "name":    full_name,
                    "role":    role,
                }), 201
            except Exception as e:
                conn.rollback()
                return jsonify({"error": str(e)}), 500
            finally:
                cur.close()

    # ──────────────────────────────────────
    # GET /api/user/addresses
    # POST /api/user/addresses
    # ──────────────────────────────────────
    @app.route("/api/user/addresses", methods=["GET"])
    @auth_required
    def get_user_addresses():
        with get_cursor() as cur:
            cur.execute("""
                SELECT address_id, street, city, parish, postal_code,
                       latitude, longitude, is_primary, zone_id, created_at
                FROM addresses
                WHERE user_id = %s
                ORDER BY is_primary DESC, address_id
            """, (g.user_id,))
            rows = cur.fetchall()
        for r in rows:
            r["is_primary"] = bool(r["is_primary"])
            r["created_at"] = r["created_at"].isoformat() if r["created_at"] else None
            if r["latitude"]:  r["latitude"]  = float(r["latitude"])
            if r["longitude"]: r["longitude"] = float(r["longitude"])
        return jsonify({"addresses": rows})

    @app.route("/api/user/addresses", methods=["POST"])
    @auth_required
    def add_user_address():
        data   = request.get_json(force=True)
        street = data.get("street", "").strip()
        city   = data.get("city", "").strip()
        if not street or not city:
            return jsonify({"error": "street and city are required"}), 400

        with get_connection() as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            try:
                is_primary = bool(data.get("is_primary", False))
                if is_primary:
                    cur.execute(
                        "UPDATE addresses SET is_primary = FALSE WHERE user_id = %s",
                        (g.user_id,)
                    )
                cur.execute("""
                    INSERT INTO addresses
                        (user_id, street, city, parish, postal_code,
                         latitude, longitude, is_primary)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING address_id
                """, (
                    g.user_id, street, city,
                    data.get("parish"), data.get("postal_code"),
                    data.get("latitude"), data.get("longitude"),
                    is_primary,
                ))
                address_id = cur.fetchone()["address_id"]
                return jsonify({"address_id": address_id, "message": "Address added"}), 201
            except Exception as e:
                conn.rollback()
                return jsonify({"error": str(e)}), 500
            finally:
                cur.close()

    # ──────────────────────────────────────
    # GET /api/driver/route
    # ──────────────────────────────────────
    @app.route("/api/driver/route", methods=["GET"])
    @auth_required
    def driver_route():
        """Return the authenticated driver's active route + stops for today.
        Prefers in_progress over scheduled when multiple routes exist."""
        with get_cursor() as cur:
            cur.execute("""
                SELECT t.truck_id, t.plate_number,
                       r.route_id, r.route_name, r.scheduled_date,
                       r.start_time, r.status, r.total_distance_km
                FROM trucks t
                JOIN routes r ON r.truck_id = t.truck_id
                WHERE t.driver_id = %s
                  AND r.scheduled_date = CURRENT_DATE
                  AND r.status IN ('scheduled', 'in_progress')
                ORDER BY
                  CASE r.status WHEN 'in_progress' THEN 0 ELSE 1 END,
                  r.route_id DESC
                LIMIT 1
            """, (g.user_id,))
            route = cur.fetchone()

            if not route:
                return jsonify({"route": None, "stops": []})

            route["scheduled_date"]    = str(route["scheduled_date"])
            route["start_time"]        = str(route["start_time"]) if route["start_time"] else None
            if route["total_distance_km"]:
                route["total_distance_km"] = float(route["total_distance_km"])

            cur.execute("""
                SELECT rs.stop_id, rs.stop_order, rs.status,
                       rs.arrived_at, rs.completed_at,
                       a.street, a.city, a.parish, a.latitude, a.longitude
                FROM route_stops rs
                JOIN addresses a ON a.address_id = rs.address_id
                WHERE rs.route_id = %s
                ORDER BY rs.stop_order
            """, (route["route_id"],))
            stops = cur.fetchall()

        for s in stops:
            s["arrived_at"]   = s["arrived_at"].isoformat()   if s["arrived_at"]   else None
            s["completed_at"] = s["completed_at"].isoformat() if s["completed_at"] else None
            if s["latitude"]:  s["latitude"]  = float(s["latitude"])
            if s["longitude"]: s["longitude"] = float(s["longitude"])

        return jsonify({"route": route, "stops": stops})

    # ──────────────────────────────────────
    # POST /api/driver/stops/<stop_id>/complete
    # ──────────────────────────────────────
    @app.route("/api/driver/stops/<int:stop_id>/complete", methods=["POST"])
    @auth_required
    def complete_stop(stop_id):
        with get_connection() as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            try:
                # make sure the stop belongs to a route on this driver's truck
                cur.execute("""
                    SELECT rs.stop_id, rs.route_id
                    FROM route_stops rs
                    JOIN routes r  ON r.route_id   = rs.route_id
                    JOIN trucks t  ON t.truck_id   = r.truck_id
                    WHERE rs.stop_id = %s AND t.driver_id = %s
                """, (stop_id, g.user_id))
                stop = cur.fetchone()
                if not stop:
                    return jsonify({"error": "Stop not found or not assigned to you"}), 404

                cur.execute("""
                    UPDATE route_stops
                    SET status       = 'completed',
                        arrived_at   = COALESCE(arrived_at, NOW()),
                        completed_at = NOW()
                    WHERE stop_id = %s
                """, (stop_id,))

                cur.execute("""
                    UPDATE pickup_requests
                    SET status = 'completed', updated_at = NOW()
                    FROM route_stops
                    WHERE route_stops.address_id = pickup_requests.address_id
                      AND route_stops.stop_id = %s
                      AND pickup_requests.status = 'assigned'
                """, (stop_id,))

                # last stop — wrap up the route and put the truck back in the pool
                cur.execute("""
                    SELECT COUNT(*) AS remaining
                    FROM route_stops
                    WHERE route_id = %s AND status != 'completed'
                """, (stop["route_id"],))
                remaining = cur.fetchone()["remaining"]

                if remaining == 0:
                    cur.execute("""
                        UPDATE routes
                        SET status = 'completed', end_time = CURRENT_TIME, updated_at = NOW()
                        WHERE route_id = %s
                    """, (stop["route_id"],))
                    cur.execute("""
                        UPDATE trucks
                        SET status = 'available', updated_at = NOW()
                        FROM routes
                        WHERE routes.truck_id = trucks.truck_id
                          AND routes.route_id = %s
                    """, (stop["route_id"],))

                return jsonify({
                    "message":        "Stop marked complete",
                    "route_complete": remaining == 0,
                })
            except Exception as e:
                conn.rollback()
                return jsonify({"error": str(e)}), 500
            finally:
                cur.close()


    # ──────────────────────────────────────
    # GET  /api/admin/waste-categories
    # POST /api/admin/waste-categories
    # PUT  /api/admin/waste-categories/<id>
    # DELETE /api/admin/waste-categories/<id>
    # ──────────────────────────────────────
    @app.route("/api/admin/waste-categories", methods=["GET"])
    @auth_required
    def get_waste_categories():
        with get_cursor() as cur:
            cur.execute("""
                SELECT category_id, name, description, is_active, created_at, updated_at
                FROM waste_categories
                ORDER BY name
            """)
            rows = cur.fetchall()
        for r in rows:
            r["is_active"]  = bool(r["is_active"])
            r["created_at"] = r["created_at"].isoformat() if r["created_at"] else None
            r["updated_at"] = r["updated_at"].isoformat() if r["updated_at"] else None
        return jsonify({"categories": rows})

    @app.route("/api/admin/waste-categories", methods=["POST"])
    @admin_required
    def create_waste_category():
        data = request.get_json(force=True)
        name = data.get("name", "").strip()
        if not name:
            return jsonify({"error": "name is required"}), 400
        with get_cursor() as cur:
            cur.execute(
                "INSERT INTO waste_categories (name, description) VALUES (%s, %s) RETURNING category_id",
                (name, data.get("description", ""))
            )
            category_id = cur.fetchone()["category_id"]
        return jsonify({"category_id": category_id, "message": "Category created"}), 201

    @app.route("/api/admin/waste-categories/<int:category_id>", methods=["PUT"])
    @admin_required
    def update_waste_category(category_id):
        data   = request.get_json(force=True)
        fields, values = [], []
        if "name"        in data: fields.append("name = %s");        values.append(data["name"].strip())
        if "description" in data: fields.append("description = %s"); values.append(data["description"])
        if "is_active"   in data: fields.append("is_active = %s");   values.append(bool(data["is_active"]))
        if not fields:
            return jsonify({"error": "Nothing to update"}), 400
        values.append(category_id)
        with get_cursor() as cur:
            cur.execute(
                f"UPDATE waste_categories SET {', '.join(fields)} WHERE category_id = %s",
                values
            )
        return jsonify({"message": "Category updated"})

    @app.route("/api/admin/waste-categories/<int:category_id>", methods=["DELETE"])
    @admin_required
    def deactivate_waste_category(category_id):
        with get_cursor() as cur:
            cur.execute(
                "UPDATE waste_categories SET is_active = FALSE WHERE category_id = %s",
                (category_id,)
            )
        return jsonify({"message": "Category deactivated"})

    # ──────────────────────────────────────
    # GET /api/reports/collection-frequency
    # GET /api/reports/clearance-time
    # ──────────────────────────────────────
    @app.route("/api/reports/collection-frequency", methods=["GET"])
    @admin_required
    def report_collection_frequency():
        start = request.args.get("start_date", str(date.today().replace(day=1)))
        end   = request.args.get("end_date",   str(date.today()))
        with get_cursor() as cur:
            cur.execute("""
                SELECT
                    COALESCE(a.city, 'Unassigned')                                              AS community,
                    COUNT(DISTINCT r.route_id)                                                  AS total_routes,
                    COUNT(DISTINCT CASE WHEN r.status = 'completed' THEN r.route_id END)        AS completed_routes,
                    COUNT(DISTINCT CASE WHEN r.status = 'cancelled' THEN r.route_id END)        AS cancelled_routes,
                    COUNT(rs.stop_id)                                                           AS total_stops,
                    SUM(CASE WHEN rs.status = 'completed' THEN 1 ELSE 0 END)                   AS stops_completed
                FROM routes r
                LEFT JOIN route_stops rs ON rs.route_id  = r.route_id
                LEFT JOIN addresses   a  ON a.address_id = rs.address_id
                WHERE r.scheduled_date BETWEEN %s AND %s
                GROUP BY a.city
                ORDER BY total_routes DESC
            """, (start, end))
            rows = cur.fetchall()
        return jsonify({"start_date": start, "end_date": end, "data": rows})

    @app.route("/api/reports/clearance-time", methods=["GET"])
    @admin_required
    def report_clearance_time():
        start = request.args.get("start_date", str(date.today().replace(day=1)))
        end   = request.args.get("end_date",   str(date.today()))
        with get_cursor() as cur:
            cur.execute("""
                SELECT
                    request_type,
                    COUNT(*)                                                                               AS total_requests,
                    ROUND(AVG(EXTRACT(EPOCH FROM (updated_at - created_at)) / 3600.0), 1)              AS avg_clearance_hours,
                    ROUND(MIN(EXTRACT(EPOCH FROM (updated_at - created_at)) / 3600.0), 1)              AS min_clearance_hours,
                    ROUND(MAX(EXTRACT(EPOCH FROM (updated_at - created_at)) / 3600.0), 1)              AS max_clearance_hours
                FROM pickup_requests
                WHERE status = 'completed'
                  AND created_at BETWEEN %s AND %s
                GROUP BY request_type
            """, (start, end))
            rows = cur.fetchall()
        for r in rows:
            for k in ("avg_clearance_hours", "min_clearance_hours", "max_clearance_hours"):
                if r[k] is not None:
                    r[k] = float(r[k])
        return jsonify({"start_date": start, "end_date": end, "data": rows})

    # ──────────────────────────────────────
    # GET /api/trucks/<truck_id>/location
    # ──────────────────────────────────────
    @app.route("/api/trucks/<int:truck_id>/location", methods=["GET"])
    @auth_required
    def truck_location(truck_id):
        with get_cursor() as cur:
            cur.execute("""
                SELECT truck_id, plate_number, status,
                       latitude, longitude, last_gps_update
                FROM trucks WHERE truck_id = %s
            """, (truck_id,))
            truck = cur.fetchone()
        if not truck:
            return jsonify({"error": "Truck not found"}), 404
        if truck["latitude"]:        truck["latitude"]        = float(truck["latitude"])
        if truck["longitude"]:       truck["longitude"]       = float(truck["longitude"])
        if truck["last_gps_update"]: truck["last_gps_update"] = truck["last_gps_update"].isoformat()
        return jsonify(truck)

    # ──────────────────────────────────────
    # GET /api/user/profile
    # PUT /api/user/profile
    # ──────────────────────────────────────
    @app.route("/api/user/profile", methods=["GET"])
    @auth_required
    def get_profile():
        with get_cursor() as cur:
            cur.execute("""
                SELECT user_id, full_name, email, phone, role, created_at
                FROM users WHERE user_id = %s
            """, (g.user_id,))
            user = cur.fetchone()
        if not user:
            return jsonify({"error": "User not found"}), 404
        user["created_at"] = user["created_at"].isoformat() if user["created_at"] else None
        return jsonify(user)

    @app.route("/api/user/profile", methods=["PUT"])
    @auth_required
    def update_profile():
        data = request.get_json(force=True)
        fields, values = [], []
        if "full_name" in data and data["full_name"].strip():
            fields.append("full_name = %s"); values.append(data["full_name"].strip())
        if "phone" in data:
            fields.append("phone = %s"); values.append(data["phone"] or None)
        if not fields:
            return jsonify({"error": "Nothing to update"}), 400
        values.append(g.user_id)
        with get_cursor() as cur:
            cur.execute(
                f"UPDATE users SET {', '.join(fields)}, updated_at = NOW() WHERE user_id = %s",
                values
            )
        return jsonify({"message": "Profile updated"})

    # ──────────────────────────────────────
    # GET  /api/admin/trucks
    # ──────────────────────────────────────
    @app.route("/api/admin/trucks", methods=["GET"])
    @admin_required
    def list_trucks():
        with get_cursor() as cur:
            cur.execute("""
                SELECT t.truck_id, t.plate_number, t.model, t.capacity_kg,
                       t.status, t.latitude, t.longitude, t.last_gps_update,
                       u.full_name AS driver_name, u.user_id AS driver_id
                FROM trucks t
                LEFT JOIN users u ON u.user_id = t.driver_id
                ORDER BY t.truck_id
            """)
            rows = cur.fetchall()
        for t in rows:
            if t["capacity_kg"]:     t["capacity_kg"]     = float(t["capacity_kg"])
            if t["latitude"]:        t["latitude"]        = float(t["latitude"])
            if t["longitude"]:       t["longitude"]       = float(t["longitude"])
            if t["last_gps_update"]: t["last_gps_update"] = t["last_gps_update"].isoformat()
        return jsonify({"trucks": rows})

    # ──────────────────────────────────────
    # GET /api/admin/routes/<route_id>/stops
    # ──────────────────────────────────────
    @app.route("/api/admin/routes/<int:route_id>/stops", methods=["GET"])
    @admin_required
    def get_route_stops(route_id):
        with get_cursor() as cur:
            cur.execute("""
                SELECT r.route_id, r.route_name, r.scheduled_date, r.status,
                       t.plate_number
                FROM routes r
                LEFT JOIN trucks t ON t.truck_id = r.truck_id
                WHERE r.route_id = %s
            """, (route_id,))
            route = cur.fetchone()
            if not route:
                return jsonify({"error": "Route not found"}), 404
            route["scheduled_date"] = str(route["scheduled_date"])

            cur.execute("""
                SELECT rs.stop_id, rs.stop_order, rs.status,
                       rs.arrived_at, rs.completed_at,
                       a.street, a.city, a.parish,
                       a.latitude, a.longitude
                FROM route_stops rs
                JOIN addresses a ON a.address_id = rs.address_id
                WHERE rs.route_id = %s
                ORDER BY rs.stop_order
            """, (route_id,))
            stops = cur.fetchall()
        for s in stops:
            s["arrived_at"]   = s["arrived_at"].isoformat()   if s["arrived_at"]   else None
            s["completed_at"] = s["completed_at"].isoformat() if s["completed_at"] else None
            if s["latitude"]:  s["latitude"]  = float(s["latitude"])
            if s["longitude"]: s["longitude"] = float(s["longitude"])
        return jsonify({"route": route, "stops": stops})

    # ──────────────────────────────────────
    # PATCH /api/user/addresses/<id>/primary
    # DELETE /api/user/addresses/<id>
    # ──────────────────────────────────────
    @app.route("/api/user/addresses/<int:address_id>/primary", methods=["PATCH"])
    @auth_required
    def set_primary_address(address_id):
        with get_connection() as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            try:
                cur.execute("SELECT address_id FROM addresses WHERE address_id = %s AND user_id = %s",
                            (address_id, g.user_id))
                if not cur.fetchone():
                    return jsonify({"error": "Address not found"}), 404
                cur.execute("UPDATE addresses SET is_primary = FALSE WHERE user_id = %s", (g.user_id,))
                cur.execute("UPDATE addresses SET is_primary = TRUE WHERE address_id = %s", (address_id,))
                return jsonify({"message": "Primary address updated"})
            finally:
                cur.close()

    @app.route("/api/user/addresses/<int:address_id>", methods=["DELETE"])
    @auth_required
    def delete_address(address_id):
        with get_cursor() as cur:
            cur.execute("""
                DELETE FROM addresses WHERE address_id = %s AND user_id = %s
            """, (address_id, g.user_id))
        return jsonify({"message": "Address deleted"})

    # ──────────────────────────────────────
    # PATCH /api/notifications/read
    # ──────────────────────────────────────
    @app.route("/api/notifications/read", methods=["PATCH"])
    @auth_required
    def mark_notifications_read():
        data = request.get_json(silent=True) or {}
        notification_ids = data.get("ids")  # optional list of IDs; omit to mark all

        with get_cursor() as cur:
            if notification_ids:
                fmt = ",".join(["%s"] * len(notification_ids))
                cur.execute(
                    f"UPDATE notifications SET is_read = TRUE WHERE user_id = %s AND notification_id IN ({fmt})",
                    [g.user_id] + list(notification_ids)
                )
            else:
                cur.execute(
                    "UPDATE notifications SET is_read = TRUE WHERE user_id = %s",
                    (g.user_id,)
                )
        return jsonify({"message": "Notifications marked as read"})

    # ──────────────────────────────────────
    # GET /api/driver/history
    # ──────────────────────────────────────
    @app.route("/api/driver/history", methods=["GET"])
    @auth_required
    def driver_history():
        with get_cursor() as cur:
            cur.execute("""
                SELECT r.route_id, r.route_name, r.scheduled_date,
                       r.start_time, r.end_time, r.status,
                       r.total_distance_km,
                       COUNT(rs.stop_id)                                          AS total_stops,
                       SUM(CASE WHEN rs.status = 'completed' THEN 1 ELSE 0 END)  AS completed_stops
                FROM routes r
                JOIN trucks t  ON t.truck_id  = r.truck_id
                LEFT JOIN route_stops rs ON rs.route_id = r.route_id
                WHERE t.driver_id = %s
                  AND r.status = 'completed'
                GROUP BY r.route_id
                ORDER BY r.scheduled_date DESC
                LIMIT 30
            """, (g.user_id,))
            rows = cur.fetchall()
        for r in rows:
            r["scheduled_date"] = str(r["scheduled_date"])
            r["start_time"]     = str(r["start_time"]) if r["start_time"] else None
            r["end_time"]       = str(r["end_time"])   if r["end_time"]   else None
            if r["total_distance_km"]: r["total_distance_km"] = float(r["total_distance_km"])
        return jsonify({"history": rows})

    # ──────────────────────────────────────
    # GET    /api/bin-scans          — user's recent scans
    # DELETE /api/bin-scans/<id>     — delete scan + storage image
    # PUT    /api/bin-scans/<id>/image — replace image, re-run AI
    # ──────────────────────────────────────
    @app.route("/api/bin-scans", methods=["GET"])
    @auth_required
    def list_bin_scans():
        limit = min(int(request.args.get("limit", 20)), 50)
        with get_cursor() as cur:
            cur.execute("""
                SELECT bs.scan_id, bs.address_id, bs.is_full, bs.fill_level,
                       bs.predicted_class, bs.image_url, bs.scanned_at,
                       a.street, a.city
                FROM bin_scans bs
                JOIN addresses a ON a.address_id = bs.address_id
                WHERE a.user_id = %s
                ORDER BY bs.scanned_at DESC
                LIMIT %s
            """, (g.user_id, limit))
            rows = cur.fetchall()
        for r in rows:
            r["scanned_at"] = r["scanned_at"].isoformat() if r["scanned_at"] else None
            r["is_full"]    = bool(r["is_full"])
        return jsonify({"scans": rows})

    @app.route("/api/bin-scans/<int:scan_id>", methods=["DELETE"])
    @auth_required
    def delete_bin_scan(scan_id):
        with get_connection() as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            try:
                # Verify ownership
                cur.execute("""
                    SELECT bs.scan_id, bs.address_id
                    FROM bin_scans bs
                    JOIN addresses a ON a.address_id = bs.address_id
                    WHERE bs.scan_id = %s AND a.user_id = %s
                """, (scan_id, g.user_id))
                scan = cur.fetchone()
                if not scan:
                    return jsonify({"error": "Scan not found"}), 404

                delete_bin_image(scan["address_id"], scan_id)

                cur.execute("DELETE FROM bin_scans WHERE scan_id = %s", (scan_id,))
                return jsonify({"message": "Scan deleted"})
            finally:
                cur.close()

    @app.route("/api/bin-scans/<int:scan_id>/image", methods=["PUT"])
    @auth_required
    def replace_bin_image(scan_id):
        predictor = BinPredictor.get_instance()
        if not predictor.is_loaded():
            return jsonify({"error": "AI model not available"}), 503

        image_file = request.files.get("image")
        if not image_file:
            return jsonify({"error": "image file is required"}), 400

        image_bytes = image_file.read()
        if len(image_bytes) > Config.MAX_IMAGE_BYTES:
            return jsonify({"error": "Image exceeds 10 MB limit"}), 413

        try:
            PilImage.open(BytesIO(image_bytes)).verify()
        except Exception:
            return jsonify({"error": "Could not decode image"}), 422

        with get_connection() as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            try:
                cur.execute("""
                    SELECT bs.scan_id, bs.address_id, a.city
                    FROM bin_scans bs
                    JOIN addresses a ON a.address_id = bs.address_id
                    WHERE bs.scan_id = %s AND a.user_id = %s
                """, (scan_id, g.user_id))
                scan = cur.fetchone()
                if not scan:
                    return jsonify({"error": "Scan not found"}), 404

                result = predictor.predict(image_bytes)

                image_url = upload_bin_image(image_bytes, scan["address_id"], scan_id)

                cur.execute("""
                    UPDATE bin_scans
                    SET is_full = %s, fill_level = %s, predicted_class = %s,
                        image_url = %s, scanned_at = NOW()
                    WHERE scan_id = %s
                """, (result["is_full"], result["fill_level"],
                      result["predicted_class"], image_url, scan_id))

                return jsonify({
                    "scan_id":         scan_id,
                    "is_full":         result["is_full"],
                    "fill_level":      result["fill_level"],
                    "predicted_class": result["predicted_class"],
                    "confidence":      round(result["confidence"], 4),
                    "image_url":       image_url,
                })
            finally:
                cur.close()

    # ──────────────────────────────────────
    # Admin: pickup request approval queue
    # ──────────────────────────────────────
    @app.route("/api/admin/pickup-requests", methods=["GET"])
    @admin_required
    def list_pickup_requests():
        status_filter = request.args.get("status")
        type_filter   = request.args.get("request_type")
        community     = request.args.get("community")
        sort_by       = request.args.get("sort_by", "created_at")
        if sort_by not in {"created_at", "updated_at", "request_type", "city"}:
            sort_by = "created_at"

        query = """
            SELECT pr.request_id, pr.user_id, pr.request_type, pr.status,
                   pr.preferred_date, pr.notes, pr.created_at, pr.updated_at,
                   u.full_name AS user_name, u.email AS user_email,
                   a.address_id, a.street, a.city, a.parish,
                   COALESCE(wc.priority_level, 1) AS priority_level,
                   COALESCE(wc.requires_approval, FALSE) AS requires_approval,
                   pr.image_url,
                   bs.scan_id,
                   bs.fill_level,
                   bs.predicted_class,
                   bs.image_url  AS scan_image_url,
                   bs.scanned_at,
                   bs.is_full
            FROM pickup_requests pr
            JOIN users u ON u.user_id = pr.user_id
            JOIN addresses a ON a.address_id = pr.address_id
            LEFT JOIN waste_categories wc ON wc.name = pr.request_type
            LEFT JOIN LATERAL (
                SELECT scan_id, fill_level, predicted_class,
                       image_url, scanned_at, is_full
                FROM bin_scans
                WHERE address_id = a.address_id
                ORDER BY scanned_at DESC
                LIMIT 1
            ) bs ON TRUE
            WHERE 1=1
        """
        params: list = []
        if status_filter:
            query += " AND pr.status = %s"; params.append(status_filter)
        if type_filter:
            query += " AND pr.request_type = %s"; params.append(type_filter)
        if community:
            query += " AND a.city ILIKE %s"; params.append(f"%{community}%")
        query += f" ORDER BY pr.{sort_by} DESC LIMIT 300"

        with get_cursor() as cur:
            cur.execute(query, params)
            rows = cur.fetchall()
        for r in rows:
            r["created_at"]     = r["created_at"].isoformat()     if r["created_at"]     else None
            r["updated_at"]     = r["updated_at"].isoformat()     if r["updated_at"]     else None
            r["preferred_date"] = str(r["preferred_date"])        if r["preferred_date"] else None
            r["scanned_at"]     = r["scanned_at"].isoformat()     if r["scanned_at"]     else None
            r["is_full"]        = bool(r["is_full"])               if r["is_full"] is not None else None
        return jsonify({"requests": rows})

    @app.route("/api/admin/pickup-requests/<int:request_id>/approve", methods=["PATCH"])
    @admin_required
    def approve_pickup_request(request_id):
        city = None
        with get_connection() as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            try:
                cur.execute("""
                    UPDATE pickup_requests SET status = 'approved', updated_at = NOW()
                    WHERE request_id = %s AND status = 'pending'
                    RETURNING request_id, user_id, address_id
                """, (request_id,))
                row = cur.fetchone()
                if not row:
                    return jsonify({"error": "Request not found or not pending"}), 404

                cur.execute("SELECT city FROM addresses WHERE address_id = %s", (row["address_id"],))
                addr = cur.fetchone()
                city = addr["city"] if addr else None

                cur.execute("""
                    INSERT INTO notifications (user_id, request_id, type, title, message)
                    VALUES (%s, %s, 'confirmation', 'Pickup Request Approved',
                            'Your pickup request has been approved and will be scheduled.')
                """, (row["user_id"], request_id))
                # commit first — scheduler opens its own connection and needs to see this approval
                conn.commit()
            except Exception as e:
                conn.rollback()
                return jsonify({"error": str(e)}), 500
            finally:
                cur.close()

        schedule_result = None
        if city:
            try:
                schedule_result = check_and_schedule_community(city)
            except Exception:
                pass

        return jsonify({
            "message": f"Request #{request_id} approved",
            "city": city,
            "scheduling_triggered": schedule_result is not None,
            "schedule": schedule_result,
        })

    @app.route("/api/admin/pickup-requests/<int:request_id>/reject", methods=["PATCH"])
    @admin_required
    def reject_pickup_request(request_id):
        data   = request.get_json(force=True)
        reason = data.get("reason", "Request declined by admin.")
        with get_connection() as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            try:
                cur.execute("""
                    UPDATE pickup_requests SET status = 'cancelled', updated_at = NOW()
                    WHERE request_id = %s AND status IN ('pending', 'approved')
                    RETURNING request_id, user_id
                """, (request_id,))
                row = cur.fetchone()
                if not row:
                    return jsonify({"error": "Request not found or already processed"}), 404
                cur.execute("""
                    INSERT INTO notifications (user_id, request_id, type, title, message)
                    VALUES (%s, %s, 'general', 'Pickup Request Declined', %s)
                """, (row["user_id"], request_id, reason))
                return jsonify({"message": f"Request #{request_id} rejected"})
            finally:
                cur.close()

    @app.route("/api/admin/bulk-approve", methods=["POST"])
    @admin_required
    def bulk_approve_requests():
        data         = request.get_json(force=True)
        request_ids  = data.get("request_ids")
        community    = data.get("community")
        request_type = data.get("request_type")

        with get_connection() as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            try:
                if request_ids:
                    fmt = ",".join(["%s"] * len(request_ids))
                    cur.execute(f"""
                        UPDATE pickup_requests SET status = 'approved', updated_at = NOW()
                        WHERE request_id IN ({fmt}) AND status = 'pending'
                        RETURNING request_id
                    """, request_ids)
                elif community:
                    extra  = " AND pr.request_type = %s" if request_type else ""
                    params = [community] + ([request_type] if request_type else [])
                    cur.execute(f"""
                        UPDATE pickup_requests pr SET status = 'approved', updated_at = NOW()
                        FROM addresses a
                        WHERE pr.address_id = a.address_id
                          AND a.city = %s AND pr.status = 'pending' {extra}
                        RETURNING pr.request_id
                    """, params)
                else:
                    return jsonify({"error": "Provide request_ids or community"}), 400
                approved = [r["request_id"] for r in cur.fetchall()]
                conn.commit()
            except Exception as e:
                conn.rollback()
                return jsonify({"error": str(e)}), 500
            finally:
                cur.close()

        schedule_result = None
        if community:
            try:
                schedule_result = check_and_schedule_community(community)
            except Exception:
                pass

        return jsonify({
            "approved_count": len(approved),
            "request_ids": approved,
            "scheduling_triggered": schedule_result is not None,
            "schedule": schedule_result,
        })

    # ──────────────────────────────────────
    # Driver incident (updated — saves to incidents table)
    # ──────────────────────────────────────
    @app.route("/api/driver/incident", methods=["POST"])
    @auth_required
    def report_incident():
        data          = request.get_json(force=True)
        incident_type = data.get("type") or data.get("incident_type", "general")
        notes         = data.get("notes") or data.get("description", "")
        route_id      = data.get("route_id")
        latitude      = data.get("latitude")
        longitude     = data.get("longitude")

        with get_connection() as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            try:
                cur.execute("""
                    INSERT INTO incidents
                        (user_id, route_id, incident_type, description, latitude, longitude)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING incident_id
                """, (g.user_id, route_id, incident_type, notes, latitude, longitude))
                incident_id = cur.fetchone()["incident_id"]

                title   = f"Driver Incident — {incident_type}"
                message = f"Driver #{g.user_id} reported: {incident_type}."
                if notes:     message += f" Notes: {notes}"
                if route_id:  message += f" Route #{route_id}."

                cur.execute(
                    "SELECT user_id FROM users WHERE role = 'admin' AND is_active = TRUE"
                )
                for admin in cur.fetchall():
                    cur.execute("""
                        INSERT INTO notifications (user_id, type, title, message)
                        VALUES (%s, 'general', %s, %s)
                    """, (admin["user_id"], title, message))

                return jsonify({"message": "Incident reported", "incident_id": incident_id})
            except Exception as e:
                conn.rollback()
                return jsonify({"error": str(e)}), 500
            finally:
                cur.close()

    @app.route("/api/admin/incidents", methods=["GET"])
    @admin_required
    def list_incidents():
        start         = request.args.get("start_date", str(date.today().replace(day=1)))
        end           = request.args.get("end_date",   str(date.today()))
        status_filter = request.args.get("status")
        itype         = request.args.get("incident_type")

        query = """
            SELECT i.incident_id, i.incident_type, i.description, i.status,
                   i.reported_at, i.resolved_at, i.latitude, i.longitude,
                   u.full_name AS driver_name,
                   r.route_name
            FROM incidents i
            JOIN users u ON u.user_id = i.user_id
            LEFT JOIN routes r ON r.route_id = i.route_id
            WHERE DATE(i.reported_at) BETWEEN %s AND %s
        """
        params: list = [start, end]
        if status_filter:
            query += " AND i.status = %s"; params.append(status_filter)
        if itype:
            query += " AND i.incident_type = %s"; params.append(itype)
        query += " ORDER BY i.reported_at DESC LIMIT 200"

        with get_cursor() as cur:
            cur.execute(query, params)
            rows = cur.fetchall()
        for r in rows:
            r["reported_at"] = r["reported_at"].isoformat() if r["reported_at"] else None
            r["resolved_at"] = r["resolved_at"].isoformat() if r["resolved_at"] else None
            if r["latitude"]:  r["latitude"]  = float(r["latitude"])
            if r["longitude"]: r["longitude"] = float(r["longitude"])
        return jsonify({"incidents": rows})

    @app.route("/api/admin/incidents/<int:incident_id>/resolve", methods=["PATCH"])
    @admin_required
    def resolve_incident(incident_id):
        with get_cursor() as cur:
            cur.execute("""
                UPDATE incidents
                SET status = 'resolved', resolved_at = NOW(), resolved_by = %s
                WHERE incident_id = %s
                RETURNING incident_id
            """, (g.user_id, incident_id))
            if not cur.fetchone():
                return jsonify({"error": "Incident not found"}), 404
        return jsonify({"message": f"Incident #{incident_id} resolved"})

    # ──────────────────────────────────────
    # Vehicle management
    # ──────────────────────────────────────
    @app.route("/api/admin/trucks", methods=["POST"])
    @admin_required
    def add_truck():
        data  = request.get_json(force=True)
        plate = data.get("plate_number", "").strip().upper()
        if not plate:
            return jsonify({"error": "plate_number is required"}), 400
        with get_connection() as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            try:
                cur.execute("""
                    INSERT INTO trucks (plate_number, model, capacity_kg, status)
                    VALUES (%s, %s, %s, 'available')
                    RETURNING truck_id
                """, (plate, data.get("model"), data.get("capacity_kg")))
                truck_id = cur.fetchone()["truck_id"]
                return jsonify({"truck_id": truck_id, "message": f"Truck {plate} added"}), 201
            except Exception as e:
                conn.rollback()
                return jsonify({"error": str(e)}), 500
            finally:
                cur.close()

    @app.route("/api/admin/trucks/<int:truck_id>", methods=["PUT"])
    @admin_required
    def update_truck(truck_id):
        data = request.get_json(force=True)
        fields, values = [], []
        if "plate_number" in data and data["plate_number"].strip():
            fields.append("plate_number = %s"); values.append(data["plate_number"].strip().upper())
        if "model"       in data: fields.append("model = %s");       values.append(data["model"])
        if "capacity_kg" in data: fields.append("capacity_kg = %s"); values.append(data["capacity_kg"])
        if "status"      in data: fields.append("status = %s");      values.append(data["status"])
        if not fields:
            return jsonify({"error": "Nothing to update"}), 400
        values.append(truck_id)
        with get_cursor() as cur:
            cur.execute(
                f"UPDATE trucks SET {', '.join(fields)}, updated_at = NOW() WHERE truck_id = %s",
                values
            )
        return jsonify({"message": "Truck updated"})

    @app.route("/api/admin/trucks/<int:truck_id>", methods=["DELETE"])
    @admin_required
    def delete_truck(truck_id):
        """
        Remove a truck. Hard-deletes if no route references exist;
        otherwise soft-deletes by setting status = 'inactive'.
        """
        with get_connection() as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            try:
                cur.execute("SELECT COUNT(*) AS cnt FROM routes WHERE truck_id = %s", (truck_id,))
                has_routes = cur.fetchone()["cnt"] > 0
                if has_routes:
                    cur.execute("UPDATE trucks SET status='inactive', updated_at=NOW() WHERE truck_id=%s", (truck_id,))
                    return jsonify({"message": "Truck marked inactive (has route history)"})
                else:
                    cur.execute("DELETE FROM trucks WHERE truck_id=%s", (truck_id,))
                    return jsonify({"message": "Truck removed"})
            except Exception as e:
                conn.rollback()
                return jsonify({"error": str(e)}), 500
            finally:
                cur.close()

    @app.route("/api/admin/trucks/<int:truck_id>/assign-driver", methods=["PATCH"])
    @admin_required
    def assign_driver_to_truck(truck_id):
        data      = request.get_json(force=True)
        driver_id = data.get("driver_id")
        with get_cursor() as cur:
            cur.execute(
                "UPDATE trucks SET driver_id = %s, updated_at = NOW() WHERE truck_id = %s",
                (driver_id or None, truck_id)
            )
        return jsonify({"message": "Driver assignment updated"})

    # ──────────────────────────────────────
    # Driver management
    # ──────────────────────────────────────
    @app.route("/api/admin/drivers", methods=["GET"])
    @admin_required
    def list_drivers():
        with get_cursor() as cur:
            cur.execute("""
                SELECT u.user_id, u.full_name, u.email, u.phone, u.is_active,
                       t.truck_id, t.plate_number, t.status AS truck_status
                FROM users u
                LEFT JOIN trucks t ON t.driver_id = u.user_id
                WHERE u.role = 'driver'
                ORDER BY u.full_name
            """)
            rows = cur.fetchall()
        for r in rows:
            r["is_active"] = bool(r["is_active"])
        return jsonify({"drivers": rows})

    @app.route("/api/admin/drivers", methods=["POST"])
    @admin_required
    def create_driver():
        data      = request.get_json(force=True)
        email     = data.get("email", "").strip().lower()
        full_name = data.get("full_name", "").strip()
        password  = data.get("password", "")
        phone     = data.get("phone")
        if not email or not full_name or not password:
            return jsonify({"error": "email, full_name, and password are required"}), 400
        if len(password) < 8:
            return jsonify({"error": "Password must be at least 8 characters"}), 400
        pw_hash = generate_password_hash(password, method="pbkdf2:sha256")
        with get_connection() as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            try:
                cur.execute("SELECT user_id FROM users WHERE email = %s", (email,))
                if cur.fetchone():
                    return jsonify({"error": "Email already in use"}), 409
                cur.execute("""
                    INSERT INTO users (full_name, email, phone, password_hash, role, is_active)
                    VALUES (%s, %s, %s, %s, 'driver', TRUE)
                    RETURNING user_id
                """, (full_name, email, phone, pw_hash))
                user_id = cur.fetchone()["user_id"]
                return jsonify({"user_id": user_id, "message": f"Driver {full_name} created"}), 201
            except Exception as e:
                conn.rollback()
                return jsonify({"error": str(e)}), 500
            finally:
                cur.close()

    @app.route("/api/admin/drivers/<int:driver_id>", methods=["PUT"])
    @admin_required
    def update_driver(driver_id):
        data = request.get_json(force=True)
        fields, values = [], []
        if "full_name" in data and data["full_name"].strip():
            fields.append("full_name = %s"); values.append(data["full_name"].strip())
        if "phone"     in data: fields.append("phone = %s");     values.append(data["phone"] or None)
        if "is_active" in data: fields.append("is_active = %s"); values.append(bool(data["is_active"]))
        if not fields:
            return jsonify({"error": "Nothing to update"}), 400
        values.append(driver_id)
        with get_cursor() as cur:
            cur.execute(
                f"UPDATE users SET {', '.join(fields)}, updated_at = NOW() "
                "WHERE user_id = %s AND role = 'driver'",
                values
            )
        return jsonify({"message": "Driver updated"})

    # ──────────────────────────────────────
    # Driver: update own truck GPS
    # ──────────────────────────────────────
    @app.route("/api/admin/drivers/<int:driver_id>", methods=["DELETE"])
    @admin_required
    def delete_driver(driver_id):
        """
        Remove a driver account. Hard-deletes if they have no route history;
        otherwise soft-deletes by deactivating the account.
        """
        with get_connection() as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            try:
                cur.execute("""
                    SELECT COUNT(*) AS cnt FROM routes r
                    JOIN trucks t ON t.truck_id = r.truck_id
                    WHERE t.driver_id = %s
                """, (driver_id,))
                has_routes = cur.fetchone()["cnt"] > 0
                if has_routes:
                    cur.execute("UPDATE users SET is_active=FALSE, updated_at=NOW() WHERE user_id=%s AND role='driver'", (driver_id,))
                    # Unassign from truck
                    cur.execute("UPDATE trucks SET driver_id=NULL, updated_at=NOW() WHERE driver_id=%s", (driver_id,))
                    return jsonify({"message": "Driver deactivated (has route history)"})
                else:
                    cur.execute("UPDATE trucks SET driver_id=NULL, updated_at=NOW() WHERE driver_id=%s", (driver_id,))
                    cur.execute("DELETE FROM users WHERE user_id=%s AND role='driver'", (driver_id,))
                    return jsonify({"message": "Driver removed"})
            except Exception as e:
                conn.rollback()
                return jsonify({"error": str(e)}), 500
            finally:
                cur.close()

    @app.route("/api/driver/truck/location", methods=["PUT"])
    @auth_required
    def update_driver_truck_location():
        data = request.get_json(force=True)
        lat  = data.get("latitude")
        lng  = data.get("longitude")
        if lat is None or lng is None:
            return jsonify({"error": "latitude and longitude required"}), 400
        with get_cursor() as cur:
            cur.execute("""
                UPDATE trucks
                SET latitude = %s, longitude = %s,
                    last_gps_update = NOW(), updated_at = NOW()
                WHERE driver_id = %s
                RETURNING truck_id
            """, (lat, lng, g.user_id))
            row = cur.fetchone()
        if not row:
            return jsonify({"error": "No truck assigned to this driver"}), 404
        return jsonify({"truck_id": row["truck_id"], "message": "Location updated"})

    # ──────────────────────────────────────
    # Admin: community detail (for threshold alert drill-down)
    # ──────────────────────────────────────
    @app.route("/api/admin/community/<city>/requests", methods=["GET"])
    @admin_required
    def community_request_detail(city):
        """
        Return all pending/approved pickup requests for a city, each enriched
        with resident info, address details, and the most recent bin scan
        for that address (if any).  Used by the threshold-alert drill-down modal.
        """
        with get_cursor() as cur:
            cur.execute("""
                SELECT
                    pr.request_id,
                    pr.request_type,
                    pr.status,
                    pr.notes,
                    pr.preferred_date,
                    pr.created_at,
                    pr.image_url     AS request_image_url,
                    u.full_name      AS resident_name,
                    u.email          AS resident_email,
                    u.phone          AS resident_phone,
                    a.address_id,
                    a.street,
                    a.city,
                    a.parish,
                    a.latitude,
                    a.longitude,
                    bs.scan_id,
                    bs.fill_level,
                    bs.predicted_class,
                    bs.image_url     AS scan_image_url,
                    bs.scanned_at,
                    bs.is_full
                FROM pickup_requests pr
                JOIN addresses a ON a.address_id = pr.address_id
                JOIN users u     ON u.user_id     = pr.user_id
                LEFT JOIN LATERAL (
                    SELECT scan_id, fill_level, predicted_class,
                           image_url, scanned_at, is_full
                    FROM bin_scans
                    WHERE address_id = a.address_id
                    ORDER BY scanned_at DESC
                    LIMIT 1
                ) bs ON TRUE
                WHERE a.city = %s
                  AND pr.status IN ('pending', 'approved')
                ORDER BY pr.created_at DESC
            """, (city,))
            rows = cur.fetchall()

        for r in rows:
            r["created_at"]   = r["created_at"].isoformat()   if r["created_at"]   else None
            r["scanned_at"]   = r["scanned_at"].isoformat()   if r["scanned_at"]   else None
            r["preferred_date"] = str(r["preferred_date"])     if r["preferred_date"] else None
            if r["latitude"]:  r["latitude"]  = float(r["latitude"])
            if r["longitude"]: r["longitude"] = float(r["longitude"])
            r["is_full"] = bool(r["is_full"]) if r["is_full"] is not None else None

        return jsonify({"city": city, "requests": rows, "total": len(rows)})

    # ──────────────────────────────────────
    # Admin: unread threshold alerts
    # ──────────────────────────────────────
    @app.route("/api/admin/alerts", methods=["GET"])
    @admin_required
    def admin_alerts():
        """Return recent threshold alert notifications for this admin."""
        with get_cursor() as cur:
            cur.execute("""
                SELECT notification_id, title, message, is_read, sent_at
                FROM notifications
                WHERE user_id = %s AND type = 'threshold_alert'
                ORDER BY sent_at DESC
                LIMIT 20
            """, (g.user_id,))
            rows = cur.fetchall()
        for r in rows:
            r["sent_at"] = r["sent_at"].isoformat() if r["sent_at"] else None
            r["is_read"] = bool(r["is_read"])
        return jsonify({"alerts": rows})

    @app.route("/api/admin/alerts/read", methods=["PATCH"])
    @admin_required
    def mark_admin_alerts_read():
        with get_cursor() as cur:
            cur.execute("""
                UPDATE notifications SET is_read = TRUE
                WHERE user_id = %s AND type = 'threshold_alert'
            """, (g.user_id,))
        return jsonify({"message": "Alerts marked read"})

    # ──────────────────────────────────────
    # Admin: fleet live positions
    # ──────────────────────────────────────
    @app.route("/api/admin/fleet/live", methods=["GET"])
    @admin_required
    def fleet_live():
        with get_cursor() as cur:
            cur.execute("""
                SELECT t.truck_id, t.plate_number, t.model, t.status,
                       t.latitude, t.longitude, t.last_gps_update, t.capacity_kg,
                       u.full_name AS driver_name, u.user_id AS driver_id,
                       r.route_name AS current_route, r.route_id AS current_route_id
                FROM trucks t
                LEFT JOIN users u ON u.user_id = t.driver_id
                LEFT JOIN routes r ON r.truck_id = t.truck_id
                                   AND r.scheduled_date = CURRENT_DATE
                                   AND r.status IN ('scheduled', 'in_progress')
                ORDER BY t.truck_id
            """)
            rows = cur.fetchall()
        for t in rows:
            if t["capacity_kg"]:     t["capacity_kg"]     = float(t["capacity_kg"])
            if t["latitude"]:        t["latitude"]        = float(t["latitude"])
            if t["longitude"]:       t["longitude"]       = float(t["longitude"])
            if t["last_gps_update"]: t["last_gps_update"] = t["last_gps_update"].isoformat()
        return jsonify({"trucks": rows})

    # ──────────────────────────────────────
    # Admin: emergency dispatch
    # ──────────────────────────────────────
    @app.route("/api/admin/emergency-dispatch", methods=["POST"])
    @admin_required
    def emergency_dispatch():
        """
        Bypass approval threshold — immediately dispatch the nearest available
        truck to a community. Used for disaster response / exceptional backlogs.
        """
        data   = request.get_json(force=True)
        city   = data.get("city", "").strip()
        reason = data.get("reason", "Emergency dispatch")
        if not city:
            return jsonify({"error": "city is required"}), 400

        from app.scheduler import emergency_dispatch_community
        result = emergency_dispatch_community(city, reason)
        if result is None:
            return jsonify({
                "error": "No available trucks or no pending requests for this community"
            }), 404
        return jsonify(result), 201

    # ──────────────────────────────────────
    # Enhanced reports
    # ──────────────────────────────────────
    @app.route("/api/reports/requests", methods=["GET"])
    @admin_required
    def report_requests():
        start        = request.args.get("start_date", str(date.today().replace(day=1)))
        end          = request.args.get("end_date",   str(date.today()))
        waste_type   = request.args.get("waste_type")
        status_f     = request.args.get("status")
        community    = request.args.get("community")
        sort_by      = request.args.get("sort_by", "created_at")
        if sort_by not in {"created_at", "updated_at", "request_type", "status"}:
            sort_by = "created_at"

        query = """
            SELECT pr.request_id, pr.request_type, pr.status,
                   pr.created_at, pr.updated_at, pr.notes,
                   u.full_name AS resident_name,
                   a.street, a.city AS community
            FROM pickup_requests pr
            JOIN users u ON u.user_id = pr.user_id
            JOIN addresses a ON a.address_id = pr.address_id
            WHERE DATE(pr.created_at) BETWEEN %s AND %s
        """
        params: list = [start, end]
        if waste_type: query += " AND pr.request_type = %s";  params.append(waste_type)
        if status_f:   query += " AND pr.status = %s";        params.append(status_f)
        if community:  query += " AND a.city ILIKE %s";       params.append(f"%{community}%")
        query += f" ORDER BY pr.{sort_by} DESC LIMIT 500"

        with get_cursor() as cur:
            cur.execute(query, params)
            rows = cur.fetchall()
        for r in rows:
            r["created_at"] = r["created_at"].isoformat() if r["created_at"] else None
            r["updated_at"] = r["updated_at"].isoformat() if r["updated_at"] else None
        return jsonify({"start_date": start, "end_date": end, "requests": rows})

    @app.route("/api/reports/backlog-alerts", methods=["GET"])
    @admin_required
    def report_backlog_alerts():
        with get_cursor() as cur:
            cur.execute("""
                SELECT a.city AS community,
                       COUNT(*) AS pending_requests,
                       MIN(pr.created_at) AS oldest_request,
                       MAX(pr.created_at) AS newest_request,
                       CASE WHEN COUNT(*) >= %s THEN 'CRITICAL' ELSE 'ELEVATED' END AS alert_level,
                       STRING_AGG(DISTINCT pr.request_type, ', ' ORDER BY pr.request_type) AS waste_types
                FROM pickup_requests pr
                JOIN addresses a ON a.address_id = pr.address_id
                WHERE pr.status IN ('pending', 'approved')
                GROUP BY a.city
                HAVING COUNT(*) >= %s / 2
                ORDER BY pending_requests DESC
            """, (Config.COMMUNITY_PRIORITY_THRESHOLD, Config.COMMUNITY_PRIORITY_THRESHOLD))
            rows = cur.fetchall()
        for r in rows:
            r["oldest_request"] = r["oldest_request"].isoformat() if r["oldest_request"] else None
            r["newest_request"] = r["newest_request"].isoformat() if r["newest_request"] else None
        return jsonify({"communities": rows, "threshold": Config.COMMUNITY_PRIORITY_THRESHOLD})

    @app.route("/api/reports/driver-alerts", methods=["GET"])
    @admin_required
    def report_driver_alerts():
        start = request.args.get("start_date", str(date.today().replace(day=1)))
        end   = request.args.get("end_date",   str(date.today()))
        with get_cursor() as cur:
            cur.execute("""
                SELECT i.incident_id, i.incident_type, i.description,
                       i.status, i.reported_at, i.resolved_at,
                       i.latitude, i.longitude,
                       u.full_name AS driver_name,
                       r.route_name
                FROM incidents i
                JOIN users u ON u.user_id = i.user_id
                LEFT JOIN routes r ON r.route_id = i.route_id
                WHERE DATE(i.reported_at) BETWEEN %s AND %s
                ORDER BY i.reported_at DESC LIMIT 200
            """, (start, end))
            rows = cur.fetchall()
        for r in rows:
            r["reported_at"] = r["reported_at"].isoformat() if r["reported_at"] else None
            r["resolved_at"] = r["resolved_at"].isoformat() if r["resolved_at"] else None
            if r["latitude"]:  r["latitude"]  = float(r["latitude"])
            if r["longitude"]: r["longitude"] = float(r["longitude"])
        return jsonify({"start_date": start, "end_date": end, "incidents": rows})

    @app.route("/api/reports/waste-type-summary", methods=["GET"])
    @admin_required
    def report_waste_type_summary():
        start = request.args.get("start_date", str(date.today().replace(day=1)))
        end   = request.args.get("end_date",   str(date.today()))
        with get_cursor() as cur:
            cur.execute("""
                SELECT
                    pr.request_type AS waste_type,
                    COUNT(*) AS total_requests,
                    SUM(CASE WHEN pr.status = 'completed'  THEN 1 ELSE 0 END) AS completed,
                    SUM(CASE WHEN pr.status = 'pending'    THEN 1 ELSE 0 END) AS pending,
                    SUM(CASE WHEN pr.status = 'approved'   THEN 1 ELSE 0 END) AS approved,
                    SUM(CASE WHEN pr.status = 'cancelled'  THEN 1 ELSE 0 END) AS cancelled,
                    ROUND(AVG(
                        CASE WHEN pr.status = 'completed'
                        THEN EXTRACT(EPOCH FROM (pr.updated_at - pr.created_at)) / 3600.0
                        END
                    ), 1) AS avg_clearance_hours
                FROM pickup_requests pr
                WHERE DATE(pr.created_at) BETWEEN %s AND %s
                GROUP BY pr.request_type
                ORDER BY total_requests DESC
            """, (start, end))
            rows = cur.fetchall()
        for r in rows:
            if r["avg_clearance_hours"] is not None:
                r["avg_clearance_hours"] = float(r["avg_clearance_hours"])
        return jsonify({"start_date": start, "end_date": end, "data": rows})

    # ──────────────────────────────────────
    # Driver: route + map data (stops + bin alerts)
    # ──────────────────────────────────────
    @app.route("/api/driver/route/map-data", methods=["GET"])
    @auth_required
    def driver_route_map_data():
        with get_cursor() as cur:
            cur.execute("""
                SELECT r.route_id, r.route_name, r.status
                FROM trucks t
                JOIN routes r ON r.truck_id = t.truck_id
                WHERE t.driver_id = %s
                  AND r.scheduled_date = CURRENT_DATE
                  AND r.status IN ('scheduled', 'in_progress')
                ORDER BY r.route_id DESC
                LIMIT 1
            """, (g.user_id,))
            route = cur.fetchone()
            if not route:
                return jsonify({"route": None, "stops": [], "bin_alerts": []})

            cur.execute("""
                SELECT rs.stop_id, rs.stop_order, rs.status,
                       a.street, a.city, a.latitude, a.longitude, a.address_id
                FROM route_stops rs
                JOIN addresses a ON a.address_id = rs.address_id
                WHERE rs.route_id = %s
                ORDER BY rs.stop_order
            """, (route["route_id"],))
            stops = cur.fetchall()

            addr_ids   = [s["address_id"] for s in stops if s["address_id"]]
            bin_alerts = []
            if addr_ids:
                fmt = ",".join(["%s"] * len(addr_ids))
                cur.execute(f"""
                    SELECT bs.scan_id, bs.address_id, bs.is_full,
                           bs.fill_level, bs.predicted_class, bs.scanned_at,
                           a.street, a.latitude, a.longitude
                    FROM bin_scans bs
                    JOIN addresses a ON a.address_id = bs.address_id
                    WHERE bs.address_id IN ({fmt})
                      AND bs.is_full = TRUE
                      AND bs.scanned_at >= CURRENT_DATE - INTERVAL '7 days'
                    ORDER BY bs.scanned_at DESC
                """, addr_ids)
                bin_alerts = cur.fetchall()

        for s in stops:
            if s["latitude"]:  s["latitude"]  = float(s["latitude"])
            if s["longitude"]: s["longitude"] = float(s["longitude"])
        for b in bin_alerts:
            b["scanned_at"] = b["scanned_at"].isoformat() if b["scanned_at"] else None
            if b["latitude"]:  b["latitude"]  = float(b["latitude"])
            if b["longitude"]: b["longitude"] = float(b["longitude"])
        return jsonify({"route": route, "stops": stops, "bin_alerts": bin_alerts})

    # ──────────────────────────────────────
    # Frontend static file serving
    # ──────────────────────────────────────
    @app.route("/")
    def index():
        return send_from_directory(FRONTEND_DIR, "login.html")

    @app.route("/<path:path>")
    def frontend(path):
        return send_from_directory(FRONTEND_DIR, path)

    return app
