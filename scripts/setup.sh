#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
if [ ! -x .bootstrap/bin/uv ]; then
  python3 -m venv .bootstrap
  .bootstrap/bin/python -m pip install uv==0.13.10
fi
.bootstrap/bin/uv python install 3.12
if [ ! -x .venv/bin/python ]; then
  .bootstrap/bin/uv venv --python 3.12 .venv
fi
.bootstrap/bin/uv pip sync --python .venv/bin/python requirements.lock
echo 'Окружение готово. Пример: .venv/bin/python scripts/download_samples.py'
echo 'Загрузка модели: .venv/bin/python scripts/cache_model.py'
echo 'Запуск: ./run.sh'
