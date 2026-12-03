import httpx
from app.remote_model import RemoteModelService


def test_remote_model_checks_identity_and_sends_service_token(monkeypatch):
    calls = []
    def fake_get(url, **kwargs):
        calls.append(("get", url, kwargs))
        return httpx.Response(200, json={
            "model_key": "random_forest",
            "model_version": "rf-v1",
            "feature_columns": ["station", "value"],
            "metrics": {},
        })
    def fake_post(url, **kwargs):
        calls.append(("post", url, kwargs))
        return httpx.Response(200, json={
            "model_key": "random_forest",
            "model_version": "rf-v1",
            "predictions": [8.0],
        })
    monkeypatch.setattr("app.remote_model.httpx.get", fake_get)
    monkeypatch.setattr("app.remote_model.httpx.post", fake_post)
    model = RemoteModelService("https://model.example/", "test-token", "random_forest")
    assert model.predict([{"station": "A", "value": 1.0}]) == [8.0]
    assert calls[0][2]["headers"]["X-Model-API-Key"] == "test-token"
    assert calls[1][2]["headers"]["X-Model-API-Key"] == "test-token"


def test_remote_model_refreshes_metadata_after_independent_deploy(monkeypatch):
    versions = iter(("rf-v1", "rf-v2"))

    def metadata(*args, **kwargs):
        version = next(versions)
        return httpx.Response(200, json={
            "model_key": "random_forest",
            "model_version": version,
            "metrics": {"version": version},
        })

    monkeypatch.setattr("app.remote_model.httpx.get", metadata)
    monkeypatch.setattr("app.remote_model.httpx.post", lambda *args, **kwargs: httpx.Response(
        200, json={
            "model_key": "random_forest",
            "model_version": "rf-v2",
            "predictions": [8.0],
        },
    ))
    model = RemoteModelService("https://model.example", "test-token", "random_forest")

    assert model.predict([{"station": "A"}]) == [8.0]
    assert model.model_version == "rf-v2"
    assert model.metrics == {"version": "rf-v2"}
