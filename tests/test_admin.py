import httpx
from fastapi.testclient import TestClient

from app import admin, auth, main


def test_admin_page_and_logs_require_current_admin(monkeypatch):
    async def member():
        return {"id": "user", "is_admin": False}

    async def administrator(request, response):
        return {"id": "user", "is_admin": True}

    client = TestClient(main.app)
    assert client.get("/admin", follow_redirects=False).status_code == 303
    client.cookies.set(admin.COOKIE_NAME, "example-session")
    main.app.dependency_overrides[auth.current_user] = member
    try:
        assert client.get("/api/admin/logs").status_code == 403
        assert client.get("/api/admin/users").status_code == 403
        monkeypatch.setattr(auth, "current_user", administrator)
        page = client.get("/admin")
        assert page.status_code == 200
        assert "Tài khoản Shared Auth" in page.text
        assert "no-store" in page.headers["Cache-Control"]
    finally:
        main.app.dependency_overrides.clear()


def test_admin_directory_forwards_cookie_and_filters_profiles(monkeypatch):
    async def administrator():
        return {"id": "admin", "is_admin": True}

    def upstream(request):
        assert request.headers["X-Session-Token"] == "cookie-token"
        assert request.headers["X-Client-ID"] == "local-web"
        assert request.url.params["search"] == "alice"
        return httpx.Response(200, json={"items": [{"id": "123", "name": "Alice",
                                                    "unexpected_private_field": "hidden"}], "total": 1})

    client_type = httpx.AsyncClient
    monkeypatch.setattr(admin.httpx, "AsyncClient",
                        lambda **kwargs: client_type(transport=httpx.MockTransport(upstream), **kwargs))
    monkeypatch.setattr(admin, "identity_service", lambda: ("https://identity.test", "local-web", "secret"))
    main.app.dependency_overrides[auth.current_user] = administrator
    try:
        client = TestClient(main.app)
        client.cookies.set(admin.COOKIE_NAME, "cookie-token")
        response = client.get("/api/admin/users?search=alice")
        assert response.status_code == 200
        assert response.json()["items"] == [{"id": "123", "name": "Alice"}]
    finally:
        main.app.dependency_overrides.clear()


def test_account_logs_treat_blank_dates_as_absent(monkeypatch):
    def list_accounts(request, user_id, station, model, lower, upper, page, size):
        assert user_id == "account-id"
        assert lower is None and upper is None
        return {"items": [{"user_id": user_id}]}

    monkeypatch.setattr(admin, "account_logs", list_accounts)
    main.app.dependency_overrides[admin.require_admin] = lambda: {"is_admin": True}
    try:
        response = TestClient(main.app).get(
            "/api/admin/logs?source=account&user_id=account-id&start=&end=")
        assert response.status_code == 200
        assert response.json()["items"][0]["user_id"] == "account-id"
    finally:
        main.app.dependency_overrides.pop(admin.require_admin)


def test_clear_all_history_requires_admin_and_explicit_confirmation():
    client = TestClient(main.app)
    async def member():
        return {"id": "member", "is_admin": False}
    async def administrator():
        return {"id": "admin", "is_admin": True}

    client.cookies.set(admin.COOKIE_NAME, "cookie")
    headers = {"X-DA-Admin-Request": "1"}
    try:
        main.app.dependency_overrides[auth.current_user] = member
        assert client.request("DELETE", "/api/admin/logs/all", json={"confirm": True},
                              headers=headers).status_code == 403
        main.app.dependency_overrides[auth.current_user] = administrator
        assert client.request("DELETE", "/api/admin/logs/all", json={"confirm": True}).status_code == 403
        assert client.request("DELETE", "/api/admin/logs/all", json={"confirm": False},
                              headers=headers).status_code == 400
        assert client.request("DELETE", "/api/admin/logs/all", json={"confirm": "true"},
                              headers=headers).status_code == 422
    finally:
        main.app.dependency_overrides.pop(auth.current_user, None)
