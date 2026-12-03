import asyncio
from types import SimpleNamespace

import pytest

from app import main


def test_alternative_model_reuses_observations_without_switching_default(monkeypatch):
    source = main.RealtimeState(48, "forest-v1")
    source.session_id = "session-a"
    source.last_sequence = 25
    source.buffers["Station"].extend({"pm25": 10} for _ in range(25))
    source.forecasts["Station"] = {"model_version": "forest-v1"}

    async def exercise():
        fake_app = SimpleNamespace(state=SimpleNamespace(
            state=source, alternative_locks={"voting": asyncio.Lock()},
            alternative_models={}, alternative_forecasts={}, history=None,
        ))
        monkeypatch.setattr(main, "app", fake_app)
        calls = []

        def load(key):
            assert key == "voting"
            return SimpleNamespace(metrics={}, model_version="voting-v1"), "voting-v1"

        def predict(snapshot, model, horizon):
            calls.append(snapshot.last_sequence)
            assert snapshot.buffers["Station"] is not source.buffers["Station"]
            snapshot.model_version = model.model_version
            snapshot.forecasts["Station"] = {"model_version": model.model_version}

        monkeypatch.setattr(main, "load_forecast_model", load)
        monkeypatch.setattr(main.RealtimeState, "predict", predict)

        with pytest.raises(main.HTTPException) as error:
            await main.alternative_forecast("stacking")
        assert error.value.status_code == 422
        first, second = await asyncio.gather(
            main.alternative_forecast("voting"), main.alternative_forecast("voting")
        )
        assert first == second
        assert first["forecasts"] == [{"model_version": "voting-v1"}]
        assert calls == [25]
        source.last_sequence = 26
        await main.alternative_forecast("voting")
        assert calls == [25, 26]
        assert source.forecasts["Station"]["model_version"] == "forest-v1"

    asyncio.run(exercise())
