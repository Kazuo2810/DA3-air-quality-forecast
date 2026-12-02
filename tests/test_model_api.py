from fastapi.testclient import TestClient
from app import model_api


class DummyModel:
    def predict(self, frame):
        return [12.5 for _ in range(len(frame))]


def setup_api(monkeypatch):
    monkeypatch.setenv("MODEL_API_TOKEN", "test-model-token")
    model_api.app.state.model = DummyModel()
    model_api.app.state.feature_columns = ["station", "value"]
    model_api.app.state.model_key = "random_forest"
    model_api.app.state.model_version = "test-version"
    model_api.app.state.metrics = {}


def test_model_api_health_and_service_auth(monkeypatch):
    setup_api(monkeypatch)
    client = TestClient(model_api.app)
    assert client.get("/health").status_code == 200
    payload = {"rows": [{"station": "A", "value": 1.0}]}
    assert client.post("/predict/batch", json=payload).status_code == 401
    response = client.post(
        "/predict/batch",
        json=payload,
        headers={"X-Model-API-Key": "test-model-token"},
    )
    assert response.status_code == 200
    assert response.json()["predictions"] == [12.5]
    assert response.json()["model_key"] == "random_forest"


def test_model_api_rejects_missing_service_secret(monkeypatch):
    setup_api(monkeypatch)
    monkeypatch.delenv("MODEL_API_TOKEN", raising=False)
    client = TestClient(model_api.app)
    response = client.post(
        "/predict/batch",
        json={"rows": [{"station": "A", "value": 1.0}]},
        headers={"X-Model-API-Key": "anything"},
    )
    assert response.status_code == 503
