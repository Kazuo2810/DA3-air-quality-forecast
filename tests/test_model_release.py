import hashlib
import io
import tarfile

import pytest

from app import model_release


def test_release_checksum_and_expected_files(tmp_path, monkeypatch):
    key = "random_forest"
    files = {
        f"{key}.joblib": b"test artifact",
        "feature_columns.json": b'["station"]',
        f"{key}.metrics.json": b"{}",
    }
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as archive:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))

    payload = stream.getvalue()
    monkeypatch.setattr(model_release, "urlopen", lambda *args, **kwargs: io.BytesIO(payload))
    monkeypatch.setenv("MODEL_RELEASE_URL",
        f"https://github.com/Kazuo2810/DA3-air-quality-forecast/releases/download/test/da3-{key}.tar.gz")
    monkeypatch.setenv("MODEL_RELEASE_SHA256", hashlib.sha256(payload).hexdigest())
    paths = model_release.release_paths(key, tmp_path)
    assert {path.name: path.read_bytes() for path in paths} == files

    monkeypatch.setenv("MODEL_RELEASE_SHA256", "0" * 64)
    with pytest.raises(RuntimeError, match="SHA-256 verification failed"):
        model_release.release_paths(key, tmp_path)
