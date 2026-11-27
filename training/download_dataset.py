from pathlib import Path
from urllib.request import Request, urlopen
from zipfile import ZipFile, is_zipfile

# Official UCI Machine Learning Repository dataset (ID 501).
URL = (
    "https://archive.ics.uci.edu/static/public/501/"
    "beijing+multi+site+air+quality+data.zip"
)
ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
ZIP_PATH = RAW / "beijing_air_quality.zip"


def main():
    RAW.mkdir(parents=True, exist_ok=True)

    if not ZIP_PATH.exists():
        print("Downloading Beijing Multi-Site Air Quality dataset from UCI...")
        request = Request(URL, headers={"User-Agent": "DA3-air-quality-forecast/1.0"})
        with urlopen(request, timeout=120) as response, ZIP_PATH.open("wb") as output:
            output.write(response.read())

    if not is_zipfile(ZIP_PATH):
        ZIP_PATH.unlink(missing_ok=True)
        raise RuntimeError("Downloaded file is not a valid ZIP archive.")

    with ZipFile(ZIP_PATH) as archive:
        csv_files = [name for name in archive.namelist() if name.lower().endswith(".csv")]
        if not csv_files:
            raise RuntimeError("The UCI ZIP archive does not contain CSV files.")
        archive.extractall(RAW)

    print(f"Extracted {len(csv_files)} CSV files to {RAW}")


if __name__ == "__main__":
    main()
