"""DA3-owned persistence and a small, bounded PostgreSQL connection pool."""
import os
import logging
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg.conninfo import make_conninfo
from psycopg_pool import ConnectionPool

from .migrations import migrate, provision_runtime


class Database:
    def __init__(self, url=None):
        self.url = (os.getenv("DA3_RUNTIME_DATABASE_URL") or
                    os.getenv("DA3_DATABASE_URL", "")) if url is None else url
        self.pool = None
        self.runtime_provisioned = False
        self.runtime_isolated = False
        self.forecast_activity_status = "unavailable"

    def initialize(self):
        if not self.url:
            return
        if os.getenv("DA3_MIGRATIONS_ENABLED", "1").lower() in {"1", "true", "yes"}:
            migration_url = os.getenv("DA3_MIGRATION_DATABASE_URL") or os.getenv("DA3_DATABASE_URL") or self.url
            with psycopg.connect(migration_url, connect_timeout=5) as connection:
                migrate(connection, self.url if os.getenv("DA3_RUNTIME_DATABASE_URL") else None)
            # Provision first, verify second; do not change the service's active DSN here.
            password = os.getenv("DA3_PROVISION_RUNTIME_PASSWORD", "")
            if password:
                runtime_url = make_conninfo(self.url, user="da3_runtime", password=password)
                try:
                    with psycopg.connect(migration_url, connect_timeout=5) as connection:
                        provision_runtime(connection, runtime_url)
                    with psycopg.connect(runtime_url, connect_timeout=5) as connection:
                        assert connection.execute("SELECT current_user").fetchone()[0] == "da3_runtime"
                        connection.execute("SELECT id FROM da3_app_users LIMIT 0")
                        connection.execute("SELECT user_id FROM da3_user_preferences LIMIT 0")
                        connection.execute("SELECT station FROM da3_forecasts LIMIT 0")
                    self.runtime_provisioned = True
                except Exception as exc:
                    # A failed optional provisioning never switches to unverified credentials.
                    logging.getLogger(__name__).warning("DA3 runtime provisioning failed: %s", type(exc).__name__)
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
                self.runtime_isolated = connection.execute(
                    "SELECT current_user = 'da3_runtime' AS isolated"
                ).fetchone()["isolated"]
                connection.execute("SELECT id FROM da3_app_users LIMIT 0")
                connection.execute("SELECT user_id FROM da3_user_preferences LIMIT 0")
                connection.execute("SELECT station FROM da3_forecasts LIMIT 0")
                self.forecast_activity_status = connection.execute("""
                    SELECT CASE
                        WHEN activity IS NULL THEN 'missing_table'
                        WHEN has_table_privilege(activity, 'SELECT')
                         AND has_table_privilege(activity, 'INSERT') THEN 'ready'
                        ELSE 'missing_privileges'
                    END AS status
                    FROM (SELECT to_regclass('public.da3_forecast_activity') AS activity) AS relation
                """).fetchone()["status"]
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
        return {"configured": bool(self.url), "pool_open": self.pool is not None,
                "runtime_provisioned": self.runtime_provisioned}
