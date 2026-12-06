"""Synchronous batch client for an independently deployed DA3 Model API."""
import math

import httpx


class RemoteModelService:
    def __init__(self, base_url, token, model_key, transport=None):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.model_key = model_key
        self.client = httpx.Client(
            transport=transport, limits=httpx.Limits(max_connections=4, max_keepalive_connections=2)
        )
        try:
            self.refresh_metadata()
        except Exception:
            self.close()
            raise

    def close(self):
        self.client.close()

    def refresh_metadata(self):
        model_key = self.model_key
        headers = {"X-Model-API-Key": self.token}
        try:
            response = self.client.get(
                self.base_url + "/model",
                headers=headers,
                timeout=httpx.Timeout(8, connect=3),
            )
        except httpx.RequestError as exc:
            raise RuntimeError(
                f"DA3 Model API {model_key} is unreachable ({type(exc).__name__})."
            ) from None
        if not response.is_success:
            raise RuntimeError(
                f"DA3 Model API {model_key} metadata check failed "
                f"(HTTP {response.status_code}): {self._response_detail(response)}"
            )
        try:
            metadata = response.json()
        except ValueError:
            raise RuntimeError(f"DA3 Model API {model_key} returned invalid metadata.") from None
        if metadata.get("model_key") != model_key or not metadata.get("model_version"):
            raise RuntimeError(f"DA3 Model API identity mismatch for {model_key}.")
        self.model_version = metadata["model_version"]
        self.feature_columns = metadata.get("feature_columns", [])
        self.metrics = metadata.get("metrics", {})

    @staticmethod
    def _response_detail(response):
        """Extract a bounded API error message without exposing request headers."""
        try:
            payload = response.json()
            detail = payload.get("detail", payload)
            if isinstance(detail, (dict, list)):
                detail = str(detail)
            return str(detail)[:500]
        except (ValueError, TypeError):
            return (response.text or "No response body")[:500]

    def predict(self, rows):
        return self._predict(rows)

    def _predict(self, rows, horizon=None, method="ridge"):
        if not rows:
            return []
        try:
            response = self.client.post(
                self.base_url + (f"/predict/horizons/{horizon}" if horizon else "/predict/batch"),
                params={"method": method} if horizon and method != "ridge" else None,
                json={"rows": rows},
                headers={"X-Model-API-Key": self.token},
                timeout=httpx.Timeout(15, connect=3),
            )
        except httpx.TimeoutException:
            raise RuntimeError(f"DA3 Model API {self.model_key} timed out.") from None
        except httpx.RequestError as exc:
            raise RuntimeError(
                f"DA3 Model API {self.model_key} request failed ({type(exc).__name__})."
            ) from None
        if not response.is_success:
            raise RuntimeError(
                f"DA3 Model API {self.model_key} returned HTTP {response.status_code}: "
                f"{self._response_detail(response)}"
            )
        try:
            payload = response.json()
            values = payload.get("predictions")
            if payload.get("model_key") != self.model_key or not isinstance(values, list) or len(values) != len(rows):
                raise ValueError("invalid response shape")
            predictions = [float(value) for value in values]
            version = payload.get("model_version")
            if not isinstance(version, str) or not version:
                raise ValueError("missing model version")
            if not all(math.isfinite(value) and value >= 0 for value in predictions):
                raise ValueError("invalid prediction value")
        except (ValueError, TypeError):
            raise RuntimeError(f"DA3 Model API {self.model_key} returned invalid predictions.") from None
        if horizon:
            return predictions, version, payload.get("metrics", {})
        if version != self.model_version:
            self.refresh_metadata()
            if version != self.model_version:
                raise RuntimeError(
                    f"DA3 Model API {self.model_key} changed version during prediction; retry."
                )
        return predictions


class RemoteHorizon:
    def __init__(self, remote, hours, method="ridge"):
        from .horizons import COLUMNS

        self.remote = remote
        self.hours = hours
        self.method = method
        self.feature_columns = COLUMNS
        self.model_version = None
        self.metrics = {}

    def predict(self, rows):
        result, self.model_version, self.metrics = self.remote._predict(rows, self.hours, self.method)
        return result
