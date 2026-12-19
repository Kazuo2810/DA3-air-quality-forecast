import asyncio
import hashlib
import json
import logging
import os
from time import perf_counter
from contextlib import asynccontextmanager
from collections import deque
from datetime import datetime, timezone
from functools import lru_cache

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal

from . import admin
from .config import *
from .remote_model import RemoteModelService, RemoteHorizon
from .state import RealtimeState
from .consumer import consume, store_forecasts
from .forecast_history import ForecastHistory
from .auth import router as auth_router, current_user
from .database import Database
from .users import UserStore
from .telemetry import RequestMetrics
from .station_diagnostics import station_diagnostics
from .horizons import ARTIFACT, CASES_ARTIFACT


MODEL_LABELS = {
    "random_forest": "Random Forest",
    "voting": "Voting Ensemble",
    "stacking": "Stacking Ensemble",
}


def configured_model_keys():
    urls = json.loads(os.getenv("DA3_MODEL_API_URLS", "").strip() or "{}")
    return [key for key in MODEL_LABELS if urls.get(key)]


def default_model_key():
    return os.getenv("DA3_MODEL_KEY", "random_forest").strip().lower()


def load_forecast_model(model_key=None):
    urls_raw = os.getenv("DA3_MODEL_API_URLS", "").strip()
    if urls_raw:
        urls = json.loads(urls_raw)
        tokens = json.loads(os.getenv("DA3_MODEL_API_TOKENS", "{}"))
        model_key = model_key or default_model_key()
        url = urls.get(model_key)
        token = tokens.get(model_key)
        if not url or not token:
            raise RuntimeError(f"DA3 Model API mapping/token missing for {model_key}")
        remote = RemoteModelService(url, token, model_key)
        return remote, remote.model_version

    if os.getenv("DA3_REQUIRE_REMOTE", "0").strip().lower() in {"1", "true", "yes"}:
        raise RuntimeError("DA3_REQUIRE_REMOTE is enabled but no Model API mapping is configured.")

    from .model_service import ModelService

    path = MODEL_PATH
    key = model_key or default_model_key()
    if "MODEL_PATH" not in os.environ and key in MODEL_LABELS and (model_key or not path.is_file()):
        path = ROOT / "artifacts" / "models" / f"{key}.joblib"
    local = ModelService(path, FEATURE_COLUMNS_PATH, METRICS_PATH)
    with path.open("rb") as artifact:
        digest = hashlib.file_digest(artifact, "sha256").hexdigest()[:12]
    local.model_version = f"{MODEL_VERSION}-{digest}"
    return local, local.model_version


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
    app.state.database = Database()
    await asyncio.to_thread(app.state.database.initialize)
    app.state.users = UserStore(app.state.database)
    app.state.history = ForecastHistory(app.state.database)
    app.state.state = RealtimeState(BUFFER_HOURS)
    app.state.alternative_models = {}
    app.state.alternative_forecasts = {}
    app.state.alternative_locks = {key: asyncio.Lock() for key in configured_model_keys()}
    app.state.task = asyncio.create_task(run_forecaster(app))
    try:
        yield
    finally:
        app.state.task.cancel()
        try:
            await app.state.task
        except asyncio.CancelledError:
            pass
        for model in (app.state.model, *app.state.alternative_models.values()):
            if isinstance(model, RemoteModelService):
                await asyncio.to_thread(model.close)
        await asyncio.to_thread(app.state.database.close)


app = FastAPI(
    title="DA3 Air Quality Forecast API",
    version="1.0.0",
    lifespan=lifespan,
)
request_metrics = RequestMetrics()


@app.middleware("http")
async def measure_requests(request: Request, call_next):
    started = perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    finally:
        route = getattr(request.scope.get("route"), "path", "unmatched")
        request_metrics.record(route, status_code, (perf_counter() - started) * 1000)

app.mount(
    "/static",
    StaticFiles(directory="dashboard/static"),
    name="static",
)
templates = Jinja2Templates(directory="dashboard/templates")
app.include_router(auth_router)
app.include_router(admin.router)


DASHBOARD_PAGES = {
    "/": ("about", "Giới thiệu"),
    "/forecast": ("forecast", "Dự báo thời gian thực"),
    "/history": ("history", "Lịch sử dự báo"),
    "/evaluation": ("evaluation", "Đánh giá mô hình"),
}


