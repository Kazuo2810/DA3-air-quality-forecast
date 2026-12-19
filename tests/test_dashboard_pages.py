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
    assert response.headers["location"] == ("/guest" if path == "/" else "/login")


@pytest.mark.parametrize("path", ["/guest", "/guest/forecast", "/guest/evaluation"])
def test_guest_dashboard_skips_session_and_history(monkeypatch, path):
    async def unexpected_session(*args):
        pytest.fail("Guest pages must not restore an account")

    monkeypatch.setattr(main, "current_user", unexpected_session)
    response = TestClient(main.app).get(path)
    assert response.status_code == 200
    assert 'href="/history"' not in response.text
    assert 'href="/guest/forecast"' in response.text
    assert "Chế độ khách" in response.text
    assert "Không lưu lịch sử" not in response.text


@pytest.mark.parametrize("hours", ["1", "3", "6"])
def test_guest_forecasts_are_transient(monkeypatch, hours):
    async def predict(key, *, persist):
        assert persist is False
        return {"key": key}

    monkeypatch.setattr(main, "default_model_key", lambda: "default")
    monkeypatch.setattr(main, "alternative_forecast", predict)
    monkeypatch.setattr(main, "direct_forecast", predict)
    response = TestClient(main.app).get("/api/guest/forecasts/latest",
                                        params={"model": "other", "hours": hours})
    assert response.json() == {"key": "other" if hours == "1" else int(hours)}
