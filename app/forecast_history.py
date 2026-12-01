"""PostgreSQL storage for forecast history, enabled with DA3_DATABASE_URL."""

import os
from contextlib import contextmanager


class ForecastHistory:
    def __init__(self):
        self.url = os.getenv("DA3_DATABASE_URL", "").strip()

    @contextmanager
    def connect(self):
        import psycopg
        from psycopg.rows import dict_row

        with psycopg.connect(self.url, connect_timeout=5, row_factory=dict_row) as connection:
            yield connection

    def initialize(self):
        if not self.url:
            return
        with self.connect() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS da3_forecasts (
                    station text NOT NULL,
                    forecast_time timestamp NOT NULL,
                    observation_time timestamp NOT NULL,
                    model_version text NOT NULL,
                    predicted_pm25 double precision NOT NULL,
                    observed_pm25 double precision,
                    PRIMARY KEY (station, forecast_time, model_version)
                )
            """)

    def save(self, forecasts):
        if not self.url or not forecasts:
            return
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.executemany("""
                INSERT INTO da3_forecasts
                    (station, forecast_time, observation_time, model_version, predicted_pm25, observed_pm25)
                VALUES
                    (%(station)s, %(forecast_time)s, %(observation_time)s,
                     %(model_version)s, %(predicted_pm25)s, %(observed_pm25)s)
                ON CONFLICT (station, forecast_time, model_version) DO NOTHING
            """, forecasts)

    def latest(self, station, limit):
        with self.connect() as connection:
            return connection.execute("""
                SELECT station, forecast_time, observation_time, model_version,
                       predicted_pm25, observed_pm25
                FROM da3_forecasts
                WHERE station = %s
                ORDER BY forecast_time DESC, model_version
                LIMIT %s
            """, (station, limit)).fetchall()
