#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo "Run ./setup.sh first."
  exit 1
fi
export YOLO_CONFIG_DIR="$PWD/data/ultralytics"
export MPLCONFIGDIR="$PWD/data/matplotlib"
export PYTORCH_ENABLE_MPS_FALLBACK=1
export OTEL_SDK_DISABLED=true
if [ "$(uname -s)" = "Darwin" ] && command -v caffeinate >/dev/null 2>&1; then
  exec caffeinate -i .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port "${PRINTWATCH_PORT:-8765}" --no-access-log
else
  exec .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port "${PRINTWATCH_PORT:-8765}" --no-access-log
fi