@app.get("/guest", response_class=HTMLResponse)
@app.get("/guest/forecast", response_class=HTMLResponse)
@app.get("/guest/evaluation", response_class=HTMLResponse)
@app.get("/", response_class=HTMLResponse)
@app.get("/history", response_class=HTMLResponse)
@app.get("/evaluation", response_class=HTMLResponse)
@app.get("/forecast", response_class=HTMLResponse)
async def dashboard(request: Request, response: Response):
    guest = request.url.path.startswith("/guest")
    try:
        user = {"name": "Khách"} if guest else await current_user(request, response)
    except HTTPException as exc:
        if exc.status_code == 401:
            if request.url.path == "/":
                return RedirectResponse("/guest", status_code=303)
            return RedirectResponse("/login", status_code=303)
        raise
    page, title = DASHBOARD_PAGES[request.url.path.removeprefix("/guest") or "/"]
    return templates.TemplateResponse(request=request, name="index.html", context={
        "guest": guest,
        "page": page,
        "local_user_id": user.get("id", ""),
        "account_name": user.get("username") or user.get("name") or "Tài khoản DA3",
        "is_admin": user.get("is_admin") is True,
        "title": title,
        "model_options": [(key, MODEL_LABELS[key]) for key in configured_model_keys()],
        "default_model": default_model_key(),
    })


@app.get("/about", include_in_schema=False)
def about_alias():
    return RedirectResponse("/", status_code=307)


@app.get("/health")
def health():
    return {
        "status": "ok",
        "model_loaded": app.state.model is not None,
        "model_error": app.state.model_error,
        "database_ready": getattr(app.state, "database", None) is not None and app.state.database.pool is not None,
        "database_runtime_provisioned": getattr(getattr(app.state, "database", None), "runtime_provisioned", False),
        "database_runtime_isolated": getattr(getattr(app.state, "database", None), "runtime_isolated", False),
        "forecast_activity_status": getattr(getattr(app.state, "database", None), "forecast_activity_status", "unavailable"),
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


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    station: str | None = Field(default=None, max_length=100)
    model_key: Literal["random_forest", "voting", "stacking"] = "random_forest"


@app.get("/api/v1/preferences")
def preferences(user: dict = Depends(current_user)):
    return app.state.users.preferences(user["id"])


@app.get("/api/v1/operations")
def operations(user: dict = Depends(current_user)):
    if not user.get("is_admin"):
        raise HTTPException(403, "Chỉ quản trị viên được xem số liệu vận hành.")
    database = app.state.database
    with database.connect() as connection:
        identity = dict(connection.execute(
            "SELECT current_database() AS database, current_user AS role"
        ).fetchone())
    return {"database": {**identity, **database.status(), "pool": database.pool.get_stats()},
            "requests": request_metrics.summary(), "sample_window": 512,
            "forecast": app.state.state.status()}


@app.put("/api/v1/preferences")
def save_preferences(payload: Preferences, request: Request, user: dict = Depends(current_user)):
    # Cookie-authenticated writes accept only same-origin browser requests.
    from .auth import PUBLIC_BASE_URL
    origin = request.headers.get("origin")
    if origin and origin.rstrip("/") != PUBLIC_BASE_URL.rstrip("/"):
        raise HTTPException(403, "Origin không được phép.")
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "Yêu cầu khác nguồn không được phép.")
    return app.state.users.save_preferences(user["id"], payload.station, payload.model_key)


@app.get("/api/v1/observations/latest")
def observations(user: dict = Depends(current_user)):
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "observations": [
            dict(v[-1]) for v in app.state.state.buffers.values() if v
        ],
    }


