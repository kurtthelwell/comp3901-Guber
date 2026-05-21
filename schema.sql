-- Guber — Waste Collection Management System
-- PostgreSQL schema for Supabase

-- ============================================================
-- USERS
-- ============================================================
CREATE TABLE IF NOT EXISTS users (
    user_id       SERIAL PRIMARY KEY,
    full_name     VARCHAR(100)  NOT NULL,
    email         VARCHAR(150)  NOT NULL UNIQUE,
    phone         VARCHAR(20),
    password_hash VARCHAR(255)  NOT NULL DEFAULT '',
    role          VARCHAR(20)   NOT NULL DEFAULT 'resident'
                  CHECK (role IN ('resident','admin','driver')),
    fcm_token     VARCHAR(255),
    is_active     BOOLEAN       NOT NULL DEFAULT TRUE,
    created_at    TIMESTAMP     NOT NULL DEFAULT NOW(),
    updated_at    TIMESTAMP     NOT NULL DEFAULT NOW()
);

-- ============================================================
-- ZONES
-- ============================================================
CREATE TABLE IF NOT EXISTS zones (
    zone_id              SERIAL PRIMARY KEY,
    zone_number          SMALLINT      NOT NULL,
    zone_name            VARCHAR(100)  NOT NULL,
    contact_phone        VARCHAR(20),
    boundary_description TEXT,
    centroid_lat         DECIMAL(10,8),
    centroid_lng         DECIMAL(11,8),
    is_active            BOOLEAN       NOT NULL DEFAULT TRUE,
    created_at           TIMESTAMP     NOT NULL DEFAULT NOW(),
    UNIQUE (zone_number)
);

-- ============================================================
-- ADDRESSES
-- ============================================================
CREATE TABLE IF NOT EXISTS addresses (
    address_id  SERIAL PRIMARY KEY,
    user_id     INT           NOT NULL REFERENCES users(user_id)  ON DELETE CASCADE,
    zone_id     INT                    REFERENCES zones(zone_id)  ON DELETE SET NULL,
    street      VARCHAR(200)  NOT NULL,
    city        VARCHAR(100)  NOT NULL,
    parish      VARCHAR(100),
    postal_code VARCHAR(20),
    latitude    DECIMAL(10,8),
    longitude   DECIMAL(11,8),
    is_primary  BOOLEAN       NOT NULL DEFAULT FALSE,
    created_at  TIMESTAMP     NOT NULL DEFAULT NOW()
);

-- ============================================================
-- TRUCKS
-- ============================================================
CREATE TABLE IF NOT EXISTS trucks (
    truck_id        SERIAL PRIMARY KEY,
    plate_number    VARCHAR(20)  NOT NULL UNIQUE,
    model           VARCHAR(100),
    capacity_kg     DECIMAL(8,2),
    driver_id       INT          REFERENCES users(user_id) ON DELETE SET NULL,
    status          VARCHAR(20)  NOT NULL DEFAULT 'available'
                    CHECK (status IN ('available','on_route','maintenance','inactive')),
    latitude        DECIMAL(10,8),
    longitude       DECIMAL(11,8),
    last_gps_update TIMESTAMP,
    created_at      TIMESTAMP    NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMP    NOT NULL DEFAULT NOW()
);

-- ============================================================
-- ZONE_SCHEDULE
-- ============================================================
CREATE TABLE IF NOT EXISTS zone_schedule (
    entry_id    SERIAL PRIMARY KEY,
    zone_id     INT      NOT NULL REFERENCES zones(zone_id) ON DELETE CASCADE,
    day_of_week SMALLINT NOT NULL,
    areas       JSONB    NOT NULL,
    UNIQUE (zone_id, day_of_week)
);

-- ============================================================
-- ROUTES
-- ============================================================
CREATE TABLE IF NOT EXISTS routes (
    route_id          SERIAL PRIMARY KEY,
    zone_id           INT          REFERENCES zones(zone_id)  ON DELETE SET NULL,
    truck_id          INT          REFERENCES trucks(truck_id) ON DELETE SET NULL,
    route_name        VARCHAR(150),
    scheduled_date    DATE         NOT NULL,
    start_time        TIME,
    end_time          TIME,
    status            VARCHAR(20)  NOT NULL DEFAULT 'scheduled'
                      CHECK (status IN ('scheduled','in_progress','completed','cancelled')),
    schedule_type     VARCHAR(20)  NOT NULL DEFAULT 'default'
                      CHECK (schedule_type IN ('default','priority')),
    total_distance_km DECIMAL(8,2),
    created_at        TIMESTAMP    NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMP    NOT NULL DEFAULT NOW()
);

