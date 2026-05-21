-- Garbage Collection Management System 
-- ============================================================

DROP DATABASE IF EXISTS garbage_collection_db;

CREATE DATABASE IF NOT EXISTS garbage_collection_db
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;

USE garbage_collection_db;

-- ============================================================
-- USERS
-- Stores resident and admin accounts
-- ============================================================
CREATE TABLE users (
    user_id       INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    full_name     VARCHAR(100)        NOT NULL,
    email         VARCHAR(150)        NOT NULL UNIQUE,
    phone         VARCHAR(20),
    password_hash VARCHAR(255)        NOT NULL,
    role          ENUM('resident','admin','driver') NOT NULL DEFAULT 'resident',
    fcm_token     VARCHAR(255),                          -- Firebase Cloud Messaging token
    is_active     BOOLEAN             NOT NULL DEFAULT TRUE,
    created_at    DATETIME            NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at    DATETIME            NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
);

-- ============================================================
-- ZONES
-- Geographic collection zones managed by NSWMA
-- (Must be created before ADDRESSES which references it)
-- ============================================================
CREATE TABLE zones (
    zone_id              INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    zone_number          TINYINT UNSIGNED    NOT NULL,
    zone_name            VARCHAR(100)        NOT NULL,    -- e.g. 'Leighton Calder'
    contact_phone        VARCHAR(20),
    boundary_description TEXT,
    centroid_lat         DECIMAL(10, 8),                 -- used for nearest-truck lookup
    centroid_lng         DECIMAL(11, 8),
    is_active            BOOLEAN             NOT NULL DEFAULT TRUE,
    created_at           DATETIME            NOT NULL DEFAULT CURRENT_TIMESTAMP,

    UNIQUE KEY uq_zone_number (zone_number)
);

-- ============================================================
-- ADDRESSES
-- Resident pickup locations
-- ============================================================
CREATE TABLE addresses (
    address_id    INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    user_id       INT UNSIGNED        NOT NULL,
    zone_id       INT UNSIGNED,                          -- assigned collection zone
    street        VARCHAR(200)        NOT NULL,
    city          VARCHAR(100)        NOT NULL,
    parish        VARCHAR(100),
    postal_code   VARCHAR(20),
    latitude      DECIMAL(10, 8),
    longitude     DECIMAL(11, 8),
    is_primary    BOOLEAN             NOT NULL DEFAULT FALSE,
    created_at    DATETIME            NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT fk_addresses_user
        FOREIGN KEY (user_id) REFERENCES users (user_id)
        ON DELETE CASCADE,

    CONSTRAINT fk_addresses_zone
        FOREIGN KEY (zone_id) REFERENCES zones (zone_id)
        ON DELETE SET NULL
);

-- ============================================================
-- TRUCKS
-- Garbage collection fleet
-- ============================================================
CREATE TABLE trucks (
    truck_id      INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    plate_number  VARCHAR(20)         NOT NULL UNIQUE,
    model         VARCHAR(100),
    capacity_kg   DECIMAL(8, 2),
    driver_id     INT UNSIGNED,                          -- assigned driver (user)
    status        ENUM('available','on_route','maintenance','inactive')
                                      NOT NULL DEFAULT 'available',
    latitude      DECIMAL(10, 8),                        -- last known GPS position
    longitude     DECIMAL(11, 8),
    last_gps_update DATETIME,
    created_at    DATETIME            NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at    DATETIME            NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

    CONSTRAINT fk_trucks_driver
        FOREIGN KEY (driver_id) REFERENCES users (user_id)
        ON DELETE SET NULL
);

-- ============================================================
-- ZONE_SCHEDULE
-- Weekly recurring collection template per zone.
-- day_of_week uses ISO convention: 1=Monday … 7=Sunday.
-- areas is a JSON array of human-readable collection area
-- descriptions for that day (e.g. "MAIN ROADS",
-- "PARADE GARDENS: Mark Lane, Johns Lane").
-- ============================================================
CREATE TABLE zone_schedule (
    entry_id     INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    zone_id      INT UNSIGNED        NOT NULL,
    day_of_week  TINYINT UNSIGNED    NOT NULL,           -- 1=Mon, 2=Tue, … 7=Sun
    areas        JSON                NOT NULL,

    CONSTRAINT fk_zs_zone
        FOREIGN KEY (zone_id) REFERENCES zones (zone_id)
        ON DELETE CASCADE,

    UNIQUE KEY uq_zone_day (zone_id, day_of_week)
);

