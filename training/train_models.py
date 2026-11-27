from pathlib import Path
import json
import sys

import joblib
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.preprocessing import OneHotEncoder
from sklearn.pipeline import Pipeline
from sklearn.ensemble import (
    RandomForestRegressor,
    ExtraTreesRegressor,
    HistGradientBoostingRegressor,
    VotingRegressor,
    StackingRegressor,
)
from sklearn.linear_model import Ridge
from sklearn.model_selection import TimeSeriesSplit
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.feature_builder import FEATURE_COLUMNS

DATA = ROOT / "data" / "processed" / "training_features.parquet"
OUT = ROOT / "artifacts"


def score(name, model, x, y):
    prediction = model.predict(x)
    return {
        "model": name,
        "mae": float(mean_absolute_error(y, prediction)),
        "rmse": float(mean_squared_error(y, prediction) ** 0.5),
        "r2": float(r2_score(y, prediction)),
    }


def main():
    if not DATA.exists():
        raise FileNotFoundError(
            f"Training data not found at {DATA}. "
            "Run training/prepare_training_data.py first."
        )

    data = pd.read_parquet(DATA).sort_values(
        ["source_datetime", "station"]
    )
    timestamps = pd.to_datetime(data["source_datetime"])

    train = data[timestamps <= pd.Timestamp("2015-12-31 23:00")]
    validation = data[
        (timestamps > pd.Timestamp("2015-12-31 23:00"))
        & (timestamps <= pd.Timestamp("2016-08-31 23:00"))
    ]
    test = data[timestamps > pd.Timestamp("2016-08-31 23:00")]

    if min(len(train), len(validation), len(test)) == 0:
        raise ValueError(
            "A chronological train/validation/test split is empty. "
            "Check the dataset timestamps."
        )

    preprocessor = ColumnTransformer(
        [
            (
                "station",
                OneHotEncoder(handle_unknown="ignore", sparse_output=False),
                ["station"],
            ),
            (
                "numeric",
                "passthrough",
                [column for column in FEATURE_COLUMNS if column != "station"],
            ),
        ]
    )

    random_forest = RandomForestRegressor(
        n_estimators=300,
        max_depth=24,
        min_samples_leaf=2,
        max_features=0.7,
        n_jobs=-1,
        random_state=42,
    )
    extra_trees = ExtraTreesRegressor(
        n_estimators=300,
        max_depth=24,
        min_samples_leaf=2,
        n_jobs=-1,
        random_state=42,
    )
    hist_gradient = HistGradientBoostingRegressor(
        max_iter=300,
        learning_rate=0.05,
        max_leaf_nodes=31,
        random_state=42,
    )

    models = {
        "random_forest": Pipeline(
            [("prep", preprocessor), ("model", random_forest)]
        ),
        "voting": Pipeline(
            [
                ("prep", preprocessor),
                (
                    "model",
                    VotingRegressor(
                        [
                            ("rf", random_forest),
                            ("extra", extra_trees),
                            ("hgb", hist_gradient),
                        ],
                        weights=[0.4, 0.35, 0.25],
                        n_jobs=-1,
                    ),
                ),
            ]
        ),
        "stacking": Pipeline(
            [
                ("prep", preprocessor),
                (
                    "model",
                    StackingRegressor(
                        [
                            ("rf", random_forest),
                            ("extra", extra_trees),
                            ("hgb", hist_gradient),
                        ],
                        final_estimator=Ridge(alpha=1),
                        cv=TimeSeriesSplit(5),
                        n_jobs=-1,
                    ),
                ),
            ]
        ),
    }

    results = []
    for name, model in models.items():
        print(f"Training {name}...", flush=True)
        model.fit(train[FEATURE_COLUMNS], train["pm25_target"])
        results.append(
            score(name, model, validation[FEATURE_COLUMNS], validation["pm25_target"])
        )

    results.sort(key=lambda item: item["rmse"])
    best_name = results[0]["model"]
    best_model = models[best_name]

    train_validation = pd.concat([train, validation]).sort_values(
        ["source_datetime", "station"]
    )
    print(f"Retraining selected model: {best_name}...", flush=True)
    best_model.fit(
        train_validation[FEATURE_COLUMNS],
        train_validation["pm25_target"],
    )
    test_metrics = score(
        best_name,
        best_model,
        test[FEATURE_COLUMNS],
        test["pm25_target"],
    )

    OUT.mkdir(parents=True, exist_ok=True)
    joblib.dump(best_model, OUT / "model.joblib", compress=3)
    (OUT / "feature_columns.json").write_text(
        json.dumps(FEATURE_COLUMNS, indent=2),
        encoding="utf-8",
    )
    metrics = {
        "selected_model": best_name,
        "validation": results,
        "test": test_metrics,
        "target": "PM2.5 at t+1 hour",
        "horizon_hours": 1,
    }
    (OUT / "metrics.json").write_text(
        json.dumps(metrics, indent=2),
        encoding="utf-8",
    )
    print(f"Selected model: {best_name}", flush=True)
    print(f"Test metrics: {test_metrics}", flush=True)


if __name__ == "__main__":
    main()
