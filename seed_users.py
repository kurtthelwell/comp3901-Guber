"""
Seed mock users — admin, driver, and six residents spread across
different Kingston communities.

Run from the project root:
    source .venv/bin/activate
    python seed_users.py

Credentials
───────────
  Admin    → admin@gcms.dev      / Admin123!
  Driver   → driver@gcms.dev     / Driver123!
  Residents (all use Resident123!):
    resident@gcms.dev        — Kingston
    riley.brown@gcms.dev     — New Kingston
    omar.campbell@gcms.dev   — Portmore
    kezia.morgan@gcms.dev    — Spanish Town
    troy.watson@gcms.dev     — Constant Spring
    nadine.francis@gcms.dev  — Half Way Tree
"""

from dotenv import load_dotenv
load_dotenv()

import psycopg2
from werkzeug.security import generate_password_hash
from app.config import Config

STAFF = [
    {"full_name": "Admin User",     "email": "admin@gcms.dev",  "phone": "876-555-0001", "password": "Admin123!",    "role": "admin"},
    {"full_name": "Driver Davis",   "email": "driver@gcms.dev", "phone": "876-555-0002", "password": "Driver123!",   "role": "driver"},
]

RESIDENTS = [
    {
        "full_name": "Resident Riley",  "email": "resident@gcms.dev",
        "phone": "876-555-0010",        "password": "Resident123!",
        "street": "12 Harbour View Terrace", "city": "Kingston",
        "parish": "Kingston",           "lat": 17.9972, "lng": -76.7936,
    },
    {
        "full_name": "Riley Brown",     "email": "riley.brown@gcms.dev",
        "phone": "876-555-0011",        "password": "Resident123!",
        "street": "28 Trafalgar Road",  "city": "New Kingston",
        "parish": "Kingston",           "lat": 17.9940, "lng": -76.7910,
    },
    {
        "full_name": "Omar Campbell",   "email": "omar.campbell@gcms.dev",
        "phone": "876-555-0012",        "password": "Resident123!",
        "street": "22 Portmore Parkway","city": "Portmore",
        "parish": "St. Catherine",      "lat": 17.9590, "lng": -76.8920,
    },
    {
        "full_name": "Kezia Morgan",    "email": "kezia.morgan@gcms.dev",
        "phone": "876-555-0013",        "password": "Resident123!",
        "street": "33 Brunswick Avenue","city": "Spanish Town",
        "parish": "St. Catherine",      "lat": 17.9910, "lng": -76.9600,
    },
    {
        "full_name": "Troy Watson",     "email": "troy.watson@gcms.dev",
        "phone": "876-555-0014",        "password": "Resident123!",
        "street": "109 Constant Spring Road", "city": "Constant Spring",
        "parish": "Kingston",           "lat": 18.0150, "lng": -76.7820,
    },
    {
        "full_name": "Nadine Francis",  "email": "nadine.francis@gcms.dev",
        "phone": "876-555-0015",        "password": "Resident123!",
        "street": "5 Dunrobin Avenue",  "city": "Half Way Tree",
        "parish": "Kingston",           "lat": 18.0080, "lng": -76.7965,
    },
]


def main():
    conn = psycopg2.connect(dsn=Config.DATABASE_URL)
    cur  = conn.cursor()

    # ── Staff ─────────────────────────────────────────────────────────────────
    for u in STAFF:
        hashed = generate_password_hash(u["password"], method="pbkdf2:sha256")
        cur.execute("""
            INSERT INTO users (full_name, email, phone, password_hash, role, is_active)
            VALUES (%s, %s, %s, %s, %s, TRUE)
            ON CONFLICT (email) DO NOTHING
        """, (u["full_name"], u["email"], u["phone"], hashed, u["role"]))

    # ── Residents + primary address ───────────────────────────────────────────
    for r in RESIDENTS:
        hashed = generate_password_hash(r["password"], method="pbkdf2:sha256")
        cur.execute("""
            INSERT INTO users (full_name, email, phone, password_hash, role, is_active)
            VALUES (%s, %s, %s, %s, 'resident', TRUE)
            ON CONFLICT (email) DO NOTHING
        """, (r["full_name"], r["email"], r["phone"], hashed))

        cur.execute("SELECT user_id FROM users WHERE email = %s", (r["email"],))
        row = cur.fetchone()
        if not row:
            continue
        uid = row[0]

        # Map city to zone
        city_zone = {"Kingston": 1, "New Kingston": 2, "Portmore": 3}
        zone_num  = city_zone.get(r["city"])
        zone_id   = None
        if zone_num:
            cur.execute("SELECT zone_id FROM zones WHERE zone_number = %s LIMIT 1", (zone_num,))
            zrow = cur.fetchone()
            zone_id = zrow[0] if zrow else None

        # Only insert if no primary address exists yet
        cur.execute("SELECT address_id FROM addresses WHERE user_id = %s AND is_primary = TRUE LIMIT 1", (uid,))
        if not cur.fetchone():
            cur.execute("""
                INSERT INTO addresses
                    (user_id, zone_id, street, city, parish, latitude, longitude, is_primary)
                VALUES (%s, %s, %s, %s, %s, %s, %s, TRUE)
            """, (uid, zone_id, r["street"], r["city"], r["parish"], r["lat"], r["lng"]))

    conn.commit()
    cur.close()
    conn.close()

    print("\nMock users seeded\n")
    print(f"{'Role':<12} {'Email':<35} {'Password':<15}")
    print("-" * 65)
    for u in STAFF:
        print(f"{u['role']:<12} {u['email']:<35} {u['password']:<15}")
    for r in RESIDENTS:
        print(f"{'resident':<12} {r['email']:<35} {r['password']:<15}")
    print()


if __name__ == "__main__":
    main()
