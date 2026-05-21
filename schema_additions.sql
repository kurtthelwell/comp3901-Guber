-- Guber — Schema Additions
-- Run this on top of schema.sql for existing databases
-- All statements are idempotent (safe to re-run).

-- ============================================================
-- INCIDENTS  (driver incident reports — structured storage)
-- ============================================================
CREATE TABLE IF NOT EXISTS incidents (
    incident_id   SERIAL PRIMARY KEY,
    user_id       INT NOT NULL REFERENCES users(user_id)    ON DELETE CASCADE,
    route_id      INT          REFERENCES routes(route_id)  ON DELETE SET NULL,
    incident_type VARCHAR(50)  NOT NULL DEFAULT 'general',
    description   TEXT,
    latitude      DECIMAL(10,8),
    longitude     DECIMAL(11,8),
    status        VARCHAR(20)  NOT NULL DEFAULT 'open'
                  CHECK (status IN ('open', 'resolved', 'dismissed')),
    reported_at   TIMESTAMP    NOT NULL DEFAULT NOW(),
    resolved_at   TIMESTAMP,
    resolved_by   INT REFERENCES users(user_id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_incidents_user   ON incidents (user_id);
CREATE INDEX IF NOT EXISTS idx_incidents_status ON incidents (status);
CREATE INDEX IF NOT EXISTS idx_incidents_date   ON incidents (reported_at);

-- ============================================================
-- WASTE CATEGORIES — add priority_level + requires_approval
-- ============================================================
ALTER TABLE waste_categories
    ADD COLUMN IF NOT EXISTS priority_level      SMALLINT NOT NULL DEFAULT 1,
    ADD COLUMN IF NOT EXISTS requires_approval   BOOLEAN  NOT NULL DEFAULT FALSE;

-- Seed priorities: standard=1 (low), recycling=2, bulk=3, hazardous=4 (highest)
UPDATE waste_categories SET
    priority_level    = CASE name
                            WHEN 'hazardous' THEN 4
                            WHEN 'bulk'      THEN 3
                            WHEN 'recycling' THEN 2
                            ELSE 1
                        END,
    requires_approval = CASE name
                            WHEN 'hazardous' THEN TRUE
                            WHEN 'bulk'      THEN TRUE
                            ELSE FALSE
                        END
WHERE name IN ('standard', 'bulk', 'hazardous', 'recycling');

-- ============================================================
-- BIN_SCANS — add predicted_class + image_url if missing
-- ============================================================
ALTER TABLE bin_scans
    ADD COLUMN IF NOT EXISTS predicted_class VARCHAR(20),
    ADD COLUMN IF NOT EXISTS image_url       TEXT;

-- ============================================================
-- pickup_requests: add image_url for special requests
-- ============================================================
ALTER TABLE pickup_requests
    ADD COLUMN IF NOT EXISTS image_url TEXT;

-- ============================================================
-- Allow 'threshold_alert' notification type
-- ============================================================
ALTER TABLE notifications
    DROP CONSTRAINT IF EXISTS notifications_type_check;

ALTER TABLE notifications
    ADD CONSTRAINT notifications_type_check
    CHECK (type IN (
        'confirmation','pickup_reminder','truck_dispatched',
        'special_request','general','threshold_alert'
    ));

-- ============================================================
-- INDEXES (idempotent)
-- ============================================================
CREATE INDEX IF NOT EXISTS idx_incidents_type   ON incidents (incident_type);
CREATE INDEX IF NOT EXISTS idx_pickup_type      ON pickup_requests (request_type);
CREATE INDEX IF NOT EXISTS idx_pickup_approved  ON pickup_requests (status, address_id);
