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

            connection.execute("""
                CREATE INDEX IF NOT EXISTS da3_forecasts_observation_idx
                ON da3_forecasts (station, observation_time, forecast_time, model_version)
                WHERE observed_pm25 IS NOT NULL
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

    def latest(self, station, limit, *, through=None, model_version=None):
        with self.connect() as connection:
            return connection.execute("""
                WITH history AS (
                    SELECT station, forecast_time, observation_time, model_version,
                           predicted_pm25, observed_pm25
                    FROM da3_forecasts
                    WHERE station = %s
                      AND (%s::timestamp IS NULL OR forecast_time <= %s::timestamp)
                      AND (%s::text IS NULL OR model_version = %s::text)
                    ORDER BY forecast_time DESC, model_version
                    LIMIT %s
                )
                SELECT history.*, actual.pm25 AS actual_pm25,
                       abs(history.predicted_pm25 - actual.pm25) AS absolute_error
                FROM history
                LEFT JOIN LATERAL (
                    SELECT later.observed_pm25 AS pm25
                    FROM da3_forecasts AS later
                    WHERE later.station = history.station
                      AND later.observation_time = history.forecast_time
                      AND later.observed_pm25 IS NOT NULL
                    ORDER BY later.forecast_time, later.model_version
                    LIMIT 1
                ) AS actual ON true
                ORDER BY history.forecast_time DESC, history.model_version
            """, (station, through, through, model_version, model_version, limit)).fetchall()
