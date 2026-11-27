from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
# Make the project root importable when launched as a standalone script.
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.feature_builder import add_features, FEATURE_COLUMNS

RAW = ROOT / "data" / "raw"
OUT = ROOT / "data" / "processed"


def main():
    files = sorted(RAW.rglob("PRSA_Data_*.csv"))
    if not files:
        raise FileNotFoundError(
            f"No PRSA_Data_*.csv files found under {RAW}. "
            "Run python training/download_dataset.py first and check the ZIP contents."
        )

    data = pd.concat([pd.read_csv(path) for path in files], ignore_index=True)
    data = data.rename(
        columns={
            "PM2.5": "pm25",
            "PM10": "pm10",
            "SO2": "so2",
            "NO2": "no2",
            "CO": "co",
            "O3": "o3",
            "TEMP": "temperature",
            "PRES": "pressure",
            "DEWP": "dew_point",
            "RAIN": "rain",
            "WSPM": "wind_speed",
        }
    )

    data["source_datetime"] = pd.to_datetime(
        data[["year", "month", "day", "hour"]]
    )
    data = (
        data.sort_values(["station", "source_datetime"])
        .drop_duplicates(["station", "source_datetime"])
    )

    features = add_features(data, 1).dropna(
        subset=FEATURE_COLUMNS + ["pm25_target"]
    )
    OUT.mkdir(parents=True, exist_ok=True)
    output_path = OUT / "training_features.parquet"
    features.to_parquet(output_path, index=False)

    print(
        f"Prepared {len(features):,} rows from {len(files)} CSV files "
        f"across {features['station'].nunique()} stations."
    )
    print(f"Saved: {output_path}")


if __name__ == "__main__":
    main()
