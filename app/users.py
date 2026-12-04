"""Application-specific users. Credentials and authentication remain in Shared Auth."""
from uuid import uuid4


class UserStore:
    def __init__(self, database):
        self.database = database

    def resolve(self, issuer, subject, username=None, name=None):
        with self.database.connect() as connection:
            # Fast path avoids writing a row on every dashboard poll.
            row = connection.execute("""
                SELECT id, username, display_name, last_seen_at > now() - interval '5 minutes' AS recent
                FROM da3_app_users WHERE identity_issuer = %s AND identity_subject = %s
            """, (issuer, subject)).fetchone()
            if row and row["recent"] and row["username"] == username and row["display_name"] == name:
                return str(row["id"])
            row = connection.execute("""
                INSERT INTO da3_app_users (id, identity_issuer, identity_subject, username, display_name)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (identity_issuer, identity_subject) DO UPDATE SET
                    username = EXCLUDED.username, display_name = EXCLUDED.display_name,
                    last_seen_at = now()
                RETURNING id
            """, (uuid4(), issuer, subject, username, name)).fetchone()
            return str(row["id"])

    def preferences(self, user_id):
        with self.database.connect() as connection:
            row = connection.execute("""
                SELECT station, model_key FROM da3_user_preferences WHERE user_id = %s
            """, (user_id,)).fetchone()
            return dict(row) if row else {"station": None, "model_key": "random_forest"}

    def save_preferences(self, user_id, station, model_key):
        with self.database.connect() as connection:
            return dict(connection.execute("""
                INSERT INTO da3_user_preferences (user_id, station, model_key)
                VALUES (%s, %s, %s)
                ON CONFLICT (user_id) DO UPDATE SET station = EXCLUDED.station,
                    model_key = EXCLUDED.model_key, updated_at = now()
                RETURNING station, model_key
            """, (user_id, station, model_key)).fetchone())
