from datetime import datetime, timedelta

from fastapi.testclient import TestClient
import pytest

from app import model_api
from app.horizons import COLUMNS, HorizonModel
from app.replay_verification import ReplayVerification
from app.state import RealtimeState


def test_matches_observed_value_only_at_same_station_session_and_hour():
    replay = ReplayVerification()
    target = "2016-09-01T03:00:00"
    replay.add([{"source_session_id": "a", "station": "X", "forecast_time": target,
                 "model_version": "ridge-3h", "horizon_hours": 3, "predicted_pm25": 25}])
    replay.observe("b", "X", target, 100)
    replay.observe("a", "Y", target, 100)
    replay.observe("a", "X", "2016-09-01T02:00:00", 100)
    replay.observe("a", "X", target, float("nan"))
    assert replay.report("a", "X", 3)["items"][0]["actual_pm25"] is None
    replay.observe("a", "X", target, 20)
    result = replay.report("a", "X", 3, datetime.fromisoformat(target))
    assert result["items"][0]["absolute_error"] == 5
    assert result["metrics"][0] == {"model_version": "ridge-3h", "matched": 1, "mae": 5}
    assert replay.report("a", "X", 1)["items"] == []


@pytest.mark.parametrize("hours", [3, 6])
def test_real_horizon_predicts_requested_target_and_serves_batch(monkeypatch, hours):
    model = HorizonModel(hours)
    source = RealtimeState()
    start = datetime(2016, 9, 1)
    for index in range(25):
        source.append({
            "session_id": "demo", "sequence": index,
            "source_datetime": (start + timedelta(hours=index)).isoformat(),
            "observations": [{"station": "Aotizhongxin", "pm25": 37 + index,
                              "pm10": 75, "no2": 35, "temperature": 20, "pressure": 1015,
                              "wind_speed": 4}],
        })
    source.predict(model, hours)
    row = source.forecasts["Aotizhongxin"]
    assert datetime.fromisoformat(row["forecast_time"]) - datetime.fromisoformat(row["observation_time"]) == timedelta(hours=hours)
    assert row["predicted_pm25"] >= 0
    assert model.metrics["count"] > 50000
    monkeypatch.setenv("MODEL_API_TOKEN", "test-model-key")
    monkeypatch.setattr(model_api.app.state, "horizons", {hours: model}, raising=False)
    monkeypatch.setattr(model_api.app.state, "model_key", "random_forest", raising=False)
    client = TestClient(model_api.app)
    payload = {"rows": [{column: 10 for column in COLUMNS}]}
    assert client.post(f"/predict/horizons/{hours}", json=payload).status_code == 401
    response = client.post(f"/predict/horizons/{hours}", json=payload,
                           headers={"X-Model-API-Key": "test-model-key"})
    assert response.status_code == 200
    assert response.json()["predictions"] == model.predict(payload["rows"])


def test_comparison_uses_one_station_snapshot_even_if_live_state_advances(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from app import main

    live = RealtimeState()
    live.session_id = "replay"
    live.last_sequence = 25
    live.buffers["X"].extend({"pm25": 30} for _ in range(25))
    keys = list(main.MODEL_LABELS)
    models = {key: SimpleNamespace(model_version=key) for key in keys}
    state = SimpleNamespace(state=live, model=models[keys[0]],
                            alternative_models=models.copy(), alternative_locks={})
    monkeypatch.setattr(main, "app", SimpleNamespace(state=state))
    monkeypatch.setattr(main, "configured_model_keys", lambda: keys)
    monkeypatch.setattr(main, "default_model_key", lambda: keys[0])

    def predict(snapshot, model, horizon):
        live.last_sequence = 30
        assert snapshot.last_sequence == 25
        assert list(snapshot.buffers) == ["X"]
        snapshot.forecasts["X"] = {
            "station": "X", "source_session_id": "replay", "source_sequence": snapshot.last_sequence,
            "forecast_time": "2016-09-01T01:00:00", "horizon_hours": horizon,
            "observed_pm25": 30, "predicted_pm25": 28, "model_version": model.model_version,
        }

    monkeypatch.setattr(RealtimeState, "predict", predict)
    result = asyncio.run(main.comparison("X", {}))
    assert not result["unavailable"]
    assert [row["model_version"] for row in result["items"]] == [*keys, "persistence"]
    assert result["items"][-1]["predicted_pm25"] == 30
    assert all(row["source_sequence"] == 25 for row in result["items"])


def test_threshold_report_separates_horizons_and_ignores_unmatched():
    replay = ReplayVerification()
    for index, (prediction, actual) in enumerate([(90, 100), (90, 75), (75, 80), (10, 40), (90, None)]):
        target = datetime(2016, 9, 1, index).isoformat()
        for horizon in (3, 6):
            replay.add([{"source_session_id": "a", "station": "X", "forecast_time": target,
                         "model_version": "persistence", "horizon_hours": horizon,
                         "predicted_pm25": prediction}])
        if actual is not None:
            replay.observe("a", "X", target, actual)
    for horizon in (3, 6):
        assert replay.threshold_report("a", "X", horizon, 75) == [{
            "model_version": "persistence", "label": "persistence", "matched": 4,
            "hits": 1, "false_alarms": 1, "misses": 1, "correct_negatives": 1,
        }]


def test_diagnostics_counts_missing_hours_separately_from_missing_readings():
    from app.station_diagnostics import station_diagnostics

    rows = [
        {"source_datetime": "2016-09-01T01:00", "pm25": 10},
        {"source_datetime": "2016-09-01T03:00", "pm25": 20},
        {"source_datetime": "2016-09-01T03:00", "pm25": None},
    ]
    report, = station_diagnostics({"X": rows})
    assert report["duplicates"] == report["missing_hours"] == report["missing_pm25"] == 1
    assert report["last_25_present"] == 2
    assert report["last_25_valid"] == 1


def test_demo_hides_answer_until_reveal_and_serves_fixed_predictions():
    from app.main import demo_case, list_demo_cases

    cases = list_demo_cases("Aotizhongxin", "3", {})
    assert len(cases) == 6
    first = demo_case(cases[0]["id"], False, {})
    reveal = demo_case(cases[0]["id"], True, {})
    assert "actual_pm25" not in first
    assert reveal["actual_pm25"] >= 0
    assert first["predictions"] == reveal["predictions"]
    assert len(first["predictions"]) == 3


@pytest.mark.parametrize("hours", [3, 6])
def test_random_forest_horizon_is_served(monkeypatch, hours):
    from app.horizons import load_horizon_forests

    forest = load_horizon_forests()[hours]
    monkeypatch.setenv("MODEL_API_TOKEN", "test-model-key")
    monkeypatch.setattr(model_api.app.state, "horizon_forests", {hours: forest}, raising=False)
    monkeypatch.setattr(model_api.app.state, "model_key", "random_forest", raising=False)
    rows = [{column: 10 for column in COLUMNS}]
    response = TestClient(model_api.app).post(
        f"/predict/horizons/{hours}?method=random_forest", json={"rows": rows},
        headers={"X-Model-API-Key": "test-model-key"},
    )
    assert response.status_code == 200
    assert response.json()["predictions"] == forest.predict(rows)
    assert response.json()["model_version"].startswith(f"random-forest-{hours}h-")