-- ============================================================
-- ROUTES
-- Scheduled collection routes.
-- schedule_type='default' → generated from zone_schedule.
-- schedule_type='priority' → generated by the priority-queue
--   scheduler when community request count hits the threshold.
-- ============================================================
CREATE TABLE routes (
    route_id          INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    zone_id           INT UNSIGNED,                      -- NULL for legacy / priority routes
    truck_id          INT UNSIGNED,
    route_name        VARCHAR(150),
    scheduled_date    DATE            NOT NULL,
    start_time        TIME,
    end_time          TIME,
    status            ENUM('scheduled','in_progress','completed','cancelled')
                                      NOT NULL DEFAULT 'scheduled',
    schedule_type     ENUM('default','priority') NOT NULL DEFAULT 'default',
    total_distance_km DECIMAL(8, 2),
    created_at        DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

    CONSTRAINT fk_routes_zone
        FOREIGN KEY (zone_id) REFERENCES zones (zone_id)
        ON DELETE SET NULL,

    CONSTRAINT fk_routes_truck
        FOREIGN KEY (truck_id) REFERENCES trucks (truck_id)
        ON DELETE SET NULL
);

-- ============================================================
-- PICKUP_REQUESTS
-- Special or one-off collection requests from residents
-- ============================================================
CREATE TABLE pickup_requests (
    request_id    INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    user_id       INT UNSIGNED        NOT NULL,
    address_id    INT UNSIGNED        NOT NULL,
    route_id      INT UNSIGNED,                          -- assigned after dispatching
    request_type  ENUM('standard','bulk','hazardous','recycling') NOT NULL DEFAULT 'standard',
    status        ENUM('pending','approved','assigned','completed','cancelled')
                                      NOT NULL DEFAULT 'pending',
    preferred_date DATE,
    notes         TEXT,
    created_at    DATETIME            NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at    DATETIME            NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

    CONSTRAINT fk_pickup_user
        FOREIGN KEY (user_id) REFERENCES users (user_id)
        ON DELETE CASCADE,

    CONSTRAINT fk_pickup_address
        FOREIGN KEY (address_id) REFERENCES addresses (address_id)
        ON DELETE CASCADE,

    CONSTRAINT fk_pickup_route
        FOREIGN KEY (route_id) REFERENCES routes (route_id)
        ON DELETE SET NULL
);

-- ============================================================
-- NOTIFICATIONS
-- FCM / in-app notifications sent to residents
-- ============================================================
CREATE TABLE notifications (
    notification_id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    user_id         INT UNSIGNED       NOT NULL,
    request_id      INT UNSIGNED,                        -- optional link to a pickup request
    type            ENUM('confirmation','pickup_reminder','truck_dispatched','special_request','general')
                                       NOT NULL,
    title           VARCHAR(200)       NOT NULL,
    message         TEXT               NOT NULL,
    is_read         BOOLEAN            NOT NULL DEFAULT FALSE,
    sent_at         DATETIME           NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT fk_notif_user
        FOREIGN KEY (user_id) REFERENCES users (user_id)
        ON DELETE CASCADE,

    CONSTRAINT fk_notif_request
        FOREIGN KEY (request_id) REFERENCES pickup_requests (request_id)
        ON DELETE SET NULL
);

-- ============================================================
-- ROUTE_STOPS
-- Individual address stops within a route (ordered)
-- ============================================================
CREATE TABLE route_stops (
    stop_id       INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    route_id      INT UNSIGNED        NOT NULL,
    address_id    INT UNSIGNED        NOT NULL,
    stop_order    SMALLINT UNSIGNED   NOT NULL,
    arrived_at    DATETIME,
    completed_at  DATETIME,
    status        ENUM('pending','skipped','completed') NOT NULL DEFAULT 'pending',

    CONSTRAINT fk_stop_route
        FOREIGN KEY (route_id) REFERENCES routes (route_id)
        ON DELETE CASCADE,

    CONSTRAINT fk_stop_address
        FOREIGN KEY (address_id) REFERENCES addresses (address_id)
        ON DELETE CASCADE,

    UNIQUE KEY uq_route_stop_order (route_id, stop_order)
);

-- ============================================================
-- BIN_SCANS
-- Records from fill-analysis service (IoT / manual scan)
-- ============================================================
CREATE TABLE bin_scans (
    scan_id       INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    address_id    INT UNSIGNED        NOT NULL,
    is_full       BOOLEAN             NOT NULL DEFAULT FALSE,
    fill_level    TINYINT UNSIGNED,                      -- 0-100 %
    scanned_at    DATETIME            NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT fk_scan_address
        FOREIGN KEY (address_id) REFERENCES addresses (address_id)
        ON DELETE CASCADE
);

-- ============================================================
-- WASTE_CATEGORIES
-- Configurable catalog of waste types. Admins can add, rename,
-- or deactivate categories. Serves as the canonical reference
-- for request_type values used in pickup_requests.
-- ============================================================
CREATE TABLE waste_categories (
    category_id  INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    name         VARCHAR(100)  NOT NULL UNIQUE,
    description  TEXT,
    is_active    BOOLEAN       NOT NULL DEFAULT TRUE,
    created_at   DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at   DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
);

-- Seed default categories that match the pickup_requests.request_type ENUM
INSERT INTO waste_categories (name, description) VALUES
    ('standard',   'Regular household garbage collected on scheduled routes'),
    ('bulk',       'Large items such as furniture, appliances, or construction debris'),
    ('hazardous',  'Hazardous materials requiring special handling (chemicals, batteries, paint)'),
    ('recycling',  'Recyclable materials separated for processing (paper, plastic, glass, metal)');

