"""DA3-owned persistence and a small, bounded PostgreSQL connection pool."""
import os
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .migrations import migrate


class Database:
    def __init__(self, url=None):
        self.url = (os.getenv("DA3_RUNTIME_DATABASE_URL") or
                    os.getenv("DA3_DATABASE_URL", "")) if url is None else url
        self.pool = None

    def initialize(self):
        if not self.url:
            return
        if os.getenv("DA3_MIGRATIONS_ENABLED", "1").lower() in {"1", "true", "yes"}:
            migration_url = os.getenv("DA3_MIGRATION_DATABASE_URL") or os.getenv("DA3_DATABASE_URL") or self.url
            with psycopg.connect(migration_url, connect_timeout=5) as connection:
                migrate(connection, self.url if os.getenv("DA3_RUNTIME_DATABASE_URL") else None)
        maximum = max(1, min(10, int(os.getenv("DA3_DB_POOL_MAX", "4"))))
        self.pool = ConnectionPool(
            self.url, min_size=1, max_size=maximum, timeout=5,
            kwargs={"row_factory": dict_row, "connect_timeout": 5,
                    "options": "-c statement_timeout=5000 -c lock_timeout=3000"},
            check=ConnectionPool.check_connection, open=False,
        )
        self.pool.open(wait=True, timeout=10)
        try:
            with self.connect() as connection:
                connection.execute("SELECT id FROM da3_app_users LIMIT 0")
                connection.execute("SELECT user_id FROM da3_user_preferences LIMIT 0")
                connection.execute("SELECT station FROM da3_forecasts LIMIT 0")
        except Exception:
            self.close()
            raise

    @contextmanager
    def connect(self):
        if self.pool is None:
            raise RuntimeError("DA3 database is not configured or initialized.")
        with self.pool.connection() as connection:
            yield connection

    def close(self):
        if self.pool is not None:
            self.pool.close()
            self.pool = None

    def status(self):
        return {"configured": bool(self.url), "pool_open": self.pool is not None}
