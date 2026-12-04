"""Resolve a checksum-verified GitHub release for one DA3 Model API."""
import hashlib
import hmac
import io
import os
from pathlib import Path
import re
import tarfile
from urllib.parse import urlsplit
from urllib.request import urlopen

MAX_BYTES = 96 * 1024 * 1024


def release_paths(key, directory):
    url = os.getenv("MODEL_RELEASE_URL", "").strip()
    if not url:
        return None
    checksum = os.getenv("MODEL_RELEASE_SHA256", "").strip().lower()
    parsed = urlsplit(url)
    prefix = "/Kazuo2810/DA3-air-quality-forecast/releases/download/"
    if (parsed.scheme != "https" or parsed.netloc != "github.com"
            or not parsed.path.startswith(prefix)
            or not parsed.path.endswith(f"/da3-{key}.tar.gz")
            or not re.fullmatch("[0-9a-f]{64}", checksum)):
        raise RuntimeError("Invalid DA3 model release URL or SHA-256.")

    with urlopen(url, timeout=60) as response:
        payload = response.read(MAX_BYTES + 1)
    if len(payload) > MAX_BYTES or not hmac.compare_digest(hashlib.sha256(payload).hexdigest(), checksum):
        raise RuntimeError("DA3 model release size or SHA-256 verification failed.")

    names = (f"{key}.joblib", "feature_columns.json", f"{key}.metrics.json")
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as archive:
        for name in names:
            entry = archive.getmember(name)
            if not entry.isfile() or entry.size > MAX_BYTES:
                raise RuntimeError("Invalid file inside DA3 model release.")
            with archive.extractfile(entry) as source:
                (directory / name).write_bytes(source.read())
    return tuple(directory / name for name in names)