-- ============================================================
-- INDEXES for common query patterns
-- ============================================================
CREATE INDEX idx_users_email          ON users (email);
CREATE INDEX idx_addresses_user       ON addresses (user_id);
CREATE INDEX idx_pickup_user          ON pickup_requests (user_id);
CREATE INDEX idx_pickup_status        ON pickup_requests (status);
CREATE INDEX idx_pickup_date          ON pickup_requests (preferred_date);
CREATE INDEX idx_routes_date          ON routes (scheduled_date);
CREATE INDEX idx_routes_status        ON routes (status);
CREATE INDEX idx_notif_user           ON notifications (user_id);
CREATE INDEX idx_notif_read           ON notifications (is_read);
CREATE INDEX idx_trucks_status        ON trucks (status);
CREATE INDEX idx_route_stops_route    ON route_stops (route_id);
CREATE INDEX idx_bin_scans_address    ON bin_scans (address_id);
CREATE INDEX idx_bin_scans_address_full ON bin_scans (address_id, is_full);
CREATE INDEX idx_zones_active          ON zones (is_active);
CREATE INDEX idx_zone_sched_day        ON zone_schedule (day_of_week);
CREATE INDEX idx_routes_zone           ON routes (zone_id);
CREATE INDEX idx_routes_type           ON routes (schedule_type);
CREATE INDEX idx_addresses_zone        ON addresses (zone_id);

-- ============================================================
-- BIN SCAN TRIGGER
-- Auto-create a pickup_request when a full bin is scanned.
-- Serves as a data-integrity safety net: if the app crashes
-- after inserting bin_scans but before inserting pickup_requests,
-- this trigger ensures the request still gets created.
-- ============================================================
DELIMITER $$

CREATE TRIGGER trg_bin_scan_create_request
AFTER INSERT ON bin_scans
FOR EACH ROW
BEGIN
    DECLARE v_user_id       INT UNSIGNED;
    DECLARE v_existing_req  INT UNSIGNED;

    IF NEW.is_full = TRUE THEN

        -- Resolve the owner of this address
        SELECT user_id INTO v_user_id
        FROM addresses
        WHERE address_id = NEW.address_id
        LIMIT 1;

        -- Check for an already-pending/approved request at this address
        SELECT request_id INTO v_existing_req
        FROM pickup_requests
        WHERE address_id = NEW.address_id
          AND status IN ('pending', 'approved')
        LIMIT 1;

        -- Only insert if no duplicate exists
        IF v_existing_req IS NULL THEN
            INSERT INTO pickup_requests
                (user_id, address_id, request_type, status, notes)
            VALUES
                (v_user_id, NEW.address_id, 'standard', 'pending',
                 CONCAT('Auto-created by bin scan #', NEW.scan_id,
                        '. Fill level: ', NEW.fill_level, '%.'));
        END IF;

    END IF;
END$$

DELIMITER ;

-- ============================================================
-- SEED DATA — Zone 1 (Leighton Calder)
-- ============================================================

INSERT INTO zones (zone_number, zone_name, contact_phone, boundary_description, centroid_lat, centroid_lng)
VALUES (
    1,
    'Leighton Calder',
    '876 480-7504',
    'Bordered on the west by Ocean Boulevard, Pechon Street and Rose Lane from North Street to Kingston Harbour; on the north by North Street, King Street, Beeston Street, East Queen Street and Victoria Avenue from Rose Lane to South Camp Road Windward Road intersection; bordered on the east by South Camp Road and the Barnes Gully from Victoria Avenue to the Harbour; on the South by the Kingston Harbour from Barnes Gully to Ocean Boulevard.',
    17.99720000,   -- approximate centroid — downtown Kingston
    -76.79360000
);

-- Zone 1 weekly schedule (day_of_week: 1=Mon, 2=Tue, 3=Wed, 4=Thu, 5=Fri, 6=Sat, 7=Sun)
INSERT INTO zone_schedule (zone_id, day_of_week, areas) VALUES
(1, 1, '["MAIN ROADS", "PARADE GARDENS: Mark Lane, Johns Lane, Georges Lane, Rum Lane, Rosemary Lane"]'),
(1, 2, '["MAIN ROADS", "PARADE GARDENS: Maiden Lane, Gold Street, Foster Lane"]'),
(1, 3, '["MAIN ROADS", "FLEET STREET", "HIGHOLBOURNE STREET", "LADD LANE"]'),
(1, 4, '["MAIN ROADS", "PARADE GARDENS: Mark Lane, Johns Lane, Georges Lane, Rum Lane, Rosemary Lane"]'),
(1, 5, '["MAIN ROADS", "PARADE GARDENS: Maiden Lane, Gold Street, Foster Lane"]'),
(1, 6, '["MAIN ROADS", "FLEET STREET", "HIGHOLBOURNE STREET", "LADD LANE"]'),
(1, 7, '["MAIN ROADS"]');
