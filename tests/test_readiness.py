from datetime import datetime, timedelta, timezone
from fastapi.testclient import TestClient
from app import main
from app.state import RealtimeState


def setup_state(monkeypatch, *, model=True, forecasts=True, connected=True, age=0):
    state = RealtimeState()
    state.consumer_connected = connected
    state.last_event_at = (datetime.now(timezone.utc) - timedelta(seconds=age)).isoformat()
    if forecasts: state.forecasts['station'] = {'predicted_pm25': 10}
    monkeypatch.setitem(main.app.state._state, 'state', state)
    monkeypatch.setitem(main.app.state._state, 'model', object() if model else None)
    monkeypatch.setitem(main.app.state._state, 'model_version', 'test-version')


def test_ready_requires_model_and_fresh_source(monkeypatch):
    setup_state(monkeypatch)
    client = TestClient(main.app)
    assert client.get('/ready').status_code == 200
    for values in ({'model': False}, {'forecasts': False}, {'connected': False}, {'age': 301}):
        setup_state(monkeypatch, **values)
        assert client.get('/ready').status_code == 503