-- ============================================================
-- PICKUP_REQUESTS
-- ============================================================
CREATE TABLE IF NOT EXISTS pickup_requests (
    request_id    SERIAL PRIMARY KEY,
    user_id       INT         NOT NULL REFERENCES users(user_id)    ON DELETE CASCADE,
    address_id    INT         NOT NULL REFERENCES addresses(address_id) ON DELETE CASCADE,
    route_id      INT                  REFERENCES routes(route_id)  ON DELETE SET NULL,
    request_type  VARCHAR(20) NOT NULL DEFAULT 'standard'
                  CHECK (request_type IN ('standard','bulk','hazardous','recycling')),
    status        VARCHAR(20) NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending','approved','assigned','completed','cancelled')),
    preferred_date DATE,
    notes         TEXT,
    created_at    TIMESTAMP   NOT NULL DEFAULT NOW(),
    updated_at    TIMESTAMP   NOT NULL DEFAULT NOW()
);

-- ============================================================
-- NOTIFICATIONS
-- ============================================================
CREATE TABLE IF NOT EXISTS notifications (
    notification_id SERIAL PRIMARY KEY,
    user_id         INT         NOT NULL REFERENCES users(user_id)           ON DELETE CASCADE,
    request_id      INT                  REFERENCES pickup_requests(request_id) ON DELETE SET NULL,
    type            VARCHAR(30) NOT NULL
                    CHECK (type IN ('confirmation','pickup_reminder','truck_dispatched','special_request','general')),
    title           VARCHAR(200) NOT NULL,
    message         TEXT         NOT NULL,
    is_read         BOOLEAN      NOT NULL DEFAULT FALSE,
    sent_at         TIMESTAMP    NOT NULL DEFAULT NOW()
);

-- ============================================================
-- ROUTE_STOPS
-- ============================================================
CREATE TABLE IF NOT EXISTS route_stops (
    stop_id      SERIAL PRIMARY KEY,
    route_id     INT      NOT NULL REFERENCES routes(route_id)    ON DELETE CASCADE,
    address_id   INT      NOT NULL REFERENCES addresses(address_id) ON DELETE CASCADE,
    stop_order   SMALLINT NOT NULL,
    arrived_at   TIMESTAMP,
    completed_at TIMESTAMP,
    status       VARCHAR(20) NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending','skipped','completed')),
    UNIQUE (route_id, stop_order)
);

-- ============================================================
-- BIN_SCANS
-- ============================================================
CREATE TABLE IF NOT EXISTS bin_scans (
    scan_id    SERIAL PRIMARY KEY,
    address_id INT      NOT NULL REFERENCES addresses(address_id) ON DELETE CASCADE,
    is_full    BOOLEAN  NOT NULL DEFAULT FALSE,
    fill_level SMALLINT,
    scanned_at TIMESTAMP NOT NULL DEFAULT NOW()
);

-- ============================================================
-- WASTE_CATEGORIES
-- ============================================================
CREATE TABLE IF NOT EXISTS waste_categories (
    category_id SERIAL PRIMARY KEY,
    name        VARCHAR(100) NOT NULL UNIQUE,
    description TEXT,
    is_active   BOOLEAN      NOT NULL DEFAULT TRUE,
    created_at  TIMESTAMP    NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMP    NOT NULL DEFAULT NOW()
);

INSERT INTO waste_categories (name, description) VALUES
    ('standard',  'Regular household garbage'),
    ('bulk',      'Large items such as furniture or appliances'),
    ('hazardous', 'Hazardous materials requiring special handling'),
    ('recycling', 'Recyclable materials: paper, plastic, glass, metal')
ON CONFLICT (name) DO NOTHING;

