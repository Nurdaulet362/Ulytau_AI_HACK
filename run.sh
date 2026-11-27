#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo 'Сначала выполните: ./scripts/setup.sh'
  exit 1
fi
exec .venv/bin/python -m uvicorn ylg.api:app --host 127.0.0.1 --port "${YLG_PORT:-8780}"
