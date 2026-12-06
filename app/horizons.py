"""Feature contract and inference for the independent direct-horizon models."""
import hashlib
import json
from pathlib import Path

import numpy as np

HORIZONS = (3, 6)
COLUMNS = (
    "pm25", "pm10", "no2", "temperature", "pressure", "wind_speed",
    "hour_sin", "hour_cos", "pm25_lag_1", "pm25_lag_3", "pm25_lag_6",
    "pm25_lag_24", "pm25_roll_mean_6", "pm25_roll_mean_24",
)
ARTIFACT = Path(__file__).resolve().parents[1] / "artifacts/direct_horizons.json"

FOREST_ARTIFACT = ARTIFACT.with_name("direct_forests.joblib")
CASES_ARTIFACT = ARTIFACT.with_name("forecast_demo_cases.json")


class HorizonForest:
    feature_columns = COLUMNS

    def __init__(self, horizon, bundle, version):
        self.parameters = bundle[horizon]
        self.model_version = f"random-forest-{horizon}h-{version}"
        self.metrics = self.parameters["test"]

    def predict(self, rows):
        if not rows:
            return []
        values = np.asarray([[row[key] for key in COLUMNS] for row in rows], dtype=float)
        if not np.isfinite(values).all():
            raise ValueError("Feature values must be finite.")
        return np.maximum(self.parameters["model"].predict(values), 0).tolist()


def load_horizon_forests():
    import joblib

    with FOREST_ARTIFACT.open("rb") as artifact:
        version = hashlib.file_digest(artifact, "sha256").hexdigest()[:12]
        artifact.seek(0)
        bundle = joblib.load(artifact)
    return {hours: HorizonForest(hours, bundle, version) for hours in HORIZONS}


class HorizonModel:
    feature_columns = COLUMNS

    def __init__(self, horizon, path=ARTIFACT):
        raw = path.read_bytes()
        self.parameters = json.loads(raw)["horizons"][str(horizon)]
        self.model_version = f"ridge-{horizon}h-{hashlib.sha256(raw).hexdigest()[:12]}"
        self.metrics = self.parameters["test"]

    def predict(self, rows):
        if not rows:
            return []
        values = np.asarray([[row[key] for key in COLUMNS] for row in rows], dtype=float)
        if not np.isfinite(values).all():
            raise ValueError("Feature values must be finite.")
        p = self.parameters
        result = ((values - p["mean"]) / p["scale"]) @ p["coef"] + p["intercept"]
        return np.maximum(result, 0).tolist()
