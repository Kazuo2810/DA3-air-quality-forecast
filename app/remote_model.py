"""Synchronous batch client for an independently deployed DA3 Model API."""
import math

import httpx


class RemoteModelService:
    def __init__(self, base_url, token, model_key):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.model_key = model_key
        headers = {"X-Model-API-Key": token}
        try:
            response = httpx.get(
                self.base_url + "/model",
                headers=headers,
                timeout=httpx.Timeout(8, connect=3),
            )
        except httpx.RequestError as exc:
            raise RuntimeError(f"DA3 Model API {model_key} is unreachable ({type(exc).__name__}).") from None
        if not response.is_success:
            raise RuntimeError(f"DA3 Model API {model_key} metadata check failed (HTTP {response.status_code}).")
        try:
            metadata = response.json()
        except ValueError:
            raise RuntimeError(f"DA3 Model API {model_key} returned invalid metadata.") from None
        if metadata.get("model_key") != model_key or not metadata.get("model_version"):
            raise RuntimeError(f"DA3 Model API identity mismatch for {model_key}.")
        self.model_version = metadata["model_version"]
        self.feature_columns = metadata.get("feature_columns", [])
        self.metrics = metadata.get("metrics", {})

    def predict(self, rows):
        if not rows:
            return []
        try:
            response = httpx.post(
                self.base_url + "/predict/batch",
                json={"rows": rows},
                headers={"X-Model-API-Key": self.token},
                timeout=httpx.Timeout(15, connect=3),
            )
        except httpx.TimeoutException:
            raise RuntimeError(f"DA3 Model API {self.model_key} timed out.") from None
        except httpx.RequestError:
            raise RuntimeError(f"DA3 Model API {self.model_key} request failed.") from None
        if not response.is_success:
            raise RuntimeError(f"DA3 Model API {self.model_key} returned HTTP {response.status_code}.")
        try:
            payload = response.json()
            values = payload.get("predictions")
            if payload.get("model_key") != self.model_key or not isinstance(values, list) or len(values) != len(rows):
                raise ValueError("invalid response shape")
            predictions = [float(value) for value in values]
            if not all(math.isfinite(value) and value >= 0 for value in predictions):
                raise ValueError("invalid prediction value")
            return predictions
        except (ValueError, TypeError):
            raise RuntimeError(f"DA3 Model API {self.model_key} returned invalid predictions.") from None
