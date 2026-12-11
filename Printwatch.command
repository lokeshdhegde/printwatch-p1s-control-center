#!/usr/bin/env bash
cd "$(dirname "$0")"
(
  for attempt in {1..60}; do
    if curl --silent --fail "http://127.0.0.1:${PRINTWATCH_PORT:-8765}/api/state" >/dev/null 2>&1; then
      open "http://127.0.0.1:${PRINTWATCH_PORT:-8765}"
      exit 0
    fi
    sleep 0.25
  done
  open "http://127.0.0.1:${PRINTWATCH_PORT:-8765}"
) &
exec ./run.sh
