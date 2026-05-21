import os

class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "change-me-in-production")
    JWT_SECRET = os.environ.get("JWT_SECRET", "jwt-secret-change-me")
    JWT_ALGORITHM = "HS256"
    JWT_EXPIRY_HOURS = 24

    # PostgreSQL / Supabase connection string
    # Format: postgresql://user:password@host:port/dbname
    DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://postgres:postgres@localhost/garbage_collection_db")

    # Bin-scan AI model
    BIN_MODEL_PATH = os.environ.get("BIN_MODEL_PATH", "model/bin_classifier.keras")
    BIN_CONFIDENCE_THRESHOLD = float(os.environ.get("BIN_CONFIDENCE_THRESHOLD", "0.65"))
    BIN_FILL_LEVEL_FULL_THRESHOLD = 80   # fill_level >= this value → is_full=TRUE
    MAX_IMAGE_BYTES = 10 * 1024 * 1024   # 10 MB upload limit
    ALLOWED_IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}

    # Supabase Storage
    SUPABASE_URL         = os.environ.get("SUPABASE_URL", "")
    SUPABASE_SERVICE_KEY = os.environ.get("SUPABASE_SERVICE_KEY", "")
    SUPABASE_BUCKET      = os.environ.get("SUPABASE_BUCKET", "bin-scans")

    # Google OAuth
    GOOGLE_CLIENT_ID = os.environ.get(
        "GOOGLE_CLIENT_ID",
        "162800272312-l1312529427qhlhq7crtqslet0i5r5ra.apps.googleusercontent.com"
    )

    # Scheduling thresholds
    COMMUNITY_PRIORITY_THRESHOLD = 10   # pending requests to trigger HIGH priority
    MAX_STOPS_PER_ROUTE = 30           # max addresses per truck run
    SCHEDULING_RADIUS_KM = 50         # max distance to assign a truck


class DevelopmentConfig(Config):
    DEBUG = True


class ProductionConfig(Config):
    DEBUG = False
