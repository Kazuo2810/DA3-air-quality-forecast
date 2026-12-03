import argparse
from pathlib import Path
import json
import sys

import joblib
import pandas as pd
from sklearn.base import clone
from sklearn.compose import ColumnTransformer
from sklearn.preprocessing import OneHotEncoder
from sklearn.pipeline import Pipeline
from sklearn.ensemble import (
    RandomForestRegressor,
    ExtraTreesRegressor,
    HistGradientBoostingRegressor,
    VotingRegressor,
)
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.feature_builder import FEATURE_COLUMNS
from app.stacking import TimeSeriesStackingRegressor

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


def main(model_key=None):
    if not DATA.exists():
        raise FileNotFoundError(
            f"Training data not found at {DATA}. "
            "Run training/prepare_training_data.py first."
        )

    data = pd.read_parquet(DATA).sort_values(
        ["source_datetime", "station"]
    )
    timestamps = pd.to_datetime(data["source_datetime"])

    target_timestamps = pd.to_datetime(data["target_datetime"])
    train = data[target_timestamps <= pd.Timestamp("2015-12-31 23:00")]
    validation = data[
        (timestamps > pd.Timestamp("2015-12-31 23:00"))
        & (target_timestamps <= pd.Timestamp("2016-08-31 23:00"))
    ]
    test = data[timestamps > pd.Timestamp("2016-08-31 23:00")]

    if min(len(train), len(validation), len(test)) == 0:
        raise ValueError(
            "A chronological train/validation/test split is empty. "
            "Check the dataset timestamps."
        )

    print(
        f"Data split: train={len(train):,}, "
        f"validation={len(validation):,}, test={len(test):,}",
        flush=True,
    )

    numeric_columns = [
        column for column in FEATURE_COLUMNS if column != "station"
    ]
    preprocessor = ColumnTransformer(
        [
            (
                "station",
                OneHotEncoder(handle_unknown="ignore", sparse_output=False),
                ["station"],
            ),
            ("numeric", "passthrough", numeric_columns),
        ]
    )

    # Main model settings: retain useful model capacity while reducing
    # unnecessary tree counts for the hosted CI runner.
    rf = RandomForestRegressor(
        n_estimators=30,
        max_depth=14,
        min_samples_leaf=2,
        max_features=0.7,
        n_jobs=-1,
        random_state=42,
    )
    extra = ExtraTreesRegressor(
        n_estimators=30,
        max_depth=14,
        min_samples_leaf=2,
        n_jobs=-1,
        random_state=42,
    )
    hgb = HistGradientBoostingRegressor(
        max_iter=80,
        learning_rate=0.05,
        max_leaf_nodes=31,
        random_state=42,
    )

    # Stacking is the most expensive model because it refits base estimators
    # on chronological folds. Use lighter base estimators and two time folds.
    stack_estimators = [
        (
            "rf",
            RandomForestRegressor(
                n_estimators=20,
                max_depth=12,
                min_samples_leaf=3,
                max_features=0.7,
                n_jobs=-1,
                random_state=42,
            ),
        ),
        (
            "extra",
            ExtraTreesRegressor(
                n_estimators=20,
                max_depth=12,
                min_samples_leaf=3,
                n_jobs=-1,
                random_state=42,
            ),
        ),
        (
            "hgb",
            HistGradientBoostingRegressor(
                max_iter=60,
                learning_rate=0.05,
                max_leaf_nodes=25,
                random_state=42,
            ),
        ),
    ]

    models = {
        "random_forest": Pipeline(
            [("prep", clone(preprocessor)), ("model", clone(rf))]
        ),
        "voting": Pipeline(
            [
                ("prep", clone(preprocessor)),
                (
                    "model",
                    VotingRegressor(
                        [
                            ("rf", clone(rf)),
                            ("extra", clone(extra)),
                            ("hgb", clone(hgb)),
                        ],
                        weights=[0.4, 0.35, 0.25],
                        # Avoid nested parallelism: each tree model already
                        # uses the available CPU cores.
                        n_jobs=1,
                    ),
                ),
            ]
        ),
        "stacking": Pipeline(
            [
                ("prep", clone(preprocessor)),
                (
                    "model",
                    TimeSeriesStackingRegressor(
                        estimators=stack_estimators,
                        final_estimator=Ridge(alpha=1.0),
                        n_splits=2,
                    ),
                ),
            ]
        ),
    }

    if model_key is not None:
        models = {model_key: models[model_key]}

    results = []
    for name, model in models.items():
        print(f"\n=== Training {name} ===", flush=True)
        model.fit(train[FEATURE_COLUMNS], train["pm25_target"])
        result = score(
            name, model, validation[FEATURE_COLUMNS], validation["pm25_target"]
        )
        results.append(result)
        print(f"Validation result: {result}", flush=True)

    results.sort(key=lambda item: item["rmse"])
    best_name = results[0]["model"]

    train_validation = pd.concat([train, validation]).sort_values(
        ["source_datetime", "station"]
    )
    OUT.mkdir(parents=True, exist_ok=True)
    models_dir = OUT / "models"
    models_dir.mkdir(parents=True, exist_ok=True)

    test_results = []
    selected_test_metrics = None
    for name, model in models.items():
        print(
            f"\nRetraining {name} on {len(train_validation):,} rows...",
            flush=True,
        )
        model.fit(
            train_validation[FEATURE_COLUMNS],
            train_validation["pm25_target"],
        )
        test_result = score(
            name, model, test[FEATURE_COLUMNS], test["pm25_target"]
        )
        test_results.append(test_result)
        joblib.dump(model, models_dir / f"{name}.joblib", compress=9)
        print(f"Saved independent artifact: {models_dir / f'{name}.joblib'}", flush=True)
        if model_key is not None:
            (models_dir / f"{name}.metrics.json").write_text(
                json.dumps({
                    "selected_model": name,
                    "validation": results,
                    "test": test_result,
                    "test_by_model": [test_result],
                    "target": "PM2.5 at t+1 hour",
                    "horizon_hours": 1,
                    "dataset": "UCI Beijing Multi-Site Air Quality (12 stations)",
                }, indent=2) + "\n",
                encoding="utf-8",
            )
        else:
            (models_dir / f"{name}.metrics.json").unlink(missing_ok=True)
        if model_key is None and name == best_name:
            selected_test_metrics = test_result
            # Keep the original artifact path for backward compatibility.
            joblib.dump(model, OUT / "model.joblib", compress=9)

    if model_key is not None:
        return

    (OUT / "feature_columns.json").write_text(
        json.dumps(FEATURE_COLUMNS, indent=2),
        encoding="utf-8",
    )
    metrics = {
        "selected_model": best_name,
        "validation": results,
        "test": selected_test_metrics,
        "test_by_model": test_results,
        "target": "PM2.5 at t+1 hour",
        "horizon_hours": 1,
        "dataset": "UCI Beijing Multi-Site Air Quality (12 stations)",
    }
    (OUT / "metrics.json").write_text(
        json.dumps(metrics, indent=2),
        encoding="utf-8",
    )
    print(f"Selected model: {best_name}", flush=True)
    print(f"Test metrics by model: {test_results}", flush=True)



if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Train DA3 forecasting models.")
    parser.add_argument("--model", choices=("random_forest", "voting", "stacking"))
    main(parser.parse_args().model)
