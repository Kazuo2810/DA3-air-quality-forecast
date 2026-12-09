from collections import defaultdict, deque
from datetime import datetime, timezone
import logging
import math
from numbers import Real

import pandas as pd

from .feature_builder import build_latest
from .replay_verification import ReplayVerification


class RealtimeState:
    def __init__(self, size=48, model_version=None):
        self.model_version = model_version
        self.verification = ReplayVerification()
        self.buffers = defaultdict(lambda: deque(maxlen=size))
        self.forecasts = {}
        self.session_id = None
        self.last_sequence = None
        self.consumer_connected = False
        self.last_event_at = None
        self.last_error = None
        self.history_last_saved_at = None
        self.history_write_failures = 0

    def append(self, event):
        sid = event.get("session_id")
        if sid and sid != self.session_id:
            self.buffers.clear()
            self.forecasts.clear()
            self.last_sequence = None
            self.session_id = sid

        seq = event.get("sequence")
        if seq is not None and self.last_sequence is not None and seq <= self.last_sequence:
            return False

        ts = event.get("source_datetime") or event.get("timestamp")
        obs = event.get("observations") or event.get("data") or []
        if isinstance(obs, dict):
            obs = obs.get("observations", [])

        from .feature_builder import normalize
        for item in obs:
            row = normalize(item, ts)
            if row.get("source_datetime") is not None:
                station = str(row.get("station", "unknown"))
                self.buffers[station].append(row)
                self.verification.observe(self.session_id, station, row["source_datetime"], row.get("pm25"))

        if seq is not None:
            self.last_sequence = seq
        self.last_event_at = datetime.now(timezone.utc).isoformat()
        return True

    def predict(self, model, horizon):
        if model is None:
            return

        pending = []
        skipped = {}
        for station, rows in self.buffers.items():
            frame = pd.DataFrame(list(rows))
            if frame.empty or "pm25" not in frame:
                skipped[station] = "missing_pm25"
                continue

            frame["pm25"] = pd.to_numeric(frame["pm25"], errors="coerce").ffill()
            if frame["pm25"].notna().sum() < 25:
                skipped[station] = "fewer_than_25_pm25_rows"
                continue

            features = build_latest(frame)
            if features is None:
                skipped[station] = "feature_builder_not_ready"
                continue

            # Recompute calendar features here as native Python floats. This
            # prevents pandas/object scalar types from leaking into model rows.
            latest = frame.sort_values("source_datetime").iloc[-1].to_dict()
            timestamp = pd.Timestamp(latest["source_datetime"])
            hour_angle = 2.0 * math.pi * timestamp.hour / 24.0
            dow_angle = 2.0 * math.pi * timestamp.dayofweek / 7.0
            month_angle = 2.0 * math.pi * (timestamp.month - 1) / 12.0
            features.update({
                "hour_sin": math.sin(hour_angle),
                "hour_cos": math.cos(hour_angle),
                "dow_sin": math.sin(dow_angle),
                "dow_cos": math.cos(dow_angle),
                "month_sin": math.sin(month_angle),
                "month_cos": math.cos(month_angle),
                "station": str(station),
            })

            required = getattr(model, "feature_columns", []) or list(features)
            missing = [column for column in required if column not in features]
            if missing:
                skipped[station] = f"missing_features:{missing[:8]}"
                continue

            valid = True
            for column in required:
                if column == "station":
                    continue
                raw_value = features[column]
                try:
                    value = float(raw_value) if isinstance(raw_value, Real) else float(
                        pd.to_numeric(raw_value, errors="raise")
                    )
                except (TypeError, ValueError) as exc:
                    valid = False
                    skipped[station] = (
                        f"non_numeric_feature:{column}:"
                        f"type={type(raw_value).__name__},value={str(raw_value)[:60]},"
                        f"error={type(exc).__name__}"
                    )
                    break
                if not math.isfinite(value):
                    valid = False
                    skipped[station] = f"non_finite_feature:{column}"
                    break
                features[column] = value

            if not valid:
                continue

            pending.append((station, features, latest, timestamp))

        if not pending:
            self.last_error = "No stations produced valid model features. " + str(skipped)[:700]
            logging.getLogger(__name__).warning(self.last_error)
            return

        try:
            predictions = model.predict([item[1] for item in pending])
            if len(predictions) != len(pending):
                raise ValueError("Model API returned an unexpected prediction count")
        except Exception as exc:
            self.last_error = f"model prediction: {type(exc).__name__}: {str(exc)[:700]}"
            logging.getLogger(__name__).exception("DA3 model inference failed")
            return

        self.model_version = getattr(model, "model_version", self.model_version)
        for item, prediction in zip(pending, predictions):
            station, features, latest, timestamp = item
            observed_pm25 = latest.get("pm25")
            self.forecasts[station] = {
                "station": station,
                "observation_time": timestamp.isoformat(),
                "forecast_time": (timestamp + pd.Timedelta(hours=horizon)).isoformat(),
                "observed_pm25": float(observed_pm25) if pd.notna(observed_pm25) else None,
                "predicted_pm25": max(0.0, float(prediction)),
                "horizon_hours": horizon,
                "model_version": self.model_version,
                "source_session_id": self.session_id,
                "source_sequence": self.last_sequence,
            }

        self.last_error = None

    def status(self):
        return {
            "consumer_connected": self.consumer_connected,
            "source_session_id": self.session_id,
            "last_sequence": self.last_sequence,
            "last_event_at": self.last_event_at,
            "last_error": self.last_error,
            "history_last_saved_at": self.history_last_saved_at,
            "history_write_failures": self.history_write_failures,
            "buffer_ready_stations": sum(len(v) >= 25 for v in self.buffers.values()),
            "stations_in_buffer": len(self.buffers),
            "state": "ready" if self.forecasts else "warming_up",
        }
