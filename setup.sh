#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export UV_CACHE_DIR="$PWD/.uv-cache"
export UV_PYTHON_INSTALL_DIR="$PWD/.python"
if command -v uv >/dev/null 2>&1; then
  uv python install 3.12
  uv sync --frozen --python 3.12
else
  P1S_PYTHON="${P1S_PYTHON:-python3.12}"
  if ! command -v "$P1S_PYTHON" >/dev/null 2>&1; then
    echo "Install uv (https://docs.astral.sh/uv/getting-started/installation/) or Python 3.12, then run ./setup.sh again."
    exit 1
  fi
  "$P1S_PYTHON" -m venv .venv
  .venv/bin/python -m pip install --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.txt
fi
.venv/bin/python scripts/download_model.py
echo "Ready. Run ./run.sh and open http://127.0.0.1:8765"
