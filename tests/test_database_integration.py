"""Real PostgreSQL tests; CI supplies an isolated, disposable da3_test database."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from app.database import Database
from app.users import UserStore


@pytest.fixture
def database(monkeypatch):
    url = os.getenv("DA3_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set DA3_TEST_DATABASE_URL to run PostgreSQL integration tests")
    assert conninfo_to_dict(url)["dbname"] == "da3_test", "Use the isolated test database only"
    monkeypatch.setenv("DA3_DATABASE_URL", url)
    monkeypatch.setenv("DA3_MIGRATIONS_ENABLED", "1")
    monkeypatch.delenv("DA3_RUNTIME_DATABASE_URL", raising=False)
    db = Database(url)
    db.initialize()
    yield db
    db.close()


def test_identity_is_stable_concurrent_and_namespaced_by_issuer(database):
    subject = str(uuid4())
    users = UserStore(database)
    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = list(pool.map(lambda _: users.resolve("https://idp.test", subject, "student", "Student"), range(8)))
    assert len(set(ids)) == 1
    assert ids[0] != subject
    assert users.resolve("https://other-idp.test", subject) != ids[0]


def test_preferences_are_separate_for_each_local_user(database):
    users = UserStore(database)
    a = users.resolve("https://idp.test", str(uuid4()))
    b = users.resolve("https://idp.test", str(uuid4()))
    users.save_preferences(a, "Aotizhongxin", "voting")
    assert users.preferences(a) == {"station": "Aotizhongxin", "model_key": "voting"}
    assert users.preferences(b) == {"station": None, "model_key": "random_forest"}


def test_runtime_role_can_use_da3_tables_but_not_admin_tables(database, monkeypatch):
    from app.migrations import provision_runtime
    runtime_url = make_conninfo(database.url, user="da3_runtime", password="isolated-ci-runtime-secret")
    with psycopg.connect(database.url) as admin:
        admin.execute("CREATE TABLE IF NOT EXISTS da3_test_private_canary (id integer)")
        provision_runtime(admin, runtime_url)
    monkeypatch.setenv("DA3_MIGRATIONS_ENABLED", "0")
    runtime = Database(runtime_url)
    runtime.initialize()
    try:
        user_id = UserStore(runtime).resolve("https://idp.test", str(uuid4()))
        assert UserStore(runtime).preferences(user_id)["station"] is None
        with runtime.connect() as connection:
            role = connection.execute("SELECT current_user AS role").fetchone()["role"]
            assert role == "da3_runtime"
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with runtime.connect() as connection:
                connection.execute("SELECT * FROM da3_test_private_canary")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with runtime.connect() as connection:
                connection.execute("CREATE ROLE forbidden_admin")
    finally:
        runtime.close()


def test_provisioning_verifies_role_before_active_connection_changes(database, monkeypatch):
    monkeypatch.setenv("DA3_PROVISION_RUNTIME_PASSWORD", "isolated-ci-runtime-secret")
    candidate = Database(database.url)
    candidate.initialize()
    try:
        assert candidate.runtime_provisioned
        assert not candidate.runtime_isolated
        with candidate.connect() as connection:
            assert connection.execute("SELECT current_user AS role").fetchone()["role"] == "postgres"
    finally:
        candidate.close()


def test_failed_optional_provisioning_keeps_existing_database_working(database, monkeypatch):
    import app.database as module
    def fail(*args): raise RuntimeError("provisioning intentionally failed")
    monkeypatch.setattr(module, "provision_runtime", fail)
    monkeypatch.setenv("DA3_PROVISION_RUNTIME_PASSWORD", "unused-test-secret")
    candidate = Database(database.url)
    candidate.initialize()
    try:
        assert not candidate.runtime_provisioned
        with candidate.connect() as connection:
            assert connection.execute("SELECT 1 AS value").fetchone()["value"] == 1
    finally:
        candidate.close()


def test_forecast_admin_delete_uses_exact_record_key(database):
    from datetime import datetime
    from app.admin import delete_selected

    date = datetime(2016, 9, 1)
    with database.connect() as connection:
        connection.execute("""
            INSERT INTO da3_forecasts
                (station, forecast_time, observation_time, model_version, predicted_pm25)
            VALUES ('admin-test-A', %s, %s, 'test', 10), ('admin-test-B', %s, %s, 'test', 20)
        """, (date, date, date, date))
        assert delete_selected(connection, {("admin-test-A", date, "test")}) == 1
        assert connection.execute("""
            SELECT station FROM da3_forecasts WHERE model_version = 'test'
        """).fetchall() == [{"station": "admin-test-B"}]


def test_admin_account_forecast_history_with_runtime_role(database, monkeypatch):
    from types import SimpleNamespace
    from fastapi import HTTPException

    from app import admin, main
    from app.migrations import provision_runtime

    runtime_url = make_conninfo(database.url, user="da3_runtime", password="isolated-ci-runtime-secret")
    with psycopg.connect(database.url) as connection:
        provision_runtime(connection, runtime_url)
    monkeypatch.setenv("DA3_MIGRATIONS_ENABLED", "0")
    runtime = Database(runtime_url)
    runtime.initialize()
    try:
        subject = str(uuid4())
        owner = UserStore(runtime).resolve("https://idp.test", subject)
        monkeypatch.setattr(main.app.state, "database", runtime, raising=False)
        main.record_forecast_activity(owner, {
            "station": "Wanliu", "forecast_time": "2026-01-01T12:00:00", "predicted_pm25": 23.5,
        }, "voting:v1", 1)
        request = SimpleNamespace(app=main.app, headers={"X-DA-Admin-Request": "1"})
        records = json.loads(admin.account_logs(request, subject, "Wanliu", "voting", None, None, 1, 20).body)
        assert records["can_delete"] and records["total"] == 1
        event = int(records["items"][0]["event_id"])
        unsuccessful = admin.AccountDeleteSelection(items=[{"event_id": event}, {"event_id": 2**63 - 1}], confirm=True)
        with pytest.raises(HTTPException) as error:
            admin.delete_account_logs(unsuccessful, request, {"id": "admin"})
        assert error.value.status_code == 409
        assert json.loads(admin.account_logs(request, subject, "", "", None, None, 1, 20).body)["total"] == 1
        selection = admin.AccountDeleteSelection(items=[{"event_id": event}], confirm=True)
        assert json.loads(admin.delete_account_logs(selection, request, {"id": "admin"}).body)["deleted"] == 1
    finally:
        runtime.close()
