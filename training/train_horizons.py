"""Fit direct Ridge and Random Forest models per horizon on the original UCI observations."""
import json

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error
from sklearn.preprocessing import StandardScaler

from app.feature_builder import add_features, ALIASES
from app.horizons import ARTIFACT, COLUMNS, HORIZONS, FOREST_ARTIFACT, CASES_ARTIFACT
from training.prepare_training_data import RAW


def metrics(target, forecast):
    return {
        "mae": float(mean_absolute_error(target, forecast)),
        "rmse": float(np.sqrt(mean_squared_error(target, forecast))),
    }


def main():
    files = sorted(RAW.rglob("PRSA_Data_*.csv"))
    if len(files) != 12:
        raise ValueError("Expected 12 original UCI station files.")
    data = pd.concat((pd.read_csv(path) for path in files), ignore_index=True).rename(columns=ALIASES)
    data["source_datetime"] = pd.to_datetime(data[["year", "month", "day", "hour"]])
    keys = ["station", "source_datetime"]
    data = data.drop_duplicates(keys).sort_values(keys)
    features = add_features(data, 1)[[*keys, *COLUMNS]]
    targets = data.set_index(keys)["pm25"].rename("target")
    cutoff = pd.Timestamp("2016-01-01")
    test_start = pd.Timestamp("2016-09-01")
    output = {"dataset": "UCI Beijing Multi-Site Air Quality", "features": COLUMNS, "horizons": {}}

    forests = {}
    cases = []
    for horizon in HORIZONS:
        frame = features.assign(target_time=features.source_datetime + pd.Timedelta(hours=horizon))
        frame = frame.join(targets, on=["station", "target_time"]).dropna()
        train = frame[frame.target_time < cutoff]
        test = frame[frame.source_datetime >= test_start]
        scaler = StandardScaler().fit(train[list(COLUMNS)])
        model = Ridge(alpha=10).fit(scaler.transform(train[list(COLUMNS)]), train.target)
        predicted = np.maximum(model.predict(scaler.transform(test[list(COLUMNS)])), 0)
        forest = RandomForestRegressor(n_estimators=24, max_depth=7, min_samples_leaf=12,
                                       random_state=42, n_jobs=2)
        forest.fit(train[list(COLUMNS)].to_numpy(), train.target)
        forest_predictions = forest.predict(test[list(COLUMNS)].to_numpy())
        forest.set_params(n_jobs=1)
        forests[horizon] = {"model": forest, "test": metrics(test.target, forest_predictions)}
        demo_rows = test.assign(ridge_pm25=predicted, forest_pm25=forest_predictions)
        for station, station_rows in demo_rows.groupby("station"):
            # Fixed, evenly spaced origins from the held-out data for the demo.
            positions = np.linspace(0, len(station_rows) - 1, 6, dtype=int)
            for row in station_rows.iloc[positions].itertuples():
                cases.append({
                    "station": station, "hours": horizon,
                    "observation_time": row.source_datetime.isoformat(),
                    "forecast_time": row.target_time.isoformat(),
                    "observed_pm25": float(row.pm25), "actual_pm25": float(row.target),
                    "ridge_pm25": float(row.ridge_pm25), "forest_pm25": float(row.forest_pm25),
                })
        output["horizons"][horizon] = {
            "mean": scaler.mean_.tolist(), "scale": scaler.scale_.tolist(),
            "coef": model.coef_.tolist(), "intercept": float(model.intercept_),
            "test": {**metrics(test.target, predicted), "baseline": metrics(test.target, test.pm25),
                     "count": len(test), "train_count": len(train), "random_forest": forests[horizon]["test"],
                     "train_targets_before": str(cutoff), "test_origins_from": str(test_start)},
        }
    ARTIFACT.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
    joblib.dump(forests, FOREST_ARTIFACT, compress=3)
    CASES_ARTIFACT.write_text(json.dumps(cases, indent=2) + "\n", encoding="utf-8")
    print({key: val["test"] for key, val in output["horizons"].items()})


if __name__ == "__main__":
    main()
