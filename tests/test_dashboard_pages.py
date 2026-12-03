import pytest
from fastapi.testclient import TestClient

from app import main


@pytest.mark.parametrize(("path", "section"), [
    ("/", "forecastRows"),
    ("/history", "historyRows"),
    ("/evaluation", "metrics"),
])
def test_dashboard_pages_have_real_links_and_distinct_content(monkeypatch, path, section):
    async def signed_in(request, response):
        return {"username": "test"}

    monkeypatch.setattr(main, "current_user", signed_in)
    response = TestClient(main.app).get(path)

    assert response.status_code == 200
    assert 'id="sidebarToggle"' in response.text
    assert response.text.count('aria-current="page"') == 1
    assert all(f'href="{route}"' in response.text for route in main.DASHBOARD_PAGES)
    for section_id in ("forecastRows", "historyRows", "metrics"):
        assert (f'id="{section_id}"' in response.text) == (section_id == section)


@pytest.mark.parametrize("path", main.DASHBOARD_PAGES)
def test_dashboard_pages_require_login(monkeypatch, path):
    from app import auth

    monkeypatch.setattr(auth, "CLIENT_SECRET", "test-secret")
    response = TestClient(main.app).get(path, follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/login"
