import asyncio
import hashlib
import json
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .config import *
from .model_service import ModelService
from .remote_model import RemoteModelService
from .state import RealtimeState
from .consumer import consume
from .forecast_history import ForecastHistory
from .auth import router as auth_router, current_user


def load_forecast_model():
    urls_raw = os.getenv("DA3_MODEL_API_URLS", "").strip()
    if urls_raw:
        urls = json.loads(urls_raw)
        tokens = json.loads(os.getenv("DA3_MODEL_API_TOKENS", "{}"))
        model_key = os.getenv("DA3_MODEL_KEY", "random_forest").strip().lower()
        url = urls.get(model_key)
        token = tokens.get(model_key)
        if not url or not token:
            raise RuntimeError(f"DA3 Model API mapping/token missing for {model_key}")
        remote = RemoteModelService(url, token, model_key)
        return remote, remote.model_version

    if os.getenv("DA3_REQUIRE_REMOTE", "0").strip().lower() in {"1", "true", "yes"}:
        raise RuntimeError("DA3_REQUIRE_REMOTE is enabled but no Model API mapping is configured.")

    local = ModelService(MODEL_PATH, FEATURE_COLUMNS_PATH, METRICS_PATH)
    with MODEL_PATH.open("rb") as artifact:
        digest = hashlib.file_digest(artifact, "sha256").hexdigest()[:12]
    return local, f"{MODEL_VERSION}-{digest}"


async def run_forecaster(app):
    while app.state.model is None:
        try:
            model, version = await asyncio.to_thread(load_forecast_model)
        except Exception as exc:
            app.state.model_error = f"{type(exc).__name__}: {exc}"
            await asyncio.sleep(10)
        else:
            app.state.model = model
            app.state.state.model_version = version
            app.state.model_error = None

    await consume(app.state.state, app.state.model, FORECAST_HORIZON, app.state.history)


@asynccontextmanager
async def lifespan(app):
    app.state.model = None
    app.state.model_error = None
    app.state.history = ForecastHistory()
    await asyncio.to_thread(app.state.history.initialize)
    app.state.state = RealtimeState(BUFFER_HOURS)
    app.state.task = asyncio.create_task(run_forecaster(app))
    yield

    app.state.task.cancel()
    try:
        await app.state.task
    except asyncio.CancelledError:
        pass


app = FastAPI(
    title="DA3 Air Quality Forecast API",
    version="1.0.0",
    lifespan=lifespan,
)

app.mount(
    "/static",
    StaticFiles(directory="dashboard/static"),
    name="static",
)
templates = Jinja2Templates(directory="dashboard/templates")
app.include_router(auth_router)


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request, response: Response):
    try:
        await current_user(request, response)
    except HTTPException as exc:
        if exc.status_code == 401:
            return RedirectResponse("/login", status_code=303)
        raise
    return templates.TemplateResponse(request=request, name="index.html")


@app.get("/health")
def health():
    return {
        "status": "ok",
        "model_loaded": app.state.model is not None,
        "model_error": app.state.model_error,
        **app.state.state.status(),
    }


@app.get("/api/v1/model")
def model_info(user: dict = Depends(current_user)):
    m = app.state.model
    return {
        "loaded": m is not None,
        "model_version": app.state.state.model_version,
        "error": app.state.model_error,
        "feature_count": len(m.feature_columns) if m else 0,
        "metrics": m.metrics if m else {},
    }


@app.get("/api/v1/model/evaluation")
def model_evaluation(user: dict = Depends(current_user)):
    """Expose the active remote model's held-out evaluation through the Gateway."""
    model = app.state.model
    if model is None:
        raise HTTPException(503, app.state.model_error or "Model is not loaded.")
    metrics = model.metrics or {}
    model_key = getattr(model, "model_key", metrics.get("selected_model", "configured_model"))
    validation = next(
        (item for item in metrics.get("validation", [])
         if item.get("model") == model_key),
        None,
    )
    test = next(
        (item for item in metrics.get("test_by_model", [])
         if item.get("model") == model_key),
        metrics.get("test") if metrics.get("selected_model") == model_key else None,
    )
    return {
        "model_key": model_key,
        "model_version": app.state.state.model_version,
        "dataset": metrics.get("dataset"),
        "target": metrics.get("target", "PM2.5 at t+1 hour"),
        "horizon_hours": metrics.get("horizon_hours", 1),
        "validation": validation,
        "test": test,
    }


@app.get("/ready")
def ready():
    """Prediction readiness, separate from process liveness and buffer warming."""
    state = app.state.state.status()
    model_ready = app.state.model is not None
    forecast_ready = bool(app.state.state.forecasts)
    source_ready = state["consumer_connected"]
    last_event = state.get("last_event_at")
    fresh = False
    if last_event:
        try:
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(last_event)).total_seconds()
            fresh = 0 <= age <= 300
        except (ValueError, TypeError):
            pass
    healthy = model_ready and forecast_ready and source_ready and fresh and not state.get("last_error")
    return JSONResponse(status_code=200 if healthy else 503, content={
        "status": "ready" if healthy else "not_ready",
        "model_loaded": model_ready, "forecasts_available": forecast_ready,
        "consumer_connected": source_ready, "observations_fresh": fresh,
        "model_version": app.state.state.model_version,
        "state": state["state"],
    })


@app.get("/api/v1/model/station-metrics")
def station_metrics(user: dict = Depends(current_user)):
    path = METRICS_PATH.with_name("metrics_by_station.json")
    if not path.is_file():
        return {"items": []}
    return {"items": json.loads(path.read_text(encoding="utf-8"))}


@app.get("/api/v1/status")
def status(user: dict = Depends(current_user)):
    return app.state.state.status()


@app.get("/api/v1/observations/latest")
def observations(user: dict = Depends(current_user)):
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "observations": [
            dict(v[-1]) for v in app.state.state.buffers.values() if v
        ],
    }


@app.get("/api/v1/forecasts/latest")
def latest(user: dict = Depends(current_user)):
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "count": len(app.state.state.forecasts),
        "forecasts": list(app.state.state.forecasts.values()),
    }


@app.get("/api/v1/forecasts/history/{station}")
def forecast_history(
    station: str,
    limit: int = Query(48, ge=1, le=200),
    through: datetime | None = None,
    model_version: str | None = Query(None, max_length=100),
    user: dict = Depends(current_user),
):
    history = app.state.history
    if not history.url:
        raise HTTPException(503, "Chưa cấu hình CSDL lịch sử DA3.")
    return {"items": history.latest(station, limit, through=through, model_version=model_version)}


@app.get("/api/v1/forecasts/{station}")
def station(station: str, user: dict = Depends(current_user)):
    if station not in app.state.state.forecasts:
        raise HTTPException(
            404,
            "Chưa có dự báo cho trạm này; hệ thống có thể đang warming_up.",
        )
    return app.state.state.forecasts[station]
