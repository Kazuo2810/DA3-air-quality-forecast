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


def test_guest_forecast_can_reveal_actual_without_a_session():
    row = main.demo_cases()[0]
    params = {"station": row["station"], "hours": row["hours"], "case_id": 0}
    client = TestClient(main.app)
    prediction = client.get("/guest", params=params)
    assert prediction.status_code == 200
    assert "Mở đáp án" in prediction.text
    assert "Số đo thực tế" not in prediction.text

    revealed = client.get("/guest", params={**params, "reveal": "true"})
    assert revealed.status_code == 200
    assert "Số đo thực tế" in revealed.text