async def alternative_forecast(model_key, *, persist=True):
    if model_key not in app.state.alternative_locks:
        raise HTTPException(422, "Mô hình dự báo chưa được cấu hình.")
    async with app.state.alternative_locks[model_key]:
        source = app.state.state
        observation_id = (source.session_id, source.last_sequence, source.last_event_at)
        cached = app.state.alternative_forecasts.get(model_key)
        if cached and cached[0] == observation_id:
            return cached[1]
        if not any(len(rows) >= 25 for rows in source.buffers.values()):
            raise HTTPException(503, "Đang chờ đủ dữ liệu quan trắc.")

        snapshot = RealtimeState(BUFFER_HOURS)
        snapshot.buffers.update({station: deque(rows) for station, rows in source.buffers.items()})
        snapshot.session_id = source.session_id
        snapshot.last_sequence = source.last_sequence

        model = app.state.alternative_models.get(model_key)
        if model is None:
            try:
                model, _ = await asyncio.to_thread(load_forecast_model, model_key)
            except Exception as exc:
                raise HTTPException(503, "API mô hình tạm thời chưa sẵn sàng.") from exc
            app.state.alternative_models[model_key] = model
        await asyncio.to_thread(snapshot.predict, model, FORECAST_HORIZON)
        if not snapshot.forecasts:
            raise HTTPException(503, "Mô hình chưa trả được dự báo.")
        if not persist:
            return forecast_response(snapshot, model_key, model)
        await store_forecasts(snapshot, app.state.history)
        app.state.state.verification.add(
            row for row in snapshot.forecasts.values() if "source_session_id" in row
        )
        result = forecast_response(snapshot, model_key, model)
        app.state.alternative_forecasts[model_key] = (observation_id, result)
        return result


def forecast_response(state, model_key, model):
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "count": len(state.forecasts),
        "forecasts": list(state.forecasts.values()),
        "model": {
            "key": model_key,
            "label": MODEL_LABELS.get(model_key, model_key),
            "loaded": model is not None,
            "model_version": state.model_version,
            "metrics": model.metrics if model else {},
        },
    }


@app.get("/api/v1/forecasts/latest")
async def latest(model: str | None = Query(None), hours: Literal["1", "3", "6"] = "1",
                 user: dict = Depends(current_user)):
    if hours != "1":
        return await direct_forecast(int(hours))
    default_key = default_model_key()
    if model and model != default_key:
        return await alternative_forecast(model)
    return forecast_response(app.state.state, default_key, app.state.model)


def record_forecast_activity(user_id, forecast, model_version, hours):
    with app.state.database.connect() as db:
        db.execute("""
            INSERT INTO da3_forecast_activity
                (user_id, station, forecast_time, model_version, hours, predicted_pm25)
            VALUES (%s, %s, %s, %s, %s, %s)
        """, (user_id, forecast["station"], forecast["forecast_time"],
              model_version, hours, forecast["predicted_pm25"]))


@app.post("/api/v1/forecasts/refresh")
async def refresh_forecast(request: Request, model: str | None = Query(None),
                           hours: Literal["1", "3", "6"] = "1",
                           station: str = Query("", max_length=100),
                           user: dict = Depends(current_user)):
    origin = request.headers.get("origin")
    if (request.headers.get("X-DA3-Forecast-Request") != "1"
            or request.headers.get("sec-fetch-site") == "cross-site"
            or (origin and origin.rstrip("/") != admin.public_url().rstrip("/"))):
        raise HTTPException(403, "Yêu cầu cập nhật dự báo không hợp lệ.")
    result = await latest(model, hours, user)
    forecasts = result["forecasts"]
    forecast = next((row for row in forecasts if row["station"] == station), None)
    if not station and forecasts:
        forecast = min(forecasts, key=lambda row: row["station"])
    saved = False
    if forecast:
        version = result["model"]["model_version"] or result["model"]["key"]
        try:
            await asyncio.to_thread(record_forecast_activity, user["id"], forecast, version, int(hours))
            saved = True
        except (DatabaseError, PoolTimeout, RuntimeError) as exc:
            logging.getLogger(__name__).warning("DA3 forecast activity write failed: %s", type(exc).__name__)
    return {**result, "activity_saved": saved}


@app.get("/api/v1/forecasts/history/{station}")
def forecast_history(
    station: str,
    limit: int = Query(48, ge=1, le=200),
    through: datetime | None = None,
    model_version: str | None = Query(None, max_length=100),
    model_key: Literal["random_forest", "voting", "stacking"] | None = None,
    user: dict = Depends(current_user),
):
    history = app.state.history
    if not history.url:
        raise HTTPException(503, "Chưa cấu hình CSDL lịch sử DA3.")
    return {"items": history.latest(
        station, limit, through=through, model_version=model_version, model_key=model_key
    )}


