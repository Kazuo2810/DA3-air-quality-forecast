"""Fit a direct Ridge model per horizon on the original UCI observations."""
import json

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error
from sklearn.preprocessing import StandardScaler

from app.feature_builder import add_features, ALIASES
from app.horizons import ARTIFACT, COLUMNS, HORIZONS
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

    for horizon in HORIZONS:
        frame = features.assign(target_time=features.source_datetime + pd.Timedelta(hours=horizon))
        frame = frame.join(targets, on=["station", "target_time"]).dropna()
        train = frame[frame.target_time < cutoff]
        test = frame[frame.source_datetime >= test_start]
        scaler = StandardScaler().fit(train[list(COLUMNS)])
        model = Ridge(alpha=10).fit(scaler.transform(train[list(COLUMNS)]), train.target)
        predicted = np.maximum(model.predict(scaler.transform(test[list(COLUMNS)])), 0)
        output["horizons"][horizon] = {
            "mean": scaler.mean_.tolist(), "scale": scaler.scale_.tolist(),
            "coef": model.coef_.tolist(), "intercept": float(model.intercept_),
            "test": {**metrics(test.target, predicted), "baseline": metrics(test.target, test.pm25),
                     "count": len(test), "train_count": len(train),
                     "train_targets_before": str(cutoff), "test_origins_from": str(test_start)},
        }
    ARTIFACT.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
    print({key: val["test"] for key, val in output["horizons"].items()})


if __name__ == "__main__":
    main()
