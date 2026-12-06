"""Independent, service-authenticated DA3 model inference API."""
from contextlib import asynccontextmanager
import hashlib
import hmac
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Literal

import joblib
import numpy as np
import pandas as pd
from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from .model_release import release_paths
from .horizons import HorizonModel, HORIZONS, load_horizon_forests

ROOT = Path(__file__).resolve().parents[1]
ALLOWED_MODELS = {"random_forest", "voting", "stacking"}
MODEL_KEY = os.getenv("MODEL_KEY", "random_forest").strip().lower()
MODEL_PATH = Path(os.getenv("MODEL_ARTIFACT_PATH", str(ROOT / "artifacts" / "models" / f"{MODEL_KEY}.joblib")))
FEATURES_PATH = ROOT / "artifacts" / "feature_columns.json"
METRICS_PATH = ROOT / "artifacts" / "metrics.json"
MODEL_VERSION = os.getenv("MODEL_VERSION", "da3-ensemble-v1")


class BatchPayload(BaseModel):
    rows: list[dict[str, Any]] = Field(min_length=1, max_length=500)


class SinglePayload(BaseModel):
    row: dict[str, Any]


def require_service_auth(x_model_api_key: str = Header(default="", alias="X-Model-API-Key")):
    expected = os.getenv("MODEL_API_TOKEN", "").strip()
    if not expected:
        raise HTTPException(503, "DA3 Model API service authentication is not configured.")
    if not x_model_api_key or not hmac.compare_digest(x_model_api_key, expected):
        raise HTTPException(401, "Invalid DA3 Model API service credential.")


@asynccontextmanager
async def lifespan(app: FastAPI):
    if MODEL_KEY not in ALLOWED_MODELS:
        raise RuntimeError(f"Unsupported MODEL_KEY: {MODEL_KEY}")
    model_metrics = MODEL_PATH.with_suffix(".metrics.json")
    bundled = (MODEL_PATH, FEATURES_PATH, model_metrics if model_metrics.is_file() else METRICS_PATH)
    with tempfile.TemporaryDirectory(prefix="da3-model-") as scratch:
        model_path, features_path, metrics_path = release_paths(MODEL_KEY, Path(scratch)) or bundled
        if not model_path.is_file() or not features_path.is_file():
            raise RuntimeError(f"Model artifact or feature schema is missing for {MODEL_KEY}")
        app.state.model = joblib.load(model_path)
        app.state.feature_columns = json.loads(features_path.read_text(encoding="utf-8"))
        app.state.metrics = json.loads(metrics_path.read_text(encoding="utf-8")) if metrics_path.is_file() else {}
        with model_path.open("rb") as artifact:
            digest = hashlib.file_digest(artifact, "sha256").hexdigest()[:12]
    app.state.horizon_forests = load_horizon_forests() if MODEL_KEY == "random_forest" else {}
    app.state.horizons = {hours: HorizonModel(hours) for hours in HORIZONS} if MODEL_KEY == "random_forest" else {}
    app.state.model_key = MODEL_KEY
    app.state.model_version = f"{MODEL_VERSION}-{MODEL_KEY}-{digest}"
    yield


app = FastAPI(title="DA3 Air Quality Model API", version="1.0.0", lifespan=lifespan)


@app.get("/health")
def health():
    return {
        "status": "ok",
        "model_loaded": getattr(app.state, "model", None) is not None,
        "model_key": getattr(app.state, "model_key", MODEL_KEY),
        "model_version": getattr(app.state, "model_version", None),
    }


@app.get("/model", dependencies=[Depends(require_service_auth)])
def model_info():
    if getattr(app.state, "model", None) is None:
        raise HTTPException(503, "Model is not loaded.")
    return {
        "model_key": app.state.model_key,
        "model_version": app.state.model_version,
        "feature_columns": app.state.feature_columns,
        "metrics": app.state.metrics,
    }


@app.post("/predict/batch", dependencies=[Depends(require_service_auth)])
def predict_batch(payload: BatchPayload):
    if getattr(app.state, "model", None) is None:
        raise HTTPException(503, "Model is not loaded.")
    required = app.state.feature_columns
    for row in payload.rows:
        missing = [column for column in required if column not in row]
        if missing:
            raise HTTPException(422, f"Missing required feature columns: {missing}")
    frame = pd.DataFrame(payload.rows).reindex(columns=required)
    for column in required:
        if column != "station":
            frame[column] = pd.to_numeric(frame[column], errors="coerce")
    numeric = frame.drop(columns=["station"], errors="ignore").to_numpy(dtype=float)
    if frame.isna().any().any() or not np.isfinite(numeric).all():
        raise HTTPException(422, "Feature values must be finite and complete.")
    try:
        predictions = app.state.model.predict(frame)
        values = [max(0.0, float(value)) for value in predictions]
    except Exception as exc:
        # Bounded diagnostic for Gateway troubleshooting; never include credentials.
        detail = f"Model inference failed ({type(exc).__name__}): {str(exc)[:300]}"
        raise HTTPException(422, detail) from None
    return {
        "model_key": app.state.model_key,
        "model_version": app.state.model_version,
        "predictions": values,
    }


@app.post("/predict", dependencies=[Depends(require_service_auth)])
def predict(payload: SinglePayload):
    result = predict_batch(BatchPayload(rows=[payload.row]))
    return {
        "model_key": result["model_key"],
        "model_version": result["model_version"],
        "prediction": result["predictions"][0],
    }


@app.get("/evaluation", dependencies=[Depends(require_service_auth)])
def evaluation():
    """Return held-out validation and test metrics for this model only."""
    if getattr(app.state, "model", None) is None:
        raise HTTPException(503, "Model is not loaded.")
    metrics = app.state.metrics or {}
    validation = next(
        (item for item in metrics.get("validation", [])
         if item.get("model") == app.state.model_key),
        None,
    )
    test = next(
        (item for item in metrics.get("test_by_model", [])
         if item.get("model") == app.state.model_key),
        metrics.get("test") if metrics.get("selected_model") == app.state.model_key else None,
    )
    return {
        "model_key": app.state.model_key,
        "model_version": app.state.model_version,
        "dataset": metrics.get("dataset"),
        "target": metrics.get("target", "PM2.5 at t+1 hour"),
        "horizon_hours": metrics.get("horizon_hours", 1),
        "validation": validation,
        "test": test,
    }


@app.post("/predict/horizons/{hours}", dependencies=[Depends(require_service_auth)])
def predict_horizon(hours: Literal["3", "6"], payload: BatchPayload,
                    method: Literal["ridge", "random_forest"] = "ridge"):
    models = "horizon_forests" if method == "random_forest" else "horizons"
    model = getattr(app.state, models, {}).get(int(hours))
    if model is None:
        raise HTTPException(404, "This Model API does not serve direct horizons.")
    try:
        values = model.predict(payload.rows)
    except (TypeError, ValueError, KeyError):
        raise HTTPException(422, "Invalid direct-horizon features.") from None
    return {"model_key": app.state.model_key, "model_version": model.model_version,
            "predictions": values, "metrics": model.metrics}