@app.get("/api/v1/forecasts/{station}")
def station(station: str, user: dict = Depends(current_user)):
    if station not in app.state.state.forecasts:
        raise HTTPException(
            404,
            "Chưa có dự báo cho trạm này; hệ thống có thể đang warming_up.",
        )
    return app.state.state.forecasts[station]


def source_snapshot(source, station=None):
    snapshot = RealtimeState(BUFFER_HOURS)
    snapshot.session_id = source.session_id
    snapshot.last_sequence = source.last_sequence
    snapshot.last_event_at = source.last_event_at
    snapshot.buffers.update({
        name: deque(rows) for name, rows in source.buffers.items() if station is None or name == station
    })
    return snapshot


async def load_direct_model(hours, method="ridge"):
    if not os.getenv("DA3_MODEL_API_URLS", "").strip():
        from .horizons import HorizonModel

        return HorizonModel(hours) if method == "ridge" else local_horizon_forests()[hours]
    if default_model_key() == "random_forest" and app.state.model is not None:
        return RemoteHorizon(app.state.model, hours, method)
    async with app.state.alternative_locks.setdefault("random_forest", asyncio.Lock()):
        remote = app.state.alternative_models.get("random_forest")
        if remote is None:
            remote, _ = await asyncio.to_thread(load_forecast_model, "random_forest")
            app.state.alternative_models["random_forest"] = remote
    return RemoteHorizon(remote, hours, method)


@lru_cache(maxsize=1)
def local_horizon_forests():
    from .horizons import load_horizon_forests

    return load_horizon_forests()


async def direct_forecast(hours, *, persist=True):
    key = f"ridge-{hours}h"
    source = app.state.state
    lock = app.state.alternative_locks.setdefault(key, asyncio.Lock())
    async with lock:
        identity = (source.session_id, source.last_sequence, source.last_event_at)
        cached = app.state.alternative_forecasts.get(key)
        if cached and cached[0] == identity:
            return cached[1]
        snapshot = source_snapshot(source)
        try:
            model = await load_direct_model(hours)
        except RuntimeError as exc:
            raise HTTPException(503, "Model API dự báo xa đang khởi động.") from exc
        await asyncio.to_thread(snapshot.predict, model, hours)
        if not snapshot.forecasts:
            raise HTTPException(503, "Chưa đủ dữ liệu cho dự báo xa.")
        if persist:
            source.verification.add(snapshot.forecasts.values())
        result = forecast_response(snapshot, key, model)
        result["model"]["label"] = f"Ridge trực tiếp {hours} giờ"
        if persist:
            app.state.alternative_forecasts[key] = (identity, result)
        return result


@app.get("/api/v1/verification/{station}")
async def verification(station: str, hours: Literal["1", "3", "6"] = "1", target: datetime | None = None,
                 user: dict = Depends(current_user)):
    source = app.state.state
    return source.verification.report(source.session_id, station, int(hours), target)


@app.get("/api/v1/comparison/{station}")
async def comparison(station: str, user: dict = Depends(current_user),
                     hours: Literal["1", "3", "6"] = "1"):
    source = app.state.state
    snapshot = source_snapshot(source, station)
    if len(snapshot.buffers.get(station, ())) < 25:
        raise HTTPException(503, "Chưa đủ dữ liệu cho trạm.")
    keys = (configured_model_keys() or list(MODEL_LABELS)) if hours == "1" else ["ridge", "random_forest"]
    labels = MODEL_LABELS if hours == "1" else {"ridge": "Ridge trực tiếp", "random_forest": "Random Forest trực tiếp"}

    async def predict(key):
        result = source_snapshot(snapshot)
        if hours != "1":
            model = await load_direct_model(int(hours), key)
            await asyncio.to_thread(result.predict, model, int(hours))
            return result.forecasts.get(station)
        model = app.state.model if key == default_model_key() else None
        if model is None:
            async with app.state.alternative_locks.setdefault(key, asyncio.Lock()):
                model = app.state.alternative_models.get(key)
                if model is None:
                    model, _ = await asyncio.to_thread(load_forecast_model, key)
                    app.state.alternative_models[key] = model
        await asyncio.to_thread(result.predict, model, 1)
        return result.forecasts.get(station)

    results = await asyncio.gather(*(predict(key) for key in keys), return_exceptions=True)
    rows = []
    unavailable = []
    for key, row in zip(keys, results):
        if not isinstance(row, dict):
            unavailable.append(key)
            continue
        rows.append({**row, "label": labels[key]})
    if rows:
        baseline = {**rows[0], "model_version": "persistence", "label": "Giữ nguyên PM2.5",
                    "predicted_pm25": rows[0]["observed_pm25"]}
        rows.append(baseline)
        if user is not None:
            source.verification.add(rows)
    return {"items": rows, "unavailable": unavailable}


