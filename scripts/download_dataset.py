#!/usr/bin/env python3
"""Reproduce the small public comparison dataset without Kaggle credentials."""
import hashlib
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = "https://www.kaggle.com/datasets/bshaurya/3d-printing-success-failure-dataset-finetuned"
URL = "https://www.kaggle.com/api/v1/datasets/download/bshaurya/3d-printing-success-failure-dataset-finetuned?datasetVersionNumber=1"
SHA256 = "353624f16224a82aa1ec0236c5233c723357fba970b475d6ceb0045ddfc4fcda"


def main():
    base = ROOT / "data" / "datasets"
    base.mkdir(parents=True, exist_ok=True)
    archive = base / "success-failure-v1.zip"
    if not archive.exists() or hashlib.sha256(archive.read_bytes()).hexdigest() != SHA256:
        temporary = archive.with_suffix(".download")
        try:
            with urllib.request.urlopen(URL, timeout=90) as response, temporary.open("wb") as output:
                size = 0
                while chunk := response.read(262144):
                    size += len(chunk)
                    if size > 50 * 1024 * 1024:
                        raise RuntimeError("Unexpected dataset size.")
                    output.write(chunk)
            if hashlib.sha256(temporary.read_bytes()).hexdigest() != SHA256:
                raise RuntimeError("Dataset does not match the pinned version.")
            temporary.replace(archive)
        finally:
            temporary.unlink(missing_ok=True)
    destination = base / "success-failure-v1"
    with zipfile.ZipFile(archive) as zipped:
        if sum(i.file_size for i in zipped.infolist()) > 250 * 1024 * 1024:
            raise RuntimeError("Dataset expands beyond its expected size.")
        for entry in zipped.infolist():
            path = Path(entry.filename)
            if path.is_absolute() or ".." in path.parts or len(path.parts) != 3:
                raise RuntimeError("Unexpected dataset path.")
            if path.parts[0] not in {"train", "valid", "test"} or path.parts[1] not in {"success", "failure"}:
                raise RuntimeError("Unexpected dataset labels.")
            if path.suffix.lower() not in {".png", ".jpg", ".jpeg"}:
                continue
            output = destination / path
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(zipped.read(entry))
    (destination / "SOURCE.md").write_text(f"Source: {SOURCE}\nAuthor: bshaurya\nKaggle lists MIT as the license.\nVersion: 1\nArchive SHA-256: {SHA256}\n226 train / 63 validation / 35 test images.\nNo claim of independence from public pretrained model training data.\n")
    print(destination)


if __name__ == "__main__":
    main()
