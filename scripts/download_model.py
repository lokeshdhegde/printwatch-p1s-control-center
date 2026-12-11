#!/usr/bin/env python3
"""Install the two pinned local detection models; never execute downloaded code."""
import hashlib
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import MODEL, MODEL_FILENAME, MODEL_REPO, MODEL_REVISION, MODEL_SHA256
from app.config import OBICO_MODEL, OBICO_URL, OBICO_SHA256


def download(path, url, checksum, limit):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == checksum:
        print(f"{path.name} is installed and verified.")
        return
    temporary = path.with_suffix(".download")
    print(f"Downloading {path.name}…")
    try:
        with urllib.request.urlopen(url, timeout=60) as response, temporary.open("wb") as output:
            size = 0
            while chunk := response.read(65536):
                size += len(chunk)
                if size > limit:
                    raise RuntimeError("Unexpected model size; download aborted.")
                output.write(chunk)
        if hashlib.sha256(temporary.read_bytes()).hexdigest() != checksum:
            raise RuntimeError("Checkpoint checksum does not match the pinned public model.")
        temporary.replace(path)
        print("Model checkpoint installed and verified.")
    finally:
        temporary.unlink(missing_ok=True)


def main():
    download(MODEL, f"https://huggingface.co/{MODEL_REPO}/resolve/{MODEL_REVISION}/{MODEL_FILENAME}", MODEL_SHA256, 10 * 1024 * 1024)
    download(OBICO_MODEL, OBICO_URL, OBICO_SHA256, 210 * 1024 * 1024)


if __name__ == "__main__":
    main()
