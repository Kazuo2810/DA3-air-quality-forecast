"""Bounded per-session forecast verification against raw replay measurements."""
from collections import OrderedDict
from datetime import datetime
from math import isfinite


class ReplayVerification:
    def __init__(self, limit=2400):
        self.limit = limit
        self.actual = OrderedDict()
        self.predictions = OrderedDict()

    def _store(self, mapping, key, value):
        mapping[key] = value
        mapping.move_to_end(key)
        if len(mapping) > self.limit:
            mapping.popitem(last=False)

    def observe(self, session, station, timestamp, value):
        if session is None:
            return
        try:
            value = float(value)
            timestamp = datetime.fromisoformat(str(timestamp))
        except (ValueError, TypeError):
            return
        if isfinite(value) and value >= 0:
            self._store(self.actual, (session, str(station), timestamp), value)

    def add(self, rows):
        for row in rows:
            session = row["source_session_id"]
            if session is None:
                continue
            target = datetime.fromisoformat(row["forecast_time"])
            key = (session, row["station"], target, row["model_version"], row["horizon_hours"])
            self._store(self.predictions, key, row.copy())

    def report(self, session, station, horizon, target_time=None, limit=48):
        rows = []
        for (sid, name, target, _, row_horizon), row in reversed(self.predictions.items()):
            if (sid != session or name != station or row_horizon != horizon
                    or (target_time is not None and target != target_time)):
                continue
            actual = self.actual.get((sid, name, target))
            forecast = row["predicted_pm25"]
            rows.append({
                **row, "actual_pm25": actual,
                "absolute_error": abs(forecast - actual) if actual is not None else None,
            })
            if len(rows) == limit:
                break
        mae = {}
        for row in rows:
            if row["absolute_error"] is not None:
                mae.setdefault(row["model_version"], []).append(row["absolute_error"])
        return {"items": rows, "metrics": [
            {"model_version": key, "matched": len(values), "mae": sum(values) / len(values)}
            for key, values in mae.items()
        ]}

    def threshold_report(self, session, station, horizon, threshold):
        rows = self.report(session, station, horizon, limit=self.limit)["items"]
        groups = {}
        for row in rows:
            if row["actual_pm25"] is None:
                continue
            version = row["model_version"]
            counts = groups.setdefault(version, {
                "model_version": version, "label": row.get("label", version),
                "matched": 0, "hits": 0, "false_alarms": 0, "misses": 0, "correct_negatives": 0,
            })
            predicted = row["predicted_pm25"] > threshold
            observed = row["actual_pm25"] > threshold
            category = {
                (True, True): "hits", (True, False): "false_alarms",
                (False, True): "misses", (False, False): "correct_negatives",
            }[predicted, observed]
            counts["matched"] += 1
            counts[category] += 1
        return list(groups.values())
