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
