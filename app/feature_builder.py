import numpy as np
import pandas as pd

LAGS = [1, 2, 3, 6, 12, 24]
WINDOWS = [3, 6, 12, 24]
NUMERIC = [
    "pm25", "pm10", "so2", "no2", "co", "o3", "temperature",
    "pressure", "dew_point", "rain", "wind_speed",
]
CYCLIC = [
    "hour_sin", "hour_cos", "dow_sin", "dow_cos", "month_sin", "month_cos",
]
FEATURE_COLUMNS = [
    "station", *CYCLIC, *NUMERIC,
    *[f"pm25_lag_{x}" for x in LAGS],
    *[f"pm25_roll_mean_{x}" for x in WINDOWS],
    *[f"pm25_roll_std_{x}" for x in WINDOWS],
]
ALIASES = {
    "PM2.5": "pm25", "PM10": "pm10", "SO2": "so2", "NO2": "no2",
    "CO": "co", "O3": "o3", "TEMP": "temperature", "PRES": "pressure",
    "DEWP": "dew_point", "RAIN": "rain", "WSPM": "wind_speed",
}


def normalize(row, ts=None):
    d = dict(row)
    for alias, name in ALIASES.items():
        if name not in d and alias in d:
            d[name] = d[alias]
    if ts is not None:
        d["source_datetime"] = ts
    if "source_datetime" not in d:
        parts = [d.get(k) for k in ("year", "month", "day", "hour")]
        if all(value is not None for value in parts):
            d["source_datetime"] = pd.Timestamp(*map(int, parts))
    d.setdefault("station", d.get("station_id", "unknown"))
    return d


def add_features(frame, horizon=1):
    d = frame.copy()
    d["source_datetime"] = pd.to_datetime(d["source_datetime"])
    d = d.sort_values(["station", "source_datetime"])
    for column in NUMERIC:
        if column not in d:
            d[column] = np.nan
    d[NUMERIC] = d.groupby("station")[NUMERIC].ffill()
    t = d["source_datetime"]
    d["hour_sin"] = np.sin(2 * np.pi * t.dt.hour / 24)
    d["hour_cos"] = np.cos(2 * np.pi * t.dt.hour / 24)
    d["dow_sin"] = np.sin(2 * np.pi * t.dt.dayofweek / 7)
    d["dow_cos"] = np.cos(2 * np.pi * t.dt.dayofweek / 7)
    d["month_sin"] = np.sin(2 * np.pi * (t.dt.month - 1) / 12)
    d["month_cos"] = np.cos(2 * np.pi * (t.dt.month - 1) / 12)
    group = d.groupby("station", group_keys=False)
    for lag in LAGS:
        d[f"pm25_lag_{lag}"] = group["pm25"].shift(lag)
    past = group["pm25"].shift(1)
    for window in WINDOWS:
        rolling = past.groupby(d["station"]).rolling(window)
        d[f"pm25_roll_mean_{window}"] = rolling.mean().reset_index(level=0, drop=True)
        d[f"pm25_roll_std_{window}"] = rolling.std().reset_index(level=0, drop=True)
    d["target_datetime"] = group["source_datetime"].shift(-horizon)
    d["pm25_target"] = group["pm25"].shift(-horizon).where(
        d["target_datetime"].eq(t + pd.Timedelta(hours=horizon))
    )
    return d


def build_latest(frame):
    d = frame.copy()
    d["source_datetime"] = pd.to_datetime(d["source_datetime"])
    d = d.sort_values("source_datetime").drop_duplicates(
        "source_datetime", keep="last"
    )
    if len(d) < 25:
        return None

    latest = d.iloc[-1].copy()
    timestamp = pd.Timestamp(latest["source_datetime"])
    history = d.iloc[:-1]

    # Convert generated calendar features to native Python floats so JSON
    # serialization and downstream numeric validation see plain numbers.
    latest.update({
        "hour_sin": float(np.sin(2 * np.pi * timestamp.hour / 24)),
        "hour_cos": float(np.cos(2 * np.pi * timestamp.hour / 24)),
        "dow_sin": float(np.sin(2 * np.pi * timestamp.dayofweek / 7)),
        "dow_cos": float(np.cos(2 * np.pi * timestamp.dayofweek / 7)),
        "month_sin": float(np.sin(2 * np.pi * (timestamp.month - 1) / 12)),
        "month_cos": float(np.cos(2 * np.pi * (timestamp.month - 1) / 12)),
    })

    for column in NUMERIC:
        if column not in latest or pd.isna(latest[column]):
            latest[column] = (
                history[column].ffill().iloc[-1]
                if column in history and history[column].notna().any()
                else 0.0
            )

    for lag in LAGS:
        latest[f"pm25_lag_{lag}"] = d["pm25"].iloc[-1 - lag]
    for window in WINDOWS:
        values = d["pm25"].iloc[:-1].iloc[-window:]
        latest[f"pm25_roll_mean_{window}"] = float(values.mean())
        latest[f"pm25_roll_std_{window}"] = float(values.std())

    result = {}
    for column in FEATURE_COLUMNS:
        value = latest.get(column)
        if column != "station" and value is not None and not pd.isna(value):
            value = float(value)
        result[column] = value
    return result
