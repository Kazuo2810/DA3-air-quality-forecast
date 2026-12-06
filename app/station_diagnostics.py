"""Summarize original observations within each station's current replay buffer."""

from datetime import timedelta
from math import isfinite

import pandas as pd


def station_diagnostics(buffers):
    stations = []
    for station, rows in sorted(buffers.items()):
        observations = {}
        duplicates = 0
        for row in rows:
            try:
                hour = pd.Timestamp(row["source_datetime"]).floor("h")
            except (TypeError, ValueError):
                continue
            if pd.isna(hour):
                continue
            duplicates += hour in observations
            value = pd.to_numeric(row.get("pm25"), errors="coerce")
            observations[hour] = float(value) if pd.notna(value) and isfinite(value) and value >= 0 else None
        if not observations:
            continue
        latest = max(observations)
        first = min(observations)
        window = [latest - timedelta(hours=offset) for offset in range(25)]
        stations.append({
            "station": station,
            "latest_hour": latest.isoformat(),
            "duplicates": duplicates,
            "missing_hours": int((latest - first) / timedelta(hours=1)) + 1 - len(observations),
            "missing_pm25": sum(value is None for value in observations.values()),
            "last_25_present": sum(hour in observations for hour in window),
            "last_25_valid": sum(observations.get(hour) is not None for hour in window),
            "observations": [{"hour": hour.isoformat(), "pm25": value}
                             for hour, value in sorted(observations.items())],
        })
    return stations
