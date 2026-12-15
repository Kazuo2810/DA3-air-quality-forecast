import pytest
from fastapi.testclient import TestClient

from app import main


@pytest.mark.parametrize(("path", "page"), [
    ("/", "about"),
    ("/forecast", "forecast"),
    ("/history", "history"),
    ("/evaluation", "evaluation"),
])
def test_dashboard_pages_have_real_links_and_distinct_content(monkeypatch, path, page):
    async def signed_in(request, response):
        return {"username": "test"}

    monkeypatch.setattr(main, "current_user", signed_in)
    response = TestClient(main.app).get(path)

    assert response.status_code == 200
    assert 'id="sidebarToggle"' in response.text
    assert response.text.count('aria-current="page"') == 1
    assert all(f'href="{route}"' in response.text for route in main.DASHBOARD_PAGES)
    assert f'<main data-page="{page}">' in response.text
    for view in ("forecast", "history", "evaluation", "about"):
        hidden = "" if view == page else " hidden"
        assert f'<div data-view="{view}"{hidden}>' in response.text


@pytest.mark.parametrize("path", main.DASHBOARD_PAGES)
def test_dashboard_pages_require_login(monkeypatch, path):
    from app import auth

    monkeypatch.setattr(auth, "CLIENT_SECRET", "test-secret")
    response = TestClient(main.app).get(path, follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/login"
