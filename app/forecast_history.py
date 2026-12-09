"""PostgreSQL storage for forecast history, enabled with DA3_DATABASE_URL."""

from .database import Database


class ForecastHistory:
    def __init__(self, database=None):
        self.database = database or Database()
        self.url = self.database.url

    def connect(self):
        return self.database.connect()

    def initialize(self):
        self.database.initialize()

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

    def latest(self, station, limit, *, through=None, model_version=None, model_key=None):
        with self.connect() as connection:
            return connection.execute("""
                WITH history AS (
                    SELECT station, forecast_time, observation_time, model_version,
                           predicted_pm25, observed_pm25
                    FROM da3_forecasts
                    WHERE station = %s
                      AND (%s::timestamp IS NULL OR forecast_time <= %s::timestamp)
                      AND (%s::text IS NULL OR model_version = %s::text)
                      AND (%s::text IS NULL OR model_version ILIKE %s::text)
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
            """, (station, through, through, model_version, model_version,
                   model_key, f"%{model_key}%" if model_key else None, limit)).fetchall()