-- ============================================================
-- INDEXES
-- ============================================================
CREATE INDEX IF NOT EXISTS idx_addresses_user      ON addresses (user_id);
CREATE INDEX IF NOT EXISTS idx_pickup_user         ON pickup_requests (user_id);
CREATE INDEX IF NOT EXISTS idx_pickup_status       ON pickup_requests (status);
CREATE INDEX IF NOT EXISTS idx_routes_date         ON routes (scheduled_date);
CREATE INDEX IF NOT EXISTS idx_routes_status       ON routes (status);
CREATE INDEX IF NOT EXISTS idx_notif_user          ON notifications (user_id);
CREATE INDEX IF NOT EXISTS idx_trucks_status       ON trucks (status);
CREATE INDEX IF NOT EXISTS idx_route_stops_route   ON route_stops (route_id);
CREATE INDEX IF NOT EXISTS idx_bin_scans_address   ON bin_scans (address_id);
CREATE INDEX IF NOT EXISTS idx_zones_active        ON zones (is_active);

-- ============================================================
-- updated_at trigger (reusable for all tables)
-- ============================================================
CREATE OR REPLACE FUNCTION set_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE TRIGGER trg_users_updated_at
    BEFORE UPDATE ON users
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE OR REPLACE TRIGGER trg_trucks_updated_at
    BEFORE UPDATE ON trucks
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE OR REPLACE TRIGGER trg_routes_updated_at
    BEFORE UPDATE ON routes
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE OR REPLACE TRIGGER trg_pickup_updated_at
    BEFORE UPDATE ON pickup_requests
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE OR REPLACE TRIGGER trg_categories_updated_at
    BEFORE UPDATE ON waste_categories
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- ============================================================
-- Bin scan trigger — auto-create pickup request for full bins
-- ============================================================
CREATE OR REPLACE FUNCTION trg_bin_scan_create_request_fn()
RETURNS TRIGGER AS $$
DECLARE
    v_user_id      INT;
    v_existing_req INT;
BEGIN
    IF NEW.is_full = TRUE THEN
        SELECT user_id INTO v_user_id
        FROM addresses WHERE address_id = NEW.address_id LIMIT 1;

        SELECT request_id INTO v_existing_req
        FROM pickup_requests
        WHERE address_id = NEW.address_id
          AND status IN ('pending', 'approved')
        LIMIT 1;

        IF v_existing_req IS NULL THEN
            INSERT INTO pickup_requests (user_id, address_id, request_type, status, notes)
            VALUES (v_user_id, NEW.address_id, 'standard', 'pending',
                    'Auto-created by bin scan #' || NEW.scan_id ||
                    '. Fill level: ' || NEW.fill_level || '%.');
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE TRIGGER trg_bin_scan_create_request
    AFTER INSERT ON bin_scans
    FOR EACH ROW EXECUTE FUNCTION trg_bin_scan_create_request_fn();

-- ============================================================
-- SEED DATA — Zone 1 (Leighton Calder)
-- ============================================================
INSERT INTO zones (zone_number, zone_name, contact_phone, boundary_description, centroid_lat, centroid_lng)
VALUES (1, 'Leighton Calder', '876 480-7504',
    'Bordered on the west by Ocean Boulevard, Pechon Street and Rose Lane...',
    17.99720000, -76.79360000)
ON CONFLICT (zone_number) DO NOTHING;

INSERT INTO zone_schedule (zone_id, day_of_week, areas)
SELECT zone_id, d.day, d.areas::jsonb FROM zones, (VALUES
    (1, '["MAIN ROADS","PARADE GARDENS: Mark Lane, Johns Lane, Georges Lane"]'),
    (2, '["MAIN ROADS","PARADE GARDENS: Maiden Lane, Gold Street, Foster Lane"]'),
    (3, '["MAIN ROADS","FLEET STREET","HIGHOLBOURNE STREET","LADD LANE"]'),
    (4, '["MAIN ROADS","PARADE GARDENS: Mark Lane, Johns Lane, Georges Lane"]'),
    (5, '["MAIN ROADS","PARADE GARDENS: Maiden Lane, Gold Street, Foster Lane"]'),
    (6, '["MAIN ROADS","FLEET STREET","HIGHOLBOURNE STREET","LADD LANE"]'),
    (7, '["MAIN ROADS"]')
) AS d(day, areas)
WHERE zones.zone_number = 1
ON CONFLICT (zone_id, day_of_week) DO NOTHING;
