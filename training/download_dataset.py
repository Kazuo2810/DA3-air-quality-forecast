from pathlib import Path
from urllib.request import Request, urlopen
from zipfile import ZipFile, is_zipfile

# UCI's current dataset bundle. It contains the original PRSA station-data ZIP.
URL = (
    "https://archive.ics.uci.edu/static/public/501/"
    "beijing+multi+site+air+quality+data.zip"
)
ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
BUNDLE = RAW / "uci_beijing_dataset.zip"


def safe_extract(archive: ZipFile, destination: Path) -> None:
    root = destination.resolve()
    for member in archive.infolist():
        target = (destination / member.filename).resolve()
        if target != root and root not in target.parents:
            raise RuntimeError(f"Unsafe path in dataset archive: {member.filename}")
        archive.extract(member, destination)


def main():
    RAW.mkdir(parents=True, exist_ok=True)

    # Always fetch a fresh bundle so an earlier incomplete download is not reused.
    BUNDLE.unlink(missing_ok=True)
    request = Request(URL, headers={"User-Agent": "DA3-air-quality-forecast/1.0"})
    print(f"Downloading UCI dataset bundle: {URL}", flush=True)
    with urlopen(request, timeout=180) as response, BUNDLE.open("wb") as output:
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            output.write(chunk)

    if not is_zipfile(BUNDLE):
        raise RuntimeError("UCI download did not return a valid ZIP file.")

    # UCI's downloadable bundle is a ZIP containing the original PRSA ZIP.
    # Extract nested ZIPs recursively until the 12 station CSVs are present.
    pending = [BUNDLE]
    visited = set()
    while pending:
        archive_path = pending.pop(0).resolve()
        if archive_path in visited:
            continue
        visited.add(archive_path)

        if not is_zipfile(archive_path):
            continue

        print(f"Extracting: {archive_path.name}", flush=True)
        with ZipFile(archive_path) as archive:
            safe_extract(archive, RAW)

        nested = [
            path for path in RAW.rglob("*.zip")
            if path.resolve() not in visited
        ]
        pending.extend(nested)

        station_files = list(RAW.rglob("PRSA_Data_*.csv"))
        if len(station_files) >= 12:
            break

    station_files = sorted(RAW.rglob("PRSA_Data_*.csv"))
    if len(station_files) != 12:
        archive_names = []
        for path in RAW.rglob("*.zip"):
            if is_zipfile(path):
                with ZipFile(path) as archive:
                    archive_names.extend(archive.namelist()[:12])
        raise RuntimeError(
            "Expected exactly 12 PRSA_Data station CSV files after recursively "
            f"extracting the UCI bundle, but found {len(station_files)}. "
            "ZIP entries seen: " + ", ".join(archive_names[:30])
        )

    print(f"SUCCESS: extracted {len(station_files)} station CSV files.", flush=True)
    for path in station_files:
        print(f" - {path.name}", flush=True)


if __name__ == "__main__":
    main()
