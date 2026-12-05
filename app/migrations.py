"""Additive, serialized migrations; run with the migration role, never at request time."""
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict


def migrate(connection, runtime_url=None):
    connection.execute("SELECT pg_advisory_xact_lock(334003)")
    connection.execute("""
        CREATE TABLE IF NOT EXISTS da3_forecasts (
            station text NOT NULL, forecast_time timestamp NOT NULL,
            observation_time timestamp NOT NULL, model_version text NOT NULL,
            predicted_pm25 double precision NOT NULL, observed_pm25 double precision,
            PRIMARY KEY (station, forecast_time, model_version)
        )
    """)
    connection.execute("""CREATE INDEX IF NOT EXISTS da3_forecasts_observation_idx
        ON da3_forecasts (station, observation_time, forecast_time, model_version)
        WHERE observed_pm25 IS NOT NULL""")
    connection.execute("""
        CREATE TABLE IF NOT EXISTS da3_app_users (
            id uuid PRIMARY KEY,
            identity_issuer text NOT NULL,
            identity_subject text NOT NULL,
            username text, display_name text,
            created_at timestamptz NOT NULL DEFAULT now(),
            last_seen_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (identity_issuer, identity_subject)
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS da3_user_preferences (
            user_id uuid PRIMARY KEY REFERENCES da3_app_users(id),
            station text,
            model_key text NOT NULL DEFAULT 'random_forest'
                CHECK (model_key IN ('random_forest', 'voting', 'stacking')),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS da3_forecast_activity (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            user_id uuid NOT NULL REFERENCES da3_app_users(id),
            created_at timestamptz NOT NULL DEFAULT now(),
            station text NOT NULL,
            forecast_time timestamp NOT NULL,
            model_version text NOT NULL,
            hours smallint NOT NULL CHECK (hours IN (1, 3, 6)),
            predicted_pm25 double precision NOT NULL
        )
    """)
    connection.execute("""CREATE INDEX IF NOT EXISTS da3_forecast_activity_owner_idx
        ON da3_forecast_activity (user_id, created_at DESC, id DESC)""")
    if runtime_url:
        provision_runtime(connection, runtime_url)


def provision_runtime(connection, runtime_url):
    """One-time least-privilege role provisioning; existing credentials are never rotated."""
    config = conninfo_to_dict(runtime_url)
    role = config.get("user")
    database = connection.execute("SELECT current_database()").fetchone()[0]
    if role != "da3_runtime" or config.get("dbname") != database or not config.get("password"):
        raise ValueError("Runtime DSN must target da3_runtime in the DA3 database.")
    exists = connection.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone()
    if not exists:
        connection.execute(sql.SQL(
            "CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION"
        ).format(sql.Identifier(role), sql.Literal(config["password"])))
    privileges = connection.execute(
        "SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication FROM pg_roles WHERE rolname=%s",
        (role,),
    ).fetchone()[0]
    if privileges:
        raise ValueError("DA3 runtime role must not have administrative privileges.")
    connection.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
        sql.Identifier(database), sql.Identifier(role)))
    connection.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(role)))
    connection.execute(sql.SQL(
        "GRANT SELECT, INSERT ON da3_forecasts TO {}"
    ).format(sql.Identifier(role)))
    connection.execute(sql.SQL(
        "GRANT SELECT, INSERT, UPDATE ON da3_app_users, da3_user_preferences TO {}"
    ).format(sql.Identifier(role)))

    connection.execute(sql.SQL(
        "GRANT SELECT, INSERT, DELETE ON da3_forecast_activity TO {}"
    ).format(sql.Identifier(role)))
