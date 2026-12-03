from fastapi import FastAPI
from fastapi.testclient import TestClient
from urllib.parse import parse_qs, urlparse
from app import auth


def make_client():
    app = FastAPI()
    app.include_router(auth.router)
    return TestClient(app)


def test_oauth_login_redirect_creates_s256_pkce(monkeypatch):
    monkeypatch.setattr(auth, "IDP_URL", "https://idp.example")
    monkeypatch.setattr(auth, "CLIENT_ID", "da3-web")
    monkeypatch.setattr(auth, "CLIENT_SECRET", "test-secret")
    monkeypatch.setattr(auth, "REQUIRED_SCOPE", "da3:access")
    monkeypatch.setattr(auth, "PUBLIC_BASE_URL", "https://da3.example")
    monkeypatch.setattr(auth, "COOKIE_SECURE", False)
    response = make_client().get("/oauth/login", follow_redirects=False)
    assert response.status_code == 303
    location = urlparse(response.headers["location"])
    query = parse_qs(location.query)
    assert location.path == "/oauth/authorize"
    assert query["client_id"] == ["da3-web"]
    assert query["redirect_uri"] == ["https://da3.example/oauth/callback"]
    assert query["scope"] == ["da3:access"]
    assert query["code_challenge_method"] == ["S256"]
    assert len(query["state"][0]) >= 16
    assert "da3_oauth_verifier" in response.cookies


def test_callback_rejects_missing_state(monkeypatch):
    monkeypatch.setattr(auth, "IDP_URL", "https://idp.example")
    monkeypatch.setattr(auth, "CLIENT_ID", "da3-web")
    monkeypatch.setattr(auth, "CLIENT_SECRET", "test-secret")
    monkeypatch.setattr(auth, "REQUIRED_SCOPE", "da3:access")
    monkeypatch.setattr(auth, "PUBLIC_BASE_URL", "https://da3.example")
    monkeypatch.setattr(auth, "COOKIE_SECURE", False)
    response = make_client().get("/oauth/callback?code=abc&state=wrong")
    assert response.status_code == 400
    assert 'href="/login"' in response.text
    assert response.headers["cache-control"] == "no-store"


def test_logout_redirects_through_central_idp(monkeypatch):
    monkeypatch.setattr(auth, "IDP_URL", "https://idp.example")
    monkeypatch.setattr(auth, "CLIENT_ID", "da3-web")
    monkeypatch.setattr(auth, "CLIENT_SECRET", "test-secret")
    monkeypatch.setattr(auth, "REQUIRED_SCOPE", "da3:access")
    monkeypatch.setattr(auth, "PUBLIC_BASE_URL", "https://da3.example")
    monkeypatch.setattr(auth, "COOKIE_SECURE", False)
    client = make_client()
    client.cookies.set(auth.ACCESS_COOKIE, "test-token")
    response = client.get("/oauth/logout", follow_redirects=False)
    assert response.status_code == 303
    location = urlparse(response.headers["location"])
    query = parse_qs(location.query)
    assert location.path == "/oauth/logout"
    assert query["client_id"] == ["da3-web"]
    assert query["post_logout_redirect_uri"] == ["https://da3.example/oauth/callback"]
    assert "da3_logout_state" in response.cookies
    state = query["state"][0]
    invalid = client.get("/oauth/callback?state=wrong", follow_redirects=False)
    assert invalid.status_code == 400
    completed = client.get("/oauth/callback", params={"state": state}, follow_redirects=False)
    assert completed.status_code == 303
    assert completed.headers["location"] == "/login"
    assert auth.LOGOUT_STATE_COOKIE not in client.cookies


def test_current_user_requires_cookie(monkeypatch):
    monkeypatch.setattr(auth, "IDP_URL", "https://idp.example")
    monkeypatch.setattr(auth, "CLIENT_ID", "da3-web")
    monkeypatch.setattr(auth, "CLIENT_SECRET", "test-secret")
    monkeypatch.setattr(auth, "REQUIRED_SCOPE", "da3:access")
    monkeypatch.setattr(auth, "PUBLIC_BASE_URL", "https://da3.example")
    client = make_client()
    response = client.get("/api/auth/me")
    assert response.status_code == 401


def test_logout_without_session_redirects_locally():
    response = make_client().get("/oauth/logout", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"
    assert "set-cookie" not in response.headers



def test_duplicate_callback_returns_to_authenticated_dashboard(monkeypatch):
    monkeypatch.setattr(auth, "CLIENT_SECRET", "test-secret")
    client = make_client()
    client.cookies.set(auth.ACCESS_COOKIE, "already-signed-in")
    response = client.get("/oauth/callback?code=already-used&state=old", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    assert response.headers["cache-control"] == "no-store"
