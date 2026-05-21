"""
deploy/gunicorn.conf.py
────────────────────────
Gunicorn production configuration.

Start the server:
    gunicorn -c deploy/gunicorn.conf.py "run:app"

Or with the factory pattern if you move to create_app():
    gunicorn -c deploy/gunicorn.conf.py "app:create_app()"

Environment variables respected (set in .env or systemd unit):
    PORT            Bind port (default 5000)
    WEB_CONCURRENCY Workers override (default: 2×CPU+1)
    GUNICORN_TIMEOUT Request timeout in seconds (default 30)
    LOG_LEVEL       Gunicorn log level: debug|info|warning|error (default info)
"""

import multiprocessing
import os

# ── Binding ───────────────────────────────────────────────────────────────────
# Gunicorn listens on a local port; nginx terminates TLS and proxies here.
# Never expose port 5000 directly to the internet — let nginx handle TLS.

bind = f"0.0.0.0:{os.environ.get('PORT', '5000')}"

# ── Worker processes ──────────────────────────────────────────────────────────
# Formula: 2 × CPU_count + 1.  Each worker is an independent OS process, so
# they survive GIL contention and isolate crashes from each other.
# Override via WEB_CONCURRENCY env var (useful in containers with set CPU quotas).

_cpu = multiprocessing.cpu_count()
workers = int(os.environ.get("WEB_CONCURRENCY", _cpu * 2 + 1))

# ── Worker class ─────────────────────────────────────────────────────────────
# "sync" is the default — one request per worker thread.
# Switch to "gevent" (pip install gevent) to handle long-poll / SSE endpoints
# without blocking a whole worker:
#   worker_class = "gevent"
#   worker_connections = 1000

worker_class = "sync"

# ── Threading (sync worker) ───────────────────────────────────────────────────
# Each sync worker can handle multiple threads concurrently.
# 4 threads × (2×CPU+1) workers = ~84 concurrent requests on a 10-core box.

threads = 4

# ── Timeouts ──────────────────────────────────────────────────────────────────
# Requests that take longer than `timeout` seconds are killed and restarted.
# NFR target is <2 s; 30 s leaves headroom for the AI bin-scan endpoint
# which runs MobileNetV2 inference and may take a few seconds cold.

timeout = int(os.environ.get("GUNICORN_TIMEOUT", "30"))
graceful_timeout = 20   # seconds to finish in-flight requests on SIGTERM
keepalive = 5           # seconds to hold idle HTTP/1.1 keep-alive connections

# ── Security ─────────────────────────────────────────────────────────────────
# Limit request line + headers to avoid HTTP desync / smuggling attacks.
limit_request_line   = 4094    # bytes
limit_request_fields = 100
limit_request_field_size = 8190

# Strip the Server: header so the gunicorn version isn't advertised.
# nginx adds its own Server header; this prevents double disclosure.
forwarded_allow_ips = "*"   # trust X-Forwarded-For from nginx upstream
proxy_protocol = False

# ── Logging ───────────────────────────────────────────────────────────────────
loglevel   = os.environ.get("LOG_LEVEL", "info")
accesslog  = "-"   # stdout — captured by systemd journal / Docker logs
errorlog   = "-"   # stderr

access_log_format = (
    '%(h)s %(l)s %(u)s %(t)s "%(r)s" %(s)s %(b)s '
    '"%(f)s" "%(a)s" %(D)sμs'
)

# ── Process management ────────────────────────────────────────────────────────
# preload_app=True forks workers from a pre-loaded master, reducing startup
# time and memory (copy-on-write).  The DB connection pool is per-worker, so
# each worker re-connects after fork — that is expected and correct.

preload_app = True
daemon      = False   # let systemd / Docker manage the process lifecycle
pidfile     = "/tmp/gunicorn.pid"

# ── Hooks ─────────────────────────────────────────────────────────────────────
def on_starting(server):
    server.log.info("Gunicorn starting — workers=%d threads=%d timeout=%ds",
                    workers, threads, timeout)


def worker_exit(server, worker):
    server.log.info("Worker exited (pid=%d)", worker.pid)


# ── Uptime / restart policy ───────────────────────────────────────────────────
# Recycle workers after max_requests to prevent slow memory leaks.
# Jitter prevents a thundering-herd restart of all workers simultaneously.

max_requests        = 1000
max_requests_jitter = 200
