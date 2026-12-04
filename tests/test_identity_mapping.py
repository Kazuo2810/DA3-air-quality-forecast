from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import auth, main


def client_with_identity(monkeypatch, result, users=None):
    monkeypatch.setattr(auth, "CLIENT_SECRET", "test-secret")
    class IdPClient:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, *args, **kwargs): return httpx.Response(200, json=result)
    monkeypatch.setattr(auth.httpx, "AsyncClient", IdPClient)
    app = FastAPI()
    app.include_router(auth.router)
    app.state.users = users
    client = TestClient(app)
    client.cookies.set(auth.ACCESS_COOKIE, "opaque-token")
    return client


def valid_identity():
    return {"active": True, "sub": "central-123", "client_id": auth.CLIENT_ID,
            "scope": [auth.REQUIRED_SCOPE], "username": "student", "name": "Student"}


def test_me_returns_local_id_and_central_subject_separately(monkeypatch):
    calls = []
    def resolve(*args):
        calls.append(args)
        return "local-da3-456"
    client = client_with_identity(monkeypatch, valid_identity(), SimpleNamespace(resolve=resolve))
    result = client.get("/api/auth/me")
    assert result.status_code == 200
    user = result.json()["user"]
    assert user["id"] == "local-da3-456"
    assert user["identity_subject"] == "central-123"
    assert calls == [(auth.IDENTITY_ISSUER, "central-123", "student", "Student")]


@pytest.mark.parametrize("change,status", [
    ({"client_id": "da2-web"}, 403), ({"sub": None}, 502),
    ({"scope": []}, 403), ({"active": False}, 401),
])
def test_rejected_identity_never_creates_local_user(monkeypatch, change, status):
    def resolve(*args): raise AssertionError("Untrusted identity reached database")
    result = {**valid_identity(), **change}
    client = client_with_identity(monkeypatch, result, SimpleNamespace(resolve=resolve))
    assert client.get("/api/auth/me").status_code == status


def test_database_failure_does_not_fall_back_to_central_id(monkeypatch):
    def resolve(*args): raise RuntimeError("secret database details")
    client = client_with_identity(monkeypatch, valid_identity(), SimpleNamespace(resolve=resolve))
    response = client.get("/api/auth/me")
    assert response.status_code == 503
    assert "secret database" not in response.text


def test_preferences_use_authenticated_local_id_and_reject_cross_origin(monkeypatch):
    calls = []
    def save(user_id, station, model):
        calls.append(user_id)
        return {"station": station, "model_key": model}
    monkeypatch.setattr(main.app.state, "users", SimpleNamespace(save_preferences=save), raising=False)
    main.app.dependency_overrides[auth.current_user] = lambda: {"id": "local-da3"}
    try:
        client = TestClient(main.app)
        payload = {"station": "Aotizhongxin", "model_key": "random_forest"}
        assert client.put("/api/v1/preferences", json=payload, headers={"Origin": "https://evil.example"}).status_code == 403
        assert client.put("/api/v1/preferences", json={**payload, "user_id": "another-user"}).status_code == 422
        assert client.put("/api/v1/preferences", json=payload).status_code == 200
        assert calls == ["local-da3"]
    finally:
        main.app.dependency_overrides.clear()
