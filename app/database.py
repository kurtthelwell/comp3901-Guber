"""
psycopg2 connection pool — thread-safe, shared across all Flask workers.
"""
import psycopg2
from psycopg2 import pool as pg_pool
from psycopg2.extras import RealDictCursor
from contextlib import contextmanager
from app.config import Config


_pool: pg_pool.ThreadedConnectionPool | None = None


def init_pool(minconn: int = 1, maxconn: int = 10):
    """Initialise the global connection pool (call once at app start)."""
    global _pool
    _pool = pg_pool.ThreadedConnectionPool(
        minconn,
        maxconn,
        dsn=Config.DATABASE_URL,
    )


@contextmanager
def get_connection():
    """Yield a connection from the pool; commit on success, rollback on error."""
    conn = _pool.getconn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        _pool.putconn(conn)


@contextmanager
def get_cursor(dictionary: bool = True):
    """Yield a cursor (RealDictCursor by default) that auto-closes."""
    with get_connection() as conn:
        factory = RealDictCursor if dictionary else None
        cur = conn.cursor(cursor_factory=factory)
        try:
            yield cur
        finally:
            cur.close()