@app.get("/api/v1/stations/diagnostics")
async def diagnostics(user: dict = Depends(current_user)):
    source = app.state.state
    buffers = {station: tuple(rows) for station, rows in source.buffers.items()}
    return {"session": source.session_id, "stations": station_diagnostics(buffers)}


@app.get("/api/v1/evaluation/threshold/{station}")
async def threshold_evaluation(station: str, hours: Literal["1", "3", "6"] = "1",
                               threshold: float = Query(75, gt=0, le=1000),
                               user: dict = Depends(current_user)):
    source = app.state.state
    return {"session": source.session_id,
            "items": source.verification.threshold_report(source.session_id, station, int(hours), threshold)}


@lru_cache(maxsize=1)
def demo_cases():
    return json.loads(CASES_ARTIFACT.read_text(encoding="utf-8"))


@app.get("/api/v1/demo/cases")
def list_demo_cases(station: str, hours: Literal["3", "6"],
                    user: dict = Depends(current_user)):
    return [{"id": index, "observation_time": row["observation_time"]}
            for index, row in enumerate(demo_cases())
            if row["station"] == station and row["hours"] == int(hours)]


@app.get("/api/v1/demo/cases/{case_id}")
def demo_case(case_id: int, reveal: bool = False, user: dict = Depends(current_user)):
    cases = demo_cases()
    if not 0 <= case_id < len(cases):
        raise HTTPException(404, "Không tìm thấy lượt dự báo.")
    row = cases[case_id]
    result = {key: row[key] for key in ("station", "hours", "observation_time", "forecast_time")}
    result["predictions"] = [
        {"label": label, "pm25": row[key]}
        for label, key in (("Ridge", "ridge_pm25"), ("Random Forest", "forest_pm25"),
                           ("Giữ nguyên PM2.5", "observed_pm25"))
    ]
    if reveal:
        result["actual_pm25"] = row["actual_pm25"]
    return result


@app.get("/api/v1/evaluation/direct")
def direct_evaluation(user: dict = Depends(current_user)):
    data = json.loads(ARTIFACT.read_text(encoding="utf-8"))
    return {hours: entry["test"] for hours, entry in data["horizons"].items()}

# Public, read-only views. No account, preferences or activity writes.
@app.get("/api/guest/forecasts/latest")
async def guest_latest(model: str | None = None, hours: Literal["1", "3", "6"] = "1"):
    if hours != "1":
        return await direct_forecast(int(hours), persist=False)
    if model and model != default_model_key():
        return await alternative_forecast(model, persist=False)
    return forecast_response(app.state.state, default_model_key(), app.state.model)


@app.get("/api/guest/stations/diagnostics")
async def guest_diagnostics():
    return await diagnostics({})


@app.get("/api/guest/comparison/{station}")
async def guest_comparison(station: str, hours: Literal["1", "3", "6"] = "1"):
    return await comparison(station, None, hours)


@app.get("/api/guest/model/station-metrics")
def guest_metrics():
    return station_metrics({})


@app.get("/api/guest/demo/cases")
def guest_cases(station: str, hours: Literal["3", "6"]):
    return list_demo_cases(station, hours, {})


@app.get("/api/guest/demo/cases/{case_id}")
def guest_case(case_id: int, reveal: bool = False):
    return demo_case(case_id, reveal, {})


@app.get("/api/guest/evaluation/direct")
def guest_direct():
    return direct_evaluation({})


@app.get("/api/guest/evaluation/threshold/{station}")
async def guest_threshold(station: str, hours: Literal["1", "3", "6"] = "1",
                          threshold: float = Query(75, gt=0, le=1000)):
    return await threshold_evaluation(station, hours, threshold, {})
