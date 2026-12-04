"""Small authenticated benchmark using synthetic feature rows, never user records.

Example: python tools/benchmark_apis.py --env-file .env --output docs/api-benchmark.json
Measures client-observed network latency, not forecast accuracy or load-test capacity.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from time import perf_counter

from dotenv import dotenv_values
import httpx
import numpy as np

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--samples", type=int, default=5)
    args = parser.parse_args()
    if not 1 <= args.samples <= 20:
        parser.error("samples must be between 1 and 20")
    config = dotenv_values(args.env_file)
    urls = json.loads(config.get("DA3_MODEL_API_URLS", "{}"))
    tokens = json.loads(config.get("DA3_MODEL_API_TOKENS", "{}"))
    columns = json.loads((ROOT / "artifacts/feature_columns.json").read_text())
    stations = [row["station"] for row in json.loads((ROOT / "artifacts/metrics_by_station.json").read_text())]
    rows = [{**{column: 0.0 for column in columns}, "station": station} for station in stations]
    results = []
    for key, base in urls.items():
        result = {"model_key": key, "rows_per_batch": len(rows), "samples": args.samples}
        try:
            with httpx.Client(base_url=base.rstrip("/"), headers={"X-Model-API-Key": tokens[key]}, timeout=90) as client:
                start = perf_counter()
                warmup = client.post("/predict/batch", json={"rows": rows})
                warmup.raise_for_status()
                result["first_request_ms"] = round((perf_counter() - start) * 1000, 2)
                durations = []
                for _ in range(args.samples):
                    start = perf_counter()
                    response = client.post("/predict/batch", json={"rows": rows})
                    response.raise_for_status()
                    payload = response.json()
                    assert payload["model_key"] == key and len(payload["predictions"]) == len(rows)
                    assert all(np.isfinite(value) and value >= 0 for value in payload["predictions"])
                    durations.append((perf_counter() - start) * 1000)
                start = perf_counter()
                single_values = []
                for row in rows:
                    response = client.post("/predict", json={"row": row})
                    response.raise_for_status()
                    single_values.append(response.json()["prediction"])
                single_duration = (perf_counter() - start) * 1000
                result.update({
                    "status": "passed", "model_version": payload["model_version"],
                    "batch_p50_ms": round(float(np.percentile(durations, 50)), 2),
                    "batch_p95_ms": round(float(np.percentile(durations, 95)), 2),
                    "single_requests_total_ms": round(single_duration, 2),
                    "single_batch_equal": bool(np.allclose(single_values, payload["predictions"])),
                })
        except Exception as exc:
            result.update({"status": "failed", "error_type": type(exc).__name__})
        results.append(result)
    report = {"measured_at": datetime.now(timezone.utc).isoformat(),
              "method": "Sequential HTTPS requests with pooled client; first request excluded from percentiles; synthetic zero-valued numeric features for 12 known stations.",
              "limitations": "Small functional benchmark including network latency. Does not measure forecast accuracy, concurrent load capacity, server-only inference time or an SLA.",
              "results": results}
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    if not results or any(item["status"] != "passed" or not item["single_batch_equal"] for item in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
