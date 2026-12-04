import httpx
from app.remote_model import RemoteModelService


def test_remote_model_checks_identity_and_sends_service_token():
    calls = []
    def fake_get(request):
        calls.append(request)
        return httpx.Response(200, json={
            "model_key": "random_forest",
            "model_version": "rf-v1",
            "feature_columns": ["station", "value"],
            "metrics": {},
        })
    def fake_post(request):
        calls.append(request)
        return httpx.Response(200, json={
            "model_key": "random_forest",
            "model_version": "rf-v1",
            "predictions": [8.0],
        })
    transport = httpx.MockTransport(lambda request: fake_get(request) if request.method == "GET" else fake_post(request))
    model = RemoteModelService("https://model.example/", "test-token", "random_forest", transport)
    try:
        assert model.predict([{"station": "A", "value": 1.0}]) == [8.0]
        assert [request.url.path for request in calls] == ["/model", "/predict/batch"]
        assert all(request.headers["X-Model-API-Key"] == "test-token" for request in calls)
    finally:
        model.close()


def test_remote_model_refreshes_metadata_after_independent_deploy():
    versions = iter(("rf-v1", "rf-v2"))

    def metadata(*args, **kwargs):
        version = next(versions)
        return httpx.Response(200, json={
            "model_key": "random_forest",
            "model_version": version,
            "metrics": {"version": version},
        })

    def handle(request):
        if request.method == "GET":
            return metadata()
        return httpx.Response(200, json={
            "model_key": "random_forest",
            "model_version": "rf-v2",
            "predictions": [8.0],
        })

    model = RemoteModelService("https://model.example", "test-token", "random_forest", httpx.MockTransport(handle))
    try:
        assert model.predict([{"station": "A"}]) == [8.0]
        assert model.model_version == "rf-v2"
        assert model.metrics == {"version": "rf-v2"}
    finally:
        model.close()
