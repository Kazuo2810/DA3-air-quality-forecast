from pathlib import Path
from urllib.request import Request, urlopen
from zipfile import ZipFile, is_zipfile

# Original UCI archive containing the 12 station-level PRSA_Data CSV files.
URL = (
    "https://archive.ics.uci.edu/machine-learning-databases/00501/"
    "PRSA2017_Data_20130301-20170228.zip"
)
ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
ZIP_PATH = RAW / "beijing_air_quality.zip"


def main():
    RAW.mkdir(parents=True, exist_ok=True)

    if not ZIP_PATH.exists():
        print("Downloading the original Beijing Multi-Site dataset from UCI...")
        request = Request(URL, headers={"User-Agent": "DA3-air-quality-forecast/1.0"})
        with urlopen(request, timeout=180) as response, ZIP_PATH.open("wb") as output:
            output.write(response.read())

    if not is_zipfile(ZIP_PATH):
        ZIP_PATH.unlink(missing_ok=True)
        raise RuntimeError(
            "UCI did not return a valid ZIP archive. "
            "Check the dataset URL or try the download again."
        )

    with ZipFile(ZIP_PATH) as archive:
        members = archive.namelist()
        station_files = [
            name for name in members
            if Path(name).name.startswith("PRSA_Data_")
            and name.lower().endswith(".csv")
        ]
        if len(station_files) < 10:
            preview = ", ".join(Path(name).name for name in members[:20])
            raise RuntimeError(
                "The downloaded archive does not contain the expected 12 "
                "PRSA_Data station CSV files. "
                f"Found {len(station_files)} matching files. "
                f"Archive entries: {preview}"
            )
        archive.extractall(RAW)

    extracted = list(RAW.rglob("PRSA_Data_*.csv"))
    if len(extracted) < 10:
        raise RuntimeError(
            f"Expected 12 station CSV files after extraction, found {len(extracted)}."
        )

    print(f"Extracted {len(extracted)} station CSV files to {RAW}")


if __name__ == "__main__":
    main()
